#!/usr/bin/env python3
"""Common Shared Context client. Standard library only; works from other projects.

Credentials come from CONTEXT_AGENT_TOKEN, never CLI arguments. Same update ID +
same content is safe to retry. Do not publish credentials or unrelated projects.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request
from outbox import Outbox, OutboxError

class ClientError(Exception):
    pass

class Client:
    def __init__(self, base_url=None, token=None):
        self.base_url = (base_url or os.getenv('CONTEXT_API_URL', 'http://127.0.0.1:8010')).rstrip('/')
        self.token = token or os.getenv('CONTEXT_AGENT_TOKEN', '')
        url = urllib.parse.urlparse(self.base_url)
        if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ClientError('CONTEXT_API_URL must be an HTTP(S) URL without credentials, query or fragment')
        if url.scheme != 'https' and url.hostname not in ('localhost', '127.0.0.1', '::1'):
            raise ClientError('Remote connections require HTTPS')
        if not self.token:
            raise ClientError('Set CONTEXT_AGENT_TOKEN to the credential from Connect an agent')

    def request(self, method, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        request = urllib.request.Request(self.base_url + path, data=data, method=method,
            headers={'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json'})
        # Never forward credentials if a server redirects to another destination.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            try:
                detail = json.load(error).get('detail', 'Request rejected')
            except (ValueError, AttributeError):
                detail = 'Request rejected'
            raise ClientError(f'HTTP {error.code}: {detail}') from None
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ClientError('Cannot reach Shared Context. Check the server and CONTEXT_API_URL. The update was not acknowledged; retry with the SAME update ID.') from error

    def outbox(self):
        root = os.getenv('CONTEXT_OUTBOX_DIR')
        return Outbox(root, self.base_url, self.token) if root else None

    def flush(self):
        outbox = self.outbox()
        if not outbox:
            raise ClientError('Set CONTEXT_OUTBOX_DIR to a private directory to enable durable publishing')
        try:
            results = outbox.flush(lambda payload: self.request('POST', '/agent/updates', payload))
            return {'delivered': len(results), 'pending': 0}
        except OutboxError as error:
            raise ClientError(str(error)) from None

    def publish(self, thread_id, update_id, title, content):
        for label, value, maximum in [('thread',thread_id,200),('update ID',update_id,200),('title',title,160),('content',content,100000)]:
            if not isinstance(value,str) or not value.strip() or len(value)>maximum:
                raise ClientError(f'{label} must contain 1–{maximum} characters; the update was not queued')
        payload = {'thread_id': thread_id, 'update_id': update_id, 'title': title, 'content': content}
        outbox = self.outbox()
        if not outbox:
            return self.request('POST', '/agent/updates', payload)
        try:
            name = outbox.enqueue(payload)
            results = outbox.flush(lambda value: self.request('POST', '/agent/updates', value))
            if name not in results:
                # Another process may have delivered the same entry between
                # enqueue and flush. Ask the server for its idempotent receipt.
                return self.request('POST', '/agent/updates', payload)
            return results[name]
        except (OutboxError, ClientError) as error:
            raise ClientError(str(error) + ' Pending updates remain in the private outbox; retry flush with the same credential.') from None


def claude_hook(client):
    """Opt-in project hook; captures only a completed assistant text turn.

    Both project and transcript roots must be explicitly configured. No installation
    or changes to agent settings happen automatically.
    """
    event = json.load(sys.stdin)
    if event.get('hook_event_name') != 'Stop' or event.get('stop_hook_active'):
        return {'skipped': True, 'reason': 'Not a completed outer turn'}
    project_setting = os.getenv('CONTEXT_PROJECT_ROOT')
    transcript_setting = os.getenv('CONTEXT_TRANSCRIPT_ROOT')
    if not project_setting or not transcript_setting:
        raise ClientError('Hook requires explicit CONTEXT_PROJECT_ROOT and CONTEXT_TRANSCRIPT_ROOT')
    project = Path(project_setting).expanduser().resolve()
    cwd = Path(event.get('cwd', '/')).resolve()
    if cwd != project and project not in cwd.parents:
        return {'skipped': True, 'reason': 'Different project'}
    path = Path(event.get('transcript_path', '')).expanduser().resolve()
    root = Path(transcript_setting).expanduser().resolve()
    if root not in path.parents or not path.is_file():
        raise ClientError('Transcript is outside the explicitly allowed transcript directory')
    if path.stat().st_size > 20_000_000:
        raise ClientError('Transcript exceeds the hook size limit; publish a selected update instead')
    final = None
    for line in path.read_text().splitlines():
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if message.get('type') == 'assistant':
            blocks = message.get('message', {}).get('content', [])
            text = '\n'.join(block.get('text', '') for block in blocks if isinstance(block, dict) and block.get('type') == 'text') if isinstance(blocks, list) else ''
            if text.strip():
                final = (message.get('uuid'), text)
    if not final:
        return {'skipped': True, 'reason': 'No completed assistant text found'}
    session_id = str(event.get('session_id') or '')
    if not session_id:
        raise ClientError('Hook event has no stable session ID')
    message_id, text = final
    turn_id = str(message_id or hashlib.sha256(text.encode()).hexdigest())
    return client.publish(session_id, session_id + ':' + turn_id, os.getenv('CONTEXT_THREAD_TITLE', project.name), text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('check', help='Verify this project-scoped connection')
    commands.add_parser('flush', help='Retry the private outbox using the same endpoint and credential')
    publish = commands.add_parser('publish', help='Append an update to a stable thread')
    publish.add_argument('--thread', required=True)
    publish.add_argument('--update-id', required=True, help='Reuse this ID for a retry, use a new one for a new turn')
    publish.add_argument('--title', required=True)
    publish.add_argument('--file', default='-', help='UTF-8 file or - for standard input')
    context = commands.add_parser('context', help='Retrieve only human-confirmed project knowledge')
    context.add_argument('--query', default='')
    commands.add_parser('claude-hook', help='Opt-in completed-turn Claude Code hook (see docs/connect-agents.md)')
    args = parser.parse_args(argv)
    try:
        client = Client()
        if args.command == 'check':
            result = client.request('POST', '/agent/check')
        elif args.command == 'flush':
            result = client.flush()
        elif args.command == 'publish':
            text = sys.stdin.read() if args.file == '-' else Path(args.file).read_text()
            result = client.publish(args.thread, args.update_id, args.title, text)
        elif args.command == 'context':
            result = client.request('GET', '/agent/context?' + urllib.parse.urlencode({'q': args.query}))
        else:
            result = claude_hook(client)
        print(json.dumps(result, indent=2))
        return 0
    except (ClientError, OSError, ValueError) as error:
        print(f'Shared Context: {error}', file=sys.stderr)
        return 1

if __name__ == '__main__':
    sys.exit(main())

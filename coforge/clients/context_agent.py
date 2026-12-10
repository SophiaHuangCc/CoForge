#!/usr/bin/env python3
"""Common CoForge client. Standard library only; works from other projects.

Credentials come from CONTEXT_AGENT_TOKEN or the private file `coforge.py connect`
writes, never CLI arguments. Same update ID + same content is safe to retry. Do not
publish credentials or unrelated projects.
"""
import argparse
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from outbox import Outbox, OutboxError

# Control characters, plus Unicode separators and bidirectional overrides that can
# rewrite what a terminal shows. Newlines stay: this client's own messages use them.
_UNPRINTABLE = re.compile('[\x00-\x09\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069]')


def printable(text):
    """Remote or log-derived text made safe for a terminal. Display only, never uploads."""
    return _UNPRINTABLE.sub('', str(text)).encode('utf-8', 'replace').decode('utf-8')


# What an error says when its reply carried no detail of its own, as from a proxy or tunnel.
NO_DETAIL = 'Request rejected'
UNREACHABLE = 'Cannot reach CoForge. Check the server and CONTEXT_API_URL. The update was not acknowledged; retry with the SAME update ID.'
BAD_ADDRESS = 'CONTEXT_API_URL must be an HTTP(S) URL without credentials, query or fragment'


class ClientError(Exception):
    def __init__(self, message, status=None, detail=None):
        super().__init__(message)
        self.status = status
        self.detail = detail


def coforge_home():
    return Path(os.getenv('COFORGE_HOME') or Path.home() / '.coforge')


def load_config():
    try:
        value = json.loads((coforge_home() / 'config.json').read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(config):
    home = coforge_home()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(home, 0o700)
    path = home / 'config.json'
    # A running watcher reads this on every pass, so it must never see half a file.
    temporary = path.with_suffix(f'.{os.getpid()}.tmp')
    descriptor = os.open(temporary, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w') as handle:
        json.dump(config, handle, indent=2)
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    return path


class Client:
    def __init__(self, base_url=None, token=None, allow_insecure_http=None):
        config = load_config()
        self.base_url = (base_url or os.getenv('CONTEXT_API_URL') or config.get('server') or 'http://127.0.0.1:8010').rstrip('/')
        self.token = token or os.getenv('CONTEXT_AGENT_TOKEN') or config.get('token', '')
        if allow_insecure_http is None:
            allow_insecure_http = bool(config.get('allow_insecure_http')) or os.getenv('COFORGE_ALLOW_INSECURE_HTTP') == '1'
        url = urllib.parse.urlparse(self.base_url)
        if url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ClientError(BAD_ADDRESS)
        if url.scheme != 'https' and url.hostname not in ('localhost', '127.0.0.1', '::1') and not allow_insecure_http:
            raise ClientError('Remote connections require HTTPS. On a private network you trust, pass --allow-insecure-http to connect.')
        if not self.token:
            raise ClientError('Run `python3 coforge.py connect --server <URL>`, or set CONTEXT_AGENT_TOKEN, using the credential from Computers')

    @contextmanager
    def _response(self, method, path, payload=None, timeout=20, failure_message=UNREACHABLE):
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
        request = urllib.request.Request(self.base_url + path, data=data, method=method,
            headers={'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json', 'User-Agent': 'coforge-client/0.4'})
        # Never forward credentials if a server redirects to another destination.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        try:
            handlers = [NoRedirect()]
            if urllib.parse.urlparse(self.base_url).hostname in ('localhost', '127.0.0.1', '::1'):
                handlers.append(urllib.request.ProxyHandler({}))
            with urllib.request.build_opener(*handlers).open(request, timeout=timeout) as response:
                yield response
        except urllib.error.HTTPError as error:
            try:
                detail = json.load(error).get('detail', NO_DETAIL)
            except (ValueError, AttributeError, RecursionError, OSError, http.client.HTTPException):
                detail = NO_DETAIL
            raise ClientError(f'HTTP {error.code}: {detail}{self.address_hint(error.code, detail)}', error.code, detail) from None
        except (OSError, http.client.HTTPException, json.JSONDecodeError, UnicodeDecodeError, RecursionError) as error:
            # A cut-off body or a proxy's HTML page means this was not acknowledged either.
            raise ClientError(failure_message) from error

    def request(self, method, path, payload=None, timeout=20):
        with self._response(method, path, payload, timeout) as response:
            return json.load(response)

    def download_project_context(self):
        """Stream the website's full project snapshot into this connector's private downloads."""
        with self._response('GET', '/agent/history/export', timeout=120,
                            failure_message='Could not download the complete project history. Check the connection and retry.') as response:
            # A hosting proxy can replace Content-Length with chunked framing.
            sizes = (response.headers.get_all('X-CoForge-Export-Bytes', [])
                     + response.headers.get_all('Content-Length', []))
            if (response.status != 200 or response.headers.get('Content-Range') is not None
                    or not response.headers.get('Content-Type') or response.headers.get_content_type() != 'text/plain'
                    or not sizes or any(len(s) > 20 or not s.isascii() or not s.isdecimal() for s in sizes)):
                raise ClientError('CoForge did not return a complete text export. Check the server version.')
            size = int(sizes[0])
            if any(int(s) != size for s in sizes[1:]):
                raise ClientError('CoForge did not return a complete text export. Check the server version.')
            directory = coforge_home().absolute() / 'downloads'
            partial = None
            try:
                directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=directory, prefix='project-context-', suffix='.part', delete=False) as file:
                    partial = Path(file.name)
                    while chunk := response.read(64 * 1024):
                        file.write(chunk)
                    written = file.tell()
                if not written or written != size:
                    raise ClientError('The project download was incomplete. Request it again.')
                destination = partial.with_suffix('.txt')
                os.link(partial, destination)  # Publish only completed files, without overwriting a previous download.
                return {'path': str(destination), 'bytes': written}
            except OSError as error:
                raise ClientError('Could not complete the download. Check the connection and local disk space.') from error
            finally:
                if partial is not None:
                    partial.unlink(missing_ok=True)

    def address_hint(self, status, detail):
        # What a server answers to an address it was not told about, before any of its own code runs.
        if status != 400 or detail not in (NO_DETAIL, 'Invalid host header'):
            return ''
        return f". The server's COFORGE_ALLOWED_HOSTS must include this address ({urllib.parse.urlparse(self.base_url).hostname}). Whoever runs the server can add it and restart."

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
        print(f'CoForge: {printable(error)}', file=sys.stderr)
        return 1

if __name__ == '__main__':
    sys.exit(main())

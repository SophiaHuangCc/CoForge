#!/usr/bin/env python3
"""Pair one local assistant project with CoForge. Standard library, Python 3.9+."""
import argparse
import contextlib
import fcntl
import getpass
import hashlib
import http.client
import io
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile


class SetupError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def origin(value):
    try:
        url = urllib.parse.urlsplit(value)
        port = url.port
    except ValueError:
        raise SetupError('Invalid CoForge address.') from None
    if (url.scheme not in ('http', 'https') or not url.hostname or url.username is not None
            or url.password is not None or url.path not in ('', '/') or url.query or url.fragment
            or any(ord(c) < 33 or c == '\\' for c in value)):
        raise SetupError('Use the CoForge origin only, without a path, credentials, query, or fragment.')
    if url.scheme != 'https' and url.hostname not in ('localhost', '127.0.0.1', '::1'):
        raise SetupError('Use HTTPS for a remote CoForge server.')
    host = f'[{url.hostname}]' if ':' in url.hostname else url.hostname
    return f'{url.scheme}://{host}' + (f':{port}' if port is not None else '')


def request(server, path, *, token=None, data=None, bundle=False):
    headers = {'Accept': 'application/zip' if bundle else 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(server + '/api' + path, data=body, headers=headers)
    handlers = [NoRedirect()]
    if urllib.parse.urlsplit(server).hostname in ('localhost', '127.0.0.1', '::1'):
        handlers.append(urllib.request.ProxyHandler({}))
    try:
        with urllib.request.build_opener(*handlers).open(req, timeout=30) as response:
            limit = 8_000_000 if bundle else 16_000_000
            content = response.read(limit + 1)
            if len(content) > limit:
                raise SetupError('The server response exceeded the setup limit.')
            if bundle:
                return content
            result = json.loads(content)
            if not isinstance(result, dict):
                raise SetupError('Unexpected CoForge response.')
            return result
    except urllib.error.HTTPError as exc:
        status = exc.code
        exc.close()
        if path.endswith('/redeem') and status in (400, 401, 403, 404, 409, 410):
            raise SetupError('Pairing expired or was already used. Copy a fresh prompt in CoForge.') from None
        raise SetupError(f'CoForge returned HTTP {status} for {path}.') from None
    except (OSError, http.client.HTTPException, ValueError):
        raise SetupError('Could not read the expected response from CoForge.') from None


def safe_dir(path, private=False):
    if path.is_symlink():
        raise SetupError(f'Choose a regular directory instead of the symbolic link at {path}.')
    path.mkdir(mode=0o700, exist_ok=True)
    if not path.is_dir() or (private and (path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077)):
        raise SetupError(f'Expected a private directory owned by you at {path}.')


def read_file(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise SetupError(f'Expected a regular file at {path}.')
    return path.read_bytes() if path.exists() else None


UNSET = object()


def write_file(path, data, original=UNSET):
    existing = read_file(path)
    if original is not UNSET and original != existing:
        raise SetupError(f'{path} changed during setup. Run the same prompt again.')
    if data == existing:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        try:
            file.write(data)
            file.flush()
            if existing is not None:
                os.chmod(temp, stat.S_IMODE(path.stat().st_mode))
            if read_file(path) != existing:
                raise SetupError(f'{path} changed during setup. Run the same prompt again.')
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def json_bytes(value):
    return (json.dumps(value, indent=2) + '\n').encode()


def key(*parts):
    return hashlib.sha256('\0'.join(parts).encode()).hexdigest()


WORKER_MODULES = ('sharing_service.py', 'sharing_worker.py', 'conversation_sources.py',
                  'coforge.py', 'context_agent.py', 'outbox.py')


def read_bundle(data, sharing=False):
    required = ('context_agent.py', 'context_mcp.py', 'outbox.py', 'skills/coforge-project-context/SKILL.md')
    if sharing:
        required = tuple(dict.fromkeys(required + WORKER_MODULES))
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > 50 or len(entries) != len(set(i.filename for i in entries)):
            raise SetupError('Unexpected client bundle contents.')
        for i in entries:
            parts = i.filename.split('/')
            if (parts[0] != 'coforge-client' or any(p in ('', '.', '..') or '\\' in p for p in parts)
                    or stat.S_ISLNK(i.external_attr >> 16) or i.file_size > 4_000_000):
                raise SetupError('Unexpected path or size in the client bundle.')
        if not all('coforge-client/' + name in archive.namelist() for name in required):
            raise SetupError('The downloaded client is missing a required file.')
        return {name: archive.read('coforge-client/' + name) for name in required}


def configure_mcp(project, assistant, name, command):
    entry = {'command': command[0], 'args': command[1:]}
    if assistant == 'claude':
        cli = shutil.which('claude')
        if not cli:
            raise SetupError('The Claude Code CLI is unavailable for local MCP registration.')
        entry['type'] = 'stdio'
        options = dict(cwd=project, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        try:
            added = subprocess.run([cli, 'mcp', 'add-json', '--scope', 'local', name, json.dumps(entry)], **options)
            if added.returncode:
                # Repeating a completed pairing must preserve the existing registration.
                found = subprocess.run([cli, 'mcp', 'get', name], **options)
                lines = {line.strip() for line in found.stdout.splitlines()}
                if (found.returncode or not any(s.startswith('Scope: Local config') for s in lines)
                        or 'Command: ' + command[0] not in lines or 'Args: ' + ' '.join(command[1:]) not in lines):
                    raise SetupError('Claude Code could not register this project-local MCP server.')
        except subprocess.TimeoutExpired:
            raise SetupError('Claude Code timed out during project-local MCP registration.') from None
    else:
        parent = project / '.codex'
        safe_dir(parent)
        path = parent / 'config.toml'
        existing = read_file(path)
        content = (existing or b'').decode()
        block = (f'[mcp_servers.{name}]\ncommand = {json.dumps(command[0], ensure_ascii=False)}\n'
                 f'args = {json.dumps(command[1:], ensure_ascii=False)}\n')
        merged = content.rstrip('\n') + ('\n\n' if content else '') + block
        try:
            import tomllib
        except ImportError:  # Python 3.9/3.10 have no standard TOML parser.
            # Ask a local newer interpreter to parse the proposed file without exposing it in argv.
            if content.strip():
                candidates = ('python3.14', 'python3.13', 'python3.12', 'python3.11', 'python3')
                program = ('import json, sys, tomllib\n'
                           'original, merged, name, entry = json.load(sys.stdin)\n'
                           'if tomllib.loads(original).get("mcp_servers", {}).get(name) == entry: sys.exit(3)\n'
                           'sys.exit(0 if tomllib.loads(merged)["mcp_servers"][name] == entry else 2)')
                for executable in candidates:
                    path_to_python = shutil.which(executable)
                    if path_to_python and os.path.realpath(path_to_python) != os.path.realpath(sys.executable):
                        result = subprocess.run([path_to_python, '-I', '-c', program], text=True, capture_output=True,
                                                input=json.dumps([content, merged, name, entry]))
                        if result.returncode == 3:
                            return
                        if result.returncode == 0:
                            break
                else:
                    raise SetupError('Could not validate the existing Codex TOML. Use Python 3.11+ to retry.')
        else:
            try:
                if tomllib.loads(content).get('mcp_servers', {}).get(name) == entry:
                    return
                if tomllib.loads(merged)['mcp_servers'][name] != entry:
                    raise ValueError
            except (ValueError, KeyError, TypeError, AttributeError):
                raise SetupError('Could not add the server while preserving the existing Codex TOML.') from None
        write_file(path, merged.encode(), existing)


def skill(project, assistant, name, template, commands):
    parent = project
    for part in ('.claude' if assistant == 'claude' else '.agents', 'skills', name):
        parent = parent / part
        safe_dir(parent)
    target = parent / 'SKILL.md'
    text = template.decode().replace('name: coforge-project-context\n', f'name: {name}\n', 1)
    text += (f'\nUse MCP server `{name}` for this connection. If this session has not loaded its MCP tools, '
             'run the installed command below to download the shared history and read the returned file.\n\n'
             + '```sh\n' + commands['export'] + '\n```\n')
    content = text.encode()
    existing = read_file(target)
    if existing not in (None, content):
        raise SetupError(f'A different skill already exists at {target}.')
    write_file(target, content, existing)


def installed(action):
    profile = Path(__file__).resolve().parent
    receipt = json.loads((profile / 'credential.json').read_bytes())
    client_dir = profile / receipt.get('runtime', 'client')
    # Agent hosts may have credentials for a different project in their environment.
    os.environ['COFORGE_HOME'] = str(profile)
    os.environ['CONTEXT_API_URL'] = receipt['server'] + '/api'
    os.environ['CONTEXT_AGENT_TOKEN'] = receipt['token']
    os.environ.pop('COFORGE_ALLOW_INSECURE_HTTP', None)
    sys.path.insert(0, str(client_dir))
    if action == 'mcp':
        import context_mcp
        return context_mcp.main(history_read_only=True)
    from context_agent import Client, ClientError
    try:
        client = Client()
        result = client.download_project_context() if action == 'export' else client.request('GET', '/agent/conversations')
        print(json.dumps(result, ensure_ascii=True))
    except ClientError:
        raise SetupError('CoForge could not read this project. Check the connection or pair again.') from None
    return 0


def pair(args, project, private, code):
    server = origin(args.server)
    scope = key(server, args.workspace, args.account, str(project), args.assistant)[:20]
    share = args.enable_sharing
    binding = private.parent / 'sharing-devices' / scope
    if share:
        if sys.platform not in ('darwin', 'linux'):
            raise SetupError('Background sharing is supported on macOS and Linux with systemd.')
        safe_dir(binding.parent, private=True)
        safe_dir(binding, private=True)
        device_id_path = binding / 'install-id'
        if read_file(device_id_path) is None:
            write_file(device_id_path, secrets.token_hex(16).encode())
        device_id = read_file(device_id_path).decode()
        if not re.fullmatch(r'[0-9a-f]{32}', device_id):
            raise SetupError('Invalid local device identity.')
    attempt_id = key(server, str(project), args.assistant, code)
    attempt = (binding if share else private) / ('pair-' + attempt_id + '.json')
    previous = read_file(attempt)
    if previous:
        receipt = json.loads(previous)
        if 'profile' in receipt:
            receipt = json.loads((private / receipt['profile'] / 'credential.json').read_bytes())
            if share:
                receipt['device_token'] = json.loads(read_file(binding / 'device.json'))['token']
    else:
        data = {'code': code}
        if share:
            data['device_id'] = device_id
        receipt = request(server, '/agent/pairings/redeem', data=data)
    fields = ('token', 'user_id', 'workspace_id', 'workspace_name')
    if (not all(isinstance(receipt.get(k), str) and receipt[k] for k in fields)
            or not re.fullmatch(r'cf_agent_[A-Za-z0-9_-]{43}', receipt['token'])):
        raise SetupError('Incomplete project pairing response.')
    if args.workspace != receipt['workspace_id'] or args.account != receipt['user_id']:
        raise SetupError('This pairing belongs to a different account or project.')
    checked = request(server, '/agent/check', token=receipt['token'], data={})
    if (checked.get('workspace_id') != receipt['workspace_id'] or checked.get('owner_id') != receipt['user_id']
            or checked.get('history_read_only') is not True or checked.get('can_read_history') is not True or checked.get('can_publish_summary') is not False
            or checked.get('can_capture') is not False or checked.get('can_read_context') is not False):
        raise SetupError('The credential does not match the expected read-only project and account.')
    if share:
        token = receipt.get('device_token')
        if not isinstance(token, str) or not re.fullmatch(r'cf_agent_[A-Za-z0-9_-]{43}', token) or token == receipt['token']:
            raise SetupError('This prompt does not authorize sharing. Copy a new computer setup prompt from your project.')
        access = request(server, '/agent/check', token=token, data={})
        if (access.get('workspace_id') != args.workspace or access.get('owner_id') != args.account
                or access.get('can_share_selected_chats') is not True or access.get('can_capture') is not False
                or access.get('can_read_context') is not False
                or access.get('can_read_history') is not False):
            raise SetupError('The sharing credential does not match this project, account, and permission.')
    if not previous:
        # A transient failure fetching the client can resume with the same prompt on this device.
        write_file(attempt, json_bytes({k: receipt[k] for k in fields + (('device_token',) if share else ())}))
    listing = request(server, '/agent/conversations', token=receipt['token'])
    if listing.get('workspace_id') != receipt['workspace_id'] or not isinstance(listing.get('conversations'), list):
        raise SetupError('Could not verify shared chat access for this project.')
    archive = read_bundle(request(server, '/client/download', token=receipt['token'], bundle=True), sharing=share)
    profile = private / scope
    safe_dir(profile, private=True)
    # Publish the new credential only after all modules it needs are present together.
    modules = ('context_agent.py', 'context_mcp.py', 'outbox.py')
    version = key(*(hashlib.sha256(archive[module]).hexdigest() for module in modules))[:16]
    client_dir = profile / ('client-' + version)
    safe_dir(client_dir, private=True)
    for filename in modules:
        write_file(client_dir / filename, archive[filename])
    launcher = profile / 'agent_setup.py'
    write_file(launcher, Path(__file__).resolve().read_bytes())
    write_file(profile / 'credential.json', json_bytes({**{k: receipt[k] for k in fields}, 'server': server, 'runtime': client_dir.name}))
    if share:
        version = key(*(hashlib.sha256(archive[module]).hexdigest() for module in WORKER_MODULES))[:16]
        runtime = binding / ('client-' + version)
        safe_dir(runtime, private=True)
        for module in WORKER_MODULES:
            write_file(runtime / module, archive[module])
        config = binding / 'device.json'
        variable, folder = ('CODEX_HOME', '.codex') if args.assistant == 'codex' else ('CLAUDE_CONFIG_DIR', '.claude')
        assistant_home = Path(os.environ.get(variable) or Path.home() / folder).expanduser().resolve()
        write_file(config, json_bytes(dict(token=token, project=str(project), assistant=args.assistant, assistant_home=str(assistant_home),
                                           server=server, workspace_id=args.workspace, user_id=args.account)))
        spec = importlib.util.spec_from_file_location('coforge_sharing_service', runtime / 'sharing_service.py')
        service = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(service)
        try:
            service.install(scope, runtime / 'sharing_worker.py', config, write_file, safe_dir)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise SetupError(f'Background sharing setup needs attention. Run the same prompt to retry. {exc}') from None
        print('Background helper started. On the website, open Connect a chat and choose a title.')
    write_file(attempt, json_bytes({'profile': scope}))
    name = 'coforge-' + scope
    base = [sys.executable, '-I', str(launcher)]
    commands = {op: shlex.join(base + [op]) for op in ('read', 'export')}
    partial = False
    for install in (lambda: skill(project, args.assistant, name, archive['skills/coforge-project-context/SKILL.md'], commands),
                    lambda: configure_mcp(project, args.assistant, name, base + ['mcp'])):
        try:
            install()
        except (SetupError, OSError, ValueError) as exc:
            partial = True
            print(f'Project integration needs attention: {exc}', file=sys.stderr)
    print('Verified access to ' + json.dumps(receipt['workspace_name']) + f' ({len(listing["conversations"])} shared chats).')
    if not partial:
        print(f'Installed project skill and MCP server {name}.')
    print('List shared chats now: ' + commands['read'])
    print('Download full project context now: ' + commands['export'])
    return 2 if partial else 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        if sys.platform == 'darwin' and not ssl.get_default_verify_paths().cafile and Path('/etc/ssl/cert.pem').is_file():
            os.environ.setdefault('SSL_CERT_FILE', '/etc/ssl/cert.pem')
        if len(argv) == 1 and argv[0] in ('read', 'export', 'mcp'):
            return installed(argv[0])
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--enable-sharing', action='store_true')
        parser.add_argument('--assistant', choices=['codex','claude'], required=True)
        parser.add_argument('--project', required=True)
        parser.add_argument('--server', required=True)
        parser.add_argument('--workspace', required=True)
        parser.add_argument('--account', required=True)
        args = parser.parse_args(argv)
        origin(args.server)
        project = Path(args.project).expanduser().resolve(strict=True)
        home = Path.home().resolve()
        if not project.is_dir() or project == home or project in home.parents:
            raise SetupError('Choose a project folder separate from your home directory.')
        code = (getpass.getpass('CoForge pairing code: ') if sys.stdin.isatty() else sys.stdin.readline(128)).strip()
        if not re.fullmatch(r'cf_pair_[a-zA-Z0-9_-]{32}', code):
            raise SetupError('Expected a CoForge pairing code on standard input.')
        base = home / '.coforge'
        if project == base or base in project.parents:
            raise SetupError('Choose a workspace outside the private CoForge client directory.')
        safe_dir(base)
        if base.stat().st_uid != os.getuid() or base.stat().st_mode & 0o022:
            raise SetupError(f'Only your account should be able to modify {base}.')
        private = base / 'agent-pairings'
        safe_dir(private, private=True)
        with contextlib.ExitStack() as stack:
            lock = os.open(private / 'setup.lock', os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR, 0o600)
            stack.callback(os.close, lock)
            fcntl.flock(lock, fcntl.LOCK_EX)
            return pair(args, project, private, code)
    except (SetupError, OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
        print(f'CoForge: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

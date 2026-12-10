"""A synthetic project and temporary home exercise both phases of agent pairing."""
import io
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
from threading import Thread
import zipfile

import pytest

CLIENTS = Path(__file__).resolve().parents[2] / 'clients'
sys.path.insert(0, str(CLIENTS))
import agent_setup as setup

PAIR = 'cf_pair_' + 'e' * 32
TOKEN = 'cf_agent_' + 'z' * 43
TEXT = b'Synthetic project decision: use a shared database.\n'


def archive(extra=None):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        for name in ('context_agent.py', 'context_mcp.py', 'outbox.py', 'skills/coforge-project-context/SKILL.md'):
            z.write(CLIENTS / name, 'coforge-client/' + name)
        if extra is not None:
            z.writestr(extra, 'bad entry')
    return out.getvalue()


@pytest.fixture
def pair_server():
    calls = []
    state = {'fail_bundle': False, 'unsafe_scope': False, 'redirect': False}
    bundle = archive()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.do_GET()

        def do_GET(self):
            auth = self.headers.get('Authorization')
            calls.append((self.path, auth))
            size = int(self.headers.get('Content-Length') or '0')
            data = json.loads(self.rfile.read(size)) if size else {}
            status, kind = 200, 'application/json'
            if self.path == '/api/agent/pairings/redeem' and data.get('code') == PAIR:
                payload = {'workspace_id': 'w', 'user_id': 'u', 'workspace_name': 'Demo', 'token': TOKEN}
            elif auth != 'Bearer ' + TOKEN:
                status, payload = 401, {}
            elif self.path == '/api/agent/check':
                payload = {'workspace_id': 'w', 'owner_id': 'u', 'can_read_history': True, 'history_read_only': True,
                           'can_publish_summary': False, 'can_capture': state['unsafe_scope'], 'can_read_context': False}
            elif self.path.startswith('/api/agent/conversations'):
                payload = {'workspace_id': 'w', 'conversations': [{'id': 'chat-1', 'title': 'Shared test'}]}
            elif self.path == '/api/client/download':
                if state['redirect']:
                    self.send_response(307)
                    self.send_header('Location', '/unexpected')
                    self.end_headers()
                    return
                status = 503 if state['fail_bundle'] else 200
                kind, payload = 'application/zip', bundle
            elif self.path == '/api/agent/history/export':
                kind, payload = 'text/plain', TEXT
            else:
                status, payload = 404, {}
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Content-Type', kind)
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}', calls, state
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def local(tmp_path):
    home, project = tmp_path / 'home', tmp_path / 'project with spaces'
    home.mkdir()
    project.mkdir()
    env = {'PATH': os.environ['PATH'], 'HOME': str(home), 'CLAUDE_CONFIG_DIR': str(home / '.claude'),
           'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1', 'CONTEXT_API_URL': 'http://127.0.0.1:1',
           'COFORGE_HOME': str(tmp_path / 'wrong-account'), 'CONTEXT_AGENT_TOKEN': 'unrelated-token',
           'http_proxy': 'http://127.0.0.1:1', 'no_proxy': ''}
    return home, project, env


def install(local, pair_server, assistant='codex', workspace='w'):
    _, project, env = local
    return subprocess.run([sys.executable, '-I', str(CLIENTS / 'agent_setup.py'), '--assistant', assistant,
                           '--server', pair_server[0], '--workspace', workspace, '--account', 'u', '--project', '.'],
                          input=PAIR + '\n', cwd=project, env=env, text=True, capture_output=True, timeout=40)


def test_claude_registration_requests_local_scope_and_stdio(tmp_path, monkeypatch):
    # Check the command contract even on runners without a native Claude CLI.
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs['cwd']))
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(setup.shutil, 'which', lambda name: '/test-bin/claude' if name == 'claude' else None)
    monkeypatch.setattr(setup.subprocess, 'run', run)
    command = ['python3', '-I', '/synthetic profile/agent_setup.py', 'mcp']
    setup.configure_mcp(tmp_path, 'claude', 'coforge-test', command)
    (args, directory), = calls
    assert directory == tmp_path and args[:-1] == ['/test-bin/claude', 'mcp', 'add-json', '--scope', 'local', 'coforge-test']
    assert json.loads(args[-1]) == {'type': 'stdio', 'command': 'python3', 'args': command[1:]}


@pytest.mark.parametrize('assistant', ['codex', 'claude'])
def test_project_pairing_and_immediate_reads_with_stale_ambient_credentials(local, pair_server, assistant):
    home, project, env = local
    if assistant == 'claude' and not shutil.which('claude'):
        pytest.skip('Claude CLI unavailable')
    if assistant == 'codex':
        (project / '.codex').mkdir()
        (project / '.codex/config.toml').write_text('# keep this\n[mcp_servers.other]\ncommand = "existing"\n')
    outcome = install(local, pair_server, assistant)
    assert outcome.returncode == 0, outcome.stderr
    again = install(local, pair_server, assistant)
    assert again.returncode == 0, again.stderr
    assert (TOKEN not in outcome.stdout + outcome.stderr and PAIR not in outcome.stdout + outcome.stderr)
    assert [p for p, _ in pair_server[1]].count('/api/agent/pairings/redeem') == 1
    profile = next((home / '.coforge/agent-pairings').glob('*/credential.json')).parent
    assert stat.S_IMODE(profile.stat().st_mode) == 0o700
    assert stat.S_IMODE((profile / 'credential.json').stat().st_mode) == 0o600
    skills = list(project.glob('.*/skills/*/SKILL.md'))
    assert len(skills) == 1 and 'export' in skills[0].read_text()
    assert all(TOKEN not in file.read_text() for file in project.rglob('*') if file.is_file())
    base = [sys.executable, '-I', str(profile / 'agent_setup.py')]
    read = subprocess.run(base + ['read'], env=env, text=True, capture_output=True, check=True)
    assert json.loads(read.stdout)['conversations'][0]['id'] == 'chat-1'
    command = next(line.split(': ', 1)[1] for line in outcome.stdout.splitlines() if line.startswith('Download full project context now:'))
    saved = subprocess.run(shlex.split(command), cwd=project, env=env, capture_output=True, check=True)
    assert Path(json.loads(saved.stdout)['path']).read_bytes() == TEXT
    protocol = [{'jsonrpc':'2.0','id':1,'method':'initialize','params':{}},
                {'jsonrpc':'2.0','method':'notifications/initialized'},
                {'jsonrpc':'2.0','id':2,'method':'tools/list'},
                {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'publish_conversation_summary',
                 'arguments':{'conversation_id':'chat-1','summary':{'overview':'a','status':'b'}}}}]
    rpc = subprocess.run(base + ['mcp'], input=''.join(json.dumps(x)+'\n' for x in protocol), env=env,
                         text=True, capture_output=True, check=True)
    _, tools, rejected = (json.loads(line) for line in rpc.stdout.splitlines())
    names = {t['name'] for t in tools['result']['tools']}
    assert {'check_connection', 'download_project_context'} <= names
    assert not names.intersection({'publish_update', 'publish_conversation_summary', 'get_coforge_context'})
    assert rejected['result']['isError'] and all('/summary' not in path for path, _ in pair_server[1])
    if assistant == 'codex':
        import tomllib
        config = tomllib.loads((project / '.codex/config.toml').read_text())
        assert config['mcp_servers']['other'] == {'command': 'existing'}
        assert len(config['mcp_servers']) == 2
    else:
        name = skills[0].parent.name
        get = subprocess.run(['claude','mcp','get',name],cwd=project,env=env,text=True,capture_output=True,timeout=30)
        assert get.returncode == 0 and 'Local config' in get.stdout and 'Connected' in get.stdout
        assert not (project / '.mcp.json').exists()


def test_wrong_scope_rejected_before_any_project_installation(local, pair_server):
    assert install(local, pair_server, workspace='other').returncode == 1
    pair_server[2]['unsafe_scope'] = True
    assert install(local, pair_server).returncode == 1
    assert not list(local[1].iterdir())
    assert not list(local[0].rglob('*.json'))


def test_retry_after_bundle_failure_does_not_spend_code_again(local, pair_server):
    pair_server[2]['fail_bundle'] = True
    assert install(local, pair_server).returncode == 1
    pair_server[2]['fail_bundle'] = False
    assert install(local, pair_server).returncode == 0
    assert [p for p, _ in pair_server[1]].count('/api/agent/pairings/redeem') == 1


def test_bearer_is_never_forwarded_on_redirect(local, pair_server):
    pair_server[2]['redirect'] = True
    response = install(local, pair_server)
    assert response.returncode == 1 and 'HTTP 307' in response.stderr
    assert TOKEN not in response.stderr
    assert '/unexpected' not in [p for p, _ in pair_server[1]]


def test_conflicting_config_is_preserved_and_fallback_is_usable(local, pair_server):
    _, project, env = local
    target = project / '.codex'
    target.mkdir()
    config = target / 'config.toml'
    config.write_text('invalid TOML!')
    response = install(local, pair_server)
    assert response.returncode == 2 and 'Verified access' in response.stdout and 'Installed project skill and MCP' not in response.stdout
    assert config.read_text() == 'invalid TOML!'
    command = response.stdout.split('List shared chats now: ')[1].splitlines()[0]
    result = subprocess.run(shlex.split(command), env=env, capture_output=True, check=True)
    assert json.loads(result.stdout)['workspace_id'] == 'w'


@pytest.mark.parametrize('url', ['https://u:p@example.test', 'http://example.test', 'https://example.test/path', 'https://example.test/#secret'])
def test_origin_rejects_unexpected_urls(url):
    with pytest.raises(setup.SetupError):
        setup.origin(url)


def test_zip_extraction_and_project_skill_paths_are_confined(tmp_path):
    for name in ('../other', 'coforge-client/../other', '/coforge-client/other'):
        with pytest.raises(setup.SetupError):
            setup.read_bundle(archive(name))
    link = zipfile.ZipInfo('coforge-client/link')
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(setup.SetupError):
        setup.read_bundle(archive(link))
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    (tmp_path / '.agents').symlink_to(elsewhere)
    with pytest.raises(setup.SetupError):
        setup.skill(tmp_path, 'codex', 'coforge-test', b'contents', {'export':'command'})
    assert not list(elsewhere.iterdir())


def test_computer_setup_retries_without_redeeming_twice_or_exposing_upload_key(local, monkeypatch):
    from types import SimpleNamespace
    home, project, _ = local
    monkeypatch.setenv('HOME', str(home))
    private = home / '.coforge/agent-pairings'
    private.mkdir(parents=True, mode=0o700)
    args = SimpleNamespace(server='https://coforge.example', assistant='codex', workspace='w', account='u', enable_sharing=True)
    device_token = 'cf_agent_' + 'd' * 43
    codes = []
    attempts = []
    bundle = io.BytesIO()
    with zipfile.ZipFile(bundle, 'w') as archive_file:
        for name in set(setup.WORKER_MODULES) | {'skills/coforge-project-context/SKILL.md', 'context_mcp.py'}:
            path = CLIENTS / name if name != 'conversation_sources.py' else CLIENTS.parent / 'backend/app' / name
            archive_file.write(path, 'coforge-client/' + name)

    def request(server, path, *, token=None, data=None, bundle=False):
        if path.endswith('/redeem'):
            assert data['code'] == PAIR and len(data['device_id']) == 32
            codes.append(data['device_id'])
            return dict(token=TOKEN, device_token=device_token, user_id='u', workspace_id='w', workspace_name='Demo')
        if path.endswith('/check'):
            assert token in (TOKEN, device_token)
            return dict(workspace_id='w', owner_id='u', history_read_only=True, can_read_history=token==TOKEN,
                        can_share_selected_chats=token==device_token, can_publish_summary=False, can_capture=False, can_read_context=False)
        assert token == TOKEN
        if path.endswith('/conversations'):
            return dict(workspace_id='w', conversations=[])
        if path.endswith('/download'):
            return archive_bytes
        raise AssertionError(path)

    archive_bytes = bundle.getvalue()
    monkeypatch.setattr(setup, 'request', request)
    def register(*args, **kwargs):
        attempts.append(args)
        fail = len(attempts) == 1
        return subprocess.CompletedProcess(args[0], 1 if fail else 0)
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr(shutil, 'which', lambda *args, **kwargs: '/bin/systemctl')
    monkeypatch.setattr(subprocess, 'run', register)
    with pytest.raises(setup.SetupError, match='same prompt'):
        setup.pair(args, project, private, PAIR)
    for _ in range(2):
        assert setup.pair(args, project, private, PAIR) == 0
    assert len(codes) == 1
    device, = (private.parent / 'sharing-devices').glob('*/device.json')
    assert json.loads(device.read_bytes())['token'] == device_token
    assert device.stat().st_mode & 0o077 == 0
    for root in (private, project):
        assert all(device_token.encode() not in f.read_bytes() for f in root.rglob('*') if f.is_file())

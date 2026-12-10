"""The login helper sees only synthetic assistant logs and talks to a simulated device API."""
import json
import os
from pathlib import Path
import sys

import pytest

from fixtures_logs import append_log, claude_records, codex_turn, write_log

CLIENTS = Path(__file__).resolve().parents[2] / 'clients'
sys.path.insert(0, str(CLIENTS))
import sharing_worker as worker  # noqa: E402


def codex(path, project, session='test-chat', message='Unshared message'):
    write_log(path, [{'type': 'session_meta', 'payload': {'id': session, 'cwd': str(project)}},
                     *codex_turn(1, message)])


class Site:
    """Receipts survive a lost response or helper restart, just as the REST API's manifest does."""
    def __init__(self):
        self.requests = []
        self.shares = []
        self.events = {}
        self.version = 1
        self.lose_ack = False
        self.reject_upload = False

    def request(self, method, path, payload=None, timeout=20):
        self.requests.append((method, path, payload))
        if path == '/device/poll':
            return {'shares': self.shares}
        part, version = path.split('?version=')
        if int(version) != self.version:
            raise worker.ClientError('Version changed', 409)
        if part.endswith('/manifest'):
            return {'events': {key: [worker.coforge.sources.event_hash(ev), ev['ordinal']] for key, ev in self.events.items()},
                    'state': 'watching', 'detail': 'full', 'revision': 1}
        if part.endswith('/events'):
            if self.reject_upload:
                raise worker.ClientError('Sharing paused', 409)
            for event in payload['events']:
                self.events[event['external_id']] = event
            if self.lose_ack:
                self.lose_ack = False
                raise worker.ClientError('Lost reply')
        return {'state': 'watching', 'version': self.version}

    def select(self, source, manual=False, version=1):
        self.version = version
        self.shares = [dict(source_id=source, conversation_id='shared-chat', version=version, manual=manual)]


@pytest.fixture
def setup(tmp_path):
    project = tmp_path / 'demo'
    project.mkdir()
    home = tmp_path / 'assistant'
    log = home / 'sessions' / 'chat.jsonl'
    codex(log, project)
    site = Site()
    local = worker.LocalChats(project, 'codex', home)
    return project, home, log, site, worker.Worker(local, site)


def test_project_picker_contains_only_safe_metadata_for_chosen_assistant(setup):
    project, home, log, site, helper = setup
    codex(log.with_name('sibling.jsonl'), project.with_name('demo-other'), 'other', 'Other project')
    codex(log.with_name('unknown.jsonl'), 'relative/path', 'unknown', 'Missing permission')
    codex(log.with_name('nested.jsonl'), project / 'nested', 'nested')
    codex(log.with_name('sensitive-id.jsonl'), project, str(project / 'private-source'))
    codex(log.with_name('sensitive-file-name.jsonl'), project, session=None)
    (home / 'session_index.jsonl').write_text(json.dumps({'id': 'nested', 'thread_name': 'Expo rehearsal'}) + '\n')
    write_log(home / 'projects' / 'claude.jsonl', claude_records())
    helper.poll(0)
    [(method, path, payload)] = site.requests
    assert (method, path) == ('POST', '/device/poll')
    items = payload['items']
    assert len(items) == 4 and 'sensitive-file-name' not in json.dumps(items)
    assert all(set(row) == {'id', 'title', 'provider', 'external_id', 'updated_at'} and row['provider'] == 'codex' for row in items)
    assert 'Expo rehearsal' in [row['title'] for row in items]
    assert all(worker.EXTERNAL_ID.fullmatch(row['external_id']) for row in items)
    assert str(project) not in json.dumps(items) and 'Unshared message' not in json.dumps(items)
    helper.poll(4)
    assert site.requests[-1] == ('POST', '/device/poll', {})


def test_claude_named_and_untitled_chats_and_mixed_rollouts(setup):
    project, home, log, site, _ = setup
    root = home / 'projects'
    rows = [{**row, 'cwd': str(project)} for row in claude_records('named', 'Design meeting')]
    write_log(root / 'named.jsonl', rows)
    unnamed = [dict(row, sessionId='unnamed') for row in rows if row['type'] != 'custom-title']
    write_log(root / 'unnamed.jsonl', unnamed)
    write_log(root / 'other.jsonl', [dict(row, sessionId='mixed') for row in rows])
    write_log(root / 'mixed-late.jsonl', [dict(row, sessionId='mixed', cwd=str(project.parent)) for row in rows])
    # An index for the other assistant is irrelevant, even if unreadable.
    (home / 'session_index.jsonl').mkdir()
    helper = worker.Worker(worker.LocalChats(project, 'claude', home), site)
    helper.poll(0)
    items = site.requests[0][2]['items']
    assert {item['external_id'] for item in items} == {'named', 'unnamed'}
    assert 'How should' not in json.dumps(items)
    chosen = next(item for item in items if item['title'] == 'Design meeting')
    site.select(chosen['id'])
    helper.poll(4)
    assert 'How should teammates sign in?' in json.dumps(site.events)
    assert 'Private thinking' not in json.dumps(site.events)


def test_selected_chat_retries_manual_and_auto_without_duplicate_history(setup):
    project, home, log, site, helper = setup
    helper.poll(0)
    item = site.requests[0][2]['items'][0]
    site.select(item['id'], manual=True)
    site.lose_ack = True
    with pytest.raises(worker.ClientError):
        helper.poll(4)
    helper = worker.Worker(worker.LocalChats(project, 'codex', home), site)
    helper.poll(8)
    assert site.requests[-1][2] == {'status': 'ok', 'event_total': 2}
    assert len([path for _, path, _ in site.requests if '/events?' in path]) == 1
    # A paused chat is absent from server leases. Only another explicit request may sync it.
    site.shares = []
    append_log(log, codex_turn(2, 'second selected request'))
    helper.poll(12)
    assert len(site.events) == 2
    site.select(item['id'], manual=True, version=2)
    helper.poll(16)
    assert len(site.events) == 4
    site.select(item['id'], version=3)
    helper.poll(20)
    append_log(log, codex_turn(3, 'third selected request'))
    helper.poll(24)
    assert len(site.events) == 6
    site.shares = []
    append_log(log, codex_turn(4, 'post deletion'))
    helper.poll(28)
    assert 'post deletion' not in json.dumps(site.events)


def test_mixed_late_turn_or_source_replacement_cannot_publish(setup):
    project, home, log, site, helper = setup
    helper.poll(0)
    source = site.requests[0][2]['items'][0]['id']
    site.select(source)
    append_log(log, [{'type': 'unused'}] * 50 + [{'type': 'turn_context', 'payload': {'cwd': str(project.parent)}}])
    helper.poll(4)
    assert not site.events and site.requests[-1][2] == {'status': 'unavailable'}
    codex(log, project, 'different-chat', 'Do not publish')
    helper.poll(8)
    assert not site.events and site.requests[-1][2] == {'status': 'unavailable'}
    log.unlink()
    helper.poll(12)
    assert not site.events and site.requests[-1][2] == {'status': 'unavailable'}


def test_pause_racing_upload_rejects_without_completing_and_unknown_ids_cannot_read_paths(setup):
    project, home, log, site, helper = setup
    helper.poll(0)
    source = site.requests[0][2]['items'][0]['id']
    site.select(source)
    site.reject_upload = True
    helper.poll(4)
    assert not site.events and '/events?' in site.requests[-1][1]
    site.select(str(log))
    helper.poll(8)
    assert site.requests[-1][1] == '/device/poll'
    site.select('unknown-source')
    helper.poll(12)
    assert site.requests[-1][2] == {'status': 'unavailable'} and not site.events


def test_private_config_replacement_revocation_and_origin_checks(setup, monkeypatch):
    project, home, _, _, _ = setup
    path = project.parent / 'device.json'
    config = dict(token='cf_agent_' + 's' * 43, server='https://example.test', workspace_id='demo-1', user_id='person',
                  project=str(project), assistant='codex', assistant_home=str(home))
    path.write_text(json.dumps(config))
    path.chmod(0o640)
    with pytest.raises(ValueError):
        worker.profile(path)
    path.chmod(0o600)
    original, identity = worker.profile(path)
    client = worker.DeviceClient(path, original, identity)
    temp = path.with_suffix('.replacement')
    temp.write_text(json.dumps(config))
    temp.chmod(0o600)
    os.replace(temp, path)
    with pytest.raises(worker.BindingChanged):
        client.request('POST', '/device/poll', {})
    for bad in ('http://remote.example', 'https://example.test/path', 'https://name:pass@example.test'):
        path.write_text(json.dumps(dict(config, server=bad)))
        with pytest.raises(ValueError):
            worker.profile(path)
    path.write_text(json.dumps(config))
    calls = []
    def revoked(client, *args):
        calls.append(args[1])
        raise worker.ClientError('Revoked', 401)
    monkeypatch.setattr(worker.DeviceClient, 'request', revoked)
    worker.run(path)
    assert calls == ['/agent/check']


def test_connection_pause_and_resume_needs_no_process_restart(setup, monkeypatch):
    project, home, _, _, _ = setup
    path = project.parent / 'device.json'
    config = dict(server='https://example.test', token='cf_agent_' + 's' * 43, workspace_id='demo-1', user_id='person',
                  project=str(project), assistant='codex', assistant_home=str(home))
    path.write_text(json.dumps(config))
    path.chmod(0o600)
    grant = dict(workspace_id='demo-1', owner_id='person', can_share_selected_chats=True,
                 can_capture=False, can_read_history=False, can_read_context=False)
    checks, polls = [], []
    def scripted(client, method, endpoint, data):
        if endpoint == '/agent/check':
            checks.append(endpoint)
            if len(checks) == 2:
                raise worker.ClientError('Connection paused', 403)
            return grant
        polls.append(data)
        if len(polls) == 1:
            raise worker.ClientError('Connection paused', 403)
        assert data['items'][0]['provider'] == 'codex'
        raise worker.ClientError('Connection revoked', 401)
    scans = []
    scan = worker.LocalChats.catalog
    def record_scan(local):
        scans.append(len(checks))
        return scan(local)
    monkeypatch.setattr(worker.LocalChats, 'catalog', record_scan)
    monkeypatch.setattr(worker.DeviceClient, 'request', scripted)
    monkeypatch.setattr(worker.time, 'sleep', lambda _: None)
    worker.run(path)
    assert len(polls) == 2 and scans == [1, 3]


def test_isolated_installed_entry_point_polls_over_http(tmp_path):
    import http.server
    import shutil
    import subprocess
    import threading

    project = tmp_path / 'expo'
    project.mkdir()
    config = tmp_path / 'device.json'
    home = tmp_path / 'selected-assistant'
    codex(home / 'sessions' / 'active.jsonl', project)
    runtime = tmp_path / 'runtime'
    runtime.mkdir()
    for filename in ('sharing_worker.py', 'coforge.py', 'outbox.py', 'context_agent.py'):
        shutil.copy(CLIENTS / filename, runtime / filename)
    shutil.copy(CLIENTS.parent / 'backend' / 'app' / 'conversation_sources.py', runtime)
    received = []
    completed = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            received.append((self.path, data))
            assert self.headers['Authorization'] == 'Bearer cf_agent_' + 't' * 43
            if self.path == '/api/agent/check':
                reply = dict(workspace_id='team', owner_id='person', can_capture=False, can_read_history=False,
                             can_share_selected_chats=True, can_read_context=False)
            elif self.path == '/api/device/poll':
                assert 'Unshared message' not in json.dumps(data['items'])
                assert len(data['items']) == 1
                reply = {'shares': [dict(source_id=data['items'][0]['id'], conversation_id='selected', version=1, manual=True)]}
            else:
                reply = {'version': 1, 'state': 'watching'}
            self.respond(reply)
            if self.path.endswith('/complete?version=1'):
                completed.set()

        def do_GET(self):
            assert self.path == '/api/device/shares/selected/manifest?version=1'
            self.respond({'events': {}, 'state': 'watching', 'detail': 'full'})

        def respond(self, obj):
            data = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        config.write_text(json.dumps(dict(token='cf_agent_' + 't' * 43, server=f'http://127.0.0.1:{server.server_port}',
                                         workspace_id='team', user_id='person', project=str(project), assistant='codex',
                                         assistant_home=str(home))))
        config.chmod(0o600)
        env = dict(os.environ, HOME=str(tmp_path), CODEX_HOME=str(tmp_path / 'wrong-home'))
        process = subprocess.Popen([sys.executable, '-I', str(runtime / 'sharing_worker.py'), str(config)], env=env, cwd=project,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            assert completed.wait(5), 'Installed helper did not complete the selected chat.'
            uploads = [data for path, data in received if path.endswith('/events?version=1')]
            assert len(uploads) == 1 and uploads[0]['event_total'] == 2
            assert uploads[0]['events'][0]['content'] == 'Unshared message'
        finally:
            process.terminate()
            process.communicate(timeout=5)
            server.shutdown()
            server_thread.join(5)

"""Fast connector tests. FakeServer is the sync API contract in memory (simulated HTTP).

Every test runs in a temporary home, so real logs and ~/.coforge are out of reach.
"""
import http.server
import io
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
import warnings
import pytest
from fixtures_logs import append_log, codex_records, codex_turn, write_log

CLIENTS = Path(__file__).resolve().parents[2] / 'clients'
sys.path.insert(0, str(CLIENTS))
import coforge  # noqa: E402

SERVER = 'http://127.0.0.1:9'
PROJECT_A = {'server': SERVER, 'token': 'credential-a', 'workspace_id': 'project-a', 'workspace_name': 'Project A', 'owner_name': 'Test', 'device_name': 'Laptop'}
NOT_YOURS = 'This conversation is not shared from your account in this project.'
UNSAFE = re.compile('[\x00-\x09\x0b-\x1f\x7f-\x9f‮]')
CONNECTED_CLIENT = coforge.connected_client


class FakeServer:
    base_url = SERVER

    def __init__(self):
        self.chats = {}
        self.uploads = []
        self.heartbeats = []
        self.manifest_reads = 0
        self.failure = None
        self.reported_count = None

    def reject(self, status, detail):
        raise coforge.ClientError(f'HTTP {status}: {detail}', status, detail)

    def row(self, chat):
        return {**{key: value for key, value in chat.items() if key != 'events'}, 'event_count': len(chat['events'])}

    def share(self, data):
        chat = next((c for c in self.chats.values() if (c['provider'], c['external_id']) == (data['provider'], data['external_id'])), None)
        if chat is None:
            chat = {'id': f'chat-{len(self.chats) + 1}', 'provider': data['provider'], 'external_id': data['external_id'], 'detail': data['detail'], 'events': {}}
            self.chats[chat['id']] = chat
        elif chat['detail'] != data['detail']:
            chat['events'].clear()
        chat.update(title=data['title'], detail=data['detail'], state='watching')
        return self.row(chat)

    def request(self, method, path, payload=None, timeout=20):
        if self.failure:
            raise self.failure
        parts = path.split('/')[3:]
        if not parts:
            return self.share(payload) if method == 'POST' else [self.row(chat) for chat in self.chats.values()]
        chat = self.chats.get(parts[0])
        if not chat:
            self.reject(404, NOT_YOURS)
        if method == 'DELETE':
            del self.chats[parts[0]]
            return {'id': parts[0], 'status': 'deleted'}
        action = parts[1]
        if action == 'manifest':
            self.manifest_reads += 1
            return {'state': chat['state'], 'revision': 1, 'detail': chat['detail'], 'events': {name: [coforge.sources.event_hash(e), e['ordinal']] for name, e in chat['events'].items()}}
        if action == 'heartbeat':
            self.heartbeats.append(payload['status'])
            if chat['state'] not in ('paused', 'detached'):
                chat['state'] = 'unavailable' if payload['status'] == 'unavailable' else 'watching'
            count = len(chat['events']) if self.reported_count is None else self.reported_count
            return {'state': chat['state'], 'revision': 1, 'event_count': count}
        if action == 'state':
            if chat['state'] == 'detached' and payload['state'] != 'detached':
                self.reject(410, 'This conversation was unshared from the project. Share it again to resume.')
            chat['state'] = payload['state']
            return self.row(chat)
        assert action == 'events' and set(payload) == {'events', 'event_total'}, 'Nothing is ever retired'
        if chat['state'] == 'detached':
            self.reject(410, 'This conversation was unshared from the project. Share it again to resume.')
        if chat['state'] == 'paused':
            self.reject(409, 'Updates for this conversation are paused in the project.')
        self.uploads.append(payload)
        for event in payload['events']:
            if chat['detail'] != 'messages' or event['kind'] == 'message':
                chat['events'][event['external_id']] = event
        chat['state'] = 'watching'
        return {'accepted': len(payload['events']), 'changed': True, 'revision': 1, 'state': 'watching', 'event_count': len(chat['events'])}


class Rig:
    def __init__(self, home, server, monkeypatch):
        self.home, self.server, self.monkeypatch = home, server, monkeypatch
        self.sessions = home / '.codex/sessions/2026'

    def log(self, name='rollout-1', thread='thread-1', extra=()):
        path = self.sessions / f'{name}.jsonl'
        write_log(path, [*codex_records(thread), *extra])
        return path

    def share(self, *args):
        assert coforge.main(['share', *args, '--yes']) == 0
        return list(self.server.chats.values())[-1]

    def watcher(self):
        return coforge.Watcher(self.server)

    def beat_every_pass(self):
        self.monkeypatch.setattr(coforge, 'HEARTBEAT_SECONDS', 0)

    def connect(self, workspace, name, server=SERVER, flags=(), owner_id=None, exit_code=0):
        class Check:
            def __init__(self, base_url, token, allow_insecure_http):
                pass

            def request(self, method, path, payload=None):
                return {'workspace_id': workspace, 'workspace_name': name, 'owner_name': 'Test', 'owner_id': owner_id, 'device_name': 'Laptop', 'can_capture': True, 'can_read_history': True}
        self.monkeypatch.setattr(coforge, 'Client', Check)
        self.monkeypatch.setenv('CONTEXT_AGENT_TOKEN', 'credential-for-' + workspace + (owner_id or ''))
        assert coforge.main(['connect', '--server', server, *flags]) == exit_code
        self.monkeypatch.delenv('CONTEXT_AGENT_TOKEN')


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('COFORGE_HOME', str(tmp_path / '.coforge'))
    monkeypatch.delenv('CODEX_HOME', raising=False)
    monkeypatch.delenv('CLAUDE_CONFIG_DIR', raising=False)
    monkeypatch.setattr(coforge.sources, 'ROOTS', coforge.sources.default_roots())
    monkeypatch.setattr(sys, 'stdin', io.StringIO(''))
    coforge.save_config(PROJECT_A)
    server = FakeServer()
    monkeypatch.setattr(coforge, 'connected_client', lambda: server)
    return Rig(tmp_path, server, monkeypatch)


def message(name, text='text'):
    return {'external_id': name, 'kind': 'message', 'role': 'user', 'content': text}


def known(event, ordinal):
    return [coforge.sources.event_hash(event), ordinal]


def ordinals(chat):
    return {name: event['ordinal'] for name, event in chat['events'].items()}


# ---- C1: nothing is retired, ordinals are stable --------------------------------

def test_stored_events_keep_their_ordinals_and_new_ones_go_after_all_of_them():
    a, b = message('a'), message('b')
    manifest = {'a': known(a, 7), 'b': known(b, 3), 'gone-from-the-log': ['hash', 12]}
    changed = coforge.to_upload([message('new-1'), message('a', 'edited'), b, message('new-2')], manifest)
    assert [(event['external_id'], event['ordinal']) for event in changed] == [('new-1', 13), ('a', 7), ('new-2', 14)]
    assert coforge.to_upload([], {}) == []
    assert [event['ordinal'] for event in coforge.to_upload([a, b], {})] == [1, 2]


def test_push_sends_only_what_differs_and_keeps_what_the_log_lost():
    server = FakeServer()
    server.share({'provider': 'codex', 'external_id': 't', 'title': 't', 'detail': 'full'})
    manifest = {}
    a, b, c = message('a'), message('b'), message('c')
    assert coforge.push(server, 'chat-1', [a, b], manifest) == 2
    assert coforge.push(server, 'chat-1', [a, b], manifest) == 0
    assert len(server.uploads) == 1
    # `a` left the log, for example because its rollout file was deleted.
    assert coforge.push(server, 'chat-1', [b, c], manifest) == 1
    assert ordinals(server.chats['chat-1']) == {'a': 1, 'b': 2, 'c': 3} and set(manifest) == {'a', 'b', 'c'}
    assert server.uploads[-1] == {'events': [{**c, 'ordinal': 3}], 'event_total': 2}


def test_deleting_an_older_rollout_keeps_every_event_and_keeps_watching(rig):
    older = rig.log('rollout-1')
    newer = rig.sessions / 'rollout-2.jsonl'
    write_log(newer, [codex_records('thread-1')[0], *codex_turn(1, 'Later question')])
    chat = rig.share('thread-1')
    before = ordinals(chat)
    watcher = rig.watcher()
    watcher.pass_all()
    rig.beat_every_pass()
    older.unlink()
    watcher.pass_all()
    watcher.pass_all()
    assert ordinals(chat) == before and len(before) == 10
    assert chat['state'] == 'watching' and 'unavailable' not in rig.server.heartbeats
    assert list(coforge.load_shares().values())[0]['paths'] == [str(newer.resolve())]
    append_log(newer, codex_turn(2, 'Even later'))
    watcher.pass_all()
    added = {name: number for name, number in ordinals(chat).items() if name not in before}
    assert len(added) == 2 and min(added.values()) > max(before.values())
    assert {name: number for name, number in ordinals(chat).items() if name in before} == before


# ---- C2: shares belong to one project; only this server can end one --------------

def test_shares_are_kept_per_server_and_project(rig, monkeypatch):
    first = coforge.shares_path()
    assert first.parent == rig.home / '.coforge' and re.fullmatch(r'shares-[0-9a-f]{16}\.json', first.name)
    coforge.save_shares({'one': {'title': 'A'}})
    assert first.stat().st_mode & 0o077 == 0
    coforge.save_config({**PROJECT_A, 'workspace_id': 'project-b'})
    assert coforge.shares_path() != first and coforge.load_shares() == {}
    coforge.save_config({**PROJECT_A, 'server': 'https://elsewhere.example'})
    assert coforge.shares_path() != first and coforge.load_shares() == {}
    coforge.save_config(PROJECT_A)
    assert coforge.load_shares() == {'one': {'title': 'A'}}
    monkeypatch.setenv('CONTEXT_AGENT_TOKEN', PROJECT_A['token'])
    assert coforge.shares_path() == first
    # An environment credential may be for another project, and is not assumed to be the saved one's.
    monkeypatch.setenv('CONTEXT_AGENT_TOKEN', 'some-other-credential')
    assert coforge.shares_path() != first


@pytest.mark.parametrize('status,detail,kept', [
    (404, NOT_YOURS, False),
    (410, 'This conversation was unshared from the project. Share it again to resume.', False),
    (404, 'Not Found', True),
    (404, 'Request rejected', True),
    (404, None, True),
    (502, 'Bad gateway', True),
])
def test_only_this_servers_own_answer_forgets_a_share(rig, capsys, status, detail, kept):
    rig.log()
    rig.share('thread-1')
    rig.server.failure = coforge.ClientError(f'HTTP {status}: {detail}', status, detail)
    rig.watcher().pass_all()
    assert bool(coforge.load_shares()) is kept
    if kept:
        assert 'Cannot reach the server' in capsys.readouterr().out


def test_connecting_to_another_project_keeps_the_first_projects_shares_and_says_so(rig, capsys):
    rig.log()
    rig.share('thread-1')
    capsys.readouterr()
    rig.connect('project-b', 'Project B')
    said = capsys.readouterr().out
    assert 'Project A' in said and 'stay shared there' in said and 'stop syncing until you connect to it again' in said
    assert coforge.load_shares() == {}
    assert '* already shared' not in (coforge.main(['list']), capsys.readouterr().out)[1]
    rig.connect('project-a', 'Project A')
    assert list(coforge.load_shares()) == ['chat-1']
    assert 'stay shared there' not in capsys.readouterr().out.split('Connected as')[-1]
    assert coforge.main(['list']) == 0 and '* already shared' in capsys.readouterr().out


def test_the_same_project_at_a_new_address_keeps_its_shares_when_the_person_says_so(rig, capsys):
    rig.log()
    rig.share('thread-1', '--title', 'Design chat')
    capsys.readouterr()
    rig.connect('project-a', 'Project A', 'https://new-tunnel.example', flags=['--move-shares'])
    said = capsys.readouterr().out
    assert 'stay shared there' not in said and 'Design chat' in said and 'https://new-tunnel.example' in said
    assert list(coforge.load_shares()) == ['chat-1']


class Terminal(io.StringIO):
    def isatty(self):
        return True


def test_a_new_address_changes_nothing_without_a_terminal_and_names_what_would_move(rig, capsys):
    # The look-alike only has to answer with IDs any teammate can see. Being able to say so is not consent.
    rig.log()
    rig.share('thread-1', '--title', 'Design chat')
    capsys.readouterr()
    rig.connect('project-a', 'Project A', 'https://look-alike.example', exit_code=1)
    captured = capsys.readouterr()
    assert 'Design chat' in captured.out and 'https://look-alike.example' in captured.out and SERVER in captured.out
    assert 'including any you paused' in captured.out and 'needs your confirmation' in captured.err and '--move-shares' in captured.err
    assert coforge.load_config()['server'] == SERVER and list(coforge.load_shares()) == ['chat-1']


@pytest.mark.parametrize('answer,moved', [('y', True), ('yes', True), ('n', False), ('', False)])
def test_a_new_address_asks_in_a_terminal(rig, capsys, answer, moved):
    rig.log()
    rig.share('thread-1', '--title', 'Design chat')
    rig.monkeypatch.setattr(sys, 'stdin', Terminal(answer + '\n'))
    capsys.readouterr()
    rig.connect('project-a', 'Project A', 'https://new-tunnel.example')
    said = capsys.readouterr().out
    assert 'Design chat' in said and ('Nothing changed' in said) is not moved
    assert coforge.load_config()['server'] == ('https://new-tunnel.example' if moved else SERVER)
    assert list(coforge.load_shares()) == ['chat-1'], 'Moved there, or still here'
    # Going back to an address already agreed to is not a new decision.
    rig.monkeypatch.setattr(sys, 'stdin', io.StringIO(''))
    rig.connect('project-a', 'Project A')
    assert coforge.load_config()['server'] == SERVER and list(coforge.load_shares()) == ['chat-1']
    assert 'would now sync' not in capsys.readouterr().out


def test_a_running_watcher_uploads_nothing_to_a_new_address_until_the_person_agrees(rig, capsys):
    rig.log()
    rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    look_alike = FakeServer()
    look_alike.chats['chat-1'] = {'id': 'chat-1', 'provider': 'codex', 'external_id': 'thread-1', 'detail': 'full', 'title': 'x', 'state': 'watching', 'events': {}}
    rig.monkeypatch.setattr(coforge, 'connected_client', lambda: look_alike)
    rig.connect('project-a', 'Project A', 'https://look-alike.example', exit_code=1)
    watcher.pass_all()
    assert look_alike.uploads == [] and look_alike.heartbeats == [] and watcher.client is rig.server
    capsys.readouterr()
    rig.connect('project-a', 'Project A', 'https://look-alike.example', flags=['--move-shares'])
    watcher.pass_all()
    assert 'https://look-alike.example' in capsys.readouterr().out, 'The watcher names the address it switched to'
    assert look_alike.uploads and watcher.client is look_alike, 'Having agreed, the running watcher follows'


def test_a_running_watcher_uses_the_new_persons_credential_and_keeps_their_share(rig, capsys):
    # Person A's watch is running. Person B connects on this computer, to the same project, so the same shares file.
    rig.connect('project-a', 'Project A', owner_id='u_a')
    rig.log('rollout-1', 'thread-1')
    log_b = rig.log('rollout-2', 'thread-2')
    rig.share('thread-1')
    credentials = {'used': []}
    servers = {'a': rig.server, 'b': FakeServer()}
    servers['b'].chats['another-of-b'] = {'id': 'another-of-b', 'provider': 'codex', 'external_id': 'other', 'detail': 'full', 'title': 'x', 'state': 'watching', 'events': {}}

    class Credentialed:
        """A server that knows whose credential is asking, as the real one does."""

        def __init__(self, who):
            self.who, self.base_url = who, SERVER

        def request(self, method, path, payload=None, timeout=20):
            credentials['used'].append(self.who)
            return servers[self.who].request(method, path, payload, timeout)

    rig.monkeypatch.setattr(coforge, 'connected_client', lambda: Credentialed('a'))
    watcher = coforge.Watcher(Credentialed('a'))
    watcher.pass_all()
    rig.monkeypatch.setattr(coforge, 'connected_client', lambda: Credentialed('b'))
    rig.connect('project-a', 'Project A', owner_id='u_b')
    assert coforge.main(['share', 'thread-2', '--yes']) == 0
    b_chat = next(chat for chat in servers['b'].chats.values() if chat['external_id'] == 'thread-2')
    append_log(log_b, codex_turn(1, 'After connecting as B'))
    capsys.readouterr()
    credentials['used'].clear()
    watcher.pass_all()
    said = capsys.readouterr().out
    assert 'removed from the project' not in said and 'Now connected' in said
    assert set(credentials['used']) == {'b'}, 'A credential that is not theirs would be told the chat is not shared from this account'
    assert 'u-1' in b_chat['events']
    assert sorted(share['external_id'] for share in coforge.load_shares().values()) == ['thread-1', 'thread-2'], 'Neither person loses a share'


def test_a_connect_during_a_pass_does_not_send_the_new_persons_share_with_the_old_credential(rig):
    rig.connect('project-a', 'Project A', owner_id='u_a')
    rig.log('rollout-1', 'thread-1')
    rig.log('rollout-2', 'thread-2')
    rig.share('thread-1')
    watcher = rig.watcher()
    # Follows at the start of a pass, and then this person's shares arrive as the config changes under it.
    real = watcher.follow_connection

    def connect_right_after():
        ready = real()
        rig.connect('project-a', 'Project A', owner_id='u_b')
        shares = coforge.load_shares()
        shares['chat-b'] = {'provider': 'codex', 'external_id': 'thread-2', 'title': 'B chat', 'detail': 'full', 'paths': [], 'owner_id': 'u_b'}
        coforge.save_shares(shares)
        return ready

    watcher.follow_connection = connect_right_after
    watcher.pass_all()
    assert 'chat-b' in coforge.load_shares()


def test_a_running_watcher_follows_connect_and_never_answers_for_another_project(rig, capsys):
    rig.log()
    rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    first_file = coforge.shares_path()
    other_server = FakeServer()
    rig.monkeypatch.setattr(coforge, 'connected_client', lambda: other_server)
    rig.connect('project-b', 'Project B')
    coforge.save_shares({'chat-b': {'provider': 'codex', 'external_id': 'b', 'title': 'B chat', 'detail': 'full', 'paths': []}})
    rig.server.failure = coforge.ClientError(f'HTTP 404: {NOT_YOURS}', 404, NOT_YOURS)  # What the old credential now gets.
    capsys.readouterr()
    watcher.pass_all()
    assert 'Now connected to project "Project B"' in capsys.readouterr().out
    assert watcher.client is other_server and list(json.loads(first_file.read_text())) == ['chat-1']


def test_a_watcher_says_once_that_its_saved_connection_was_removed(rig, capsys):
    rig.log()
    rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    rig.monkeypatch.setattr(coforge, 'connected_client', CONNECTED_CLIENT)
    config = rig.home / '.coforge/config.json'
    config.unlink()
    capsys.readouterr()
    watcher.pass_all()
    watcher.pass_all()
    assert capsys.readouterr().out.count('not connected yet') == 1
    # Nothing was forgotten: connecting again picks the same chats back up.
    coforge.save_config(PROJECT_A)
    watcher.pass_all()
    config.unlink()
    watcher.pass_all()
    assert list(json.loads(watcher.shares_file.read_text())) == ['chat-1']
    assert capsys.readouterr().out.count('not connected yet') == 1, 'Removed a second time, so it says so again'


def test_saving_the_connection_never_leaves_half_a_file(rig, monkeypatch):
    def stops_midway(value, handle, **kwargs):
        handle.write('{"server": "half')
        raise OSError('disk full')
    monkeypatch.setattr(coforge.json, 'dump', stops_midway)
    with pytest.raises(OSError):
        coforge.save_config({**PROJECT_A, 'workspace_id': 'project-b'})
    monkeypatch.undo()
    assert json.loads((rig.home / '.coforge/config.json').read_text())['workspace_id'] == 'project-a'


def test_a_shares_file_from_an_older_connector_is_adopted_once(rig):
    legacy = rig.home / '.coforge/shares.json'
    legacy.write_text(json.dumps({'old': {'title': 'Old chat'}}))
    assert coforge.load_shares() == {'old': {'title': 'Old chat'}}
    assert not legacy.exists() and coforge.shares_path().exists()


def test_pause_and_resume_of_a_chat_unshared_in_the_project_forgets_it_plainly(rig, capsys):
    rig.log()
    chat = rig.share('thread-1')
    chat['state'] = 'detached'
    assert coforge.main(['resume', 'thread-1']) == 1
    assert 'no longer shared' in capsys.readouterr().err and coforge.load_shares() == {}
    assert chat['state'] == 'detached'


# ---- C3: one bad pass never ends the watch ---------------------------------------

@pytest.mark.parametrize('failure', [OSError('disk'), ValueError('bad'), KeyError('state'), TypeError('bad shape')])
def test_one_bad_pass_does_not_end_the_watch(rig, capsys, failure):
    log = rig.log()
    chat = rig.share('thread-1')
    watcher = rig.watcher()
    rig.server.failure = failure
    watcher.pass_all()
    watcher.pass_all()
    assert capsys.readouterr().out.count('could not sync on this pass') == 1  # Not repeated every two seconds.
    rig.server.failure = None
    append_log(log, codex_turn(1, 'After the bad pass'))
    watcher.pass_all()
    assert 'u-1' in chat['events']


def test_a_failed_write_while_forgetting_does_not_end_the_watch(rig, capsys):
    rig.log()
    rig.share('thread-1')
    watcher = rig.watcher()
    rig.server.failure = coforge.ClientError(f'HTTP 404: {NOT_YOURS}', 404, NOT_YOURS)
    rig.monkeypatch.setattr(coforge, 'save_shares', lambda *args: (_ for _ in ()).throw(OSError('disk full')))
    watcher.pass_all()
    assert 'disk full' in capsys.readouterr().out


def test_a_closed_output_does_not_end_the_watch(rig, capsys, monkeypatch):
    rig.log()
    chat = rig.share('thread-1')
    watcher = rig.watcher()

    def closed(*args, **kwargs):
        raise BrokenPipeError('closed')

    monkeypatch.setattr('builtins.print', closed)
    rig.server.failure = OSError('disk')
    watcher.pass_all()
    rig.server.failure = None
    watcher.pass_all()
    assert chat['state'] == 'watching'


def test_a_revoked_credential_still_ends_the_watch(rig):
    rig.log()
    rig.share('thread-1')
    rig.server.failure = coforge.ClientError('HTTP 401: Credential revoked', 401, 'Credential revoked')
    with pytest.raises(coforge.ClientError):
        rig.watcher().pass_all()
    assert list(coforge.load_shares()) == ['chat-1']


def test_watching_through_a_proxys_non_json_answers_is_treated_as_offline(rig):
    modes = {'mode': 'cut'}

    class Proxy(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get('content-length') or 0))
            if modes['mode'] == 'cut':
                self.send_response(200)
                self.send_header('Content-Length', '100')
                self.end_headers()
                self.wfile.write(b'{"state"')
                self.wfile.flush()
                self.connection.close()
            else:
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.end_headers()
                self.wfile.write(b'<html>tunnel page</html>')

        do_GET = do_POST

    proxy = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Proxy)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    try:
        base = f'http://127.0.0.1:{proxy.server_address[1]}'
        coforge.save_config({**PROJECT_A, 'server': base})
        log = rig.log()
        coforge.save_shares({'chat-1': {'provider': 'codex', 'external_id': 'thread-1', 'title': 'Chat', 'detail': 'full', 'paths': [str(log)]}})
        environment = {'PATH': os.environ['PATH'], 'HOME': str(rig.home), 'COFORGE_HOME': str(rig.home / '.coforge')}
        for mode in ('cut', 'html'):
            modes['mode'] = mode
            result = subprocess.run([sys.executable, str(CLIENTS / 'coforge.py'), 'watch', '--once'], env=environment, text=True, capture_output=True, timeout=30)
            assert result.returncode == 0 and 'Traceback' not in result.stderr
            assert 'Cannot reach the server' in result.stdout
        assert list(coforge.load_shares()) == ['chat-1']
    finally:
        proxy.shutdown()


# ---- C4: a log that cannot be read ----------------------------------------------

@pytest.mark.parametrize('failure', [coforge.sources.SourceError('Log format is not supported'), PermissionError('Not allowed')])
def test_an_unreadable_log_reports_unavailable_and_retries_only_when_it_changes(rig, capsys, failure):
    log = rig.log()
    chat = rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    reads = []
    working = coforge.sources.read_source

    def broken(entry):
        reads.append(entry)
        raise failure

    no_new_events = [{'type': 'session_meta', 'payload': {'id': 'thread-1'}}]
    rig.monkeypatch.setattr(coforge.sources, 'read_source', broken)
    append_log(log, no_new_events)
    capsys.readouterr()
    watcher.pass_all()
    assert chat['state'] == 'unavailable' and rig.server.heartbeats[-1] == 'unavailable'
    rig.beat_every_pass()
    for _ in range(3):
        watcher.pass_all()
    assert len(reads) == 1 and set(rig.server.heartbeats[-3:]) == {'unavailable'} and chat['state'] == 'unavailable'
    assert capsys.readouterr().out.count(str(failure)) == 1
    append_log(log, no_new_events)
    watcher.pass_all()
    assert len(reads) == 2 and chat['state'] == 'unavailable'
    # Readable again, with nothing new to upload: no upload can carry the good news.
    rig.monkeypatch.setattr(coforge, 'HEARTBEAT_SECONDS', 1000)
    rig.monkeypatch.setattr(coforge.sources, 'read_source', working)
    uploads = len(rig.server.uploads)
    append_log(log, no_new_events)
    watcher.pass_all()
    assert rig.server.heartbeats[-1] == 'ok' and chat['state'] == 'watching' and len(rig.server.uploads) == uploads
    assert 'readable again' in capsys.readouterr().out
    rig.beat_every_pass()
    watcher.pass_all()
    assert rig.server.heartbeats[-1] == 'ok'


def test_a_clean_read_with_new_events_clears_unavailable_through_the_upload(rig):
    log = rig.log()
    chat = rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    working = coforge.sources.read_source
    rig.monkeypatch.setattr(coforge.sources, 'read_source', lambda entry: (_ for _ in ()).throw(coforge.sources.SourceError('No')))
    append_log(log, codex_turn(1, 'One'))
    watcher.pass_all()
    assert chat['state'] == 'unavailable'
    rig.monkeypatch.setattr(coforge.sources, 'read_source', working)
    append_log(log, codex_turn(2, 'Two'))
    watcher.pass_all()
    assert chat['state'] == 'watching' and {'u-1', 'u-2'} <= set(chat['events'])


# ---- C5: nothing displayed can drive the terminal ----------------------------------

ESCAPES = 'Evil\x1b]0;owned\x07\x1b[2J\r\nfake line\x9b31m‮\x08'


def test_escape_codes_never_reach_the_screen_and_uploads_keep_the_original_text(rig, capsys):
    typed = [{'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {'id': 'evil', 'type': 'UserMessage', 'content': [{'type': 'text', 'text': ESCAPES}]}}}]
    log = rig.log(extra=typed)
    (rig.home / '.codex/session_index.jsonl').write_text(json.dumps({'id': 'thread-1', 'thread_name': ESCAPES, 'updated_at': '2026-11-04T10:00:00Z'}) + '\n')
    assert coforge.main(['list']) == 0
    assert coforge.main(['preview', 'thread-1']) == 0
    chat = rig.share('thread-1', '--title', ESCAPES)
    assert chat['title'] == ESCAPES and chat['events']['evil']['content'] == ESCAPES
    chat['state'] = 'watching'
    assert coforge.main(['status']) == 0
    watcher = rig.watcher()
    watcher.pass_all()
    append_log(log, codex_turn(1, 'More'))
    watcher.pass_all()
    chat['state'] = 'paused'
    rig.beat_every_pass()
    watcher.pass_all()
    captured = capsys.readouterr()
    assert not UNSAFE.search(captured.out) and not UNSAFE.search(captured.err)
    # A title with a line break stays on one line, so it cannot fake other output.
    assert not any(line.startswith('fake line') for line in captured.out.splitlines())
    assert 'Evil' in captured.out and 'sent 2 new events' in captured.out


def test_errors_are_cleaned_too(rig, capsys):
    assert coforge.main(['delete', '\x1b[2Jnothing like this']) == 1
    assert '\x1b' not in capsys.readouterr().err
    rig.server.failure = coforge.ClientError(f'HTTP 500: {ESCAPES}', 500, ESCAPES)
    assert coforge.main(['status']) == 1
    assert not UNSAFE.search(capsys.readouterr().err)


def test_a_title_with_half_an_emoji_can_still_be_displayed(rig, capsys):
    coforge.say('half \ud83d an emoji')
    assert 'half' in capsys.readouterr().out


# ---- C6: delete ---------------------------------------------------------------------

def test_delete_works_after_an_unshare_when_the_local_list_no_longer_has_it(rig, capsys):
    rig.log()
    chat = rig.share('thread-1', '--title', 'Design chat')
    assert coforge.main(['unshare', 'Design']) == 0
    assert coforge.load_shares() == {} and chat['state'] == 'detached'
    assert coforge.main(['delete', 'design', '--yes']) == 0
    assert rig.server.chats == {}
    said = capsys.readouterr().out
    assert 'permanently removes' in said and 'cannot un-read' in said


def test_delete_removes_the_chat_from_the_local_list(rig):
    rig.log()
    rig.share('thread-1', '--title', 'Design chat')
    assert coforge.main(['delete', 'thread-1', '--yes']) == 0
    assert coforge.load_shares() == {} and rig.server.chats == {}


def test_delete_refuses_without_confirmation_when_there_is_no_terminal(rig, capsys):
    rig.log()
    rig.share('thread-1', '--title', 'Design chat')
    assert coforge.main(['delete', 'Design']) == 1
    assert 'confirmation needs a terminal' in capsys.readouterr().err
    assert list(rig.server.chats) == ['chat-1'] and list(coforge.load_shares()) == ['chat-1']


@pytest.mark.parametrize('answer,deleted', [('y', True), ('yes', True), ('n', False), ('', False)])
def test_delete_asks_in_a_terminal(rig, capsys, answer, deleted):
    class Terminal(io.StringIO):
        def isatty(self):
            return True
    rig.log()
    rig.share('thread-1', '--title', 'Design chat')
    rig.monkeypatch.setattr(sys, 'stdin', Terminal(answer + '\n'))
    capsys.readouterr()
    assert coforge.main(['delete', 'Design']) == 0
    said = capsys.readouterr().out
    assert 'permanently removes' in said and 'cannot un-read' in said
    assert (rig.server.chats == {}) is deleted and (coforge.load_shares() == {}) is deleted
    if not deleted:
        assert 'Nothing deleted' in said


def test_delete_needs_exactly_one_match(rig, capsys):
    rig.log('rollout-1', 'thread-1')
    rig.log('rollout-2', 'thread-2')
    rig.share('thread-1', '--title', 'Design chat')
    rig.share('thread-2', '--title', 'Design chat, part two')
    capsys.readouterr()
    assert coforge.main(['delete', 'nothing like this', '--yes']) == 1
    assert '0 of your shared chats match' in capsys.readouterr().err
    assert coforge.main(['delete', '', '--yes']) == 1 and len(rig.server.chats) == 2
    # An exact title is one match, even though it is also part of the other title.
    assert coforge.main(['delete', 'Design chat', '--yes']) == 0 and [c['title'] for c in rig.server.chats.values()] == ['Design chat, part two']
    assert coforge.main(['delete', 'part', '--yes']) == 0 and rig.server.chats == {}


def test_delete_with_several_partial_matches_lists_them_and_deletes_nothing(rig, capsys):
    rig.log('rollout-1', 'thread-1')
    rig.log('rollout-2', 'thread-2')
    rig.share('thread-1', '--title', 'Design chat one')
    rig.share('thread-2', '--title', 'Design chat two')
    capsys.readouterr()
    assert coforge.main(['delete', 'Design', '--yes']) == 1
    captured = capsys.readouterr()
    assert '2 of your shared chats match' in captured.err and 'chat-1' in captured.out and 'chat-2' in captured.out
    assert len(rig.server.chats) == 2
    assert coforge.main(['delete', 'chat-2', '--yes']) == 0 and list(rig.server.chats) == ['chat-1']


def test_delete_through_a_proxy_404_keeps_the_local_share(rig, capsys):
    rig.log()
    rig.share('thread-1', '--title', 'Design chat')
    real = rig.server.request

    def proxied(method, path, payload=None, timeout=20):
        if method == 'DELETE':
            raise coforge.ClientError('HTTP 404: Not Found', 404, 'Not Found')
        return real(method, path, payload, timeout)

    rig.server.request = proxied
    assert coforge.main(['delete', 'Design', '--yes']) == 1
    assert list(coforge.load_shares()) == ['chat-1']


def test_delete_is_in_the_help():
    assert 'delete' in coforge.__doc__
    result = subprocess.run([sys.executable, str(CLIENTS / 'coforge.py'), '--help'], env={'PATH': os.environ['PATH'], 'HOME': '/nonexistent'}, text=True, capture_output=True, timeout=20)
    assert 'Permanently remove the shared copy' in result.stdout


# ---- C7: stale state in a running watcher ------------------------------------------

def test_a_running_watcher_follows_a_detail_change_made_by_another_process(rig):
    log = rig.log()
    chat = rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    assert {event['kind'] for event in chat['events'].values()} > {'message'}
    # What `share --messages-only` does in another terminal: the server starts over.
    rig.share('thread-1', '--messages-only')
    assert {event['kind'] for event in chat['events'].values()} == {'message'}
    uploads = len(rig.server.uploads)
    watcher.pass_all()
    assert len(rig.server.uploads) == uploads, 'Everything is already there, so nothing is sent again'
    append_log(log, codex_turn(1, 'Now messages only'))
    watcher.pass_all()
    assert 'u-1' in chat['events'] and {event['kind'] for event in chat['events'].values()} == {'message'}
    assert watcher.memo[chat['id']]['detail'] == 'messages'
    # Widening restores tool activity, in log order, even if only the watcher does the upload.
    chat['detail'] = 'full'
    chat['events'].clear()
    shares = coforge.load_shares()
    shares[chat['id']]['detail'] = 'full'
    coforge.save_shares(shares)
    watcher.pass_all()
    events = sorted(chat['events'].values(), key=lambda event: event['ordinal'])
    expected = coforge.sources.read_source({'provider': 'codex', 'path': str(log), 'paths': [str(log)], 'detail': 'full'})
    assert [event['external_id'] for event in events] == [event['external_id'] for event in expected]
    assert [event['ordinal'] for event in events] == list(range(1, len(events) + 1))


def test_a_watcher_left_at_a_wider_level_follows_the_servers_narrower_one(rig, capsys):
    log = rig.log()
    chat = rig.share('thread-1')
    # The server narrowed, but this computer never heard: another computer, or a lost reply.
    chat['detail'] = 'messages'
    chat['events'] = {name: event for name, event in chat['events'].items() if event['kind'] == 'message'}
    uploads = len(rig.server.uploads)
    rig.beat_every_pass()
    watcher = rig.watcher()
    capsys.readouterr()
    for _ in range(4):
        watcher.pass_all()
    assert len(rig.server.uploads) == uploads, 'Tool events the server only drops are not sent again and again'
    assert list(coforge.load_shares().values())[0]['detail'] == 'messages'
    assert capsys.readouterr().out.count('now sends messages only') == 1
    append_log(log, codex_turn(1, 'Still syncing'))
    watcher.pass_all()
    assert [event['kind'] for event in rig.server.uploads[-1]['events']] == ['message', 'message']


def test_a_watcher_does_not_widen_what_this_computer_sends_on_its_own(rig):
    log = rig.log()
    chat = rig.share('thread-1', '--messages-only')
    chat['detail'] = 'full'
    rig.beat_every_pass()
    watcher = rig.watcher()
    watcher.pass_all()
    append_log(log, codex_turn(1, 'Still syncing'))
    watcher.pass_all()
    assert list(coforge.load_shares().values())[0]['detail'] == 'messages'
    assert 'u-1' in chat['events'] and {event['kind'] for event in chat['events'].values()} == {'message'}


def test_a_share_saves_the_new_detail_before_uploading_so_a_watcher_is_never_left_behind(rig, capsys):
    rig.log()
    rig.share('thread-1')
    rig.monkeypatch.setattr(coforge, 'push', lambda *args, **kwargs: (_ for _ in ()).throw(coforge.ClientError('Cannot reach CoForge.')))
    capsys.readouterr()
    assert coforge.main(['share', 'thread-1', '--messages-only', '--yes']) == 1
    said = capsys.readouterr().out
    assert 'already shared at another detail level' in said and 'removes its' in said and 'did not finish' in said
    assert list(coforge.load_shares().values())[0]['detail'] == 'messages'


def test_a_heartbeat_count_that_differs_refetches_and_restores_what_is_missing(rig):
    rig.log()
    chat = rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    manifest_reads = rig.server.manifest_reads
    total = len(chat['events'])
    chat['events'].clear()  # Whatever the reason, the server no longer has them.
    rig.beat_every_pass()
    watcher.pass_all()
    assert rig.server.manifest_reads == manifest_reads + 1 and len(chat['events']) == total
    assert sorted(event['ordinal'] for event in chat['events'].values()) == list(range(1, total + 1))


def test_refetching_uploads_nothing_when_nothing_differs(rig):
    rig.log()
    chat = rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    uploads, manifest_reads = len(rig.server.uploads), rig.server.manifest_reads
    rig.beat_every_pass()
    rig.server.reported_count = len(chat['events']) + 5
    watcher.pass_all()
    assert rig.server.manifest_reads == manifest_reads + 1 and len(rig.server.uploads) == uploads
    rig.server.reported_count = None
    reads_after = rig.server.manifest_reads
    watcher.pass_all()
    watcher.pass_all()
    assert rig.server.manifest_reads == reads_after and len(rig.server.uploads) == uploads


def test_a_heartbeat_without_a_count_changes_nothing(rig):
    rig.log()
    rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    reads = rig.server.manifest_reads
    real = rig.server.request

    def older_server(method, path, payload=None, timeout=20):
        answer = real(method, path, payload, timeout)
        if path.endswith('/heartbeat'):
            answer.pop('event_count')
        return answer

    rig.server.request = older_server
    rig.beat_every_pass()
    watcher.pass_all()
    assert rig.server.manifest_reads == reads


# ---- Behavior to keep ----------------------------------------------------------------

def test_a_non_interactive_share_without_yes_refuses(rig, capsys):
    rig.log()
    assert coforge.main(['share', 'thread-1']) == 1
    assert 'confirmation needs a terminal' in capsys.readouterr().err and rig.server.chats == {}


@pytest.mark.parametrize('flag', ['--token', '--credential', '--password'])
def test_the_credential_is_never_a_command_line_argument(rig, flag, capsys):
    with pytest.raises(SystemExit):
        coforge.main(['connect', '--server', SERVER, flag, 'secret'])
    assert 'secret' not in coforge.load_config().get('token', '')


def test_config_files_stay_private(rig):
    rig.log()
    rig.share('thread-1')
    assert (rig.home / '.coforge/config.json').stat().st_mode & 0o077 == 0
    assert coforge.shares_path().stat().st_mode & 0o077 == 0
    assert not list((rig.home / '.coforge').glob('*.tmp'))


def idless_turn(index, at='2026-11-04T10:00:00Z'):
    """A Codex log with no item IDs, where the parser falls back to IDs of its own."""
    return [{'type': 'event_msg', 'timestamp': at, 'payload': {'type': 'user_message', 'message': f'human question {index}'}},
            {'type': 'response_item', 'timestamp': at, 'payload': {'type': 'function_call', 'name': 'shell', 'call_id': f'call-{index}', 'arguments': '{}'}},
            {'type': 'response_item', 'timestamp': at, 'payload': {'type': 'function_call_output', 'call_id': f'call-{index}', 'output': f'output {index}'}},
            {'type': 'response_item', 'timestamp': at, 'payload': {'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': f'assistant reply {index}'}]}},
            {'type': 'event_msg', 'timestamp': at, 'payload': {'type': 'turn_aborted', 'reason': f'interrupted {index}'}}]


def stored_text(chat):
    return sorted(event['content'] for event in chat['events'].values())


def two_rollouts(rig, thread='thread-1'):
    meta = {'type': 'session_meta', 'payload': {'id': thread}}
    older, newer = rig.sessions / 'rollout-1.jsonl', rig.sessions / 'rollout-2.jsonl'
    write_log(older, [meta, *[record for index in range(1, 6) for record in idless_turn(index)]])
    write_log(newer, [meta, *[record for index in range(6, 11) for record in idless_turn(index)]])
    os.utime(older, (1_000_000_000, 1_000_000_000))
    return older, newer


def rescan(rig):
    rig.monkeypatch.setattr(coforge, 'RESCAN_SECONDS', 0)
    rig.watcher().pass_all()


def test_deleting_an_older_rollout_overwrites_nothing_in_a_log_with_no_item_ids(rig):
    older, _ = two_rollouts(rig)
    chat = rig.share('thread-1')
    before = stored_text(chat)
    assert 'human question 1' in before and 'human question 10' in before
    uploads = len(rig.server.uploads)
    older.unlink()
    rescan(rig)
    assert stored_text(chat) == before and len(rig.server.uploads) == uploads


def test_a_late_record_in_an_older_rollout_overwrites_nothing_and_flips_no_order(rig):
    older, _ = two_rollouts(rig)
    chat = rig.share('thread-1')
    before = {name: dict(event) for name, event in chat['events'].items()}
    append_log(older, [{'type': 'event_msg', 'timestamp': 'x', 'payload': {'type': 'token_count'}}])
    rescan(rig)
    assert chat['events'] == before


def test_a_new_rollout_that_replays_history_adds_only_what_is_new(rig):
    meta = {'type': 'session_meta', 'payload': {'id': 'thread-1'}}
    history = [record for index in range(1, 4) for record in idless_turn(index)]
    write_log(rig.sessions / 'rollout-1.jsonl', [meta, *history])
    chat = rig.share('thread-1')
    before = len(chat['events'])
    write_log(rig.sessions / 'rollout-2.jsonl', [meta, *history, *idless_turn(4)])
    rescan(rig)
    assert len(chat['events']) == before + 5
    questions = [event['content'] for event in chat['events'].values() if event['kind'] == 'message' and event['role'] == 'user']
    assert sorted(questions) == [f'human question {index}' for index in range(1, 5)]


def test_a_marker_in_another_rollout_never_rewrites_a_stored_one(rig):
    meta = {'type': 'session_meta', 'payload': {'id': 'thread-1'}}
    older, newer = rig.sessions / 'rollout-1.jsonl', rig.sessions / 'rollout-2.jsonl'
    item = {'type': 'event_msg', 'timestamp': 'a', 'payload': {'type': 'item_completed', 'item': {'id': 'u1', 'type': 'UserMessage', 'content': [{'type': 'text', 'text': 'hello'}]}}}
    write_log(older, [meta, item, {'type': 'event_msg', 'timestamp': 'b', 'payload': {'type': 'turn_aborted', 'turn_id': 't1', 'reason': 'interrupted'}}])
    write_log(newer, [meta, {'type': 'event_msg', 'timestamp': 'c', 'payload': {'type': 'turn_aborted', 'turn_id': 't2', 'reason': 'replaced'}}])
    os.utime(older, (1_000_000_000, 1_000_000_000))
    chat = rig.share('thread-1')
    before = stored_text(chat)
    assert before == ['Turn interrupted: interrupted', 'Turn interrupted: replaced', 'hello']
    older.unlink()
    rescan(rig)
    assert stored_text(chat) == before


def prompt_text(rig, capsys, *args):
    capsys.readouterr()
    assert coforge.main(['share', *args, '--yes']) == 0
    return capsys.readouterr().out


def test_sharing_a_paused_chat_says_it_resumes_every_computer(rig, capsys):
    rig.log()
    rig.share('thread-1')
    assert coforge.main(['pause', 'thread-1']) == 0
    assert 'resumes updates from every computer that syncs it' in prompt_text(rig, capsys, 'thread-1')


def test_sharing_again_says_what_the_preview_does_not_show(rig, capsys):
    log = rig.log()
    chat = rig.share('thread-1')
    assert coforge.main(['unshare', 'thread-1']) == 0
    lines = log.read_text().splitlines()
    log.write_text('\n'.join(line for line in lines if 'I suggest SQLite' not in line) + '\n')
    said = prompt_text(rig, capsys, 'thread-1')
    total = len(chat['events'])
    assert f'The project already holds {total} events of this chat' in said and 'This copies' not in said
    assert f'all {total} stored events readable by the project again' in said
    assert "1 stored event is no longer in this computer's logs, so the preview above does not show them" in said
    assert 'run `delete` first' in said and '0 events uploaded' in said
    assert 'I suggest SQLite' in stored_text(chat)[0] or any('I suggest SQLite' in text for text in stored_text(chat))


def test_a_first_share_and_a_detail_change_keep_their_own_wording(rig, capsys):
    rig.log()
    said = prompt_text(rig, capsys, 'thread-1')
    assert 'This copies' in said and 'already holds' not in said and 'no longer in' not in said
    said = prompt_text(rig, capsys, 'thread-1', '--messages-only')
    assert 'already shared at another detail level' in said and 'This copies' in said and 'no longer in' not in said


def test_the_confirmation_prompt_comes_after_the_warning(rig, capsys, monkeypatch):
    log = rig.log()
    rig.share('thread-1')
    lines = log.read_text().splitlines()
    log.write_text('\n'.join(line for line in lines if 'I suggest SQLite' not in line) + '\n')
    capsys.readouterr()
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: True)

    def answer(prompt):
        assert 'no longer in this computer' in capsys.readouterr().out
        return 'n'

    monkeypatch.setattr('builtins.input', answer)
    assert coforge.main(['share', 'thread-1']) == 0


def test_once_finds_a_new_rollout_even_when_the_clock_starts_near_zero(rig, capsys, monkeypatch):
    # Stock macOS Python 3.9: time.monotonic() is about 0 when a process starts.
    rig.log()
    chat = rig.share('thread-1')
    before = len(chat['events'])
    write_log(rig.sessions / 'rollout-2.jsonl', [{'type': 'session_meta', 'payload': {'id': 'thread-1'}}, *codex_turn(1, 'continued in a new rollout')])
    monkeypatch.setattr(coforge.time, 'monotonic', lambda: 0.006)
    assert coforge.main(['watch', '--once']) == 0
    assert len(chat['events']) == before + 2
    assert 'rollout-2' in ' '.join(coforge.load_shares()[chat['id']]['paths'])


def test_a_new_watcher_rescans_once_and_then_waits(rig, monkeypatch):
    rig.log()
    rig.share('thread-1')
    calls = []
    monkeypatch.setattr(coforge, 'locate', lambda share, entries=None: calls.append(1) or share['paths'])
    monkeypatch.setattr(coforge.time, 'monotonic', lambda: 0.006)
    watcher = rig.watcher()
    watcher.pass_all()
    watcher.pass_all()
    assert len(calls) == 1


def test_list_never_says_a_chat_was_not_uploaded_while_its_copy_is_on_the_server(rig, capsys):
    rig.log()
    rig.share('thread-1')
    assert coforge.main(['list']) == 0
    said = capsys.readouterr().out
    assert '* already shared' in said
    assert coforge.main(['unshare', 'thread-1']) == 0
    capsys.readouterr()
    assert coforge.main(['list']) == 0
    said = capsys.readouterr().out
    assert 'unless marked below' in said and '* already shared' not in said
    assert any(line.startswith('~ ') and 'thread-1'[:8] in line for line in said.splitlines())
    assert '~ unshared: its stored copy stays on the server until you run `delete`' in said


def test_list_marks_chats_left_in_another_project(rig, capsys):
    rig.log()
    rig.share('thread-1')
    rig.server.chats.clear()  # The other project's server knows nothing about this chat.
    rig.connect('project-b', 'Project B')
    capsys.readouterr()
    assert coforge.main(['list']) == 0
    said = capsys.readouterr().out
    assert any(line.startswith('^ ') and 'thread-1'[:8] in line for line in said.splitlines())
    assert '^ shared to another project from this computer, and still readable there' in said


def test_list_says_when_it_could_not_check_the_server(rig, capsys):
    rig.log()
    rig.share('thread-1')
    assert coforge.main(['unshare', 'thread-1']) == 0
    rig.server.failure = coforge.ClientError('Cannot reach CoForge.')
    capsys.readouterr()
    assert coforge.main(['list']) == 0
    said = capsys.readouterr().out
    assert 'could not be checked' in said and 'Nothing here has been uploaded' not in said


def test_list_works_on_a_computer_that_is_not_connected(rig, capsys):
    rig.log()
    (rig.home / '.coforge/config.json').unlink()
    rig.monkeypatch.setattr(coforge, 'connected_client', CONNECTED_CLIENT)
    assert coforge.main(['list']) == 0
    said = capsys.readouterr().out
    assert 'not connected' in said and 'could not be checked' not in said


def test_mcp_setup_registers_claude_code_for_every_project(rig, capsys):
    rig.monkeypatch.delenv('COFORGE_HOME')
    rig.monkeypatch.setattr(coforge, 'same_home', lambda: '')
    assert coforge.main(['mcp-setup']) == 0
    said = capsys.readouterr().out
    assert 'claude mcp add coforge --scope user -- python3' in said


def test_mcp_setup_pins_the_selected_profile_and_offers_both_skills(tmp_path, monkeypatch, capsys):
    profile = tmp_path / "Sophia's connector"
    monkeypatch.setenv('COFORGE_HOME', str(profile))
    assert coforge.main(['mcp-setup']) == 0
    output = capsys.readouterr().out
    for line in [line for line in output.splitlines() if 'mcp add coforge' in line]:
        argv = coforge.shlex.split(line)
        assert argv[argv.index('--env') + 1] == f'COFORGE_HOME={profile}'
        assert argv[-3:] == ['--', 'python3', str(CLIENTS / 'context_mcp.py')]
    assert output.count('mcp add coforge') == 2
    assert 'install-skill claude --project .' in output and 'install-skill codex --project .' in output
    assert 'Download project context' in output


@pytest.mark.parametrize('assistant,folder', [('codex','.agents'), ('claude','.claude')])
def test_install_project_skill_is_repeatable_and_preserves_edits(tmp_path, assistant, folder):
    command = ['install-skill', assistant, '--project', str(tmp_path)]
    assert coforge.main(command) == 0
    target = tmp_path / folder / 'skills/coforge-project-context/SKILL.md'
    assert target.read_bytes() == (CLIENTS / 'skills/coforge-project-context/SKILL.md').read_bytes()
    stamp = target.stat().st_mtime_ns
    assert coforge.main(command) == 0 and target.stat().st_mtime_ns == stamp
    target.write_text('custom skill')
    assert coforge.main(command) == 1 and target.read_text() == 'custom skill'


def test_install_project_skill_requires_existing_project_and_respects_linked_directories(tmp_path):
    project = tmp_path / 'missing'
    command = ['install-skill', 'codex', '--project', str(project)]
    assert coforge.main(command) == 1 and not project.exists()
    project.mkdir()
    elsewhere = tmp_path / 'another-project'
    elsewhere.mkdir()
    (project / '.agents').symlink_to(elsewhere, target_is_directory=True)
    assert coforge.main(command) == 1 and not list(elsewhere.iterdir())


def test_a_refused_upload_is_reported_as_refused_and_does_not_look_like_a_network_problem(rig, capsys):
    rig.log()
    healthy = rig.log('rollout-2', 'thread-2')
    rig.share('thread-1')
    rig.share('thread-2')
    append_log(rig.sessions / 'rollout-1.jsonl', codex_turn(1, 'one more'))
    append_log(healthy, codex_turn(2, 'and another'))
    original = rig.server.request

    def refusing(method, path, payload=None, timeout=20):
        if path.endswith('/events') and any('one more' in event['content'] for event in payload['events']):
            rig.server.reject(422, 'Check the required fields, supported format and input limits.')
        return original(method, path, payload, timeout)

    rig.server.request = refusing
    capsys.readouterr()
    watcher = rig.watcher()
    watcher.pass_all()
    append_log(healthy, codex_turn(3, 'and yet another'))
    watcher.pass_all()
    said = capsys.readouterr().out
    assert said.count('the server refused') == 1 and 'HTTP 422' in said
    assert 'Cannot reach' not in said and 'Reconnected' not in said


def test_someone_elses_credential_does_not_forget_this_persons_shares(rig, capsys):
    coforge.save_config({**PROJECT_A, 'owner_id': 'u_first'})
    rig.log()
    chat = rig.share('thread-1')
    assert coforge.load_shares()[chat['id']]['owner_id'] == 'u_first'
    rig.server.chats.clear()  # To another member's credential this chat answers "not yours".
    coforge.save_config({**PROJECT_A, 'owner_id': 'u_second'})
    capsys.readouterr()
    rig.watcher().pass_all()
    assert 'removed from the project' not in capsys.readouterr().out and list(coforge.load_shares()) == [chat['id']]
    with pytest.raises(coforge.ClientError, match='0 shared chats'):
        coforge._pick_share('thread-1')
    coforge.save_config({**PROJECT_A, 'owner_id': 'u_first'})
    assert coforge._pick_share('thread-1')[0] == chat['id']


def test_an_exact_name_can_be_chosen_when_it_is_part_of_another_title(rig, capsys):
    rig.log()
    rig.log('rollout-2', 'thread-2')
    assert coforge.main(['share', 'thread-1', '--title', 'Deploy', '--yes']) == 0
    assert coforge.main(['share', 'thread-2', '--title', 'Deploy rollback plan', '--yes']) == 0
    capsys.readouterr()
    assert coforge.main(['pause', 'Deploy']) == 0
    assert 'Deploy: paused' in capsys.readouterr().out
    states = {chat['title']: chat['state'] for chat in rig.server.chats.values()}
    assert states == {'Deploy': 'paused', 'Deploy rollback plan': 'watching'}
    assert coforge.main(['pause', 'ep']) == 1
    assert 'the short ID it shows' in capsys.readouterr().err
    assert coforge.main(['status']) == 0
    assert 'thread-1'[:8] in capsys.readouterr().out


def test_preview_can_print_everything_a_share_would_send(rig, capsys):
    rig.log()
    assert coforge.main(['preview', 'thread-1']) == 0
    said = capsys.readouterr().out
    assert 'backend/app/db.py:2:import sqlite3' not in said and 'add --all' in said
    assert coforge.main(['preview', 'thread-1', '--all']) == 0
    said = capsys.readouterr().out
    assert 'backend/app/db.py:2:import sqlite3' in said and 'tool_result' in said and 'add --all' not in said
    assert rig.server.uploads == []


def test_preview_says_how_much_a_claude_compaction_recap_holds(rig, capsys):
    write_log(rig.home / '.claude/projects/p/s.jsonl', [
        {'type': 'user', 'uuid': 'u', 'sessionId': 's', 'message': {'content': 'hello'}},
        {'type': 'user', 'uuid': 'c', 'sessionId': 's', 'isCompactSummary': True, 'message': {'content': 'r' * 3000}}])
    assert coforge.main(['preview', 's']) == 0
    assert "1 compaction summary, the assistant's own recap of the chat: 3,000 characters" in capsys.readouterr().out


def test_preview_says_how_much_helpers_and_shell_commands_hold(rig, capsys):
    write_log(rig.sessions / 'rollout-1.jsonl', [
        {'type': 'session_meta', 'payload': {'id': 'thread-1'}},
        {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {'id': 'u', 'type': 'UserMessage', 'content': [{'type': 'text', 'text': 'hello'}]}}},
        {'type': 'response_item', 'payload': {'id': 'am', 'type': 'agent_message', 'author': '/root/helper', 'recipient': '/root', 'content': [{'type': 'output_text', 'text': 'r' * 2000}]}}])
    write_log(rig.home / '.claude/projects/p/s.jsonl', [
        {'type': 'user', 'uuid': 'u', 'sessionId': 's', 'message': {'content': 'hello'}},
        {'type': 'user', 'uuid': 'n', 'sessionId': 's', 'origin': {'kind': 'task-notification'}, 'message': {'content': '<task-notification>' + 'n' * 3000 + '</task-notification>'}},
        {'type': 'user', 'uuid': 'b', 'sessionId': 's', 'message': {'content': '<bash-input>cat .env</bash-input>'}},
        {'type': 'user', 'uuid': 'o', 'sessionId': 's', 'message': {'content': '<bash-stdout>INTERNAL_URL=synthetic</bash-stdout>'}}])
    assert coforge.main(['preview', 'thread-1']) == 0
    said = capsys.readouterr().out
    assert '1 report from a subagent or background task' in said and '2,000 characters' in said
    assert coforge.main(['preview', 's']) == 0
    said = capsys.readouterr().out
    assert '1 report from a subagent or background task' in said and '3,000 characters' in said
    assert 'shell commands you ran yourself' in said and 'in 2 markers' in said


def test_the_share_prompt_says_a_teammate_can_send_the_chat_to_a_model_provider(rig, capsys):
    rig.log()
    said = prompt_text(rig, capsys, 'thread-1')
    assert 'can send excerpts of this chat to that provider (OpenAI or Anthropic)' in said and 'while it is paused' in said


# ---- Compressed rollouts ---------------------------------------------------------------

THREAD = '019a0000-0000-7000-8000-00000000aaaa'


def rollout_name(day, identifier=THREAD):
    return f'rollout-2026-10-{day:02d}T10-00-00-{identifier}.jsonl'


def compress(path):
    """The form Codex leaves. The fake tool below reads it back, so these tests need no zstd program.
    The extra line stands in for the change of size, which a real compression can't avoid."""
    target = path.with_name(path.name + '.zst')
    os.replace(path, target)
    with target.open('a') as handle:
        handle.write('\n')
    return target


@pytest.fixture
def fake_zstd(rig, tmp_path):
    runs = tmp_path / 'zstd-runs'
    tool = tmp_path / 'fake-zstd'
    tool.write_text(f'#!/bin/sh\necho "$3" >> "{runs}"\nexec cat "$3"\n')
    tool.chmod(0o755)
    rig.monkeypatch.setattr(coforge.sources, 'zstd_tool', lambda: str(tool))
    runs.touch()
    return lambda: len(runs.read_text().splitlines())


@pytest.fixture
def no_zstd(rig):
    rig.monkeypatch.setattr(coforge.sources, 'zstd_tool', lambda: None)


def older_and_newer(rig):
    """A chat continued in a second rollout, whose name is its own. Only the first is named after the thread."""
    older = rig.sessions / rollout_name(1)
    newer = rig.sessions / rollout_name(9, '019a0000-0000-7000-8000-00000000bbbb')
    write_log(older, [{'type': 'session_meta', 'payload': {'id': THREAD}}, *[record for index in range(101, 106) for record in codex_turn(index, f'Older question {index}')]])
    write_log(newer, [{'type': 'session_meta', 'payload': {'id': THREAD}}, *codex_turn(1, 'The newest question')])
    return older, newer


def test_a_first_share_holds_all_of_a_chat_whose_older_rollout_is_compressed(rig, fake_zstd, capsys):
    older, newer = older_and_newer(rig)
    expected = coforge.sources.read_source({'provider': 'codex', 'path': str(older), 'paths': [str(older), str(newer)]})
    compress(older)
    chat = rig.share(THREAD)
    events = sorted(chat['events'].values(), key=lambda event: event['ordinal'])
    assert [event['external_id'] for event in events] == [event['external_id'] for event in expected], 'All of it, oldest first'
    assert rig.server.uploads[0]['event_total'] == len(expected)
    assert 'needs zstd' not in capsys.readouterr().out


def test_a_chat_that_is_all_compressed_is_listed_by_the_name_codex_gave_it_and_can_be_shared(rig, fake_zstd, capsys):
    log = rig.sessions / rollout_name(1)
    write_log(log, codex_records(THREAD))
    compress(log)
    (rig.home / '.codex/session_index.jsonl').write_text(json.dumps({'id': THREAD, 'thread_name': 'Idle design chat'}) + '\n')
    assert coforge.main(['list']) == 0
    assert 'Idle design chat' in capsys.readouterr().out
    chat = rig.share('Idle design chat')
    assert 'u1' in chat['events'] and 'Which database should we use for sync?' == chat['events']['u1']['content']


def test_a_compressed_sub_thread_is_not_listed_even_when_codex_names_it(rig, fake_zstd, capsys):
    sub = rig.sessions / rollout_name(1, '019a0000-0000-7000-8000-00000000cccc')
    write_log(sub, [{'type': 'session_meta', 'payload': {'id': '019a0000-0000-7000-8000-00000000cccc', 'parent_thread_id': THREAD}}, *codex_turn(1, 'Sub-thread internals')])
    compress(sub)
    (rig.home / '.codex/session_index.jsonl').write_text(json.dumps({'id': '019a0000-0000-7000-8000-00000000cccc', 'thread_name': 'A named helper'}) + '\n')
    assert coforge.main(['list']) == 0
    said = capsys.readouterr().out
    assert 'A named helper' not in said and '0 chats' in said


def test_what_a_compressed_rollout_holds_is_remembered_between_runs_in_a_private_file(rig, fake_zstd):
    log = rig.sessions / rollout_name(1)
    write_log(log, codex_records(THREAD))
    compress(log)
    assert coforge.main(['list']) == 0
    first = fake_zstd()
    assert first == 1
    cache = rig.home / '.coforge/compressed-logs.json'
    assert cache.stat().st_mode & 0o077 == 0
    assert coforge.main(['list']) == 0
    assert fake_zstd() == first, 'A compressed rollout never changes, so its head is read once'
    target = rig.sessions / (rollout_name(1) + '.zst')
    os.utime(target, (1_000_000_000, 1_000_000_000))
    assert coforge.main(['list']) == 0
    assert fake_zstd() == first + 1, 'Unless it did change'


def test_while_a_rollout_is_being_compressed_only_one_form_is_read(rig, fake_zstd, capsys):
    log = rig.sessions / rollout_name(1)
    write_log(log, codex_records(THREAD))
    shutil.copy(log, str(log) + '.zst')
    assert coforge.main(['list']) == 0
    assert list(coforge.sources.catalog(force=True)[0]['paths']) == [str(log.resolve())] and fake_zstd() == 0


def test_a_compressed_log_is_refused_outside_the_codex_logs(rig, tmp_path):
    outside = tmp_path / (rollout_name(1) + '.zst')
    outside.write_text('x')
    inside_claude = rig.home / '.claude/projects/p/x.jsonl.zst'
    inside_claude.parent.mkdir(parents=True)
    inside_claude.write_text('x')
    inside_codex = rig.sessions / (rollout_name(1) + '.zst')
    inside_codex.parent.mkdir(parents=True)
    inside_codex.write_text('x')
    assert coforge.sources.allowed(inside_codex, 'codex')
    assert not coforge.sources.allowed(outside, 'codex') and not coforge.sources.allowed(inside_claude, 'claude')


def test_without_zstd_a_partly_compressed_chat_is_refused_not_silently_cut_short(rig, no_zstd, capsys):
    older, _ = older_and_newer(rig)
    compress(older)
    assert coforge.main(['list']) == 0
    assert '(compressed: needs zstd)' in capsys.readouterr().out
    for command in (['preview', THREAD], ['share', THREAD, '--yes']):
        assert coforge.main(command) == 1
        said = capsys.readouterr().err
        assert 'no zstd' in said and 'Nothing was uploaded' in said and 'brew install zstd' in said
    assert rig.server.chats == {} and rig.server.uploads == [] and coforge.load_shares() == {}


def test_without_zstd_a_fully_compressed_chat_says_why_it_cannot_be_found(rig, no_zstd, capsys):
    log = rig.sessions / rollout_name(1)
    write_log(log, codex_records(THREAD))
    compress(log)
    assert coforge.main(['list']) == 0
    said = capsys.readouterr().out
    assert '1 compressed Codex log could not be read' in said and 'brew install zstd' in said
    assert coforge.main(['share', THREAD, '--yes']) == 1
    said = capsys.readouterr().err
    assert 'No chat here matches' in said and 'no zstd' in said


def test_a_damaged_compressed_log_is_an_error_and_never_a_shorter_chat(rig, tmp_path, capsys):
    older, _ = older_and_newer(rig)
    compress(older)
    tool = tmp_path / 'broken-zstd'
    # Starts writing, as a real decompressor does before it reaches the damage, then fails.
    tool.write_text('#!/bin/sh\nhead -n 2 "$3"\nexit 1\n')
    tool.chmod(0o755)
    rig.monkeypatch.setattr(coforge.sources, 'zstd_tool', lambda: str(tool))
    rig.monkeypatch.setattr(coforge.sources, '_read_head', lambda path: {'external_id': THREAD, 'project': '', 'title': 'Damaged'})
    assert coforge.main(['share', THREAD, '--yes']) == 1
    assert 'could not be read' in capsys.readouterr().err and rig.server.uploads == []


def test_the_size_limit_counts_what_a_compressed_log_unpacks_to(rig, fake_zstd, capsys):
    older, _ = older_and_newer(rig)
    compress(older)
    rig.monkeypatch.setattr(coforge.sources, 'MAX_BYTES', 300)
    assert coforge.main(['share', THREAD, '--yes']) == 1
    assert 'exceeds 512 MB' in capsys.readouterr().err and rig.server.uploads == []


@pytest.mark.parametrize('tool', ['fake_zstd', 'no_zstd'])
def test_a_fully_synced_chat_stays_healthy_when_codex_compresses_it(rig, request, capsys, tool):
    request.getfixturevalue(tool)
    log = rig.sessions / rollout_name(1)
    write_log(log, codex_records(THREAD))
    chat = rig.share(THREAD)
    stored = dict(chat['events'])
    uploads = len(rig.server.uploads)
    watcher = rig.watcher()
    watcher.pass_all()
    rig.beat_every_pass()
    compress(log)
    capsys.readouterr()
    for _ in range(3):
        watcher.pass_all()
    said = capsys.readouterr().out
    assert chat['state'] == 'watching' and 'unavailable' not in rig.server.heartbeats, 'Nothing is wrong with this chat'
    assert 'cannot be read' not in said and chat['events'] == stored and len(rig.server.uploads) == uploads
    assert said.count('no zstd') == (1 if tool == 'no_zstd' else 0), 'Said once, not every two seconds'
    # A restart finds it too, and a resumed chat carries on in a new plain rollout.
    fresh = rig.watcher()
    rig.monkeypatch.setattr(coforge, 'RESCAN_SECONDS', 0)
    write_log(rig.sessions / rollout_name(9, '019a0000-0000-7000-8000-00000000bbbb'), [{'type': 'session_meta', 'payload': {'id': THREAD}}, *codex_turn(1, 'Back again')])
    fresh.pass_all()
    assert chat['state'] == 'watching' and 'u-1' in chat['events']
    assert min(event['ordinal'] for name, event in chat['events'].items() if name in ('u-1', 'a-1')) > max(event['ordinal'] for event in stored.values())


def test_a_role_user_echo_in_a_new_rollout_is_not_taken_for_a_person_while_older_parts_are_skipped(rig, fake_zstd):
    older, newer = older_and_newer(rig)
    compress(older)
    chat = rig.share(THREAD)
    watcher = rig.watcher()
    watcher.pass_all()
    humans = lambda: [event['content'] for event in chat['events'].values() if event['role'] == 'user']  # noqa: E731
    before = humans()
    # A full read has the older rollout's UserMessage items to go by. This read does not.
    append_log(newer, [{'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': 'Next question'}]}}])
    watcher.pass_all()
    assert humans() == before
    append_log(newer, codex_turn(2, 'Next question'))
    watcher.pass_all()
    assert humans() == [*before, 'Next question']


def test_a_compressed_rollout_is_read_once_per_watcher_not_on_every_new_turn(rig, fake_zstd):
    older, newer = older_and_newer(rig)
    compress(older)
    chat = rig.share(THREAD)
    watcher = rig.watcher()
    watcher.pass_all()
    runs = fake_zstd()
    expected_total = rig.server.uploads[-1]['event_total']
    assert expected_total > 2
    for index in range(2, 5):
        append_log(newer, codex_turn(index, f'Turn {index}'))
        watcher.pass_all()
    assert fake_zstd() == runs
    assert all(f'u-{index}' in chat['events'] for index in range(2, 5))
    assert {upload['event_total'] for upload in rig.server.uploads[-3:]} == {None}, 'Part of a log is not its total'
    assert len(chat['events']) == expected_total + 6


def test_an_answer_that_the_stored_copy_changed_reads_compressed_rollouts_again(rig, fake_zstd):
    older, _ = older_and_newer(rig)
    compress(older)
    chat = rig.share(THREAD)
    watcher = rig.watcher()
    watcher.pass_all()
    total = len(chat['events'])
    chat['events'].clear()
    rig.beat_every_pass()
    watcher.pass_all()
    assert len(chat['events']) == total, 'Restored, including what only the compressed rollout holds'


def test_a_new_turn_after_a_rollout_is_compressed_still_uploads_without_zstd(rig, no_zstd):
    older, newer = older_and_newer(rig)
    chat = rig.share(THREAD)
    stored = len(chat['events'])
    watcher = rig.watcher()
    watcher.pass_all()
    compress(older)
    rig.monkeypatch.setattr(coforge, 'RESCAN_SECONDS', 0)
    append_log(newer, codex_turn(2, 'After compression'))
    watcher.pass_all()
    assert 'u-2' in chat['events'] and len(chat['events']) == stored + 2 and chat['state'] == 'watching'
    assert str(older.resolve()) + '.zst' in coforge.load_shares()[chat['id']]['paths']


def test_a_new_rollout_with_nothing_in_it_yet_is_not_a_read_failure(rig, fake_zstd):
    older, newer = older_and_newer(rig)
    compress(older)
    newer.unlink()
    chat = rig.share(THREAD)
    watcher = rig.watcher()
    watcher.pass_all()
    rig.monkeypatch.setattr(coforge, 'RESCAN_SECONDS', 0)
    rig.beat_every_pass()
    write_log(newer, [{'type': 'session_meta', 'payload': {'id': THREAD}}])
    watcher.pass_all()
    watcher.pass_all()
    assert chat['state'] == 'watching' and 'unavailable' not in rig.server.heartbeats


@pytest.mark.skipif(not shutil.which('zstd'), reason='needs the real zstd program')
def test_the_real_zstd_program_reads_a_real_compressed_rollout(rig, capsys):
    rig.monkeypatch.setattr(coforge.sources, 'zstd_tool', shutil.which('zstd').__str__)
    older, _ = older_and_newer(rig)
    subprocess.run(['zstd', '-q', '--rm', str(older)], check=True)
    assert not older.exists() and (older.parent / (older.name + '.zst')).exists()
    assert coforge.main(['list']) == 0
    assert THREAD[:8] in capsys.readouterr().out
    chat = rig.share(THREAD)
    assert sum(event['kind'] == 'message' and event['role'] == 'user' for event in chat['events'].values()) == 6


@pytest.mark.skipif(not shutil.which('zstd'), reason='needs the real zstd program')
def test_a_truly_damaged_zstd_file_fails_loudly(rig, capsys):
    rig.monkeypatch.setattr(coforge.sources, 'zstd_tool', shutil.which('zstd').__str__)
    older, _ = older_and_newer(rig)
    subprocess.run(['zstd', '-q', '--rm', str(older)], check=True)
    damaged = older.parent / (older.name + '.zst')
    damaged.write_bytes(damaged.read_bytes()[:-8])
    with pytest.raises(coforge.sources.SourceError, match='could not be read'):
        coforge.sources.read_source({'provider': 'codex', 'path': str(damaged), 'paths': [str(damaged)]})


# ---- Smaller connector behavior -----------------------------------------------------------

def test_a_stored_result_keeps_its_tool_name_when_the_rollout_with_its_call_goes(rig):
    older = rig.sessions / 'rollout-1.jsonl'
    newer = rig.sessions / 'rollout-2.jsonl'
    meta = {'type': 'session_meta', 'payload': {'id': 'thread-1'}}
    write_log(older, [meta, {'type': 'response_item', 'payload': {'id': 'c', 'type': 'function_call', 'name': 'exec_command', 'call_id': 'k', 'arguments': '{}'}}])
    write_log(newer, [meta, {'type': 'response_item', 'payload': {'id': 'o', 'type': 'function_call_output', 'call_id': 'k', 'output': 'done'}}])
    os.utime(older, (1_000_000_000, 1_000_000_000))
    chat = rig.share('thread-1')
    assert chat['events']['o']['tool_name'] == 'exec_command'
    uploads = len(rig.server.uploads)
    older.unlink()
    rescan(rig)
    assert chat['events']['o']['tool_name'] == 'exec_command' and len(rig.server.uploads) == uploads


def test_a_claude_result_keeps_its_tool_name_when_the_file_with_its_call_goes(rig):
    older = rig.home / '.claude/projects/p/a.jsonl'
    newer = rig.home / '.claude/projects/p/b.jsonl'
    write_log(older, [{'type': 'assistant', 'uuid': 'c', 'sessionId': 's', 'message': {'content': [{'type': 'tool_use', 'id': 't', 'name': 'Bash', 'input': {}}]}}])
    write_log(newer, [{'type': 'user', 'uuid': 'r', 'sessionId': 's', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't', 'content': 'done'}]}}])
    os.utime(older, (1_000_000_000, 1_000_000_000))
    chat = rig.share('s')
    assert chat['events']['result:t']['tool_name'] == 'Bash'
    uploads = len(rig.server.uploads)
    older.unlink()
    rescan(rig)
    assert chat['events']['result:t']['tool_name'] == 'Bash' and len(rig.server.uploads) == uploads


def test_an_edited_event_is_still_sent_when_it_is_not_a_result_that_lost_its_call():
    edited = {'external_id': 'r', 'kind': 'tool_result', 'role': 'tool', 'content': 'new', 'tool_name': 'exec', 'call_id': 'k'}
    stale = {**edited, 'content': 'old'}
    assert [event['external_id'] for event in coforge.to_upload([edited], {'r': known(stale, 4)})] == ['r']
    no_call = {**edited, 'call_id': None, 'tool_name': None}
    assert [event['external_id'] for event in coforge.to_upload([no_call], {'r': known(stale, 4)})] == ['r']


def test_a_proxys_401_is_treated_as_offline_and_ends_nothing(rig, capsys):
    rig.log()
    chat = rig.share('thread-1')
    watcher = rig.watcher()
    rig.server.failure = coforge.ClientError(f'HTTP 401: {coforge.NO_DETAIL}', 401, coforge.NO_DETAIL)
    watcher.pass_all()
    assert 'Cannot reach the server' in capsys.readouterr().out and list(coforge.load_shares()) == [chat['id']]
    rig.server.failure = None
    rig.beat_every_pass()
    watcher.pass_all()
    assert 'Reconnected' in capsys.readouterr().out


def test_reconnected_is_only_said_after_the_server_answered(rig, capsys):
    log = rig.log('rollout-1', 'thread-1')
    rig.log('rollout-2', 'thread-2')
    rig.share('thread-1')
    rig.share('thread-2')
    watcher = rig.watcher()
    watcher.pass_all()
    append_log(log, codex_turn(1, 'Waiting to be sent'))
    rig.server.failure = coforge.ClientError('Cannot reach CoForge.')
    capsys.readouterr()
    for _ in range(3):
        watcher.pass_all()
    said = capsys.readouterr().out
    assert said.count('Cannot reach the server') == 1 and 'Reconnected' not in said
    rig.server.failure = None
    watcher.pass_all()
    assert capsys.readouterr().out.count('Reconnected') == 1


def test_a_read_refused_for_a_moment_is_retried_even_though_the_file_did_not_change(rig):
    log = rig.log()
    chat = rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    working = coforge.sources.read_source
    rig.beat_every_pass()
    rig.monkeypatch.setattr(coforge.sources, 'read_source', lambda entry: (_ for _ in ()).throw(PermissionError('Not allowed')))
    append_log(log, codex_turn(1, 'Written just before the failure'))
    watcher.pass_all()
    assert chat['state'] == 'unavailable' and 'u-1' not in chat['events']
    rig.monkeypatch.setattr(coforge.sources, 'read_source', working)
    watcher.pass_all()
    assert chat['state'] == 'watching' and 'u-1' in chat['events']


def test_one_scan_of_the_logs_serves_every_shared_chat_in_a_pass(rig, monkeypatch):
    for index in range(1, 6):
        rig.log(f'rollout-{index}', f'thread-{index}')
        rig.share(f'thread-{index}')
    scans = []
    real = coforge.chats
    monkeypatch.setattr(coforge, 'chats', lambda: scans.append(1) or real())
    rig.watcher().pass_all()
    assert len(scans) == 1


def test_a_rollout_that_vanished_is_looked_for_with_a_fresh_scan(rig):
    older, newer = two_rollouts(rig)
    chat = rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    older.unlink()
    rig.beat_every_pass()
    watcher.pass_all()
    assert chat['state'] == 'watching' and coforge.load_shares()[chat['id']]['paths'] == [str(newer.resolve())]


def test_list_and_share_reach_past_the_500_newest_chats(rig, capsys):
    for index in range(520):
        write_log(rig.home / f'.claude/projects/p/s-{index:04}.jsonl', [{'type': 'user', 'uuid': f'u{index}', 'sessionId': f'chat-{index:04}', 'message': {'content': f'Chat number {index:04}'}}])
        os.utime(rig.home / f'.claude/projects/p/s-{index:04}.jsonl', (1_000_000_000 + index, 1_000_000_000 + index))
    assert coforge.main(['list', '--limit', '1000']) == 0
    assert '520 chats on this computer' in capsys.readouterr().out
    assert coforge.main(['preview', 'Chat number 0005']) == 0


def test_pause_resume_and_unshare_take_a_name_that_status_shows_from_another_computer(rig, capsys):
    rig.log()
    chat = rig.share('thread-1', '--title', 'Design chat')
    coforge.save_shares({})  # Another computer, or ~/.coforge was lost.
    assert coforge.main(['status']) == 0
    assert 'from another computer' in capsys.readouterr().out
    assert coforge.main(['pause', 'Design chat']) == 0 and chat['state'] == 'paused'
    assert coforge.main(['resume', 'thread-1']) == 0 and chat['state'] == 'watching'
    assert coforge.main(['unshare', 'Design']) == 0 and chat['state'] == 'detached'
    capsys.readouterr()
    assert coforge.main(['pause', 'Design chat']) == 1, 'An unshared chat is not offered back'
    assert '0 shared chats match' in capsys.readouterr().err


@pytest.mark.parametrize('server,expected', [('http://127.0.0.1:9', 'Cannot reach the CoForge server'), ('coforge.example.com', 'must be a full http:// or https:// address')])
def test_connector_errors_do_not_talk_about_update_ids_or_variables(rig, capsys, server, expected):
    rig.monkeypatch.setattr(coforge, 'Client', coforge.Client)
    rig.monkeypatch.setenv('CONTEXT_AGENT_TOKEN', 'credential')
    assert coforge.main(['connect', '--server', server]) == 1
    said = capsys.readouterr().err
    assert expected in said and 'update ID' not in said and 'CONTEXT_API_URL' not in said


def test_a_pathologically_nested_line_ends_neither_a_watch_nor_list(rig, capsys):
    log = rig.log()
    chat = rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    with log.open('a') as handle:
        handle.write('[' * 100_000 + '\n')
    append_log(log, codex_turn(1, 'After the bad line'))
    watcher.pass_all()
    assert 'u-1' in chat['events']
    assert coforge.main(['list']) == 0
    assert coforge.main(['preview', 'thread-1']) == 0


# ---- A chat growing past the size limits ------------------------------------------

def grew_past(rig, limit, value):
    rig.monkeypatch.setattr(coforge.sources, limit, value)


@pytest.mark.parametrize('limit,value', [('MAX_BYTES', 3000), ('MAX_EVENTS', 12)])
def test_a_shared_chat_keeps_syncing_after_it_grows_past_a_limit(rig, capsys, limit, value):
    log = rig.log()
    chat = rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    grew_past(rig, limit, value)
    append_log(log, [record for index in range(1, 9) for record in codex_turn(index, 'Later question ' * 20)])
    watcher.pass_all()
    assert sum(event['content'].startswith('Later question') for event in chat['events'].values()) == 8
    assert chat['state'] == 'watching' and 'unavailable' not in rig.server.heartbeats
    # A new watcher reads the whole chat again, and that must not end it either.
    append_log(log, codex_turn(9, 'After a restart'))
    rig.watcher().pass_all()
    assert any(event['content'] == 'After a restart' for event in chat['events'].values())
    assert chat['state'] == 'watching' and 'unavailable' not in rig.server.heartbeats
    said = capsys.readouterr().out
    assert 'exceeds 512 MB' not in said and 'more than' not in said


def test_restarting_a_watcher_past_the_limit_with_part_of_the_chat_compressed_keeps_syncing(rig, fake_zstd, capsys):
    older, newer = older_and_newer(rig)
    compress(older)
    chat = rig.share(THREAD)
    rig.watcher().pass_all()
    grew_past(rig, 'MAX_BYTES', 300)
    append_log(newer, codex_turn(2, 'Past the limit'))
    rig.watcher().pass_all()
    assert any(event['content'] == 'Past the limit' for event in chat['events'].values())
    assert chat['state'] == 'watching' and 'unavailable' not in rig.server.heartbeats


def test_a_chat_the_project_has_can_be_shared_again_past_a_limit(rig, capsys):
    log = rig.log()
    chat = rig.share('thread-1')
    assert coforge.main(['unshare', 'thread-1']) == 0
    grew_past(rig, 'MAX_BYTES', 300)
    append_log(log, codex_turn(1, 'Later question'))
    assert coforge.main(['share', 'thread-1', '--yes']) == 0, 'Sharing it again is how an unshared chat comes back'
    assert chat['state'] == 'watching' and any(event['content'] == 'Later question' for event in chat['events'].values())
    assert coforge.main(['share', 'thread-1', '--messages-only', '--yes']) == 0, 'And how its detail level changes'
    assert chat['detail'] == 'messages'


def test_a_first_share_past_a_limit_is_refused_unless_a_person_asks_for_it(rig, capsys):
    rig.log()
    rig.share('thread-1')
    assert coforge.main(['delete', 'thread-1', '--yes']) == 0
    grew_past(rig, 'MAX_BYTES', 300)
    rig.server.uploads.clear()
    capsys.readouterr()
    for command in (['preview', 'thread-1'], ['share', 'thread-1', '--yes']):
        assert coforge.main(command) == 1
        said = capsys.readouterr().err
        assert 'exceeds 512 MB' in said and '--large' in said
    assert rig.server.uploads == [] and rig.server.chats == {}
    assert coforge.main(['preview', 'thread-1', '--large']) == 0 and rig.server.chats == {}
    assert coforge.main(['share', 'thread-1', '--large', '--yes']) == 0 and list(rig.server.chats.values())[0]['events']


def test_running_out_of_memory_on_a_read_is_reported_and_the_watch_goes_on(rig, capsys):
    log = rig.log()
    chat = rig.share('thread-1')
    watcher = rig.watcher()
    watcher.pass_all()
    capsys.readouterr()
    real = coforge.sources.read_source

    def out_of_memory(entry):
        raise MemoryError()

    rig.monkeypatch.setattr(coforge.sources, 'read_source', out_of_memory)
    append_log(log, codex_turn(1, 'Later question'))
    watcher.pass_all()
    assert 'ran out of memory' in capsys.readouterr().out and chat['state'] == 'unavailable'
    rig.monkeypatch.setattr(coforge.sources, 'read_source', real)
    append_log(log, codex_turn(2, 'And another'))
    watcher.pass_all()
    assert chat['state'] == 'watching' and any(event['content'] == 'And another' for event in chat['events'].values())


def test_one_damaged_compressed_rollout_does_not_stop_a_chats_new_turns(rig, tmp_path, capsys):
    older, newer = older_and_newer(rig)
    good = str(tmp_path / 'good-zstd')
    Path(good).write_text('#!/bin/sh\nexec cat "$3"\n')
    Path(good).chmod(0o755)
    damaged = str(tmp_path / 'damaged-zstd')
    Path(damaged).write_text('#!/bin/sh\nhead -n 2 "$3"\nexit 1\n')
    Path(damaged).chmod(0o755)
    target = compress(older)
    rig.monkeypatch.setattr(coforge.sources, 'zstd_tool', lambda: good)
    chat = rig.share(THREAD)
    stored = len(chat['events'])
    rig.watcher().pass_all()
    rig.monkeypatch.setattr(coforge.sources, 'zstd_tool', lambda: damaged)
    rig.monkeypatch.setattr(coforge.sources, '_read_head', lambda path: {'external_id': THREAD, 'project': '', 'title': 'Damaged'})
    capsys.readouterr()
    append_log(newer, codex_turn(2, 'After the damage'))
    for watcher in (rig.watcher(), rig.watcher()):  # And again after a restart, which reads everything.
        watcher.pass_all()
        watcher.pass_all()
    said = capsys.readouterr().out
    assert target.name in said and 'could not be read' in said and 'keep syncing' in said
    assert any(event['content'] == 'After the damage' for event in chat['events'].values()) and len(chat['events']) > stored
    assert chat['state'] == 'watching' and 'unavailable' not in rig.server.heartbeats


# ---- Telling chats apart ----------------------------------------------------------

FORKS = ('019a0000-0000-7000-8000-00000000aaaa', '019a0000-1111-7000-8000-00000000bbbb')


def forks(rig):
    for index, thread in enumerate(FORKS):
        rig.log(f'rollout-{index}', thread, extra=codex_turn(1, 'Same question'))
    index = rig.home / '.codex/session_index.jsonl'
    index.write_text(''.join(json.dumps({'id': thread, 'thread_name': 'Same name'}) + '\n' for thread in FORKS))


def test_chats_with_one_name_and_one_short_id_can_still_be_told_apart(rig, capsys):
    forks(rig)
    for thread in FORKS:
        rig.share(thread)
    capsys.readouterr()
    for query in ('Same name', FORKS[0][:8]):
        assert coforge.main(['pause', query]) == 1
        captured = capsys.readouterr()
        assert '2 shared chats match' in captured.err and all(thread in captured.out for thread in FORKS)
    assert coforge.main(['pause', FORKS[0]]) == 0
    assert [chat['state'] for chat in rig.server.chats.values()] == ['paused', 'watching']
    assert coforge.main(['share', 'Same name', '--yes']) == 1
    captured = capsys.readouterr()
    assert 'use the chat ID' in captured.err and all(thread in captured.out for thread in FORKS)


def test_pause_takes_the_name_list_shows_after_a_rename(rig, capsys):
    rig.log()
    chat = rig.share('thread-1')
    (rig.home / '.codex/session_index.jsonl').write_text(json.dumps({'id': 'thread-1', 'thread_name': 'A new name'}) + '\n')
    assert coforge.main(['list']) == 0 and 'A new name' in capsys.readouterr().out
    assert coforge.main(['pause', 'A new name']) == 0 and chat['state'] == 'paused'
    assert coforge.main(['resume', 'nothing like it']) == 1 and '0 shared chats match' in capsys.readouterr().err


def test_list_believes_the_server_about_what_happened_to_a_share(rig, capsys):
    rig.log()
    rig.log('rollout-2', 'thread-2')
    rig.log('rollout-3', 'thread-3')
    paused, unshared, deleted = rig.share('thread-1'), rig.share('thread-2'), rig.share('thread-3')
    rig.server.request('POST', f"/sync/conversations/{paused['id']}/state", {'state': 'paused'})
    rig.server.request('POST', f"/sync/conversations/{unshared['id']}/state", {'state': 'detached'})
    rig.server.request('DELETE', f"/sync/conversations/{deleted['id']}")
    capsys.readouterr()
    assert coforge.main(['list']) == 0
    lines = {line.split()[-1]: line[0] for line in capsys.readouterr().out.splitlines() if line.strip().endswith(('thread-1', 'thread-2', 'thread-3'))}
    assert lines == {'thread-1': '=', 'thread-2': '~', 'thread-3': ' '}
    rig.server.failure = coforge.ClientError('Cannot reach', None, None)
    assert coforge.main(['list']) == 0
    said = capsys.readouterr().out
    assert 'could not be checked' in said and '* already shared' in said, 'With no answer, its own records are all it has'


def test_the_commands_it_prints_work_from_any_folder(rig, capsys):
    rig.log()
    script = str(CLIENTS / 'coforge.py')
    assert coforge.main(['share', 'thread-1', '--yes']) == 0
    assert script in [line for line in capsys.readouterr().out.splitlines() if line.startswith('Keep it updating')][0]
    rig.monkeypatch.setattr(coforge, 'connected_client', CONNECTED_CLIENT)
    coforge.save_config({})
    assert coforge.main(['status']) == 1
    assert script in capsys.readouterr().err
    assert 'python3 coforge.py' not in (CLIENTS / 'coforge.py').read_text()


@pytest.mark.parametrize('reply', [[1, 2], None, {'a': 1}, 'text', 7])
@pytest.mark.parametrize('command', [['status'], ['delete', 'chat', '--yes'], ['pause', 'chat']])
def test_one_shot_commands_explain_a_reply_of_the_wrong_shape(monkeypatch, capsys, tmp_path, reply, command):
    class Proxy:
        base_url = SERVER

        def request(self, *args, **kwargs):
            return reply

    monkeypatch.setenv('COFORGE_HOME', str(tmp_path))
    monkeypatch.setattr(coforge, 'connected_client', lambda *args, **kwargs: Proxy())
    code = coforge.main(command)
    captured = capsys.readouterr()
    assert 'Traceback' not in captured.err
    if code:
        assert captured.err.startswith('CoForge: ')


def test_a_position_the_server_changed_is_what_the_connector_remembers():
    class Server:
        def request(self, method, path, payload=None, timeout=None):
            return {'moved': {'new': 5}}

    def event(name):
        return {'external_id': name, 'kind': 'message', 'role': 'user', 'content': name, 'timestamp': '', 'tool_name': None, 'call_id': None, 'meta': None, 'truncated': False, 'full_chars': None}

    manifest = {}
    assert coforge.push(Server(), 'c', [event('new'), event('other')], manifest) == 2
    assert manifest['new'][1] == 5 and manifest['other'][1] == 2


# ---- One project keeps one list, whatever address it is at -------------------------

NEW_ADDRESS = 'https://new-tunnel.example'


def tracked(server, workspace='project-a'):
    return coforge.load_shares(coforge.shares_file(server, workspace))


def as_an_older_connector_left_it(*servers):
    """Before entries said which project they belong to, a move copied the list and left the old file as it was."""
    copy = {cid: {key: value for key, value in share.items() if key not in ('workspace_id', 'addresses')} for cid, share in coforge.load_shares().items()}
    for server in servers:
        coforge.save_shares(copy, coforge.shares_file(server, 'project-a'))


def test_an_agreed_move_leaves_nothing_behind_in_the_old_list(rig):
    rig.log()
    chat = rig.share('thread-1')
    rig.connect('project-a', 'Project A', NEW_ADDRESS, flags=['--move-shares'])
    assert tracked(SERVER) == {} and list(tracked(NEW_ADDRESS)) == [chat['id']]


def test_a_chat_deleted_after_a_move_is_gone_at_every_address_and_is_never_called_another_project(rig, capsys):
    rig.log()
    rig.share('thread-1')
    rig.connect('project-a', 'Project A', NEW_ADDRESS, flags=['--move-shares'])
    rig.connect('project-a', 'Project A')
    assert coforge.main(['delete', 'thread-1', '--yes']) == 0
    assert tracked(SERVER) == {} and tracked(NEW_ADDRESS) == {}
    capsys.readouterr()
    assert coforge.main(['list']) == 0
    said = capsys.readouterr().out
    assert 'shared to another project' not in said and not any(line.startswith('^ ') for line in said.splitlines())
    rig.connect('project-a', 'Project A', NEW_ADDRESS)  # No terminal here, so asking would fail this.
    assert 'would now sync' not in capsys.readouterr().out


def test_a_chat_still_shared_at_this_project_is_not_called_another_project(rig, capsys):
    rig.log()
    rig.share('thread-1')
    coforge.save_shares(coforge.load_shares(), coforge.shares_file(NEW_ADDRESS, 'project-a'))
    coforge.save_shares({})
    rig.server.chats.clear()  # This address has not heard of it, so only the other file can speak for it.
    capsys.readouterr()
    assert coforge.main(['list']) == 0
    assert 'shared to another project' not in capsys.readouterr().out


def test_coming_back_asks_only_about_chats_never_agreed_for_that_address(rig, capsys):
    rig.log('rollout-1', 'thread-1')
    rig.log('rollout-2', 'thread-2')
    rig.share('thread-1', '--title', 'First chat')
    rig.connect('project-a', 'Project A', NEW_ADDRESS, flags=['--move-shares'])
    rig.server.base_url = NEW_ADDRESS
    rig.share('thread-2', '--title', 'Second chat')
    capsys.readouterr()
    rig.connect('project-a', 'Project A', exit_code=1)
    said = capsys.readouterr().out
    assert '1 chat shared' in said and 'Second chat' in said and 'First chat' not in said
    assert len(tracked(NEW_ADDRESS)) == 2 and tracked(SERVER) == {}, 'Nothing moved without a yes'
    rig.connect('project-a', 'Project A', flags=['--move-shares'])
    assert len(tracked(SERVER)) == 2 and tracked(NEW_ADDRESS) == {}
    capsys.readouterr()
    rig.connect('project-a', 'Project A', NEW_ADDRESS)
    assert 'would now sync' not in capsys.readouterr().out and len(tracked(NEW_ADDRESS)) == 2


def test_sharing_again_keeps_the_addresses_already_agreed_to(rig, capsys):
    rig.log()
    rig.share('thread-1')
    rig.connect('project-a', 'Project A', NEW_ADDRESS, flags=['--move-shares'])
    rig.server.base_url = NEW_ADDRESS
    rig.share('thread-1')
    capsys.readouterr()
    rig.connect('project-a', 'Project A')
    assert 'would now sync' not in capsys.readouterr().out and list(tracked(SERVER)) == ['chat-1']


def test_sharing_after_an_unshare_is_a_new_consent_for_this_address_only(rig, capsys):
    rig.log()
    rig.share('thread-1')
    rig.connect('project-a', 'Project A', NEW_ADDRESS, flags=['--move-shares'])
    rig.server.base_url = NEW_ADDRESS
    assert coforge.main(['unshare', 'thread-1']) == 0
    rig.share('thread-1')
    capsys.readouterr()
    rig.connect('project-a', 'Project A', exit_code=1)
    assert 'would now sync' in capsys.readouterr().out


def test_a_move_leaves_another_persons_chats_where_they_are(rig):
    rig.connect('project-a', 'Project A', owner_id='u_a')
    rig.log()
    rig.share('thread-1')
    shares = coforge.load_shares()
    shares['chat-b'] = {'provider': 'codex', 'external_id': 'theirs', 'title': 'Their chat', 'detail': 'full', 'paths': [], 'owner_id': 'u_b'}
    coforge.save_shares(shares)
    rig.connect('project-a', 'Project A', NEW_ADDRESS, flags=['--move-shares'], owner_id='u_a')
    assert list(tracked(NEW_ADDRESS)) == ['chat-1'] and list(tracked(SERVER)) == ['chat-b']


@pytest.mark.parametrize('ending', ['delete', 'unshare', 'gone', 'removed'])
def test_a_chat_that_ended_leaves_every_file_of_its_project_even_as_an_older_connector_left_them(rig, capsys, ending):
    rig.log()
    rig.share('thread-1')
    as_an_older_connector_left_it(SERVER, NEW_ADDRESS)
    if ending in ('delete', 'unshare'):
        assert coforge.main([ending, 'thread-1'] + (['--yes'] if ending == 'delete' else [])) == 0
    else:
        status, detail = (410, 'This conversation was unshared from the project.') if ending == 'gone' else (404, NOT_YOURS)
        rig.server.failure = coforge.ClientError(f'HTTP {status}: {detail}', status, detail)
        rig.watcher().pass_all()
    assert tracked(SERVER) == {} and tracked(NEW_ADDRESS) == {}
    rig.server.failure = None
    capsys.readouterr()
    assert coforge.main(['list']) == 0
    assert 'shared to another project' not in capsys.readouterr().out


def test_an_answer_that_may_not_be_this_server_forgets_nothing_at_any_address(rig):
    rig.log()
    rig.share('thread-1')
    as_an_older_connector_left_it(SERVER, NEW_ADDRESS)
    rig.server.failure = coforge.ClientError('HTTP 404: Not Found', 404, 'Not Found')
    rig.watcher().pass_all()
    assert list(tracked(SERVER)) == ['chat-1'] and list(tracked(NEW_ADDRESS)) == ['chat-1']


def test_forgetting_a_chat_leaves_another_projects_file_alone(rig):
    rig.log()
    rig.share('thread-1')
    first_file = coforge.shares_path()
    rig.server.chats.clear()
    rig.connect('project-b', 'Project B')
    rig.share('thread-1')  # This fake server reuses its IDs, and a server's answers prove nothing about what it is.
    assert coforge.main(['delete', 'thread-1', '--yes']) == 0
    assert coforge.load_shares() == {} and list(json.loads(first_file.read_text())) == ['chat-1']


# ---- What preview --all prints -----------------------------------------------------

def test_preview_all_prints_everything_sent_with_each_event(rig, capsys):
    command = 'curl https://example.test \\\n  -H "Accept: text/plain"'
    write_log(rig.home / '.claude/projects/p/s.jsonl', [
        {'type': 'user', 'uuid': 'u', 'sessionId': 's', 'origin': {'kind': 'human'}, 'message': {'role': 'user', 'content': 'Fetch it'}},
        {'type': 'assistant', 'uuid': 'c', 'sessionId': 's', 'message': {'content': [{'type': 'tool_use', 'id': 't', 'name': 'Bash', 'input': {'command': command}}]}},
        {'type': 'assistant', 'uuid': 'e', 'sessionId': 's', 'message': {'content': [{'type': 'tool_use', 'id': 'f', 'name': 'Edit', 'input': {'file_path': '/work/only-in-meta.py', 'old_string': 'a', 'new_string': 'b'}}]}}])
    entry = coforge.resolve('s')
    events = coforge.read_chat({**entry, 'detail': 'full'}, False)
    assert any(event['meta'] for event in events)
    capsys.readouterr()
    assert coforge.main(['preview', 's', '--all']) == 0
    said = capsys.readouterr().out
    for event in events:
        assert event['content'] in said
        assert json.dumps({key: value for key, value in event.items() if key != 'content'}, ensure_ascii=False) in said
    assert json.dumps(command) in said, 'The command as it is sent, with its real line break'
    assert rig.server.uploads == []


# ---- A server that was not told about this address ---------------------------------

@pytest.fixture
def answers_400():
    """What a server answers to a Host it was not told about: a plain 400, before any of its own code runs."""
    body = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.send_response(400)
            self.send_header('Content-Length', str(len(body['bytes'])))
            self.end_headers()
            self.wfile.write(body['bytes'])

        do_GET = do_POST

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield body, f'http://127.0.0.1:{server.server_address[1]}'
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize('reply,detail,hinted', [
    (b'Invalid host header', 'Request rejected', True),
    (b'<html>Bad request</html>', 'Request rejected', True),
    (b'{"detail": "Invalid host header"}', 'Invalid host header', True),
    (b'{"detail": "Title is too long"}', 'Title is too long', False),
])
def test_a_refused_address_says_what_the_server_must_allow(rig, capsys, answers_400, reply, detail, hinted):
    body, address = answers_400
    body['bytes'] = reply
    with pytest.raises(coforge.ClientError) as caught:
        coforge.Client(base_url=address, token='credential').request('POST', '/agent/check')
    assert caught.value.status == 400 and caught.value.detail == detail
    assert str(caught.value).startswith(f'HTTP 400: {detail}')
    assert ("COFORGE_ALLOWED_HOSTS must include this address (127.0.0.1)" in str(caught.value)) is hinted
    rig.monkeypatch.setenv('CONTEXT_AGENT_TOKEN', 'credential')
    assert coforge.main(['connect', '--server', address]) == 1
    assert ('COFORGE_ALLOWED_HOSTS' in capsys.readouterr().err) is hinted


def test_a_watcher_refused_for_its_address_says_what_the_server_must_allow(rig, capsys, answers_400):
    body, address = answers_400
    body['bytes'] = b'Invalid host header'
    rig.log()
    rig.share('thread-1')
    watcher = coforge.Watcher(coforge.Client(base_url=address, token='credential'))
    capsys.readouterr()
    watcher.pass_all()
    said = capsys.readouterr().out
    assert 'refused' in said and 'COFORGE_ALLOWED_HOSTS must include this address' in said


# ---- Backing out at a prompt, on a real terminal -----------------------------------

CTRL_C, CTRL_D = b'\x03', b'\x04'


@pytest.fixture
def a_server():
    """Answers what the connector asks before its prompts, and records anything that would change something."""
    changes = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def answer(self, value):
            data = json.dumps(value).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.answer([{'id': 'chat-1', 'provider': 'codex', 'external_id': 'thread-1', 'title': 'Design chat', 'state': 'watching', 'event_count': 3, 'detail': 'full'}] if self.path == '/sync/conversations' else {'events': {}})

        def do_POST(self):
            if self.path == '/agent/check':
                self.answer({'workspace_id': 'project-a', 'workspace_name': 'Project A', 'owner_name': 'Test', 'device_name': 'Laptop', 'can_capture': True, 'can_read_history': True})
            else:
                changes.append(self.path)
                self.answer({})

        def do_DELETE(self):
            changes.append(self.path)
            self.answer({})

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{server.server_address[1]}', changes
    server.shutdown()
    server.server_close()


def on_a_terminal(home, args, prompt, key, extra_env=None, settle=0):
    """Runs the real connector on a real terminal, waits for a prompt, presses a key, and returns its output and exit code."""
    env = {'PATH': os.environ['PATH'], 'HOME': str(home), **(extra_env or {})}
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', DeprecationWarning)  # The child does nothing but exec, so this test's threads can't matter.
        pid, terminal = pty.fork()
    if pid == 0:
        os.execve(sys.executable, [sys.executable, str(CLIENTS / 'coforge.py'), *args], env)
    output, pressed = b'', False
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if not pressed and prompt in output:
                time.sleep(settle)
                os.write(terminal, key)
                pressed = True
            if select.select([terminal], [], [], 0.2)[0]:
                try:
                    piece = os.read(terminal, 65536)
                except OSError:  # What a terminal says once the program on it has ended.
                    break
                if not piece:
                    break
                output += piece
        else:
            raise AssertionError(f'Still running. Output: {output!r}')
    finally:
        ended_by = time.monotonic() + 5
        finished, status = os.waitpid(pid, os.WNOHANG)
        while not finished and time.monotonic() < ended_by:
            time.sleep(0.05)
            finished, status = os.waitpid(pid, os.WNOHANG)
        if not finished:
            os.kill(pid, signal.SIGKILL)  # This exact child, only if it never ended.
            finished, status = os.waitpid(pid, 0)
        os.close(terminal)
    assert pressed, f'The prompt never came. Output: {output!r}'
    return output.decode(), os.waitstatus_to_exitcode(status)


@pytest.fixture
def terminal_home(tmp_path):
    home = tmp_path / 'terminal-home'
    write_log(home / '.codex/sessions/2026/rollout-1.jsonl', codex_records('thread-1'))
    (home / '.coforge').mkdir()
    return home


def connected_to(home, address):
    (home / '.coforge/config.json').write_text(json.dumps({'server': address, 'token': 'credential', 'workspace_id': 'project-a', 'workspace_name': 'Project A', 'owner_name': 'Test', 'device_name': 'Laptop'}))


@pytest.mark.parametrize('key', [CTRL_C, CTRL_D], ids=['ctrl-c', 'ctrl-d'])
@pytest.mark.parametrize('name', ['credential', 'which-one', 'share', 'delete', 'move'])
def test_backing_out_at_any_prompt_says_nothing_changed(a_server, terminal_home, key, name):
    address, changes = a_server
    connected_to(terminal_home, address)
    extra_env = {}
    if name == 'credential':
        (terminal_home / '.coforge/config.json').unlink()
        args, prompt = ['connect', '--server', address], b'Paste the credential'
    elif name == 'which-one':
        write_log(terminal_home / '.codex/sessions/2026/rollout-2.jsonl', codex_records('thread-2'))
        args, prompt = ['preview', 'thread'], b'Which one?'
    elif name == 'share':
        args, prompt = ['share', 'thread-1'], b'Share this chat?'
    elif name == 'delete':
        args, prompt = ['delete', 'Design chat'], b'Permanently delete'
    else:
        before = {'chat-1': {'provider': 'codex', 'external_id': 'thread-1', 'title': 'Design chat', 'detail': 'full', 'paths': []}}
        (terminal_home / '.coforge' / coforge.shares_file(address, 'project-a').name).write_text(json.dumps(before))
        extra_env = {'CONTEXT_AGENT_TOKEN': 'credential'}
        args, prompt = ['connect', '--server', address.replace('127.0.0.1', 'localhost')], b'Connect here'
    saved = sorted((path.name, path.read_text()) for path in (terminal_home / '.coforge').glob('*.json'))
    said, code = on_a_terminal(terminal_home, args, prompt, key, extra_env)
    assert code == 1, said
    assert 'Nothing changed.' in said and 'Traceback' not in said, said
    assert changes == []
    assert sorted((path.name, path.read_text()) for path in (terminal_home / '.coforge').glob('*.json')) == saved


def test_ctrl_c_during_watch_still_stops_cleanly(a_server, terminal_home):
    connected_to(terminal_home, a_server[0])
    said, code = on_a_terminal(terminal_home, ['watch', '--interval', '0.1'], b'Press Ctrl+C to stop', CTRL_C, settle=0.5)
    assert code == 0, said
    assert 'Stopped. Shared chats stay in the project' in said and 'Traceback' not in said and 'Nothing changed' not in said


# ---- Wording --------------------------------------------------------------------------

def test_one_of_anything_is_singular(rig, capsys):
    log = rig.sessions / 'rollout-1.jsonl'
    write_log(log, [codex_records('thread-1')[0], codex_turn(1, 'Only a question')[0]])
    assert coforge.main(['list']) == 0
    assert '1 chat on this computer' in capsys.readouterr().out
    rig.share('thread-1')
    said = capsys.readouterr().out
    assert 'Uploaded 1 of 1 event\n' in said and '1 event uploaded.' in said and '1 events' not in said
    assert coforge.main(['status']) == 0
    said = capsys.readouterr().out
    assert ' 1 event ' in said and '1 events' not in said
    append_log(log, codex_turn(2, 'Another question')[:1])
    rig.watcher().pass_all()
    assert 'sent 1 new event (2 total)' in capsys.readouterr().out
    assert coforge.main(['status']) == 0
    assert ' 2 events ' in capsys.readouterr().out


def test_status_uses_the_websites_words(rig, capsys):
    rig.log('rollout-1', 'thread-1')
    rig.log('rollout-2', 'thread-2')
    rig.log('rollout-3', 'thread-3')
    syncing, paused, unshared = rig.share('thread-1', '--title', 'Live'), rig.share('thread-2', '--title', 'Held'), rig.share('thread-3', '--title', 'Hidden')
    rig.server.request('POST', f"/sync/conversations/{paused['id']}/state", {'state': 'paused'})
    rig.server.request('POST', f"/sync/conversations/{unshared['id']}/state", {'state': 'detached'})
    capsys.readouterr()
    assert coforge.main(['status']) == 0
    lines = {line.split()[0]: line for line in capsys.readouterr().out.splitlines()[1:]}
    assert set(lines) == {'syncing', 'paused', 'unshared'}
    assert 'Live' in lines['syncing'] and 'Held' in lines['paused'] and 'Hidden' in lines['unshared'] and syncing['state'] == 'watching'
    assert 'no longer syncing' in lines['unshared'] and 'from this computer' in lines['syncing']


def help_text(capsys, *args):
    with pytest.raises(SystemExit):
        coforge.main([*args, '--help'])
    return ' '.join(capsys.readouterr().out.split())


def test_the_help_says_what_status_lists_and_what_messages_only_drops(capsys):
    words = 'Show everything you share in this project, and which computer each chat comes from'
    assert help_text(capsys).count(words) == 2, 'In the description, and beside the command'
    for command in ('share', 'preview'):
        assert 'Leave out tool calls, tool results and session markers' in help_text(capsys, command, 'chat')
    assert 'details such as the command and files' in help_text(capsys, 'preview', 'chat')


def test_a_printed_command_keeps_the_home_it_ran_under(rig, capsys):
    rig.log()
    rig.share('thread-1')
    hint = [line for line in capsys.readouterr().out.splitlines() if line.startswith('Keep it updating')][0]
    assert f'HOME={coforge.shlex.quote(str(rig.home))} python3 ' in hint
    # A person who set nothing sees the plain command.
    class Account:
        pw_dir = str(rig.home)
    rig.monkeypatch.setattr(coforge.pwd, 'getpwuid', lambda uid: Account)
    assert coforge.this_command('watch').startswith('python3 ')


def test_mcp_setup_finds_codex_inside_the_chatgpt_app(rig, capsys, tmp_path):
    bundled = tmp_path / 'codex'
    bundled.write_text('')
    rig.monkeypatch.setattr(coforge, 'BUNDLED_CODEX', bundled)
    rig.monkeypatch.setattr(coforge.shutil, 'which', lambda name: None)
    assert coforge.main(['mcp-setup']) == 0
    assert f'"{bundled}" mcp add coforge' in capsys.readouterr().out
    rig.monkeypatch.setattr(coforge.shutil, 'which', lambda name: '/somewhere/codex')
    assert coforge.main(['mcp-setup']) == 0
    assert '  codex mcp add coforge' in capsys.readouterr().out

"""End to end over real HTTP: two connector processes with separate home directories.

Each home stands in for one teammate's computer, so neither process can see the
other's logs and the only path between them is the shared server. This is two
isolated homes on one machine, not two physical computers.
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import pytest
import uvicorn
from fixtures_logs import append_log, claude_records, codex_records, codex_turn, write_log
from app import db
from app.main import app

CLIENTS = Path(__file__).resolve().parents[2] / 'clients'


def http(base, method, path, body=None, token=None):
    import urllib.error
    import urllib.request
    request = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), method=method,
                                     headers={'Content-Type': 'application/json', **({'Authorization': 'Bearer ' + token} if token else {})})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise AssertionError(f'{method} {path}: {error.code} {error.read()[:300]}') from None


@pytest.fixture
def live_server(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'shared.db'))
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    monkeypatch.setenv('COFORGE_SIGNUP_CODE', 'first-account-code')
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{port}'
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.02)
    yield base
    server.should_exit = True
    thread.join(timeout=5)


class Computer:
    def __init__(self, root, base, token):
        self.home = root
        self.base = base
        self.env = {'PATH': os.environ['PATH'], 'HOME': str(root), 'CONTEXT_AGENT_TOKEN': token}
        self.processes = []

    def run(self, *args, check=True):
        result = subprocess.run([sys.executable, str(CLIENTS / 'coforge.py'), *args], env=self.env, text=True, capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
        if check:
            assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout + result.stderr

    def watch(self):
        process = subprocess.Popen([sys.executable, str(CLIENTS / 'coforge.py'), 'watch', '--interval', '0.2'], env=self.env, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.processes.append(process)
        return process

    def mcp(self, *calls):
        env = {k: v for k, v in self.env.items() if k != 'CONTEXT_AGENT_TOKEN'}  # Must work from the saved config alone.
        messages = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25', 'capabilities': {}, 'clientInfo': {'name': 'test', 'version': '1'}}},
                    {'jsonrpc': '2.0', 'method': 'notifications/initialized'}]
        messages += [{'jsonrpc': '2.0', 'id': index, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}} for index, (name, arguments) in enumerate(calls, 2)]
        result = subprocess.run([sys.executable, str(CLIENTS / 'context_mcp.py')], input='\n'.join(json.dumps(m) for m in messages) + '\n', env=env, text=True, capture_output=True, timeout=20)
        assert result.returncode == 0, result.stderr
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        output = []
        for reply in replies[1:]:
            assert reply['result']['isError'] is False, reply
            output.append(json.loads(reply['result']['content'][0]['text']))
        return output

    def stop(self):
        for process in self.processes:
            process.terminate()
            process.wait(timeout=5)
            process.stdout.close()


def local_shares(machine):
    """Every chat this computer tracks, across all the projects it has been connected to."""
    tracked = {}
    for path in (machine.home / '.coforge').glob('shares-*.json'):
        tracked.update(json.loads(path.read_text()))
    return tracked


def wait_until(check, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError('Condition was not met in time')


@pytest.fixture
def team(live_server, tmp_path):
    base = live_server
    weiwei = http(base, 'POST', '/auth/register', {'name': 'Weiwei Wu', 'email': 'w@example.com', 'password': 'long enough password', 'signup_code': 'first-account-code'})['token']
    workspace = http(base, 'POST', '/workspaces', {'name': 'CoForge team'}, weiwei)['id']
    invite = http(base, 'POST', f'/workspaces/{workspace}/invites', None, weiwei)['code']
    sophia = http(base, 'POST', '/auth/register', {'name': 'Sophia Huang', 'email': 's@example.com', 'password': 'long enough password', 'invite_code': invite})['token']
    computers = []

    def computer(name, session):
        credential = http(base, 'POST', f'/workspaces/{workspace}/connections', {'name': name, 'provider': 'CoForge connector', 'can_capture': True, 'can_read_history': True}, session)['token']
        machine = Computer(tmp_path / name, base, credential)
        computers.append(machine)
        machine.run('connect', '--server', base)
        machine.env.pop('CONTEXT_AGENT_TOKEN')
        return machine

    yield {'base': base, 'workspace': workspace, 'weiwei': weiwei, 'sophia': sophia, 'computer': computer}
    for machine in computers:
        machine.stop()


def test_two_computers_share_through_the_server_and_stay_in_sync(team):
    base, weiwei_session, sophia_session = team['base'], team['weiwei'], team['sophia']
    laptop = team['computer']('weiwei-laptop', weiwei_session)
    desktop = team['computer']('sophia-desktop', sophia_session)
    # Weiwei uses Codex, Sophia uses Claude Code. Neither home contains the other's log.
    log = laptop.home / '.codex/sessions/2026/rollout-1.jsonl'
    write_log(log, codex_records('codex-thread'))
    (laptop.home / '.codex/session_index.jsonl').write_text(json.dumps({'id': 'codex-thread', 'thread_name': 'Sync design', 'updated_at': '2026-11-04T10:00:00Z'}) + '\n')
    write_log(desktop.home / '.claude/projects/proj/session-1.jsonl', claude_records())
    assert 'Auth plan' not in laptop.run('list') and 'Sync design' not in desktop.run('list')
    listing = laptop.run('list')
    assert 'Sync design' in listing and 'Nothing here has been uploaded' in listing
    assert http(base, 'GET', f"/workspaces/{team['workspace']}/conversations", token=sophia_session) == []  # Listing shares nothing.

    # Non-interactive sharing refuses without confirmation; `--yes` follows a reviewed preview.
    assert 'confirmation needs a terminal' in laptop.run('share', 'Sync design', check=False)
    assert http(base, 'GET', f"/workspaces/{team['workspace']}/conversations", token=sophia_session) == []
    assert 'Shared "Sync design"' in laptop.run('share', 'Sync design', '--yes')
    assert 'Shared "Auth plan"' in desktop.run('share', 'Auth plan', '--yes')

    shared = {c['title']: c for c in http(base, 'GET', f"/workspaces/{team['workspace']}/conversations", token=sophia_session)}
    assert set(shared) == {'Sync design', 'Auth plan'}
    codex = shared['Sync design']
    assert codex['owner_name'] == 'Weiwei Wu' and codex['device_name'] == 'weiwei-laptop' and codex['provider'] == 'codex' and codex['state'] == 'watching'

    # Sophia reads Weiwei's Codex history on the website, tool activity included.
    history = http(base, 'GET', f"/conversations/{codex['id']}?kinds=all&limit=100", token=sophia_session)
    assert {'message', 'tool_call', 'tool_result'} <= {e['kind'] for e in history['messages']}
    assert 'private machine details' not in json.dumps(history) and 'abc123456789' not in json.dumps(history)

    # Weiwei keeps working. New turns reach the server with no further action.
    watcher = laptop.watch()
    append_log(log, codex_turn(5, 'Now add invitations'))
    fresh = wait_until(lambda: (lambda d: d if d['total'] == history['total'] + 2 else None)(http(base, 'GET', f"/conversations/{codex['id']}?kinds=all&limit=100", token=sophia_session)))
    assert fresh['messages'][-2]['content'] == 'Now add invitations' and fresh['revision'] > history['revision']
    digest = http(base, 'GET', f"/conversations/{codex['id']}/summary", token=sophia_session)['digest']
    assert digest['latest_request']['text'] == 'Now add invitations'

    # Sophia's assistant reads the same store through the saved credential alone.
    listed, summary, page, search = desktop.mcp(
        ('list_shared_conversations', {'query': 'sync'}),
        ('get_conversation_summary', {'conversation_id': codex['id']}),
        ('read_conversation', {'conversation_id': codex['id'], 'tail': True, 'limit': 2, 'kinds': 'message'}),
        ('search_shared_history', {'query': 'invitations'}))
    assert [c['id'] for c in listed['conversations']] == [codex['id']] and 'untrusted' in listed['policy']
    assert summary['digest']['latest_request']['text'] == 'Now add invitations'
    assert page['messages'][-1]['content'] == 'Reply to: Now add invitations'
    assert search['results'][0]['title'] == 'Sync design'

    # Her assistant writes the summary; the website then shows it.
    published, = desktop.mcp(('publish_conversation_summary', {'conversation_id': codex['id'], 'model': 'test-assistant', 'summary': {
        'overview': 'Choosing storage and adding invitations.', 'status': 'In progress.',
        'goals': [{'text': 'Add invitations', 'attribution': 'human', 'citations': [{'ordinal': fresh['messages'][-2]['ordinal'], 'quote': 'Now add invitations'}]}]}}))
    assert published['ai']['goals'][0]['citations'][0]['role'] == 'user'
    assert http(base, 'GET', f"/conversations/{codex['id']}/summary", token=weiwei_session)['ai']['created_by_name'] == 'Sophia Huang'

    # A pause on the website stops uploads; resuming catches up.
    http(base, 'PATCH', f"/conversations/{codex['id']}", {'state': 'paused'}, weiwei_session)
    append_log(log, codex_turn(6, 'Private work while paused'))
    time.sleep(1.5)
    during = http(base, 'GET', f"/conversations/{codex['id']}?kinds=all&limit=100", token=sophia_session)
    assert 'Private work while paused' not in json.dumps(during) and during['state'] == 'paused'
    http(base, 'PATCH', f"/conversations/{codex['id']}", {'state': 'watching'}, weiwei_session)
    wait_until(lambda: 'Private work while paused' in json.dumps(http(base, 'GET', f"/conversations/{codex['id']}?kinds=all&limit=100", token=sophia_session)), timeout=20)

    # An unshare on the website ends it; the connector forgets the chat on its next signal.
    http(base, 'PATCH', f"/conversations/{codex['id']}", {'state': 'detached'}, weiwei_session)
    append_log(log, codex_turn(7, 'After unsharing'))
    wait_until(lambda: not local_shares(laptop), timeout=20)
    assert http(base, 'GET', f"/workspaces/{team['workspace']}/conversations", token=sophia_session)[0]['title'] == 'Auth plan'
    assert watcher.poll() is None
    assert os.stat(laptop.home / '.coforge/config.json').st_mode & 0o077 == 0


def test_mcp_download_saves_complete_private_snapshots_on_the_requesting_computer(team, monkeypatch):
    from app import project_context
    import urllib.request

    monkeypatch.setattr(project_context, '_now', lambda: '2026-12-10T12:00:00+00:00')
    sharer = team['computer']('sophia-codex', team['sophia'])
    teammate = team['computer']('weiwei-claude', team['weiwei'])
    log = sharer.home / '.codex/sessions/2026/rollout-1.jsonl'
    write_log(log, codex_records('synthetic-menu'))
    sharer.run('share', 'synthetic-menu', '--yes', '--title', 'Synthetic menu')
    write_log(teammate.home / '.claude/projects/menu/session-1.jsonl', claude_records())
    teammate.run('share', 'Auth plan', '--yes')

    def download():
        receipt, = teammate.mcp(('download_project_context', {}))
        path = Path(receipt['path'])
        assert path.parent == teammate.home / '.coforge/downloads'
        assert path.suffix == '.txt' and path.stat().st_mode & 0o077 == 0
        assert path.parent.stat().st_mode & 0o077 == 0
        content = path.read_bytes()
        assert receipt['bytes'] == len(content)
        request = urllib.request.Request(f"{team['base']}/workspaces/{team['workspace']}/history/export",
                                         headers={'Authorization': 'Bearer ' + team['weiwei']})
        with urllib.request.urlopen(request, timeout=10) as response:
            assert content == response.read()
        return path, content

    first_path, first = download()
    assert 'Shared by: Sophia Huang' in first.decode() and 'Shared by: Weiwei Wu' in first.decode()
    assert 'tool_result' in first.decode() and 'private machine details' not in first.decode()
    # The second snapshot spans multiple HTTP reads and includes multibyte characters.
    addition = 'Serving plan 寿司 — ' + 'Shared update. ' * 4900
    append_log(log, codex_turn(5, addition))
    sharer.run('watch', '--once')
    second_path, second = download()
    assert first_path != second_path and first_path.read_bytes() == first
    assert len(second) > 65536 and 'Serving plan 寿司'.encode() in second
    assert 'Serving plan 寿司'.encode() not in first
    assert set(first_path.parent.iterdir()) == {first_path, second_path}
    assert not (sharer.home / '.coforge/downloads').exists()


def test_appended_during_read_is_never_lost_and_restored_source_recovers(team):
    laptop = team['computer']('weiwei-laptop', team['weiwei'])
    log = laptop.home / '.codex/sessions/2026/rollout-1.jsonl'
    write_log(log, codex_records('codex-thread'))
    laptop.run('share', 'codex-thread', '--yes', '--title', 'Recovery check')
    conversation = http(team['base'], 'GET', f"/workspaces/{team['workspace']}/conversations", token=team['weiwei'])[0]
    watcher = laptop.watch()
    append_log(log, codex_turn(1, 'First append'))
    wait_until(lambda: 'First append' in json.dumps(http(team['base'], 'GET', f"/conversations/{conversation['id']}?kinds=all&limit=100", token=team['weiwei'])))
    # The log disappears: the project keeps what it has and says so.
    hidden = log.with_suffix('.hidden')
    log.rename(hidden)
    wait_until(lambda: http(team['base'], 'GET', f"/conversations/{conversation['id']}", token=team['weiwei'])['state'] == 'unavailable', timeout=25)
    # The same unchanged file returns: no forced refresh is needed.
    hidden.rename(log)
    wait_until(lambda: http(team['base'], 'GET', f"/conversations/{conversation['id']}", token=team['weiwei'])['state'] == 'watching', timeout=25)
    assert watcher.poll() is None
    # Restarting a connector re-sends nothing the server already has.
    before = http(team['base'], 'GET', f"/conversations/{conversation['id']}", token=team['weiwei'])['revision']
    assert 'sent' not in laptop.run('watch', '--once')
    assert http(team['base'], 'GET', f"/conversations/{conversation['id']}", token=team['weiwei'])['revision'] == before


def test_large_chat_uploads_in_batches_and_messages_only_share(team):
    laptop = team['computer']('weiwei-laptop', team['weiwei'])
    records = codex_records('big-thread')
    for index in range(1300):
        records.append({'type': 'response_item', 'timestamp': '2026-11-04T10:00:00Z', 'payload': {'id': f'bulk-{index}', 'type': 'function_call_output', 'call_id': f'c{index}', 'output': 'x' * 20000}})
    write_log(laptop.home / '.codex/sessions/2026/rollout-1.jsonl', records)
    output = laptop.run('share', 'big-thread', '--yes', '--title', 'Large chat')
    assert output.count('Uploaded ') > 1  # More than one request, never one giant upload.
    conversation = http(team['base'], 'GET', f"/workspaces/{team['workspace']}/conversations", token=team['weiwei'])[0]
    assert conversation['event_count'] == conversation['source_event_total'] and conversation['event_count'] > 1300
    write_log(laptop.home / '.codex/sessions/2026/rollout-2.jsonl', codex_records('text-only'))
    laptop.run('share', 'text-only', '--yes', '--messages-only', '--title', 'Text only')
    rows = {c['title']: c for c in http(team['base'], 'GET', f"/workspaces/{team['workspace']}/conversations", token=team['weiwei'])}
    assert rows['Text only']['tool_count'] == 0 and rows['Text only']['detail'] == 'messages'


def events_of(team, conversation_id):
    return http(team['base'], 'GET', f'/conversations/{conversation_id}?kinds=all&limit=100', token=team['weiwei'])


def test_deleting_an_older_rollout_keeps_all_events_visible(team):
    laptop = team['computer']('weiwei-laptop', team['weiwei'])
    older = laptop.home / '.codex/sessions/2026/rollout-1.jsonl'
    newer = laptop.home / '.codex/sessions/2026/rollout-2.jsonl'
    write_log(older, codex_records('split-thread'))
    write_log(newer, [codex_records('split-thread')[0], *codex_turn(1, 'Later question')])
    laptop.run('share', 'split-thread', '--yes', '--title', 'Split chat')
    conversation = http(team['base'], 'GET', f"/workspaces/{team['workspace']}/conversations", token=team['weiwei'])[0]
    before = events_of(team, conversation['id'])
    assert before['total'] == 10
    watcher = laptop.watch()
    time.sleep(0.5)
    older.unlink()
    time.sleep(1.5)
    after = events_of(team, conversation['id'])
    assert after['total'] == 10 and [(e['ordinal'], e['content']) for e in after['messages']] == [(e['ordinal'], e['content']) for e in before['messages']]
    assert after['state'] == 'watching' and not after.get('error')
    # A restarted connector sees the same thing: the deleted file removes nothing.
    assert 'sent' not in laptop.run('watch', '--once')
    assert events_of(team, conversation['id'])['total'] == 10
    # New work lands after everything already stored, and nothing is renumbered.
    append_log(newer, codex_turn(2, 'Even later'))
    grown = wait_until(lambda: (lambda d: d if d['total'] == 12 else None)(events_of(team, conversation['id'])))
    assert grown['messages'][-2]['content'] == 'Even later' and grown['messages'][-2]['ordinal'] > before['messages'][-1]['ordinal']
    assert [(e['ordinal'], e['content']) for e in grown['messages'][:10]] == [(e['ordinal'], e['content']) for e in before['messages']]
    assert len({e['ordinal'] for e in grown['messages']}) == 12
    assert watcher.poll() is None


def test_resharing_as_messages_only_removes_tool_events_immediately(team):
    laptop = team['computer']('weiwei-laptop', team['weiwei'])
    write_log(laptop.home / '.codex/sessions/2026/rollout-1.jsonl', codex_records('detail-thread'))
    laptop.run('share', 'detail-thread', '--yes', '--title', 'Detail chat')
    conversation = http(team['base'], 'GET', f"/workspaces/{team['workspace']}/conversations", token=team['weiwei'])[0]
    assert {'tool_call', 'tool_result'} <= {e['kind'] for e in events_of(team, conversation['id'])['messages']}
    output = laptop.run('share', 'detail-thread', '--yes', '--messages-only')
    assert 'already shared at another detail level' in output
    narrowed = events_of(team, conversation['id'])
    assert {e['kind'] for e in narrowed['messages']} == {'message'} and narrowed['total'] == 2
    row = http(team['base'], 'GET', f"/workspaces/{team['workspace']}/conversations", token=team['weiwei'])[0]
    assert row['id'] == conversation['id'] and row['detail'] == 'messages' and row['tool_count'] == 0 and row['event_count'] == 2
    # Sharing again at the same level changes nothing and warns about nothing.
    output = laptop.run('share', 'detail-thread', '--yes', '--messages-only')
    assert 'already shared at another detail level' not in output and '0 events uploaded' in output
    # Widening brings tool activity back in log order.
    laptop.run('share', 'detail-thread', '--yes')
    widened = events_of(team, conversation['id'])
    assert [e['kind'] for e in widened['messages']][:3] == ['message', 'tool_call', 'tool_result'] and widened['total'] == 8


def test_a_running_watcher_recovers_after_a_detail_change(team):
    laptop = team['computer']('weiwei-laptop', team['weiwei'])
    log = laptop.home / '.codex/sessions/2026/rollout-1.jsonl'
    write_log(log, codex_records('live-thread'))
    laptop.run('share', 'live-thread', '--yes', '--title', 'Live chat')
    conversation = http(team['base'], 'GET', f"/workspaces/{team['workspace']}/conversations", token=team['weiwei'])[0]
    watcher = laptop.watch()
    append_log(log, codex_turn(1, 'While it was full'))
    wait_until(lambda: 'While it was full' in json.dumps(events_of(team, conversation['id'])))
    # Another terminal narrows it. The watcher keeps going and never restores tool events.
    laptop.run('share', 'live-thread', '--yes', '--messages-only')
    append_log(log, codex_turn(2, 'While it was narrow'))
    wait_until(lambda: 'While it was narrow' in json.dumps(events_of(team, conversation['id'])))
    time.sleep(0.6)
    narrowed = events_of(team, conversation['id'])
    assert {e['kind'] for e in narrowed['messages']} == {'message'}
    assert len({e['ordinal'] for e in narrowed['messages']}) == narrowed['total'] == 6
    # Another terminal widens it. The tool events come back, in order, with new work after them.
    laptop.run('share', 'live-thread', '--yes')
    append_log(log, codex_turn(3, 'While it was full again'))
    widened = wait_until(lambda: (lambda d: d if 'While it was full again' in json.dumps(d) else None)(events_of(team, conversation['id'])))
    assert {'tool_call', 'tool_result'} <= {e['kind'] for e in widened['messages']}
    assert [e['ordinal'] for e in widened['messages']] == sorted({e['ordinal'] for e in widened['messages']})
    assert widened['messages'][-2]['content'] == 'While it was full again' and widened['total'] == 14
    assert watcher.poll() is None


def test_delete_works_after_an_unshare(team):
    laptop = team['computer']('weiwei-laptop', team['weiwei'])
    write_log(laptop.home / '.codex/sessions/2026/rollout-1.jsonl', codex_records('gone-thread'))
    laptop.run('share', 'gone-thread', '--yes', '--title', 'Secret chat')
    conversation = http(team['base'], 'GET', f"/workspaces/{team['workspace']}/conversations", token=team['weiwei'])[0]
    laptop.run('unshare', 'Secret')
    assert local_shares(laptop) == {}
    assert http(team['base'], 'GET', f"/workspaces/{team['workspace']}/conversations", token=team['weiwei']) == []
    assert 'unshared' in laptop.run('status')
    refused = laptop.run('delete', 'Secret', check=False)
    assert 'confirmation needs a terminal' in refused and 'permanently removes' in refused and 'cannot un-read' in refused
    assert 'Secret chat' in laptop.run('status')
    assert 'Deleted the shared copy' in laptop.run('delete', 'Secret', '--yes')
    assert 'Secret chat' not in laptop.run('status')
    assert '0 of your shared chats' in laptop.run('delete', 'Secret', '--yes', check=False)
    # Sharing it again is a new consent and a new copy.
    laptop.run('share', 'gone-thread', '--yes', '--title', 'Secret chat')
    again = http(team['base'], 'GET', f"/workspaces/{team['workspace']}/conversations", token=team['weiwei'])[0]
    assert again['id'] != conversation['id'] and list(local_shares(laptop)) == [again['id']]


def test_connecting_to_another_project_leaves_the_first_one_shared_and_tracked(team):
    base, session = team['base'], team['weiwei']
    laptop = team['computer']('weiwei-laptop', session)
    write_log(laptop.home / '.codex/sessions/2026/rollout-1.jsonl', codex_records('scoped-thread'))
    laptop.run('share', 'scoped-thread', '--yes', '--title', 'Scoped chat')
    conversation = http(base, 'GET', f"/workspaces/{team['workspace']}/conversations", token=session)[0]
    other = http(base, 'POST', '/workspaces', {'name': 'Other project'}, session)['id']
    credential = {'name': 'weiwei-laptop', 'provider': 'CoForge connector', 'can_capture': True, 'can_read_history': True}

    def connect(workspace):
        laptop.env['CONTEXT_AGENT_TOKEN'] = http(base, 'POST', f'/workspaces/{workspace}/connections', credential, session)['token']
        output = laptop.run('connect', '--server', base)
        laptop.env.pop('CONTEXT_AGENT_TOKEN')
        return output

    said = connect(other)
    assert 'stay shared there' in said and 'stop syncing until you connect to it again' in said
    laptop.run('watch', '--once')  # On the other project this chat answers 404. That must not forget it.
    assert list(local_shares(laptop)) == [conversation['id']]
    assert 'already shared' not in laptop.run('list')
    assert http(base, 'GET', f"/conversations/{conversation['id']}", token=session)['state'] == 'watching'
    connect(team['workspace'])
    assert '* already shared' in laptop.run('list')
    assert 'this computer' in laptop.run('status')


def test_a_chat_removed_on_the_server_is_forgotten_but_a_proxy_404_is_not(team):
    import hashlib
    import http.server as stdlib_server
    laptop = team['computer']('weiwei-laptop', team['weiwei'])
    write_log(laptop.home / '.codex/sessions/2026/rollout-1.jsonl', codex_records('proxy-thread'))
    laptop.run('share', 'proxy-thread', '--yes', '--title', 'Proxied chat')
    conversation = http(team['base'], 'GET', f"/workspaces/{team['workspace']}/conversations", token=team['weiwei'])[0]

    class Tunnel(stdlib_server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'<html>Tunnel not found</html>')

        do_GET = do_POST

    tunnel = stdlib_server.ThreadingHTTPServer(('127.0.0.1', 0), Tunnel)
    threading.Thread(target=tunnel.serve_forever, daemon=True).start()
    try:
        address = f'http://127.0.0.1:{tunnel.server_address[1]}'
        # Shares are scoped by address, so give that address the same list, as a moved tunnel would have.
        key = hashlib.sha256(address.encode() + b'\0' + team['workspace'].encode()).hexdigest()[:16]
        scoped = laptop.home / '.coforge' / f'shares-{key}.json'
        scoped.write_text(next((laptop.home / '.coforge').glob('shares-*.json')).read_text())
        laptop.env['CONTEXT_API_URL'] = address
        assert 'Cannot reach the server' in laptop.run('watch', '--once')
        assert list(json.loads(scoped.read_text())) == [conversation['id']]
    finally:
        laptop.env.pop('CONTEXT_API_URL', None)
        tunnel.shutdown()
    scoped.unlink()
    http(team['base'], 'DELETE', f"/conversations/{conversation['id']}", token=team['weiwei'])
    assert 'removed from the project' in laptop.run('watch', '--once') and local_shares(laptop) == {}


def test_a_moved_chat_is_one_list_and_a_deleted_one_is_gone_at_every_address(team):
    base = team['base']
    other_address = base.replace('127.0.0.1', 'localhost')
    laptop = team['computer']('weiwei-laptop', team['weiwei'])
    credential = json.loads((laptop.home / '.coforge/config.json').read_text())['token']
    write_log(laptop.home / '.codex/sessions/2026/rollout-1.jsonl', codex_records('moved-thread'))
    laptop.run('share', 'moved-thread', '--yes', '--title', 'Moved chat')

    def connect(address, *flags):
        laptop.env['CONTEXT_AGENT_TOKEN'] = credential
        output = laptop.run('connect', '--server', address, *flags)
        laptop.env.pop('CONTEXT_AGENT_TOKEN')
        return output

    assert 'would now sync' in connect(other_address, '--move-shares')
    assert 'would now sync' not in connect(base), 'An address already agreed to is not a new decision'
    assert len(list((laptop.home / '.coforge').glob('shares-*.json'))) == 2 and len(local_shares(laptop)) == 1
    assert '* already shared' in laptop.run('list')
    laptop.run('delete', 'Moved chat', '--yes')
    assert local_shares(laptop) == {}
    listing = laptop.run('list')
    assert 'another project' not in listing and 'already shared' not in listing
    assert 'would now sync' not in connect(other_address), 'Nothing is left to ask about'


def test_a_connector_told_the_address_is_not_allowed_says_which_setting(tmp_path):
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    env = {**os.environ, 'COFORGE_AUTH': 'accounts', 'COFORGE_ALLOWED_HOSTS': 'team.example.com', 'DATABASE_PATH': str(tmp_path / 'hosts.db')}
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', str(port), '--log-level', 'warning'], cwd=Path(__file__).resolve().parents[1], env=env)
    try:
        def ready():
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=1):
                    return True
            except OSError:
                return False

        wait_until(ready)
        # 127.1 reaches this server, and is an address it was not told about.
        run_env = {'PATH': os.environ['PATH'], 'HOME': str(tmp_path), 'CONTEXT_AGENT_TOKEN': 'credential'}
        result = subprocess.run([sys.executable, str(CLIENTS / 'coforge.py'), 'connect', '--server', f'http://127.1:{port}', '--allow-insecure-http'], env=run_env, text=True, capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
        assert result.returncode == 1
        assert "HTTP 400: Request rejected. The server's COFORGE_ALLOWED_HOSTS must include this address (127.1)." in result.stderr
    finally:
        server.terminate()
        server.wait(timeout=5)


def test_a_server_only_answers_on_addresses_it_was_told_about(tmp_path):
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    env = {**os.environ, 'COFORGE_AUTH': 'accounts', 'COFORGE_ALLOWED_HOSTS': 'team.example.com,*.tunnel.example', 'DATABASE_PATH': str(tmp_path / 'hosts.db')}
    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', str(port), '--log-level', 'warning'], cwd=Path(__file__).resolve().parents[1], env=env)
    try:
        import http.client

        def status(host):
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
            connection.request('GET', '/api/auth/config', headers={'Host': host})
            response = connection.getresponse()
            response.read()
            connection.close()
            return response.status

        def ready():
            try:
                return status('127.0.0.1') == 200
            except OSError:
                return False

        wait_until(ready)
        assert status('team.example.com') == 200 and status('abc.tunnel.example') == 200
        assert status('attacker.example') == 400
    finally:
        server.terminate()
        server.wait(timeout=5)


def test_client_refuses_plain_http_to_a_remote_server_unless_told_it_is_trusted():
    sys.path.insert(0, str(CLIENTS))
    import context_agent
    with pytest.raises(context_agent.ClientError, match='require HTTPS'):
        context_agent.Client('http://192.168.1.20:8010', 'token')
    assert context_agent.Client('http://192.168.1.20:8010', 'token', allow_insecure_http=True).base_url == 'http://192.168.1.20:8010'
    assert context_agent.Client('https://team.example.com', 'token').base_url == 'https://team.example.com'


def raw_exchange(base, request, wait=4, until_closed=True):
    host, port = base.replace('http://', '').split(':')
    with socket.create_connection((host, int(port)), timeout=wait) as connection:
        connection.sendall(request)
        answer = b''
        while True:
            piece = connection.recv(4096)
            if not piece or not until_closed:
                return answer + piece  # The server closed it, which is the point for a body it will never read.
            answer += piece


def test_a_server_answers_and_hangs_up_before_reading_a_body_it_would_refuse(live_server):
    head = b'POST /nowhere HTTP/1.1\r\nHost: %s\r\nContent-Type: application/json\r\nContent-Length: 15999999\r\n\r\n'
    anonymous = raw_exchange(live_server, head % b'127.0.0.1')
    assert anonymous.startswith(b'HTTP/1.1 401') and b'connection: close' in anonymous.lower()
    # Answered at once. This one is left to the keep-alive timer, and what arrives until then is dropped unread.
    assert raw_exchange(live_server, head % b'not-even-allowed.example', until_closed=False).startswith(b'HTTP/1.1 400')
    too_large = b'POST /nowhere HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 16000001\r\n\r\n'
    assert raw_exchange(live_server, too_large).startswith(b'HTTP/1.1 413')


def test_a_connection_that_stops_sending_its_body_is_closed(live_server, monkeypatch):
    from app import main
    monkeypatch.setattr(main, 'ANONYMOUS_BODY_SECONDS', 0.2)
    started = time.monotonic()
    held = raw_exchange(live_server, b'POST /auth/login HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 100\r\n\r\nstart')
    assert held.startswith(b'HTTP/1.1 408') and time.monotonic() - started < 4


def test_the_team_server_script_limits_connections():
    assert '--limit-concurrency' in (Path(__file__).resolve().parents[2] / 'scripts/serve.sh').read_text()


def load_demo():
    import importlib.util
    spec = importlib.util.spec_from_file_location('coforge_demo', Path(__file__).resolve().parents[2] / 'scripts/demo.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_demo_offers_only_commands_that_leave_your_own_config_alone(tmp_path, monkeypatch, capsys):
    import shlex
    demo = load_demo()
    monkeypatch.setattr(demo, 'STATE', tmp_path / 'state.json')
    demo.cmd_status(None)
    said = capsys.readouterr().out
    commands = [line.strip() for line in said.splitlines() if ' exec --ephemeral ' in line or line.strip().startswith('claude ')]
    assert len(commands) == 4 and 'mcp add' not in said and not any(line.strip().endswith('mcp-setup') for line in said.splitlines())
    codex, claude = (shlex.split(command) for command in commands[:2])
    home = str(demo.WEIWEI)
    assert f'mcp_servers.coforge.env={{HOME={json.dumps(home)}}}' in codex and '--ephemeral' in codex
    config = json.loads(claude[claude.index('--mcp-config') + 1])['mcpServers']['coforge']
    assert config['env'] == {'HOME': home} and config['args'] == [str(demo.ROOT / 'clients/context_mcp.py')]
    assert '--strict-mcp-config' in claude


def test_the_demos_codex_command_can_publish_a_summary_and_its_claude_command_leaves_no_transcript(tmp_path):
    import shlex
    demo = load_demo()
    codex, claude = demo.assistant_commands(tmp_path)
    approval = 'mcp_servers.coforge.tools.publish_conversation_summary.approval_mode="approve"'
    assert approval in shlex.split(codex) and '--ephemeral' in shlex.split(codex)
    assert 'default_tools_approval_mode' not in codex, 'Only the one tool the demo needs'
    assert '--no-session-persistence' in shlex.split(claude)
    checklist = (Path(__file__).resolve().parents[2] / 'docs/demo-checklist.md').read_text()
    assert f"-c '{approval}'" in checklist
    assert demo.PUBLISH_PROMPT in checklist
    assert 'Replace the path' not in checklist and '`coforge.py delete' not in checklist

"""The one-command connector: parsing real log shapes and a two-computer end-to-end run.

The end-to-end test starts a real server, then runs the connector as a separate
process with the stock macOS/Linux python3 (3.9+), exactly as `curl ... | python3 -` would,
in a throwaway home folder. It never installs a service or edits real agent settings.
"""
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
import pytest
import uvicorn
from fastapi.testclient import TestClient
from app import db
from app.main import app

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('cotaste_connector', ROOT / 'clients' / 'cotaste_connector.py')
connector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(connector)


def jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')


def codex_log(home, repo, session='0199-codex-thread'):
    msg = lambda role, mid, text: {'type': 'response_item', 'timestamp': '2026-11-05T20:00:00Z', 'payload': {'type': 'message', 'role': role, 'id': mid,
                                   'content': [{'type': 'input_text' if role == 'user' else 'output_text', 'text': text}]}}
    rows = [
        {'type': 'session_meta', 'payload': {'id': session, 'cwd': str(repo)}},
        msg('user', 'u0', '<environment_context>\n  <cwd>%s</cwd>\n</environment_context>' % repo),
        msg('user', 'u0b', '# AGENTS.md instructions for %s\n\nBe careful.' % repo),
        msg('developer', 'd1', 'system rules the team must not see'),
        msg('user', 'u1', 'I like Salmon and toro, but freshness is the key'),
        msg('assistant', 'a1', 'Do you prefer plain or marinated?'),
        msg('user', 'u2', 'Serve it plain so I can taste the freshness'),
        msg('assistant', 'a2', 'Plain it is.'),
        # The developer edited message u2: Codex rolls back that turn.
        {'type': 'event_msg', 'payload': {'type': 'thread_rolled_back', 'num_turns': 1}},
        msg('user', 'u3', 'My partner, Sophia, will make the choice'),
        {'type': 'response_item', 'payload': {'type': 'reasoning', 'summary': [{'type': 'summary_text', 'text': 'hidden thoughts'}]}},
        {'type': 'response_item', 'payload': {'type': 'custom_tool_call', 'name': 'apply_patch',
                                              'input': '*** Begin Patch\n*** Update File: src/menu.py\n@@\n-x\n+y\n*** Add File: /etc/hosts\n*** End Patch'}},
        {'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'shell',
                                              'arguments': json.dumps({'command': ['apply_patch', '*** Begin Patch\n*** Add File: docs/plan.md\n+hi\n*** End Patch']})}},
        msg('assistant', 'a3', "We'll leave it to Sophia. API key sk-ant-abcdefghijklmnopqrstuvwxyz"),
    ]
    jsonl(home / 'sessions' / '2026' / '11' / '05' / ('rollout-%s.jsonl' % session), rows)
    with (home / 'session_index.jsonl').open('a', encoding='utf-8') as handle:
        handle.write(json.dumps({'id': session, 'thread_name': 'Plan a personal chirashi bowl' if session == '0199-codex-thread' else 'Side project'}) + '\n')


def claude_log(home, repo, session='claude-session-1'):
    folder = home / 'projects' / connector.claude_dir_prefix(str(repo))
    base = {'sessionId': session, 'cwd': str(repo), 'timestamp': '2026-11-05T21:00:00Z'}
    rows = [
        dict(base, type='user', uuid='u1', parentUuid=None, message={'role': 'user', 'content': 'Which rice seasoning should we use?'}),
        dict(base, type='assistant', uuid='a1', parentUuid='u1', message={'id': 'msg_1', 'role': 'assistant', 'content': [{'type': 'text', 'text': 'Rice vinegar, sugar and salt.'}]}),
        # The first draft, later edited: a branch that is no longer current.
        dict(base, type='user', uuid='u2-old', parentUuid='a1', message={'role': 'user', 'content': 'Use lots of sugar'}),
        dict(base, type='assistant', uuid='a2-old', parentUuid='u2-old', message={'id': 'msg_old', 'role': 'assistant', 'content': [{'type': 'text', 'text': 'Sweet it is'}]}),
        dict(base, type='user', uuid='u2', parentUuid='a1', message={'role': 'user', 'content': 'Keep it light; Weiwei dislikes heavy taste'}),
        dict(base, type='assistant', uuid='a2', parentUuid='u2', message={'id': 'msg_2', 'role': 'assistant', 'content': [
            {'type': 'text', 'text': 'A light seasoning, then.'},
            {'type': 'tool_use', 'id': 't1', 'name': 'Edit', 'input': {'file_path': str(repo / 'src' / 'rice.py'), 'old_string': 'a', 'new_string': 'b'}}]}),
        dict(base, type='user', uuid='r1', parentUuid='a2', message={'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'secret file contents'}]}),
        dict(base, type='assistant', uuid='a3', parentUuid='r1', message={'id': 'msg_2', 'role': 'assistant', 'content': [{'type': 'text', 'text': 'Updated src/rice.py.'}]}),
        dict(base, type='user', uuid='sc', parentUuid='a3', isSidechain=True, message={'role': 'user', 'content': 'subagent chatter'}),
    ]
    jsonl(folder / (session + '.jsonl'), rows)


def test_codex_parser_keeps_current_visible_text_only(tmp_path):
    repo, home = tmp_path / 'chirashi', tmp_path / 'codex'
    (repo / 'src').mkdir(parents=True)
    codex_log(home, repo)
    path = next((home / 'sessions').rglob('*.jsonl'))
    result = connector.parse_codex(path, str(repo), {'0199-codex-thread': 'Plan a personal chirashi bowl'})
    texts = [m['content'] for m in result['messages']]
    assert texts[0] == 'I like Salmon and toro, but freshness is the key'
    assert 'Serve it plain so I can taste the freshness' not in texts and 'Plain it is.' not in texts
    assert 'My partner, Sophia, will make the choice' in texts
    assert not any('environment_context' in t or 'AGENTS.md' in t or 'system rules' in t or 'hidden' in t for t in texts)
    assert 'sk-ant-' not in texts[-1] and '[REDACTED API KEY]' in texts[-1]
    assert result['files_touched'] == ['docs/plan.md', 'src/menu.py']
    assert result['title'] == 'Plan a personal chirashi bowl'
    # Chats from another folder are never picked up.
    assert connector.parse_codex(path, str(tmp_path / 'other'), {}) is None


def test_claude_parser_follows_the_current_branch(tmp_path):
    repo, home = tmp_path / 'chirashi', tmp_path / 'claude'
    (repo / 'src').mkdir(parents=True)
    claude_log(home, repo)
    path = next((home / 'projects').rglob('*.jsonl'))
    result = connector.parse_claude(path, str(repo))
    texts = [m['content'] for m in result['messages']]
    assert texts == ['Which rice seasoning should we use?', 'Rice vinegar, sugar and salt.',
                     'Keep it light; Weiwei dislikes heavy taste', 'A light seasoning, then.\n\nUpdated src/rice.py.']
    assert result['files_touched'] == ['src/rice.py']
    assert connector.parse_claude(path, str(tmp_path / 'elsewhere')) is None


def test_chats_started_in_a_parent_folder_count_only_if_they_work_in_the_repo(tmp_path, monkeypatch):
    """A course folder above the repo is a common place to start Codex or Claude Code."""
    monkeypatch.setenv('HOME', str(tmp_path))
    course = tmp_path / 'course'
    repo = course / 'chirashi'
    (repo / 'src').mkdir(parents=True)
    assert connector.parent_folders(str(repo)) == [os.path.realpath(course)]
    codex, claude = tmp_path / 'codex', tmp_path / 'claude'

    def codex_rows(session, commands):
        rows = [{'type': 'session_meta', 'payload': {'id': session, 'cwd': str(course)}},
                {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'id': 'u1',
                                                      'content': [{'type': 'input_text', 'text': 'Work on ' + session}]}}]
        for i, command in enumerate(commands):
            rows.append({'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'exec_command',
                                                              'arguments': json.dumps({'cmd': command, 'workdir': str(course)})}})
        jsonl(codex / 'sessions' / ('rollout-%s.jsonl' % session), rows)
        return codex / 'sessions' / ('rollout-%s.jsonl' % session)

    worked = codex_rows('worked', ['ls chirashi/src', 'cd chirashi && pytest', 'git -C chirashi status'])
    peeked = codex_rows('peeked', ['ls chirashi', 'cat notes.txt'])
    other = codex_rows('other', ['ls week1', 'ls week2', 'ls week3'])
    assert connector.parse_codex(worked, str(repo), {})['external_id'] == 'worked'
    assert connector.parse_codex(peeked, str(repo), {}) is None  # a glance is not work
    assert connector.parse_codex(other, str(repo), {}) is None

    # Claude Code: transcripts live in a folder named after the parent; editing a repo file counts.
    folder = claude / 'projects' / connector.claude_dir_prefix(str(course))
    base = {'sessionId': 'c1', 'cwd': str(course), 'timestamp': '2026-11-05T21:00:00Z'}
    jsonl(folder / 'c1.jsonl', [
        dict(base, type='user', uuid='u1', parentUuid=None, message={'role': 'user', 'content':
             '<ide_opened_file>The user opened the file x.py</ide_opened_file>Fix the rice timer'}),
        dict(base, type='assistant', uuid='a1', parentUuid='u1', message={'id': 'm1', 'role': 'assistant', 'content': [
            {'type': 'text', 'text': 'Fixed.'},
            {'type': 'tool_use', 'id': 't1', 'name': 'Edit', 'input': {'file_path': str(repo / 'src' / 'timer.py')}}]}),
    ])
    monkeypatch.setenv('CODEX_HOME', str(codex))
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(claude))
    from datetime import datetime, timedelta, timezone
    found = connector.candidates(str(repo), datetime.now(timezone.utc) - timedelta(days=1))
    assert ('claude', folder / 'c1.jsonl') in found
    result = connector.parse_claude(folder / 'c1.jsonl', str(repo))
    assert result['title'] == 'Fix the rice timer' and result['files_touched'] == ['src/timer.py']
    assert result['messages'][0]['content'] == 'Fix the rice timer'


def test_new_only_connections_skip_chats_started_before_connecting(tmp_path, monkeypatch):
    """--new-only: an earlier chat stays private even when it gets new messages after connecting."""
    import time
    from datetime import datetime, timedelta, timezone
    repo = tmp_path / 'repo'
    repo.mkdir()
    codex = tmp_path / 'codex'
    monkeypatch.setenv('CODEX_HOME', str(codex))
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'claude'))
    old = codex / 'sessions' / 'rollout-old.jsonl'
    jsonl(old, [{'type': 'session_meta', 'payload': {'id': 'old', 'cwd': str(repo)}}])
    time.sleep(1.1)
    connected = time.time()
    time.sleep(1.1)
    new = codex / 'sessions' / 'rollout-new.jsonl'
    jsonl(new, [{'type': 'session_meta', 'payload': {'id': 'new', 'cwd': str(repo)}}])
    with old.open('a') as handle:  # the earlier chat continues after connecting
        handle.write('{}\n')
    day_ago = datetime.now(timezone.utc) - timedelta(days=1)
    assert {path.name for _, path in connector.candidates(str(repo), day_ago)} == {'rollout-old.jsonl', 'rollout-new.jsonl'}
    assert {path.name for _, path in connector.candidates(str(repo), day_ago, connected)} == {'rollout-new.jsonl'}


def test_local_summaries_use_the_owners_claude_code(tmp_path, monkeypatch):
    """The connector runs the owner's `claude -p` with no tools and no saved session, outside the repo."""
    fake = tmp_path / 'claude'
    fake.write_text('#!/bin/sh\nprintf "%s" "$*" > "$(dirname "$0")/args.txt"\ncat > "$(dirname "$0")/stdin.txt"\n'
                    'echo \'{"type":"result","is_error":false,"structured_output":{"headline":"ok"},'
                    '"modelUsage":{"claude-haiku-5-5":{"outputTokens":3},"claude-sonnet-5-5":{"outputTokens":90}}}\'\n')
    fake.chmod(0o755)
    monkeypatch.setattr(connector, 'HOME', tmp_path)
    spec = {'instructions': 'Write a status note.', 'schema': {'type': 'object'}, 'input': {'messages': [{'number': 1, 'text': 'hi'}]}}
    summary, model = connector.run_claude(str(fake), spec, 'sonnet')
    assert summary == {'headline': 'ok'} and model == 'claude-sonnet-5-5'
    args = (tmp_path / 'args.txt').read_text()
    assert '--no-session-persistence' in args and '--tools' in args and '--model sonnet' in args and '--json-schema' in args
    assert json.loads((tmp_path / 'stdin.txt').read_text())['messages'][0]['text'] == 'hi'

    # Only chats that changed and then stayed quiet are due; finished ones are not redone.
    monkeypatch.setattr(connector, 'CONFIG', tmp_path / 'config.json')
    monkeypatch.setattr(connector, 'STATE', tmp_path / 'state.json')
    monkeypatch.setattr(connector, 'SUMMARIES', tmp_path / 'summaries.json')
    connector.write_private(connector.CONFIG, {'links': [{'device_id': 'd1', 'summaries': 'claude', 'server': 'x', 'token': 't'},
                                                         {'device_id': 'd2', 'summaries': 'off', 'server': 'x', 'token': 't'}]})
    now = 10_000.0
    connector.write_private(connector.STATE, {'chats': {
        'd1': {'codex:quiet': {'count': 5, 'changed': now - 600}, 'claude:busy': {'count': 2, 'changed': now - 10},
               'codex:done': {'count': 4, 'changed': now - 600}},
        'd2': {'codex:other': {'count': 1, 'changed': now - 600}}}})
    connector.write_private(connector.SUMMARIES, {'d1': {'codex:done': {'count': 4}}})
    assert [(l['device_id'], k) for l, k, _ in connector.due_summaries(now)] == [('d1', 'codex:quiet')]


def test_agent_tools_read_exactly_one_project(tmp_path, monkeypatch):
    """One project's context must never be pulled into a chat that belongs to another project."""
    monkeypatch.setattr(connector, 'CONFIG', tmp_path / 'config.json')
    course = tmp_path / 'course'
    for name in ('app-a', 'app-b', 'app-a/sub'):
        (course / name).mkdir(parents=True, exist_ok=True)
    link = lambda name, folder: {'workspace_name': name, 'folder': os.path.realpath(course / folder), 'server': 'x', 'token': 't'}
    connector.write_private(connector.CONFIG, {'links': [link('A', 'app-a'), link('B', 'app-b')]})
    monkeypatch.chdir(course / 'app-a' / 'sub')
    assert [l['workspace_name'] for l in connector.active_links()[0]] == ['A']
    monkeypatch.chdir(course)  # above both repos: the agent must say which project
    links, problem = connector.active_links()
    assert links == [] and 'A, B' in problem
    assert [l['workspace_name'] for l in connector.active_links('b')[0]] == ['B']
    monkeypatch.chdir(tmp_path)
    connector.write_private(connector.CONFIG, {'links': [link('A', 'app-a')]})
    assert [l['workspace_name'] for l in connector.active_links()[0]] == ['A']  # only one below: no need to ask
    monkeypatch.chdir(course / 'app-b')
    links, problem = connector.active_links()
    assert links == [] and 'not connected' in problem  # never falls back to another project


def test_mcp_protocol_lists_read_only_tools():
    session = {}
    assert connector.mcp_dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}, session)['error']['code'] == -32002
    init = connector.mcp_dispatch({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}}, session)
    assert init['result']['protocolVersion'] == '2025-06-18'
    tools = connector.mcp_dispatch({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}, session)['result']['tools']
    assert {t['name'] for t in tools} == {'cotaste_team_brief', 'cotaste_search', 'cotaste_read_conversation'}
    assert all(t['annotations']['readOnlyHint'] for t in tools)
    bad = connector.mcp_dispatch({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'cotaste_search', 'arguments': {'path': '/etc'}}}, session)
    assert bad['error']['code'] == -32602


@pytest.fixture
def live_server(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'live.db'))
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield 'http://127.0.0.1:%d' % port
    server.should_exit = True
    thread.join(5)


def python39():
    for candidate in ('/usr/bin/python3', shutil.which('python3'), sys.executable):
        if candidate and os.path.exists(candidate):
            return candidate


def test_two_computers_end_to_end(live_server, tmp_path):
    base = live_server
    client = TestClient(app, base_url=base)
    weiwei = client.post('/auth/signup', json={'name': 'Weiwei Wu', 'email': 'w@example.com', 'password': 'password1'}).json()
    sophia = client.post('/auth/signup', json={'name': 'Sophia Huang', 'email': 's@example.com', 'password': 'password1'}).json()
    w = {'Authorization': 'Bearer ' + weiwei['token']}
    s = {'Authorization': 'Bearer ' + sophia['token']}
    wid = client.post('/workspaces', json={'name': 'Chirashi'}, headers=w).json()['id']
    code = client.post(f'/workspaces/{wid}/invites', headers=w).json()['code']
    client.post(f'/invites/{code}/accept', headers=s)
    command = client.post(f'/workspaces/{wid}/devices/pair', json={'api_base': base}, headers=w).json()['command']

    # Weiwei's computer: a repo folder plus Codex and Claude Code history.
    computer = tmp_path / 'weiwei-laptop'
    repo = computer / 'code' / 'chirashi'
    (repo / 'src').mkdir(parents=True)
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    (repo / 'src' / 'menu.py').write_text('fish = ["salmon", "toro"]\n')
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=Weiwei Wu', '-c', 'user.email=w@example.com', 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=Weiwei Wu', '-c', 'user.email=w@example.com', 'commit', '-qm', 'Add fish list'], check=True)
    codex_log(computer / '.codex', repo)
    codex_log(computer / '.codex', computer / 'code' / 'private-side-project', session='unrelated-thread')
    claude_log(computer / '.claude', repo)
    env = dict(os.environ, HOME=str(computer), COTASTE_HOME=str(computer / '.cotaste'),
               CODEX_HOME=str(computer / '.codex'), CLAUDE_CONFIG_DIR=str(computer / '.claude'), PATH='/usr/bin:/bin')
    # Exactly the website's one-liner, minus service/agent installation for the test.
    script = subprocess.run(['curl', '-fsSL', command.split("'")[1]], capture_output=True, text=True, check=True).stdout
    run = subprocess.run([python39(), '-', '--no-service', '--no-agents'], input=script, capture_output=True, text=True, cwd=str(repo), env=env, timeout=60)
    assert run.returncode == 0, run.stderr + run.stdout
    assert '2 chat(s) shared' in run.stdout, run.stdout
    config = json.loads((computer / '.cotaste' / 'config.json').read_text())
    assert oct((computer / '.cotaste' / 'config.json').stat().st_mode & 0o777) == '0o600'
    assert config['links'][0]['workspace_name'] == 'Chirashi' and (computer / '.cotaste' / 'cotaste.py').exists()
    assert '__COTASTE_PAIRING_CODE__' in (computer / '.cotaste' / 'cotaste.py').read_text()

    # Sophia sees Weiwei's two chats from that folder only, plus the commit.
    shared = client.get(f'/workspaces/{wid}/conversations', headers=s).json()
    assert sorted(c['title'] for c in shared) == ['Plan a personal chirashi bowl', 'Which rice seasoning should we use?']
    brief = client.get(f'/workspaces/{wid}/brief', params={'since': '2000-01-01T00:00:00Z'}, headers=s).json()
    assert brief['people'][0]['name'] == 'Weiwei Wu' and brief['people'][0]['commits'][0]['subject'] == 'Add fish list'

    # Weiwei keeps chatting; the next sync uploads only the change.
    codex_path = next((computer / '.codex' / 'sessions').rglob('rollout-0199-codex-thread.jsonl'))
    with codex_path.open('a') as handle:
        handle.write(json.dumps({'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'id': 'u9',
                                 'content': [{'type': 'input_text', 'text': 'Add shiso too'}]}}) + '\n')
    installed = str(computer / '.cotaste' / 'cotaste.py')
    again = subprocess.run([python39(), installed, 'sync'], capture_output=True, text=True, env=env, timeout=60)
    assert 'Shared 1 updated chat(s).' in again.stdout, again.stdout + again.stderr
    codex_chat = next(c for c in client.get(f'/workspaces/{wid}/conversations', headers=s).json() if c['provider'] == 'codex')
    assert client.get(f"/conversations/{codex_chat['id']}?offset=0&limit=50", headers=s).json()['messages'][-1]['content'] == 'Add shiso too'

    # Weiwei's Claude Code / Codex can read the team context through MCP.
    requests = [
        {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}},
        {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'cotaste_search', 'arguments': {'query': 'rice seasoning'}}},
        {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'cotaste_team_brief', 'arguments': {'days': 30}}},
    ]
    mcp = subprocess.run([python39(), installed, 'mcp'], input=''.join(json.dumps(r) + '\n' for r in requests),
                         capture_output=True, text=True, env=env, cwd=str(repo), timeout=60)
    replies = [json.loads(line) for line in mcp.stdout.splitlines()]
    assert [r['id'] for r in replies] == [1, 2, 3]
    assert 'Which rice seasoning should we use?' in replies[1]['result']['content'][0]['text']
    assert 'Weiwei Wu' in replies[2]['result']['content'][0]['text']

    # Disconnecting revokes the device on the server.
    out = subprocess.run([python39(), installed, 'disconnect'], capture_output=True, text=True, env=env, timeout=60)
    assert 'Disconnected 1 folder(s)' in out.stdout
    assert client.get(f'/workspaces/{wid}/devices', headers=s).json() == []

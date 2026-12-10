"""Accounts, invites, one-command pairing, device sync, summaries and the Team Brief."""
import json
import httpx
import pytest
from fastapi.testclient import TestClient
from app import answering, db, summaries
from app.main import app


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'accounts.db'))
    with TestClient(app) as client:
        yield client


def account(api, name, email):
    r = api.post('/auth/signup', json={'name': name, 'email': email, 'password': 'correct horse'})
    assert r.status_code == 201, r.text
    return {'Authorization': 'Bearer ' + r.json()['token']}, r.json()['user']['id']


def team(api):
    """Weiwei creates a project and invites Sophia with a link."""
    weiwei, weiwei_id = account(api, 'Weiwei Wu', 'weiwei@example.com')
    sophia, sophia_id = account(api, 'Sophia Huang', 'sophia@example.com')
    wid = api.post('/workspaces', json={'name': 'Chirashi app'}, headers=weiwei).json()['id']
    code = api.post(f'/workspaces/{wid}/invites', headers=weiwei).json()['code']
    assert api.get(f'/invites/{code}').json()['invited_by'] == 'Weiwei Wu'
    assert api.get(f'/workspaces/{wid}/conversations', headers=sophia).status_code == 403
    assert api.post(f'/invites/{code}/accept', headers=sophia).json()['workspace_id'] == wid
    return wid, weiwei, sophia, weiwei_id, sophia_id


def pair(api, wid, headers, folder='chirashi'):
    pairing = api.post(f'/workspaces/{wid}/devices/pair', json={'api_base': 'http://127.0.0.1:8010'}, headers=headers).json()
    assert pairing['command'] == f"curl -fsSL 'http://127.0.0.1:8010/connect/{pairing['code']}' | python3 -"
    script = api.get(f"/connect/{pairing['code']}").text
    assert pairing['code'] in script and 'SERVER = "http://127.0.0.1:8010"' in script
    exchanged = api.post('/device/pair', json={'code': pairing['code'], 'device_name': "Weiwei's MacBook", 'folder': folder})
    assert exchanged.status_code == 201, exchanged.text
    # One-time: the same command cannot pair a second computer.
    assert api.post('/device/pair', json={'code': pairing['code'], 'device_name': 'x', 'folder': 'y'}).status_code == 410
    assert 'raise SystemExit' in api.get(f"/connect/{pairing['code']}").text
    return {'Authorization': 'Bearer ' + exchanged.json()['token']}


CHAT = {
    'provider': 'codex', 'external_id': 'thread-1', 'title': 'Plan a personal chirashi bowl', 'project': 'chirashi',
    'files_touched': ['src/menu.py', '../outside.txt', '/etc/passwd'],
    'messages': [
        {'external_id': 'm1', 'role': 'user', 'content': 'I like Salmon and toro, but freshness is the key'},
        {'external_id': 'm2', 'role': 'assistant', 'content': 'Salmon and toro it is. Updated src/menu.py with the fish list.'},
        {'external_id': 'm3', 'role': 'user', 'content': 'My partner, Sophia, will make the choice about rice seasoning. token=abc123secretvalue'},
    ],
}


def test_accounts_and_invites(api):
    wid, weiwei, sophia, _, sophia_id = team(api)
    assert api.get('/me', headers=sophia).json()['name'] == 'Sophia Huang'
    members = api.get(f'/workspaces/{wid}/members', headers=weiwei).json()
    assert {m['name'] for m in members} == {'Weiwei Wu', 'Sophia Huang'}
    assert api.post('/auth/login', json={'email': 'SOPHIA@example.com', 'password': 'wrong password'}).status_code == 401
    login = api.post('/auth/login', json={'email': 'sophia@example.com', 'password': 'correct horse'})
    assert login.status_code == 200 and login.json()['user']['id'] == sophia_id
    assert api.post('/auth/signup', json={'name': 'X', 'email': 'sophia@example.com', 'password': 'another pass'}).status_code == 409
    headers = {'Authorization': 'Bearer ' + login.json()['token']}
    assert api.post('/auth/logout', headers=headers).status_code == 200
    assert api.get('/me', headers=headers).status_code == 401
    assert api.get('/invites/not-a-code').status_code == 404


def test_hosted_mode_refuses_demo_identities(api, monkeypatch):
    monkeypatch.setenv('COTASTE_MODE', 'hosted')
    assert api.get('/auth/config').json() == {'mode': 'hosted', 'demo': False, 'signup': True, 'google': None}
    assert api.post('/auth/demo-session', json={'user_id': 'sophia'}).status_code == 404
    assert api.get('/workspaces', headers={'Authorization': 'Bearer local-demo-token'}).status_code == 401
    headers, _ = account(api, 'Operator guest', 'guest@example.com')
    wid = api.post('/workspaces', json={'name': 'P'}, headers=headers).json()['id']
    assert api.get(f'/workspaces/{wid}/local-conversations', headers=headers).status_code == 404
    assert api.post(f'/workspaces/{wid}/conversations/attach', json={'source_id': 'x', 'share_with_project': True}, headers=headers).status_code == 404
    monkeypatch.setenv('COTASTE_SIGNUP', 'closed')
    assert api.post('/auth/signup', json={'name': 'A', 'email': 'a@example.com', 'password': 'password1'}).status_code == 403


def test_device_sync_is_scoped_and_respects_unsharing(api):
    wid, weiwei, sophia, weiwei_id, _ = team(api)
    device = pair(api, wid, weiwei)
    # A device token cannot act as a person.
    assert api.get('/workspaces', headers=device).status_code == 403
    commit = {'sha': 'a' * 40, 'author': 'Weiwei Wu', 'subject': 'Add fish list', 'committed_at': '2099-01-01T00:00:00Z', 'files': ['src/menu.py']}
    r = api.post('/device/sync', json={'conversations': [CHAT], 'commits': [commit]}, headers=device)
    assert r.json()['accepted'] == ['thread-1']
    listed = api.get(f'/workspaces/{wid}/conversations', headers=sophia).json()
    assert len(listed) == 1 and listed[0]['owner_id'] == weiwei_id and listed[0]['source_kind'] == 'device'
    assert json.loads(listed[0]['files_touched']) == ['src/menu.py']
    detail = api.get(f"/conversations/{listed[0]['id']}", headers=sophia).json()
    assert 'abc123secretvalue' not in detail['messages'][2]['content']
    # Re-sync with one more message updates the same conversation.
    longer = dict(CHAT, messages=CHAT['messages'] + [{'external_id': 'm4', 'role': 'assistant', 'content': 'Sophia will choose the rice seasoning.'}])
    api.post('/device/sync', json={'conversations': [longer]}, headers=device)
    listed = api.get(f'/workspaces/{wid}/conversations', headers=sophia).json()
    assert len(listed) == 1 and listed[0]['message_count'] == 4
    # Unsharing sticks: the device is told to skip it.
    cid = listed[0]['id']
    assert api.patch(f'/conversations/{cid}', json={'state': 'detached'}, headers=weiwei).status_code == 200
    assert api.post('/device/sync', json={'conversations': [longer]}, headers=device).json()['excluded'] == ['thread-1']
    assert api.get(f'/workspaces/{wid}/conversations', headers=sophia).json() == []
    assert api.get('/device/status', headers=device).json()['excluded'] == ['thread-1']
    # Devices are visible to the team and can be revoked.
    devices = api.get(f'/workspaces/{wid}/devices', headers=sophia).json()
    assert devices[0]['user_name'] == 'Weiwei Wu' and devices[0]['folder'] == 'chirashi'
    assert api.delete(f"/devices/{devices[0]['id']}", headers=sophia).status_code == 403
    assert api.delete(f"/devices/{devices[0]['id']}", headers=weiwei).status_code == 200
    assert api.post('/device/sync', json={'conversations': [CHAT]}, headers=device).status_code == 401


def test_pairing_rejects_unknown_server_address(api):
    headers, _ = account(api, 'A', 'a@example.com')
    wid = api.post('/workspaces', json={'name': 'P'}, headers=headers).json()['id']
    assert api.post(f'/workspaces/{wid}/devices/pair', json={'api_base': 'https://evil.example'}, headers=headers).status_code == 422


@pytest.fixture
def model(monkeypatch):
    """A simulated Anthropic model configured once by the server operator."""
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key-not-real')
    calls = []

    def handle(request):
        payload = json.loads(request.content)
        calls.append(payload)
        assert payload['model'] == 'claude-opus-5-5' and payload['output_config']['format']['type'] == 'json_schema'
        result = {
            'headline': 'Planned a chirashi bowl around salmon and toro.', 'status': 'in_progress',
            'decisions': [{'text': 'Use salmon and toro; freshness first.', 'decided_by': 'human', 'message': 1, 'quote': 'I like Salmon and toro'},
                          {'text': 'Serve the fish plain.', 'decided_by': 'assistant', 'message': 2, 'quote': 'this quote is invented'}],
            'changes': [{'text': 'Fish list added to src/menu.py.', 'message': 2, 'quote': 'Updated src/menu.py'}],
            'open_questions': [],
            'handoffs': [{'text': 'Choose the rice seasoning.', 'to': 'Sophia', 'message': 3, 'quote': 'Sophia, will make the choice'}],
            'next_steps': ['Sophia picks the seasoning'],
        }
        return httpx.Response(200, json={'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': json.dumps(result)}]})

    monkeypatch.setattr(answering, 'client', lambda: httpx.Client(transport=httpx.MockTransport(handle)))
    return calls


def test_activity_summary_without_model(api):
    wid, weiwei, sophia, _, _ = team(api)
    device = pair(api, wid, weiwei)
    api.post('/device/sync', json={'conversations': [CHAT]}, headers=device)
    cid = api.get(f'/workspaces/{wid}/conversations', headers=sophia).json()[0]['id']
    assert summaries.pending() == [cid]
    assert summaries.summarize(cid) == 'activity'
    summary = api.get(f'/conversations/{cid}/summary', headers=sophia).json()['summary']
    assert summary['kind'] == 'activity' and summary['headline'].startswith('I like Salmon')
    assert summary['latest_request']['message'] == 3 and summary['decisions'] == []
    assert api.get(f'/workspaces/{wid}/answering', headers=sophia).json()['configured'] is False


def test_ai_summary_verifies_quotes_and_builds_brief(api, model):
    wid, weiwei, sophia, _, sophia_id = team(api)
    device = pair(api, wid, weiwei)
    commit = {'sha': 'b' * 40, 'author': 'Weiwei Wu', 'subject': 'Add fish list', 'committed_at': '2099-01-01T00:00:00Z', 'files': ['src/menu.py']}
    api.post('/device/sync', json={'conversations': [CHAT], 'commits': [commit]}, headers=device)
    status = api.get(f'/workspaces/{wid}/answering', headers=sophia).json()
    assert status['configured'] and status['source'] == 'server' and status['model'] == 'claude-opus-5-5'
    cid = api.get(f'/workspaces/{wid}/conversations', headers=sophia).json()[0]['id']
    assert summaries.summarize(cid) == 'ai'
    summary = api.get(f'/conversations/{cid}/summary', headers=sophia).json()['summary']
    # The decision with an invented quote is dropped; the real one is kept with its message link.
    assert [d['text'] for d in summary['decisions']] == ['Use salmon and toro; freshness first.']
    assert summary['coverage']['unsupported_items_dropped'] == 1 and summary['decisions'][0]['message_id']
    prompt = json.loads(model[0]['messages'][0]['content'])
    assert 'Sophia Huang' in prompt['project_members'] and prompt['files_changed_by_agent'] == ['src/menu.py']

    brief = api.get(f'/workspaces/{wid}/brief', headers=sophia).json()
    assert brief['ai'] and brief['needs_you'][0]['text'] == 'Choose the rice seasoning.'
    assert brief['people'][0]['name'] == 'Weiwei Wu' and brief['people'][0]['commits'][0]['subject'] == 'Add fish list'
    assert brief['people'][0]['files'] == ['src/menu.py'] and brief['decisions'][0]['decided_by'] == 'human'
    # The handoff is for Sophia, not for Weiwei.
    assert api.get(f'/workspaces/{wid}/brief', headers=weiwei).json()['needs_you'] == []
    # Coding agents read the same brief and search through the device token.
    assert api.get('/device/brief', headers=device).json()['counts']['decisions'] == 1
    found = api.get('/device/search', params={'q': 'rice seasoning'}, headers=device).json()['results']
    assert found and found[0]['shared_by'] == 'Weiwei Wu'
    assert api.get(f'/device/conversations/{cid}', headers=device).json()['summary']['kind'] == 'ai'
    # Catching up hides older work.
    api.post(f'/workspaces/{wid}/brief/seen', headers=sophia)
    later = api.get(f'/workspaces/{wid}/brief', headers=sophia).json()
    assert later['counts']['conversations'] == 0 and later['last_seen_at']
    # Changed conversation → stale summary waits for a quiet period before a new AI call.
    longer = dict(CHAT, messages=CHAT['messages'] + [{'external_id': 'm5', 'role': 'user', 'content': 'Actually make it marinated.'}])
    api.post('/device/sync', json={'conversations': [longer]}, headers=device)
    assert summaries.pending() == []
    from datetime import datetime, timedelta, timezone
    assert summaries.pending(datetime.now(timezone.utc) + timedelta(minutes=5)) == [cid]


def test_server_parser_drops_injected_context_and_rolled_back_turns():
    from app.conversation_sources import parse_records
    rows = [
        {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'id': 'u0', 'content': [{'type': 'input_text', 'text': '<environment_context>\n<cwd>/x</cwd>\n</environment_context>'}]}},
        {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'id': 'u1', 'content': [{'type': 'input_text', 'text': 'Serve it plain'}]}},
        {'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant', 'id': 'a1', 'content': [{'type': 'output_text', 'text': 'Plain it is'}]}},
        {'type': 'event_msg', 'payload': {'type': 'thread_rolled_back', 'num_turns': 1}},
        {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'id': 'u2', 'content': [{'type': 'input_text', 'text': 'Leave it to Sophia'}]}},
    ]
    assert [m['content'] for m in parse_records(rows, 'codex')] == ['Leave it to Sophia']


def test_sample_project_lets_one_person_try_everything(api):
    me, me_id = account(api, 'Sophia Huang', 'solo@example.com')
    r = api.post('/workspaces/sample', headers=me)
    assert r.status_code == 201, r.text
    wid = r.json()['id']
    assert wid.startswith('sample-')
    brief = api.get(f'/workspaces/{wid}/brief', headers=me).json()
    assert brief['ai'] and brief['counts']['conversations'] == 3 and brief['counts']['commits'] == 3
    assert [h['to'] for h in brief['needs_you']] == ['Sophia']
    assert {p['name'] for p in brief['people']} == {'Maya Chen (sample)', 'Leo Park (sample)'}
    # Human-readable layers: a plain-language recap per chat, and decisions grouped by topic with a reason.
    assert all(c['recap'] for p in brief['people'] for c in p['conversations'])
    assert {d['topic'] for d in brief['decisions']} == {'Sign-in', 'Testing', 'Offline mode'} and all(d['why'] for d in brief['decisions'])
    magic = next(c for p in brief['people'] for c in p['conversations'] if c['title'] == 'Switch sign-in to magic links')
    steps = api.get(f"/conversations/{magic['conversation_id']}/timeline", headers=me).json()['entries']
    assert [(e['from_message'], e['to_message']) for e in steps] == [(1, 4), (5, 7)] and len(steps[1]['decisions']) == 1
    # Every quoted item points at a message that really contains the quote.
    for item in brief['decisions'] + brief['open_questions'] + brief['needs_you']:
        messages = api.get(f"/conversations/{item['conversation_id']}", headers=me).json()['messages']
        assert item['quote'] in next(m['content'] for m in messages if m['ordinal'] == item['message'])
    # Sample teammates cannot sign in, and other people cannot see the project.
    members = api.get(f'/workspaces/{wid}/members', headers=me).json()
    assert len(members) == 3
    for m in members:
        if m['user_id'] != me_id:
            email = m['user_id'] + '@sample.cotaste.invalid'
            assert api.post('/auth/login', json={'email': email, 'password': '!'}).status_code == 401
    other, _ = account(api, 'Someone Else', 'else@example.com')
    assert api.get(f'/workspaces/{wid}/brief', headers=other).status_code == 403


def test_device_list_reports_shared_chats_and_last_check_in(api):
    wid, weiwei, sophia, weiwei_id, sophia_id = team(api)
    device = pair(api, wid, sophia)
    api.post('/device/sync', headers=device, json={'conversations': [{'provider': 'codex', 'external_id': 't1', 'title': 'Rice',
             'messages': [{'external_id': 'm1', 'role': 'user', 'content': 'Cook rice'}]}]})
    api.get('/device/status', headers=device)
    [row] = api.get(f'/workspaces/{wid}/devices', headers=weiwei).json()
    assert row['shared_conversations'] == 1 and row['last_seen_at']


SUMMARY = {
    'headline': 'Planned a chirashi bowl around salmon and toro.', 'status': 'in_progress',
    'decisions': [{'text': 'Use salmon and toro.', 'decided_by': 'human', 'message': 1, 'quote': 'I like Salmon and toro'},
                  {'text': 'Invented.', 'decided_by': 'assistant', 'message': 2, 'quote': 'never said this'}],
    'changes': [], 'open_questions': [],
    'handoffs': [{'text': 'Choose the rice seasoning.', 'to': 'Sophia', 'message': 3, 'quote': 'Sophia, will make the choice'}],
    'next_steps': [],
}


def test_owner_claude_code_writes_summaries_and_server_checks_quotes(api):
    """Option C: no server key; the chat owner's own Claude Code writes the summary through the connector."""
    wid, weiwei, sophia, _, _ = team(api)
    device = pair(api, wid, weiwei)
    api.post('/device/sync', json={'conversations': [CHAT]}, headers=device)
    spec = api.get('/device/summary-input', params={'provider': 'codex', 'external_id': 'thread-1'}, headers=device).json()
    assert spec['message_count'] == 3 and spec['schema']['required'] and 'copied exactly' in spec['instructions']
    assert 'recap' in spec['schema']['required'] and 'topic' in spec['schema']['properties']['decisions']['items']['required']
    assert [m['number'] for m in spec['input']['messages']] == [1, 2, 3] and 'previous_summary' not in spec['input']
    stored = api.post('/device/summary', headers=device, json={'provider': 'codex', 'external_id': 'thread-1', 'message_count': 3,
                                                               'model': 'claude-sonnet-5-5', 'summary': SUMMARY}).json()
    assert stored == {'stored': True, 'current': True, 'dropped': 1}
    # An over-long summary is trimmed to the limits, not refused.
    long = dict(SUMMARY, recap='r' * 5000, next_steps=['step'] * 20)
    assert api.post('/device/summary', headers=device, json={'provider': 'codex', 'external_id': 'thread-1', 'message_count': 3,
                                                             'model': 'claude-sonnet-5-5', 'summary': long}).json()['stored'] is True
    assert api.post('/device/summary', headers=device, json={'provider': 'codex', 'external_id': 'thread-1', 'message_count': 3,
                                                             'summary': {'headline': 'x'}}).status_code == 422
    api.post('/device/summary', headers=device, json={'provider': 'codex', 'external_id': 'thread-1', 'message_count': 3,
                                                      'model': 'claude-sonnet-5-5', 'summary': SUMMARY})
    cid = api.get(f'/workspaces/{wid}/conversations', headers=sophia).json()[0]['id']
    summary = api.get(f'/conversations/{cid}/summary', headers=sophia).json()['summary']
    assert summary['kind'] == 'ai' and summary['model'] == "claude-sonnet-5-5 · Weiwei Wu's Claude Code"
    assert [d['text'] for d in summary['decisions']] == ['Use salmon and toro.']
    assert api.get(f'/workspaces/{wid}/brief', headers=sophia).json()['needs_you'][0]['text'] == 'Choose the rice seasoning.'
    # New messages: without a server key the AI summary is kept (not replaced by an activity note) until the owner's
    # Claude Code updates it, and the next request carries the previous summary for an incremental update.
    longer = dict(CHAT, messages=CHAT['messages'] + [{'external_id': 'm4', 'role': 'user', 'content': 'Actually make it marinated.'}])
    api.post('/device/sync', json={'conversations': [longer]}, headers=device)
    from datetime import datetime, timedelta, timezone
    assert summaries.pending(datetime.now(timezone.utc) + timedelta(minutes=5)) == []
    again = api.get('/device/summary-input', params={'provider': 'codex', 'external_id': 'thread-1'}, headers=device).json()
    assert again['input']['previous_summary']['decisions'][0]['text'] == 'Use salmon and toro.'
    # A summary of an older version is stored but marked stale.
    assert api.post('/device/summary', headers=device, json={'provider': 'codex', 'external_id': 'thread-1', 'message_count': 3,
                                                             'summary': SUMMARY}).json()['current'] is False
    # Nobody else's computer can write this chat's summary.
    other = pair(api, wid, sophia)
    assert api.post('/device/summary', headers=other, json={'provider': 'codex', 'external_id': 'thread-1', 'message_count': 4,
                                                            'summary': SUMMARY}).status_code == 404


def test_one_click_summary_is_paid_by_the_person_who_clicks(api, monkeypatch):
    wid, weiwei, sophia, _, _ = team(api)
    device = pair(api, wid, weiwei)
    api.post('/device/sync', json={'conversations': [CHAT]}, headers=device)
    cid = api.get(f'/workspaces/{wid}/conversations', headers=sophia).json()[0]['id']
    seen = []

    def handle(request):
        seen.append((request.headers['x-api-key'], json.loads(request.content)['model']))
        return httpx.Response(200, json={'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': json.dumps(SUMMARY)}]})

    monkeypatch.setattr(answering, 'client', lambda: httpx.Client(transport=httpx.MockTransport(handle)))
    mine = dict(sophia, **{'X-CoTaste-Provider-Key': 'sk-ant-sophias-own', 'X-CoTaste-Model': 'claude-sonnet-5-5'})
    r = api.post(f'/conversations/{cid}/summary', headers=mine)
    assert r.status_code == 200, r.text
    assert seen == [('sk-ant-sophias-own', 'claude-sonnet-5-5')]
    assert r.json()['summary']['model'] == "claude-sonnet-5-5 · Sophia Huang's API key"
    bad = dict(mine, **{'X-CoTaste-Model': 'gpt-4'})
    assert api.post(f'/conversations/{cid}/summary', headers=bad).status_code == 422
    # The key is not remembered: the automatic loop has no model afterwards.
    assert answering.runtime(wid, None) is None


def test_chats_from_a_parent_folder_wait_for_their_owner(api):
    """Only the title is reported, only its owner sees it, and nothing is shared until they choose."""
    wid, weiwei, sophia, _, _ = team(api)
    device = pair(api, wid, weiwei)
    held = {'chats': [{'provider': 'codex', 'external_id': 'mixed', 'title': 'Week 6 + chirashi', 'message_count': 40}]}
    assert api.post('/device/held', json=held, headers=device).json() == {'share': [], 'skip': []}
    [row] = api.get(f'/workspaces/{wid}/held', headers=weiwei).json()
    assert row['title'] == 'Week 6 + chirashi' and row['folder'] == 'chirashi'
    assert api.get(f'/workspaces/{wid}/held', headers=sophia).json() == []  # teammates never see it
    assert api.get(f'/workspaces/{wid}/conversations', headers=sophia).json() == []
    assert api.post(f'/workspaces/{wid}/held/decide', headers=sophia, json={'provider': 'codex', 'external_id': 'mixed', 'decision': 'share'}).status_code == 404
    api.post(f'/workspaces/{wid}/held/decide', headers=weiwei, json={'provider': 'codex', 'external_id': 'mixed', 'decision': 'share'})
    assert api.post('/device/held', json=held, headers=device).json() == {'share': ['codex:mixed'], 'skip': []}
    assert api.get(f'/workspaces/{wid}/held', headers=weiwei).json() == []
    # "Don't share" sticks; and a chat already shared earlier keeps syncing without asking again.
    other = {'chats': [{'provider': 'claude', 'external_id': 'private', 'title': 'Other class', 'message_count': 3}]}
    api.post('/device/held', json=other, headers=device)
    api.post(f'/workspaces/{wid}/held/decide', headers=weiwei, json={'provider': 'claude', 'external_id': 'private', 'decision': 'skip'})
    assert api.post('/device/held', json=other, headers=device).json() == {'share': [], 'skip': ['claude:private']}
    api.post('/device/sync', json={'conversations': [CHAT]}, headers=device)
    old = {'chats': [{'provider': 'codex', 'external_id': 'thread-1', 'title': 'x', 'message_count': 4}]}
    assert api.post('/device/held', json=old, headers=device).json()['share'] == ['codex:thread-1']


def test_each_summary_update_is_kept_as_a_timeline(api):
    """The brief shows the latest summary; the timeline keeps every update with what was new at that time."""
    wid, weiwei, sophia, _, _ = team(api)
    device = pair(api, wid, weiwei)
    api.post('/device/sync', json={'conversations': [CHAT]}, headers=device)
    first = dict(SUMMARY, since_last='Picked salmon and toro.', status='in_progress')
    api.post('/device/summary', headers=device, json={'provider': 'codex', 'external_id': 'thread-1', 'message_count': 3, 'summary': first})
    cid = api.get(f'/workspaces/{wid}/conversations', headers=sophia).json()[0]['id']
    # New messages: the brief says the status is being updated instead of showing a stale one.
    longer = dict(CHAT, messages=CHAT['messages'] + [{'external_id': 'm4', 'role': 'user', 'content': 'Done: we ship it plain, no marinade.'}])
    api.post('/device/sync', json={'conversations': [longer]}, headers=device)
    work = api.get(f'/workspaces/{wid}/brief', headers=sophia).json()['people'][0]['conversations'][0]
    assert work['summary_stale'] is True and work['updates'] == 1
    second = dict(SUMMARY, since_last='Settled on serving it plain.', status='done',
                  decisions=SUMMARY['decisions'] + [{'text': 'Serve it plain.', 'decided_by': 'human', 'message': 4, 'quote': 'we ship it plain'}])
    api.post('/device/summary', headers=device, json={'provider': 'codex', 'external_id': 'thread-1', 'message_count': 4, 'summary': second})
    entries = api.get(f'/conversations/{cid}/timeline', headers=sophia).json()['entries']
    assert [(e['from_message'], e['to_message'], e['update'], e['status']) for e in entries] == [
        (1, 3, 'Picked salmon and toro.', 'in_progress'), (4, 4, 'Settled on serving it plain.', 'done')]
    assert [d['text'] for d in entries[0]['decisions']] == ['Use salmon and toro.']
    assert [d['text'] for d in entries[1]['decisions']] == ['Serve it plain.']  # only what was new then
    work = api.get(f'/workspaces/{wid}/brief', headers=sophia).json()['people'][0]['conversations'][0]
    assert work['summary_stale'] is False and work['status'] == 'done' and work['updates'] == 2
    # Refreshing without new messages rewrites the latest entry rather than adding one.
    api.post('/device/summary', headers=device, json={'provider': 'codex', 'external_id': 'thread-1', 'message_count': 4, 'summary': second})
    assert len(api.get(f'/conversations/{cid}/timeline', headers=sophia).json()['entries']) == 2
    other, _ = account(api, 'Outsider', 'out@example.com')
    assert api.get(f'/conversations/{cid}/timeline', headers=other).status_code == 403


def test_questions_are_answered_by_the_askers_own_claude_code(api):
    """No API key anywhere: the asker's connected computer answers, and the server checks the citations."""
    wid, weiwei, sophia, _, _ = team(api)
    device = pair(api, wid, weiwei)
    api.post('/device/sync', json={'conversations': [CHAT]}, headers=device)
    ask = lambda headers, rid, text='Which fish did Weiwei choose?': api.post(
        f'/workspaces/{wid}/questions', headers=headers, json={'question': text, 'conversation_ids': [], 'request_id': rid})
    # Until a computer checks in, there is nothing to answer with.
    assert api.get(f'/workspaces/{wid}/answering', headers=weiwei).json()['configured'] is False
    assert ask(weiwei, 'r0').status_code == 409
    assert api.get('/device/questions', headers=device).json() == {'questions': []}
    status = api.get(f'/workspaces/{wid}/answering', headers=weiwei).json()
    assert status['configured'] and status['own_agent'] and status['provider'] == 'claude-code'
    assert api.get(f'/workspaces/{wid}/devices', headers=weiwei).json()[0]['claude_code'] is True
    # Sophia has not connected a computer, so Weiwei's Claude Code does not answer for her.
    assert api.get(f'/workspaces/{wid}/answering', headers=sophia).json()['configured'] is False
    assert ask(sophia, 'r1').status_code == 409

    waiting = ask(weiwei, 'r2')
    assert waiting.status_code == 202 and waiting.json()['status'] == 'pending'
    pid = waiting.json()['id']
    assert ask(weiwei, 'r2').json()['id'] == pid  # asking twice does not queue twice
    assert api.get(f'/workspaces/{wid}/questions/pending/{pid}', headers=sophia).status_code == 404
    spec = api.get('/device/questions', headers=device).json()['questions'][0]
    assert spec['id'] == pid and spec['input']['question'] == 'Which fish did Weiwei choose?'
    source = next(s for s in spec['input']['sources'] if 'Salmon and toro' in s['content'] and s['role'] == 'user')
    assert api.get('/device/questions', headers=device).json() == {'questions': []}  # handed out once
    assert api.get(f'/workspaces/{wid}/questions/pending/{pid}', headers=weiwei).json()['status'] == 'running'
    # An invented quote is refused, and asking again retries.
    bad = {'answer': 'Tuna [%s].' % source['source_id'], 'insufficient_evidence': False,
           'citations': [{'source_id': source['source_id'], 'quote': 'I like tuna'}]}
    refused = api.post('/device/answer', headers=device, json={'id': pid, 'answer': bad}).json()
    assert refused['saved'] is False and 'word for word' in refused['error']
    assert api.get(f'/workspaces/{wid}/questions/pending/{pid}', headers=weiwei).json()['status'] == 'failed'
    assert api.get(f'/workspaces/{wid}/questions', headers=weiwei).json() == []
    retry = ask(weiwei, 'r2').json()
    assert retry['status'] == 'pending' and retry['id'] != pid
    spec = api.get('/device/questions', headers=device).json()['questions'][0]
    # Someone else's computer cannot answer it.
    other = pair(api, wid, sophia)
    # One good quote is enough: a misquote and labels without a verified quote are dropped, not shown.
    good = {'answer': 'Salmon and toro [%s], served plain [S31] [S30, %s].' % (source['source_id'], source['source_id']), 'insufficient_evidence': False,
            'citations': [{'source_id': source['source_id'], 'quote': 'I like Salmon and toro'},
                          {'source_id': source['source_id'], 'quote': 'served plain'}]}
    assert api.post('/device/answer', headers=other, json={'id': spec['id'], 'answer': good}).status_code == 404
    assert api.post('/device/answer', headers=device, json={'id': spec['id'], 'model': 'claude-sonnet-5-5', 'answer': good}).json() == {'saved': True}
    done = api.get(f"/workspaces/{wid}/questions/pending/{spec['id']}", headers=weiwei).json()
    assert done['status'] == 'done' and done['question']['provider'] == 'claude-code' and done['question']['model'] == 'claude-sonnet-5-5'
    assert [c['quote'] for c in done['question']['citations']] == ['I like Salmon and toro']
    assert done['question']['answer'] == 'Salmon and toro [%s], served plain [%s].' % (source['source_id'], source['source_id'])
    # The answer is in the project's shared history; the question never became a conversation or a summary.
    assert [q['answer'] for q in api.get(f'/workspaces/{wid}/questions', headers=sophia).json()] == [done['question']['answer']]
    assert len(api.get(f'/workspaces/{wid}/conversations', headers=sophia).json()) == 1


def test_guide_progress_follows_the_account_and_guests_start_clean(api, monkeypatch):
    wid, weiwei, sophia, _, _ = team(api)
    assert api.get('/me/tour', headers=weiwei).json() == {'steps': []}
    assert api.post('/me/tour', json={'step': 'ask'}, headers=weiwei).json() == {'steps': ['ask']}
    assert api.post('/me/tour', json={'step': 'nonsense'}, headers=weiwei).status_code == 422
    # Connecting a computer, and that computer checking in with Claude Code, complete their steps for good.
    device = pair(api, wid, weiwei)
    assert api.get('/me/tour', headers=weiwei).json() == {'steps': ['ask', 'connect']}
    api.get('/device/questions', headers=device)
    assert api.get('/me/tour', headers=weiwei).json() == {'steps': ['ask', 'connect', 'summaries']}
    # A new sign-in (another browser or another link) sees the same progress; a teammate sees their own.
    again = api.post('/auth/login', json={'email': 'weiwei@example.com', 'password': 'correct horse'}).json()['token']
    assert api.get('/me/tour', headers={'Authorization': 'Bearer ' + again}).json()['steps'] == ['ask', 'connect', 'summaries']
    assert api.get('/me/tour', headers=sophia).json() == {'steps': []}

    # A guest needs no email, starts with nothing, and can use the product like any account.
    r = api.post('/auth/guest', json={})
    assert r.status_code == 201, r.text
    guest = {'Authorization': 'Bearer ' + r.json()['token']}
    assert r.json()['user']['name'].startswith('Guest ') and r.json()['user']['guest'] is True
    assert api.get('/me/tour', headers=guest).json() == {'steps': []}
    assert api.get('/workspaces', headers=guest).json() == []
    assert api.post('/workspaces', json={'name': 'Demo'}, headers=guest).status_code in (200, 201)
    assert api.post('/auth/guest', json={'name': 'Demo host'}).json()['user']['name'] == 'Demo host'
    monkeypatch.setenv('COTASTE_SIGNUP', 'closed')
    assert api.post('/auth/guest', json={}).status_code == 403


def test_continue_with_google(api, monkeypatch):
    from app import accounts
    assert api.get('/auth/config').json()['google'] is None
    assert api.post('/auth/google', json={'credential': 'x' * 40}).status_code == 404
    monkeypatch.setenv('COTASTE_GOOGLE_CLIENT_ID', 'client-1.apps.googleusercontent.com')
    assert api.get('/auth/config').json()['google'] == 'client-1.apps.googleusercontent.com'
    people = {'tok-weiwei' + 'x' * 30: {'sub': 'g-1', 'email': 'weiwei@example.com', 'name': 'Weiwei W'},
              'tok-new' + 'x' * 30: {'sub': 'g-2', 'email': 'new@example.com', 'name': 'New Person'},
              'tok-other' + 'x' * 30: {'sub': 'g-3', 'email': 'weiwei@example.com', 'name': 'Impostor'}}
    monkeypatch.setattr(accounts, 'verify_google', lambda credential: people[credential])

    # An existing email account is reused: same person, same projects, original name.
    wid, weiwei, _, weiwei_id, _ = team(api)
    r = api.post('/auth/google', json={'credential': 'tok-weiwei' + 'x' * 30})
    assert r.status_code == 200 and r.json()['user']['id'] == weiwei_id and r.json()['user']['name'] == 'Weiwei Wu'
    again = {'Authorization': 'Bearer ' + r.json()['token']}
    assert [w['id'] for w in api.get('/workspaces', headers=again).json()] == [wid]
    # A different Google account claiming the same email is refused.
    assert api.post('/auth/google', json={'credential': 'tok-other' + 'x' * 30}).status_code == 409
    # A new person gets a new account, and the same one on the next sign-in.
    first = api.post('/auth/google', json={'credential': 'tok-new' + 'x' * 30}).json()['user']
    assert first['name'] == 'New Person'
    assert api.post('/auth/google', json={'credential': 'tok-new' + 'x' * 30}).json()['user']['id'] == first['id']
    monkeypatch.setenv('COTASTE_SIGNUP', 'closed')
    people['tok-late' + 'x' * 30] = {'sub': 'g-4', 'email': 'late@example.com', 'name': 'Late'}
    assert api.post('/auth/google', json={'credential': 'tok-late' + 'x' * 30}).status_code == 403


def test_google_token_checks(monkeypatch):
    import io, time as clock
    from fastapi import HTTPException
    from app import accounts
    monkeypatch.setenv('COTASTE_GOOGLE_CLIENT_ID', 'client-1')
    good = {'aud': 'client-1', 'iss': 'https://accounts.google.com', 'email_verified': 'true', 'sub': '42',
            'email': 'A@Example.com', 'name': 'A', 'exp': str(int(clock.time()) + 600)}
    claims = dict(good)
    monkeypatch.setattr(accounts.urllib.request, 'urlopen', lambda url, timeout=0: io.BytesIO(json.dumps(claims).encode()))
    assert accounts.verify_google('t') == {'sub': '42', 'email': 'a@example.com', 'name': 'A'}
    for bad in ({'aud': 'someone-else'}, {'iss': 'evil.example'}, {'email_verified': 'false'}, {'exp': '1'}):
        claims = {**good, **bad}
        with pytest.raises(HTTPException) as error:
            accounts.verify_google('t')
        assert error.value.status_code == 401

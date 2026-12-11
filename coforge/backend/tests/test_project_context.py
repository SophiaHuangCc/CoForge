"""Synthetic shared-project export and progress checks; no real model or local logs."""
import json
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import answering, db, history, project_context, summaries
from test_shared_history import PEER, device, share, upload
from test_workflow import client, workspace


@pytest.fixture
def api(client):
    # Exercise the isolated router against the same temporary DB as the setup
    # client, without installing duplicate routes into another test's global app.
    app = FastAPI()
    app.include_router(project_context.router)
    with TestClient(app, headers=dict(client.headers)) as result:
        yield result


def event(text, role='user', kind='message', external='event-1', **extra):
    return {'external_id': external, 'role': role, 'kind': kind,
            'content': text, 'timestamp': '2026-12-07T18:00:00Z', **extra}


def make_chat(client, wid, title, events, peer=False, **extra):
    headers = PEER if peer else None
    auth, _ = device(client, wid, headers=headers)
    conversation = share(client, auth, external=title, title=title, **extra)
    response = upload(client, auth, conversation['id'], events)
    assert response.status_code == 200, response.text
    return conversation['id'], auth


def team(client):
    wid = workspace(client)
    assert client.post(f'/workspaces/{wid}/members', json={'user_id': 'weiwei'}).status_code == 201
    return wid


def test_activity_counts_distinct_shared_chats_per_utc_day_and_project(client, api):
    wid = team(client)
    path = f'/workspaces/{wid}/activity'
    empty = api.get(path, headers=PEER).json()
    today = date.fromisoformat(empty['end'])
    assert empty['days'] == [] and date.fromisoformat(empty['start']) == today - timedelta(days=364)
    yesterday = (today - timedelta(days=1)).isoformat()
    original = event('Original turn.', timestamp='2001-01-02T00:00:00Z')
    cid, auth = make_chat(client, wid, 'One', [original])
    # Its first receipt was yesterday. Re-sending identical content today is a no-op.
    with db.connect() as con:
        con.execute('UPDATE chat_activity_days SET day=? WHERE conversation_id=?', (yesterday, cid))
        con.execute('INSERT INTO chat_activity_days VALUES(?,?)', (cid, (today - timedelta(days=365)).isoformat()))
    assert upload(client, auth, cid, [original]).json()['changed'] is False
    assert api.get(path).json()['days'] == [{'day': yesterday, 'chats': 1}]
    for i in range(2):
        assert upload(client, auth, cid, [event('New turn', external=f'new-{i}', ordinal=i+2)]).json()['changed']
    peer_id, _ = make_chat(client, wid, 'Two', [event('Peer turn')], peer=True)
    other = workspace(client)
    make_chat(client, other, 'Private elsewhere', [event('Separate project')])
    assert api.get(path, headers=PEER).json()['days'] == [{'day': yesterday, 'chats': 1}, {'day': today.isoformat(), 'chats': 2}]
    assert api.get(f'/workspaces/{other}/activity', headers=PEER).status_code == 403
    assert api.get(path, headers={'Authorization': 'Bearer invalid'}).status_code == 401
    assert client.patch(f'/conversations/{peer_id}', headers=PEER, json={'state': 'detached'}).status_code == 200
    assert api.get(path).json()['days'][-1]['chats'] == 1
    assert client.delete(f'/conversations/{cid}').status_code in (200, 204)
    assert api.get(path).json()['days'] == []
    with db.connect() as con:
        assert con.execute('SELECT count(*) FROM chat_activity_days WHERE conversation_id=?', (cid,)).fetchone()[0] == 0


def test_activity_migration_recovers_only_known_first_shares(client):
    wid = workspace(client)
    cid, _ = make_chat(client, wid, 'Existing chat', [event('Existing history')])
    with db.connect() as con:
        con.execute('DROP TRIGGER activity_on_share')
        con.execute('DROP TRIGGER activity_on_sync')
        con.execute('DROP TABLE chat_activity_days')
        con.execute('PRAGMA user_version=8')
        con.execute("UPDATE conversations SET created_at='2025-07-02T23:59:30Z', synced_at='2025-07-08T00:01:00Z' WHERE id=?", (cid,))
    db.initialize()
    db.initialize()
    with db.connect() as con:
        assert [r['day'] for r in con.execute('SELECT day FROM chat_activity_days WHERE conversation_id=?', (cid,))] == ['2025-07-02']


@pytest.mark.parametrize('source', ['local', 'hosted'])
def test_summary_model_serves_only_summaries_and_decisions(client, monkeypatch, source):
    wid = team(client)
    other = workspace(client)
    make_chat(client, wid, 'Demo chat', [event('The team shared a chat.')])
    runtime = answering.Runtime('openrouter', 'example/test', 'synthetic-secret')
    if source == 'local':
        monkeypatch.setattr(client.app.state, 'project_brief_models', {wid: runtime}, raising=False)
    else:
        monkeypatch.setenv('COFORGE_BRIEF_MODEL', runtime.model)
        monkeypatch.setenv('COFORGE_BRIEF_OPENROUTER_KEY', runtime.key)
    calls = []

    def complete(model, instructions, prompt, schema, name, **kwargs):
        assert model == runtime
        calls.append(name)
        if name == 'coforge_project_decisions':
            return json.dumps({'decisions': []})
        assert name == 'coforge_project_brief'
        source = json.loads(prompt)['sources'][0]
        return json.dumps({'text': 'The team shared a chat.', 'citations': [
            {'source_id': source['source_id'], 'quote': source['content']}]})

    monkeypatch.setattr(answering, 'structured_request', complete)
    status = client.get(f'/workspaces/{wid}/answering', headers=PEER)
    assert status.json()['brief_model'] == runtime.model
    assert status.json()['configured'] is False and runtime.key not in status.text
    if source == 'local':  # The local launcher binds a model to one project.
        assert 'brief_model' not in client.get(f'/workspaces/{other}/answering').json()
        assert client.post(f'/workspaces/{other}/brief').status_code == 409
        assert client.post(f'/workspaces/{other}/decisions').status_code == 409
    else:  # A hosted server offers its key to every project.
        assert client.get(f'/workspaces/{other}/answering').json()['brief_model'] == runtime.model
    assert client.post(f'/workspaces/{wid}/progress').status_code == 409
    result = client.post(f'/workspaces/{wid}/brief', headers=PEER)
    assert result.status_code == 200 and result.json()['model'] == runtime.model
    decisions = client.post(f'/workspaces/{wid}/decisions', headers=PEER)
    assert decisions.status_code == 200 and decisions.json()['model'] == runtime.model
    question = client.post(f'/workspaces/{wid}/questions', headers=PEER,
                           json={'question': 'What did we share?', 'request_id': 'scoped-model-test'})
    assert question.status_code == 409
    assert calls == ['coforge_project_brief', 'coforge_project_decisions']


def test_saved_settings_take_precedence_over_hosted_summary_key(client, monkeypatch):
    wid = workspace(client)
    monkeypatch.setenv('COFORGE_BRIEF_MODEL', 'example/brief')
    monkeypatch.setenv('COFORGE_BRIEF_OPENROUTER_KEY', 'synthetic-brief-key')
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    route = f'/workspaces/{wid}/answering'
    monkeypatch.setattr(answering, 'models', lambda *_: ['example/saved'])
    saved = {'provider': 'openai', 'model': 'example/saved', 'api_key': 'synthetic-saved-key'}
    assert client.put(route, json=saved).status_code == 200
    assert client.get(route).json()['model'] == saved['model']
    assert 'brief_model' not in client.get(route).json()
    answering.forget(wid)  # Losing an explicit key on restart must not switch billing accounts.
    missing = client.post(f'/workspaces/{wid}/brief')
    assert missing.status_code == 409 and 'Choose an AI model' in missing.json()['detail']
    assert client.delete(route).status_code == 200
    assert client.get(route).json()['brief_model'] == 'example/brief'


@pytest.fixture
def model(monkeypatch):
    calls = []
    control = {'during': None, 'response': None}
    monkeypatch.setattr(answering, 'runtime', lambda *_: answering.Runtime('openai', 'synthetic-test-model', 'unused-test-key'))

    def request(runtime, instructions, prompt, schema, name, **kwargs):
        data = json.loads(prompt)
        calls.append(data)
        if control['during']:
            control['during']()
        result = {section: [] for section in project_context.SECTIONS}
        result['current_progress'] = [
            {'text': 'Synthetic observed statement: ' + source['content'],
             'citations': [{'source_id': source['source_id'], 'quote': source['content']} ]}
            for source in data['sources']
        ]
        result['insufficient_evidence'] = False
        return control['response'](data, result) if control['response'] else json.dumps(result)

    monkeypatch.setattr(answering, 'structured_request', request)
    return calls, control


def test_export_contains_both_teammates_complete_events_and_tool_metadata(client, api):
    wid = team(client)
    first, _ = make_chat(client, wid, 'Sophia synthetic chat', [
        event('Sophia chose a shared database.'),
        event('A complete long tool result: ' + 'abcdefghijklmnopqrstuvwxyz' * 600,
              role='tool', kind='tool_result', external='tool-result', tool_name='read_file', call_id='synthetic-call',
              meta={'file_path': 'src/example.py', 'description': 'Synthetic metadata'}),
    ])
    second, _ = make_chat(client, wid, 'Weiwei synthetic chat', [event('Weiwei added a login screen.')], peer=True)
    hidden, _ = make_chat(client, wid, 'Synthetic unshared chat', [event('Must not be exported.')])
    assert client.patch(f'/conversations/{hidden}', json={'state': 'detached'}).status_code == 200
    with db.connect() as connection:
        connection.execute('UPDATE conversations SET source_locator=? WHERE id=?', ('/private/local/path-must-not-leak', first))
    response = api.get(f'/workspaces/{wid}/history/export', headers=PEER)
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('text/plain')
    assert response.headers['content-disposition'].endswith('"coforge-project-history.txt"')
    assert response.headers['cache-control'] == 'no-store'
    assert 'Shared by: Sophia Huang' in response.text and 'Shared by: Weiwei Wu' in response.text
    assert 'Conversations: 2\nEvents: 3' in response.text
    assert 'abcdefghijklmnopqrstuvwxyz' * 600 in response.text
    assert 'tool_result' in response.text and 'Tool: read_file' in response.text and 'Call ID: synthetic-call' in response.text
    assert 'src/example.py' in response.text
    assert first in response.text and second in response.text
    assert hidden not in response.text and 'Must not be exported.' not in response.text
    assert 'path-must-not-leak' not in response.text


def test_export_has_no_event_count_limit_and_preserves_capture_truncation_notice(client, api):
    wid = team(client)
    cid, _ = make_chat(client, wid, 'Synthetic many events', [event('Stored captured text.', truncated=True, full_chars=999999)])
    with db.connect() as connection:
        connection.executemany('''INSERT INTO conversation_messages
            (id,conversation_id,external_id,ordinal,role,kind,content,timestamp,content_hash,active)
            VALUES(?,?,?,?,'assistant','message',?,'','synthetic-hash',1)''',
            ((f'synthetic-{i}', cid, f'many-event-{i}', i + 2, f'Synthetic row {i}') for i in range(20001)))
        connection.execute('UPDATE conversation_messages SET active=0 WHERE id=?', ('synthetic-2',))
    response = api.get(f'/workspaces/{wid}/history/export')
    assert response.status_code == 200
    assert 'Synthetic row 20000\n' in response.text
    assert 'Synthetic row 2\n' not in response.text
    assert 'Events: 20001\n' in response.text
    assert 'Capture was truncated; original character count: 999999.' in response.text


def test_device_history_export_matches_website_within_its_project(client, monkeypatch):
    monkeypatch.setattr(project_context, '_now', lambda: '2026-12-10T12:00:00+00:00')
    wid = team(client)
    other = team(client)
    make_chat(client, wid, 'First chat', [event('We chose rolls.')])
    make_chat(client, wid, 'Second chat', [event('We chose salmon.')], peer=True)
    hidden, _ = make_chat(client, wid, 'Removed chat', [event('No longer shared.')])
    assert client.patch(f'/conversations/{hidden}', json={'state': 'detached'}).status_code == 200
    make_chat(client, other, 'Other menu', [event('We chose nigiri.')], peer=True)
    for project_id, expected, excluded in [
        (wid, ['We chose rolls.', 'We chose salmon.'], ['We chose nigiri.', 'No longer shared.']),
        (other, ['We chose nigiri.'], ['We chose rolls.', 'We chose salmon.', 'No longer shared.']),
    ]:
        reader, _ = device(client, project_id, headers=PEER, can_capture=False)
        exported = client.get('/agent/history/export', headers=reader)
        website = client.get(f'/workspaces/{project_id}/history/export', headers=PEER)
        assert exported.status_code == website.status_code == 200
        assert exported.headers['content-type'].startswith('text/plain')
        assert int(exported.headers['content-length']) == len(exported.content)
        assert int(exported.headers['x-coforge-export-bytes']) == len(exported.content)
        assert exported.headers['cache-control'] == 'no-store'
        assert exported.content == website.content
        assert all(text in exported.text for text in expected)
        assert all(text not in exported.text for text in excluded)


@pytest.mark.parametrize('access', ['capture_only', 'revoked', 'removed_member'])
def test_device_history_export_requires_active_read_grant_and_membership(client, access):
    wid = team(client)
    make_chat(client, wid, 'Menu', [event('We decided to serve rolls.')])
    reader, connection = device(client, wid, headers=PEER, can_read_history=access != 'capture_only')
    if access == 'revoked':
        assert client.patch(f"/connections/{connection['id']}", json={'state': 'revoked'}).status_code == 200
    elif access == 'removed_member':
        assert client.delete(f'/workspaces/{wid}/members/weiwei').status_code == 200
    response = client.get('/agent/history/export', headers=reader)
    assert response.status_code == (403 if access == 'capture_only' else 401)
    assert 'We decided to serve rolls.' not in response.text


def test_device_export_checks_revocation_after_authentication(client, monkeypatch):
    wid = team(client)
    reader, connection = device(client, wid, headers=PEER, can_capture=False)
    make_chat(client, wid, 'Menu', [event('We decided to serve rolls.')])

    def revoke_before_snapshot(principal):
        assert principal.connection_id == connection['id']
        assert client.patch(f"/connections/{connection['id']}", json={'state': 'revoked'}).status_code == 200

    monkeypatch.setattr(history, 'seen_reading', revoke_before_snapshot)
    response = client.get('/agent/history/export', headers=reader)
    assert response.status_code == 403
    assert 'We decided to serve rolls.' not in response.text


@pytest.mark.parametrize('route,method', [('history/export', 'get'), ('conversations/any/history/export', 'get'),
                                          ('progress', 'post'), ('brief', 'post'), ('decisions', 'post')])
def test_project_access_is_required_and_device_tokens_cannot_act_as_people(client, api, model, route, method):
    wid = workspace(client)
    auth, _ = device(client, wid)
    call = getattr(api, method)
    assert call(f'/workspaces/{wid}/{route}', headers={'Authorization': 'Bearer invalid'}).status_code == 401
    assert call(f'/workspaces/{wid}/{route}', headers=PEER).status_code == 403
    assert call(f'/workspaces/{wid}/{route}', headers=auth).status_code == 403
    assert not model[0]


def test_progress_reads_every_chat_and_returns_citations_that_resolve_to_original_events(client, api, model):
    wid = team(client)
    first, _ = make_chat(client, wid, 'Sophia synthetic chat', [event('Sophia requested a reliable upload.')])
    second, _ = make_chat(client, wid, 'Weiwei synthetic chat', [event('Weiwei requested a simple login.')], peer=True)
    response = api.post(f'/workspaces/{wid}/progress', headers=PEER)
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(model[0]) == 1
    assert {source['conversation_id'] for source in model[0][0]['sources']} == {first, second}
    assert {source['owner_name'] for source in result['source_conversations']} == {'Sophia Huang', 'Weiwei Wu'}
    assert len(result['current_progress']) == 2
    assert 'all 2 active stored events from 2 shared conversations' in result['coverage']
    assert result['stale'] is False and result['model'] == 'synthetic-test-model'
    for item in result['current_progress']:
        citation = item['citations'][0]
        original = client.get(f"/conversations/{citation['conversation_id']}/messages/{citation['message_id']}").json()['message']
        assert citation['quote'] == original['content']
        assert citation['ordinal'] == original['ordinal']


def test_progress_never_omits_a_large_earlier_chat_or_later_teammate_to_fit_budget(client, api, model):
    wid = team(client)
    make_chat(client, wid, 'Large earlier synthetic chat', [event('x' * (summaries.EXCERPT_BUDGET + 1))])
    make_chat(client, wid, 'Later teammate synthetic chat', [event('This teammate must not be silently omitted.')], peer=True)
    response = api.post(f'/workspaces/{wid}/progress')
    assert response.status_code == 422
    assert 'No model request was made and no conversations were omitted' in response.json()['detail']
    assert 'Download project history' in response.json()['detail']
    assert not model[0]


def test_progress_budget_includes_metadata_and_does_not_clip_one_long_event(client, api, model, monkeypatch):
    wid = team(client)
    make_chat(client, wid, 'Synthetic metadata', [event('Small text.', meta={'description': 'v' * 700})])
    monkeypatch.setattr(summaries, 'EXCERPT_BUDGET', 800)
    assert api.post(f'/workspaces/{wid}/progress').status_code == 422
    assert not model[0]


def test_progress_without_model_or_events_is_an_error_not_a_fake_summary(client, api, monkeypatch):
    wid = team(client)
    monkeypatch.setattr(answering, 'runtime', lambda *_: None)
    response = api.post(f'/workspaces/{wid}/progress')
    assert response.status_code == 409 and 'Choose an AI model' in response.text
    monkeypatch.setattr(answering, 'runtime', lambda *_: answering.Runtime('openai', 'synthetic', 'unused'))
    response = api.post(f'/workspaces/{wid}/progress')
    assert response.status_code == 409 and 'Share a conversation' in response.text


def test_progress_drops_unsupported_items_and_discloses_the_missing_evidence(client, api, model):
    wid = team(client)
    make_chat(client, wid, 'Synthetic source', [event('A human requested a login screen.')])

    def bad_item(data, result):
        result['completed'] = [{'text': 'Unsupported completion claim.', 'citations': [{'source_id': data['sources'][0]['source_id'], 'quote': 'invented evidence'}]}]
        return json.dumps(result)

    model[1]['response'] = bad_item
    response = api.post(f'/workspaces/{wid}/progress')
    assert response.status_code == 200
    assert response.json()['completed'] == []
    assert response.json()['dropped_items'] == 1
    assert response.json()['insufficient_evidence'] is True
    assert '1 unsupported item(s) were removed' in response.json()['coverage']


@pytest.mark.parametrize('change', ['unshare', 'narrow', 'remove_member'])
def test_progress_rechecks_permissions_and_source_scope_after_model_returns(client, api, model, change):
    wid = team(client)
    cid, _ = make_chat(client, wid, 'Synthetic source', [event('A human requested a login screen.')])

    def during():
        with db.connect() as connection:
            if change == 'unshare':
                connection.execute("UPDATE conversations SET state='detached' WHERE id=?", (cid,))
            elif change == 'narrow':
                connection.execute("UPDATE conversations SET detail='messages',revision=revision+1 WHERE id=?", (cid,))
            else:
                connection.execute('DELETE FROM memberships WHERE workspace_id=? AND user_id=?', (wid, 'weiwei'))

    model[1]['during'] = during
    response = api.post(f'/workspaces/{wid}/progress', headers=PEER)
    assert response.status_code == (403 if change == 'remove_member' else 409)
    assert 'A human requested a login screen.' not in response.text


def test_progress_marks_new_events_stale_without_claiming_to_have_read_them(client, api, model):
    wid = team(client)
    cid, auth = make_chat(client, wid, 'Synthetic source', [event('Original shared request.')])

    def during():
        assert upload(client, auth, cid, [event('A later request arrived.', external='event-later', ordinal=2)]).status_code == 200

    model[1]['during'] = during
    response = api.post(f'/workspaces/{wid}/progress')
    assert response.status_code == 200
    result = response.json()
    assert result['stale'] is True
    assert result['source_conversations'][0]['event_count'] == 1
    assert 'A later request arrived.' not in json.dumps(result)
    assert 'Shared history changed during this check' in result['coverage']


def test_progress_provider_failure_releases_request_lock_for_retry(client, api, model, monkeypatch):
    wid = team(client)
    make_chat(client, wid, 'Synthetic source', [event('Original shared request.')])
    good_request = answering.structured_request

    def broken(*args, **kwargs):
        raise answering.ProviderError('Synthetic provider rate limit.', 429)

    monkeypatch.setattr(answering, 'structured_request', broken)
    assert api.post(f'/workspaces/{wid}/progress').status_code == 429
    monkeypatch.setattr(answering, 'structured_request', good_request)
    assert api.post(f'/workspaces/{wid}/progress').status_code == 200


def test_individual_export_contains_only_requested_visible_chat_and_all_its_shared_events(client, api):
    wid = team(client)
    cid, _ = make_chat(client, wid, '本周 / update', [
        event('First saved turn.'),
        event('Second saved turn.', role='tool', kind='tool_result', external='second',
              tool_name='test_tool', call_id='test-call', truncated=True, full_chars=1234),
    ])
    make_chat(client, wid, 'Other person', [event('Private to this other transcript.')], peer=True)
    other_project = workspace(client)
    other_cid, _ = make_chat(client, other_project, 'Another project', [event('Separate project.')])
    path = f'/workspaces/{wid}/conversations/{cid}/history/export'
    response = api.get(path, headers=PEER)
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('text/plain')
    assert 'filename*=UTF-8' in response.headers['content-disposition']
    assert response.headers['cache-control'] == 'no-store'
    for content in ('Chat: 本周 / update', 'Shared by: Sophia Huang', 'Conversations: 1\nEvents: 2',
                    '#1 | user | message | 2026-12-07', '#2 | tool | tool_result | 2026-12-07',
                    'First saved turn.', 'Second saved turn.', 'Tool: test_tool', 'original character count: 1234'):
        assert content in response.text
    assert 'Private to this other transcript.' not in response.text
    assert api.get(f'/workspaces/{wid}/conversations/{other_cid}/history/export').status_code == 404
    assert client.patch(f'/conversations/{cid}', json={'state': 'detached'}).status_code == 200
    assert api.get(path, headers=PEER).status_code == 404


def _brief_mock(control, text='The team is testing shared context.', quote=None):
    def reply(data, _):
        return json.dumps({'text': text, 'citations': [
            {'source_id': row['source_id'], 'quote': quote if quote is not None else row['content']}
            for row in data['sources']
        ]})
    control['response'] = reply


def test_brief_reads_all_contributors_and_returns_one_short_cited_result(client, api, model):
    wid = team(client)
    cid, _ = make_chat(client, wid, 'Share tests', [event('Testing shared context.')])
    peer_cid, _ = make_chat(client, wid, 'Share test results', [event('Sharing tests passed.')], peer=True)
    hidden, _ = make_chat(client, wid, 'Removed share', [event('Removed data.')])
    assert client.patch(f'/conversations/{hidden}', json={'state': 'detached'}).status_code == 200
    other = workspace(client)
    make_chat(client, other, 'Different project', [event('Different project data.')])
    text = '测' * project_context.BRIEF_LIMIT
    _brief_mock(model[1], text)
    response = api.post(f'/workspaces/{wid}/brief', headers=PEER)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['text'] == text and result['stale'] is False
    assert len(model[0]) == 1
    assert {s['conversation_id'] for s in model[0][0]['sources']} == {cid, peer_cid}
    for citation in result['citations']:
        original = client.get(f"/conversations/{citation['conversation_id']}/messages/{citation['message_id']}").json()['message']
        assert citation['quote'] == original['content'] and citation['ordinal'] == original['ordinal']
    assert {c['id'] for c in result['source_conversations']} == {cid, peer_cid}


@pytest.mark.parametrize('text,quote', [('🌱' * 201, None), ('   ', None), ('Done.', 'fabricated quote'), ('Done.', ' ')])
def test_brief_rejects_overlong_or_unverified_output_without_another_model_call(client, api, model, text, quote):
    wid = team(client)
    make_chat(client, wid, 'Source', [event('The source mentions some plans.')])
    _brief_mock(model[1], text, quote)
    response = api.post(f'/workspaces/{wid}/brief')
    assert response.status_code == 502 and len(model[0]) == 1
    assert 'citations' not in response.json()


@pytest.mark.parametrize('route', ['brief', 'decisions'])
def test_project_summary_without_model_or_context_never_sends_a_request(client, api, model, monkeypatch, route):
    wid = team(client)
    endpoint = f'/workspaces/{wid}/{route}'
    assert api.post(endpoint).status_code == 409
    make_chat(client, wid, 'Test', [event('Share only this project.')])
    with monkeypatch.context() as patch:
        patch.setattr(answering, 'runtime', lambda *_: None)
        assert api.post(endpoint).status_code == 409
    monkeypatch.setattr(summaries, 'EXCERPT_BUDGET', 200)
    assert api.post(endpoint).status_code == 422
    assert not model[0]


@pytest.mark.parametrize('change,status', [('edit', 409), ('unshare', 409), ('append', 200), ('remove_member', 403)])
def test_brief_rechecks_source_visibility_after_generation(client, api, model, change, status):
    wid = team(client)
    cid, auth = make_chat(client, wid, 'Changing source', [event('Original text.')])
    _brief_mock(model[1])

    def during():
        if change == 'edit':
            assert upload(client, auth, cid, [event('Edited text.')]).status_code == 200
        elif change == 'append':
            assert upload(client, auth, cid, [event('New text.', external='another', ordinal=2)]).status_code == 200
        elif change == 'unshare':
            assert client.patch(f'/conversations/{cid}', json={'state': 'detached'}).status_code == 200
        else:
            assert client.delete(f'/workspaces/{wid}/members/weiwei').status_code == 200

    model[1]['during'] = during
    response = api.post(f'/workspaces/{wid}/brief', headers=PEER)
    assert response.status_code == status, response.text
    if change == 'append':
        assert response.json()['stale'] and response.json()['source_conversations'][0]['event_count'] == 1
    else:
        assert 'Original text.' not in response.text


def test_decisions_can_be_empty_when_a_shared_chat_contains_only_options(client, api, model):
    wid = team(client)
    make_chat(client, wid, 'Menu ideas', [event('Should we make rolls or nigiri?')])
    model[1]['response'] = lambda *_: json.dumps({'decisions': []})
    response = api.post(f'/workspaces/{wid}/decisions')
    assert response.status_code == 200
    assert response.json()['decisions'] == [] and not response.json()['stale']
    assert len(model[0]) == 1


@pytest.mark.parametrize('output,expected_status', [('partly_supported', 200), ('unsupported', 502), ('duplicate_topic', 502)])
def test_decisions_require_verifiable_rows_and_unique_topics(client, api, model, output, expected_status):
    wid = team(client)
    make_chat(client, wid, 'Menu', [event('We decided to make rolls.')])

    def answer(data, _):
        source = data['sources'][0]
        citation = {'source_id': source['source_id'], 'quote': source['content']}
        valid = {'topic': 'Sushi style', 'decision': 'Rolls', 'citations': [citation]}
        unsupported = {'topic': 'Filling', 'decision': 'Tuna',
                       'citations': [citation, {**citation, 'quote': 'We chose tuna.'}]}
        outputs = {
            'partly_supported': [valid, unsupported],
            'unsupported': [unsupported],
            'duplicate_topic': [valid, {**valid, 'topic': ' SUSHI   style '}],
        }
        return json.dumps({'decisions': outputs[output]})

    model[1]['response'] = answer
    response = api.post(f'/workspaces/{wid}/decisions')
    assert response.status_code == expected_status, response.text
    assert len(model[0]) == 1
    if expected_status == 200:
        assert [row['topic'] for row in response.json()['decisions']] == ['Sushi style']
        assert response.json()['dropped_items'] == 1
        assert 'Tuna' not in response.text
    else:
        assert 'decisions' not in response.json()


@pytest.mark.parametrize('change,status', [('edit', 409), ('unshare', 409), ('append', 200), ('remove_member', 403)])
def test_decisions_recheck_access_and_uncited_context_after_model_returns(client, api, model, change, status):
    wid = team(client)
    first, _ = make_chat(client, wid, 'Format', [event('We decided to make rolls.')])
    later, auth = make_chat(client, wid, 'Method', [event('The rolling method is under discussion.')])

    def during():
        if change == 'edit':
            assert upload(client, auth, later, [event('We changed our choice to nigiri.')]).status_code == 200
        elif change == 'unshare':
            assert client.patch(f'/conversations/{later}', json={'state': 'detached'}).status_code == 200
        elif change == 'append':
            assert upload(client, auth, later, [event('Another update.', external='another', ordinal=2)]).status_code == 200
        else:
            assert client.delete(f'/workspaces/{wid}/members/weiwei').status_code == 200

    def answer(data, _):
        shared = next(source for source in data['sources'] if source['conversation_id'] == first)
        return json.dumps({'decisions': [{'topic': 'Sushi style', 'decision': 'Rolls', 'citations': [
            {'source_id': shared['source_id'], 'quote': shared['content']}]}]})

    model[1].update(during=during, response=answer)
    response = api.post(f'/workspaces/{wid}/decisions', headers=PEER)
    assert response.status_code == status, response.text
    if status == 200:
        assert response.json()['stale'] is True
        assert [row['decision'] for row in response.json()['decisions']] == ['Rolls']
        assert len(model[0]) == 1
    else:
        assert 'Rolls' not in response.text

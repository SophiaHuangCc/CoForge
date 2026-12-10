"""The shared store: scoped sync, what teammates can read, and summaries over it."""
import asyncio
import glob
import json
import os
import random
import sqlite3
import stat
from datetime import datetime, timezone
import httpx
import pytest
from fastapi.testclient import TestClient
from fixtures_logs import claude_records, codex_records
from app import answering, conversation_sources as sources, db, history, main, summaries
from test_workflow import client, workspace

PEER = {'Authorization': 'Bearer local-weiwei-token'}
NOT_YOURS = 'This conversation is not shared from your account in this project.'


def device(client, wid, headers=None, **scopes):
    body = {'name': 'Laptop', 'provider': 'CoForge connector', 'can_capture': True, 'can_read_history': True, **scopes}
    response = client.post(f'/workspaces/{wid}/connections', json=body, headers=headers or {})
    assert response.status_code == 201, response.text
    return {'Authorization': 'Bearer ' + response.json()['token']}, response.json()


def share(client, auth, external='thread-1', provider='codex', **extra):
    body = {'provider': provider, 'external_id': external, 'title': 'Sync design', 'share_with_project': True, **extra}
    response = client.post('/sync/conversations', json=body, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def upload(client, auth, cid, events, **extra):
    payload = [{**e, 'ordinal': e.get('ordinal') or index} for index, e in enumerate(events, 1)]
    return client.post(f'/sync/conversations/{cid}/events', json={'events': payload, **extra}, headers=auth)


def team(client):
    wid = workspace(client)
    client.post(f'/workspaces/{wid}/members', json={'user_id': 'weiwei'})
    return wid


def shared_codex(client, wid):
    auth, _ = device(client, wid)
    conversation = share(client, auth)
    events = sources.parse_events(codex_records(), 'codex')
    assert upload(client, auth, conversation['id'], events).status_code == 200
    return auth, conversation, events


def test_teammate_reads_full_history_including_tools(client):
    wid = team(client)
    _, conversation, events = shared_codex(client, wid)
    listed = client.get(f'/workspaces/{wid}/conversations', headers=PEER).json()[0]
    assert listed['device_name'] == 'Laptop' and listed['owner_name'] == 'Sophia Huang' and listed['event_count'] == len(events)
    assert listed['message_count'] == 2 and listed['tool_count'] == 2 and listed['detail'] == 'full'
    assert listed['headline'] == 'Which database should we use for sync?'
    everything = client.get(f"/conversations/{conversation['id']}?kinds=all&limit=100", headers=PEER).json()
    assert [m['ordinal'] for m in everything['messages']] == list(range(1, len(events) + 1))
    assert {'tool_call', 'tool_result', 'message', 'event'} == {m['kind'] for m in everything['messages']}
    assert everything['messages'][1]['meta']['command'].startswith('grep') and everything['total'] == len(events)
    only_tools = client.get(f"/conversations/{conversation['id']}?kinds=tool", headers=PEER).json()
    assert {m['kind'] for m in only_tools['messages']} == {'tool_call', 'tool_result'}
    assert 'source_locator' not in json.dumps(everything)


def test_paging_tail_around_and_clipping(client):
    wid = team(client)
    auth, _ = device(client, wid)
    conversation = share(client, auth)
    events = [{'external_id': f'e{i}', 'kind': 'message', 'role': 'user', 'content': f'message {i}'} for i in range(1, 121)]
    events[99]['content'] = 'x' * 5000
    upload(client, auth, conversation['id'], events)
    cid = conversation['id']
    tail = client.get(f'/conversations/{cid}?kinds=all&limit=40&tail=true').json()
    assert tail['offset'] == 80 and tail['messages'][-1]['ordinal'] == 120 and tail['has_more'] is False
    around = client.get(f'/conversations/{cid}?kinds=all&limit=40&around=60').json()
    assert any(m['ordinal'] == 60 for m in around['messages'])
    clipped = client.get(f'/conversations/{cid}?kinds=all&limit=1&around=100&max_chars=300').json()['messages'][0]
    assert clipped['clipped'] is True and len(clipped['content']) == 300 and clipped['content_chars'] == 5000
    full = client.get(f"/conversations/{cid}/messages/{clipped['id']}").json()['message']
    assert len(full['content']) == 5000


def test_a_list_query_finds_chats_by_tool_on_both_routes(client):
    wid = team(client)
    auth, _ = device(client, wid)
    codex = share(client, auth, external='thread-codex')['id']
    claude = share(client, auth, external='thread-claude', provider='claude')['id']

    def found(query):
        website = client.get(f'/workspaces/{wid}/conversations', params={'q': query}, headers=PEER).json()
        assistant = client.get('/agent/conversations', params={'q': query}, headers=auth).json()['conversations']
        assert [c['id'] for c in website] == [c['id'] for c in assistant]
        return {c['id'] for c in website}

    for query in ('Claude Code', 'claude code', 'Claude', ' claude '):
        assert found(query) == {claude}
    assert found('Codex') == {codex}
    assert found('') == {codex, claude}
    assert found('Sync design') == {codex, claude}
    assert found('Cursor') == set()


def test_retried_upload_changes_nothing_and_new_events_only_append(client):
    wid = team(client)
    auth, conversation, events = shared_codex(client, wid)
    cid = conversation['id']
    revision = client.get(f'/conversations/{cid}').json()['revision']
    assert upload(client, auth, cid, events).json()['changed'] is False
    assert client.get(f'/conversations/{cid}').json()['revision'] == revision
    new = {'external_id': 'new-1', 'kind': 'message', 'role': 'user', 'content': 'Next question', 'ordinal': len(events) + 1}
    assert upload(client, auth, cid, [new]).json()['changed'] is True
    after = client.get(f'/conversations/{cid}?kinds=all&limit=100').json()
    assert after['revision'] == revision + 1 and after['total'] == len(events) + 1 and after['messages'][-1]['content'] == 'Next question'


def test_manifest_lets_a_connector_send_only_the_difference(client):
    wid = team(client)
    auth, conversation, events = shared_codex(client, wid)
    manifest = client.get(f"/sync/conversations/{conversation['id']}/manifest", headers=auth).json()['events']
    assert all(manifest[e['external_id']] == [sources.event_hash(e), i] for i, e in enumerate(events, 1))



def test_two_computers_sending_one_chat_never_share_a_position(client):
    wid = team(client)
    first, _ = device(client, wid)
    second, _ = device(client, wid, name='Other laptop')
    conversation = share(client, first)
    assert share(client, second)['id'] == conversation['id']
    cid = conversation['id']

    def turn(name, ordinal, text=None):
        return {'external_id': name, 'kind': 'message', 'role': 'user', 'content': text or f'from {name}', 'ordinal': ordinal}

    assert upload(client, first, cid, [turn('a1', 1), turn('a2', 2)]).json()['moved'] == {}
    # The second computer has seen none of that, so it numbers from one too. Its own numbers can also repeat.
    answer = upload(client, second, cid, [turn('b1', 1), turn('b2', 2), turn('b3', 9), turn('b4', 9)]).json()
    assert answer['moved'] == {'b1': 10, 'b2': 11, 'b3': 12, 'b4': 13}
    rows = client.get(f'/conversations/{cid}?kinds=all&limit=100', headers=PEER).json()['messages']
    assert [(m['ordinal'], m['external_id'] if 'external_id' in m else m['content']) for m in rows] == [
        (1, 'from a1'), (2, 'from a2'), (10, 'from b1'), (11, 'from b2'), (12, 'from b3'), (13, 'from b4')]
    # Editing a stored event at its own position moves nothing, and resending the same thing changes nothing.
    assert upload(client, second, cid, [turn('b1', 10, 'edited')]).json() | {'revision': 0, 'event_count': 0} == {
        'accepted': 1, 'changed': True, 'revision': 0, 'state': 'watching', 'event_count': 0, 'moved': {}}
    assert upload(client, second, cid, [turn('b1', 10, 'edited')]).json()['changed'] is False
    assert client.get(f'/conversations/{cid}/summary', headers=PEER).status_code == 200


def turn(name, ordinal, text=None, **extra):
    return {'external_id': name, 'kind': 'message', 'role': 'user', 'content': text or f'from {name}', 'ordinal': ordinal, **extra}


def two_computers(client):
    wid = team(client)
    first, _ = device(client, wid)
    second, _ = device(client, wid, name='Other laptop')
    cid = share(client, first)['id']
    assert share(client, second)['id'] == cid
    return first, second, cid


def stored_events(client, cid):
    history = client.get(f'/conversations/{cid}?kinds=all&limit=100', headers=PEER).json()
    return [(m['ordinal'], m['content']) for m in history['messages']], history['revision']


def test_a_retry_after_a_lost_reply_changes_nothing(client):
    first, second, cid = two_computers(client)
    upload(client, first, cid, [turn('a1', 1), turn('a2', 2), turn('a3', 3)])
    batch = [turn('b1', 1), turn('b2', 2)]
    answer = upload(client, second, cid, batch).json()
    assert answer['moved'] == {'b1': 4, 'b2': 5} and answer['changed'] is True
    before = stored_events(client, cid)
    # The reply never arrived, so the sender's manifest is unchanged and it sends the same numbers.
    for _ in range(3):
        retry = upload(client, second, cid, batch).json()
        assert retry['moved'] == {'b1': 4, 'b2': 5} and retry['changed'] is False and retry['revision'] == answer['revision']
        assert stored_events(client, cid) == before


def test_an_edit_from_a_stale_manifest_stays_at_the_stored_position(client):
    first, second, cid = two_computers(client)
    upload(client, first, cid, [turn('x', 1), turn('y', 2)])
    _, revision = stored_events(client, cid)
    # Another computer has x at a free number, then at a number y holds.
    answer = upload(client, second, cid, [turn('x', 7, 'x edited')]).json()
    assert answer['moved'] == {'x': 1} and answer['changed'] is True
    assert stored_events(client, cid) == ([(1, 'x edited'), (2, 'from y')], revision + 1)
    answer = upload(client, second, cid, [turn('x', 2, 'x edited again')]).json()
    assert answer['moved'] == {'x': 1} and answer['changed'] is True
    assert stored_events(client, cid) == ([(1, 'x edited again'), (2, 'from y')], revision + 2)
    # The computer whose manifest is right hears nothing about a move.
    assert upload(client, first, cid, [turn('x', 1, 'x edited again')]).json()['moved'] == {}


def test_a_resent_event_at_another_number_is_not_a_change(client):
    first, second, cid = two_computers(client)
    upload(client, first, cid, [turn('x', 1), turn('y', 2)])
    before = stored_events(client, cid)
    answer = upload(client, second, cid, [turn('x', 50)]).json()
    assert answer['moved'] == {'x': 1} and answer['changed'] is False
    assert stored_events(client, cid) == before


def test_a_stored_event_in_the_batch_does_not_break_the_order_of_new_ones(client):
    first, second, cid = two_computers(client)
    upload(client, first, cid, [turn('a1', 1), turn('a2', 2)])
    answer = upload(client, second, cid, [turn('b1', 2), turn('a1', 50), turn('b2', 3)]).json()
    # a1's old number says nothing about where the new events go, and b2 follows b1 even though 3 is free.
    assert answer['moved'] == {'b1': 4, 'a1': 1, 'b2': 5}


def test_one_computers_turns_read_in_log_order_when_only_some_numbers_are_taken(client):
    first, second, cid = two_computers(client)
    upload(client, first, cid, [turn('a1', 1), turn('a2', 2)])
    upload(client, second, cid, [turn('q1', 2, 'first question'), turn('r1', 3, 'first reply', role='assistant'),
                                 turn('q2', 4, 'latest question'), turn('r2', 5, 'latest reply', role='assistant')])
    rows, _ = stored_events(client, cid)
    assert [text for _, text in rows] == ['from a1', 'from a2', 'first question', 'first reply', 'latest question', 'latest reply']
    assert client.get(f'/conversations/{cid}/summary', headers=PEER).json()['digest']['latest_request']['text'] == 'latest question'


def test_a_number_the_chat_refuses_does_not_raise_the_next_position(client):
    wid = team(client)
    auth, _ = device(client, wid)
    cid = share(client, auth, detail='messages')['id']
    upload(client, auth, cid, [turn('m1', 1)])
    tool = {'external_id': 'tool', 'kind': 'tool_call', 'role': 'assistant', 'content': 'x', 'tool_name': 'exec', 'ordinal': 2 ** 40}
    assert upload(client, auth, cid, [tool, turn('m2', 1)]).json()['moved'] == {'m2': 2}


def test_a_batch_that_would_pass_the_last_position_is_refused(client):
    first, second, cid = two_computers(client)
    limit = 2 ** 40
    upload(client, first, cid, [turn('x', 1)])
    before = stored_events(client, cid)
    for batch in ([turn('top', limit), turn('over', limit)], [turn('top', limit)]):
        refused = upload(client, first, cid, batch)
        assert refused.status_code == 422 and 'no event positions left' in refused.json()['detail']
        assert stored_events(client, cid) == before
    # The last batch that fits: its next position is still one the routes accept.
    assert upload(client, first, cid, [turn('near', limit - 1)]).json()['moved'] == {}
    assert client.get(f'/agent/conversations/{cid}/events/{limit - 1}', headers=first).status_code == 200
    # Moving a new event past the limit is refused too, but what is already stored can still be sent.
    near = stored_events(client, cid)
    assert upload(client, second, cid, [turn('y', limit - 1)]).status_code == 422
    assert stored_events(client, cid) == near
    assert upload(client, second, cid, [turn('near', limit, 'edited')]).json()['moved'] == {'near': limit - 1}
    # Even a chat stored at the limit before this check existed can still send what it holds.
    with db.connect() as connection:
        connection.execute("UPDATE conversation_messages SET ordinal=? WHERE conversation_id=? AND external_id='near'", (limit, cid))
    assert upload(client, second, cid, [turn('near', 1, 'edited again')]).json()['moved'] == {'near': limit}


def test_a_refused_detail_event_does_not_take_a_position(client):
    wid = team(client)
    auth, _ = device(client, wid)
    cid = share(client, auth, detail='messages')['id']
    events = [{'external_id': 'tool', 'kind': 'tool_call', 'role': 'assistant', 'content': 'x', 'tool_name': 'exec', 'ordinal': 1},
              {'external_id': 'typed', 'kind': 'message', 'role': 'user', 'content': 'hello', 'ordinal': 1}]
    assert upload(client, auth, cid, events).json()['moved'] == {}


def test_a_number_from_an_out_of_date_list_goes_to_the_end_even_when_it_is_free(client):
    wid = team(client)
    auth, _ = device(client, wid)
    cid = share(client, auth)['id']

    def turn(name, ordinal):
        return {'external_id': name, 'kind': 'message', 'role': 'user', 'content': 'from ' + name, 'ordinal': ordinal}

    assert upload(client, auth, cid, [turn('first', 1), turn('second', 5)]).json()['moved'] == {}
    assert upload(client, auth, cid, [turn('newest', 3)]).json()['moved'] == {'newest': 6}
    rows = client.get(f'/conversations/{cid}?kinds=all&limit=100', headers=PEER).json()['messages']
    assert [m['content'] for m in rows] == ['from first', 'from second', 'from newest']
    assert client.get(f'/conversations/{cid}/summary', headers=PEER).json()['digest']['latest_request']['text'] == 'from newest'


def test_events_are_never_retired_from_the_visible_history(client):
    wid = team(client)
    auth, conversation, events = shared_codex(client, wid)
    cid = conversation['id']
    gone = events[0]['external_id']
    # The field no longer exists: a rotated or deleted log must not remove what was shared.
    assert upload(client, auth, cid, [], retired=[gone]).status_code == 422
    assert upload(client, auth, cid, events[1:]).status_code == 200  # The local log lost its first event.
    detail = client.get(f'/conversations/{cid}?kinds=all&limit=100').json()
    assert detail['total'] == len(events) and detail['event_count'] == len(events)
    assert events[0]['content'] in [m['content'] for m in detail['messages']]
    assert gone in client.get(f'/sync/conversations/{cid}/manifest', headers=auth).json()['events']


def lock_is_free():
    other = sqlite3.connect(db.DB_PATH, timeout=0)
    try:
        other.execute('BEGIN IMMEDIATE')
        other.rollback()
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        other.close()


def test_redaction_runs_outside_the_write_lock_and_not_for_refused_uploads(client, monkeypatch):
    wid = team(client)
    auth, _ = device(client, wid)
    cid = share(client, auth)['id']
    original, seen_lock = sources.redact, []

    def probing(text):
        seen_lock.append(lock_is_free())
        return original(text)

    monkeypatch.setattr(sources, 'redact', probing)
    event = {'external_id': 'e', 'kind': 'tool_call', 'role': 'assistant', 'content': 'text', 'tool_name': 'x', 'meta': {'command': 'ls'}}
    assert upload(client, auth, cid, [event]).status_code == 200
    assert len(seen_lock) == 3 and all(seen_lock)
    client.patch(f'/conversations/{cid}', json={'state': 'paused'})
    seen_lock.clear()
    assert upload(client, auth, cid, [event]).status_code == 409
    assert seen_lock == []


def test_server_redacts_uploads_even_from_an_outdated_connector(client):
    wid = team(client)
    auth, _ = device(client, wid)
    conversation = share(client, auth)
    upload(client, auth, conversation['id'], [{'external_id': 'leak', 'kind': 'tool_result', 'role': 'tool', 'content': 'key sk-ant-' + 'a' * 30, 'meta': {'command': 'export API_TOKEN=abc123456789', 'surprise': 'dropped'}}])
    event = client.get(f"/conversations/{conversation['id']}?kinds=all").json()['messages'][0]
    assert 'sk-ant-' not in event['content'] and 'abc123456789' not in json.dumps(event['meta']) and 'surprise' not in event['meta']
    with db.connect() as connection:
        assert 'sk-ant-a' not in '\n'.join(connection.iterdump())


def test_messages_only_consent_is_enforced_by_the_server(client):
    wid = team(client)
    auth, _ = device(client, wid)
    conversation = share(client, auth, detail='messages')
    upload(client, auth, conversation['id'], sources.parse_events(codex_records(), 'codex'))
    detail = client.get(f"/conversations/{conversation['id']}?kinds=all&limit=100").json()
    assert {m['kind'] for m in detail['messages']} == {'message'} and detail['tool_count'] == 0


def question(wid, scope, name):
    with db.connect() as connection:
        connection.execute("""INSERT INTO questions(id,workspace_id,user_id,request_id,payload_hash,question,answer,citations,scope,provider,model,insufficient_evidence,coverage)
                              VALUES(?,?,'sophia',?,'h','q','a','[]',?,'openai','m',0,'c')""", (name, wid, name, json.dumps(scope)))


def question_ids():
    with db.connect() as connection:
        return {row['id'] for row in connection.execute('SELECT id FROM questions')}


def disk_contains(text):
    needle = text.encode()
    return any(needle in open(path, 'rb').read() for path in glob.glob(db.DB_PATH + '*'))


def test_changing_detail_starts_the_stored_copy_over_in_one_step(client):
    wid = team(client)
    auth, conversation, events = shared_codex(client, wid)
    cid = conversation['id']
    reader, _ = device(client, wid, headers=PEER, can_capture=False)
    assert client.post(f'/agent/conversations/{cid}/summary', headers=reader, json={'summary': good_summary()}).status_code == 201
    question(wid, [cid, 'another'], 'used-it')
    question(wid, ['another'], 'did-not')
    client.get(f'/conversations/{cid}/summary')  # Caches a digest with the tool activity in it.
    revision = client.get(f'/conversations/{cid}').json()['revision']
    assert share(client, auth)['revision'] == revision  # Same detail: nothing happens to the copy.
    assert client.get(f'/conversations/{cid}').json()['event_count'] == len(events)

    tool_text = next(e['content'] for e in events if e['kind'] == 'tool_result')
    assert disk_contains(tool_text)
    # As on a live server, another open connection stops SQLite tidying the WAL on close.
    other_connection = sqlite3.connect(db.DB_PATH)
    other_connection.execute('SELECT 1 FROM workspaces').fetchone()
    narrowed = share(client, auth, detail='messages', event_total=2)
    assert narrowed['id'] == cid and narrowed['detail'] == 'messages' and narrowed['revision'] == revision + 1
    assert (narrowed['event_count'], narrowed['message_count'], narrowed['tool_count'], narrowed['last_event_at']) == (0, 0, 0, None)
    assert client.get(f'/conversations/{cid}?kinds=all').json()['total'] == 0
    summary = client.get(f'/conversations/{cid}/summary').json()
    assert summary['ai'] is None and summary['digest']['commands_total'] == 0 and summary['digest']['tools'] == []
    assert question_ids() == {'did-not'}
    manifest = client.get(f'/sync/conversations/{cid}/manifest', headers=auth).json()
    assert manifest['events'] == {} and manifest['detail'] == 'messages'
    assert not disk_contains(tool_text)
    other_connection.close()
    # A connector still holding the wider level cannot put tool events back.
    assert upload(client, auth, cid, events).json()['accepted'] == 2
    assert {m['kind'] for m in client.get(f'/conversations/{cid}?kinds=all').json()['messages']} == {'message'}

    widened = share(client, auth, detail='full')
    assert widened['detail'] == 'full' and widened['event_count'] == 0 and widened['revision'] > narrowed['revision']
    assert upload(client, auth, cid, events).json()['accepted'] == len(events)
    after = client.get(f'/conversations/{cid}?kinds=all&limit=100').json()
    assert [m['ordinal'] for m in after['messages']] == list(range(1, len(events) + 1)) and after['tool_count'] == 2


def test_a_new_share_at_another_detail_also_clears_an_unshared_chat(client):
    wid = team(client)
    auth, conversation, _ = shared_codex(client, wid)
    cid = conversation['id']
    client.patch(f'/conversations/{cid}', json={'state': 'detached'})
    again = share(client, auth, detail='messages')
    assert again['id'] == cid and again['state'] == 'watching' and again['event_count'] == 0


def test_sharing_needs_explicit_consent_and_the_capture_scope(client):
    wid = team(client)
    auth, _ = device(client, wid)
    body = {'provider': 'codex', 'external_id': 't', 'title': 'x'}
    assert client.post('/sync/conversations', json=body, headers=auth).status_code == 422
    assert client.post('/sync/conversations', json={**body, 'share_with_project': False}, headers=auth).status_code == 422
    assert client.post('/sync/conversations', json={**body, 'share_with_project': True}).status_code == 403  # human token
    read_only, _ = device(client, wid, can_capture=False)
    assert client.post('/sync/conversations', json={**body, 'share_with_project': True}, headers=read_only).status_code == 403
    legacy, _ = device(client, wid, can_capture=False, can_read_history=False)
    assert client.get('/agent/conversations', headers=legacy).status_code == 403


def test_nobody_can_write_into_someone_elses_conversation(client):
    wid = team(client)
    _, conversation, _ = shared_codex(client, wid)
    other, _ = device(client, wid, headers=PEER)
    event = [{'external_id': 'x', 'kind': 'message', 'role': 'user', 'content': 'forged'}]
    assert upload(client, other, conversation['id'], event).status_code == 404
    assert client.post(f"/sync/conversations/{conversation['id']}/state", json={'state': 'detached'}, headers=other).status_code == 404
    foreign = workspace(client)
    stranger, _ = device(client, foreign)
    assert upload(client, stranger, conversation['id'], event).status_code == 404


def test_pause_unshare_and_resume_are_honored_by_the_connector_api(client):
    wid = team(client)
    auth, conversation, _ = shared_codex(client, wid)
    cid = conversation['id']
    event = [{'external_id': 'later', 'kind': 'message', 'role': 'user', 'content': 'Later', 'ordinal': 99}]
    client.patch(f'/conversations/{cid}', json={'state': 'paused'})
    assert upload(client, auth, cid, event).status_code == 409
    assert client.post(f'/sync/conversations/{cid}/heartbeat', json={}, headers=auth).json()['state'] == 'paused'
    client.patch(f'/conversations/{cid}', json={'state': 'watching'})
    assert upload(client, auth, cid, event).status_code == 200
    client.patch(f'/conversations/{cid}', json={'state': 'detached'})
    assert upload(client, auth, cid, event).status_code == 410
    assert client.post(f'/sync/conversations/{cid}/heartbeat', json={}, headers=auth).json()['state'] == 'detached'
    assert client.get(f'/conversations/{cid}', headers=PEER).status_code == 404
    assert client.get(f'/agent/conversations/{cid}/summary', headers=auth).status_code == 404
    assert share(client, auth)['state'] == 'watching'  # A new, explicit share reactivates it.
    assert client.get(f'/conversations/{cid}', headers=PEER).status_code == 200


@pytest.mark.parametrize('state', ['paused', 'watching'])
def test_only_a_new_share_can_bring_back_an_unshared_chat(client, state):
    wid = team(client)
    auth, conversation, _ = shared_codex(client, wid)
    cid = conversation['id']
    client.patch(f'/conversations/{cid}', json={'state': 'detached'})
    assert client.post(f'/sync/conversations/{cid}/state', json={'state': state}, headers=auth).status_code == 410
    assert client.get(f'/conversations/{cid}', headers=PEER).status_code == 404
    assert client.post(f'/sync/conversations/{cid}/state', json={'state': 'detached'}, headers=auth).status_code == 200
    assert [row['state'] for row in client.get('/sync/conversations', headers=auth).json()] == ['detached']


def test_heartbeat_reports_what_the_server_holds(client):
    wid = team(client)
    auth, conversation, events = shared_codex(client, wid)
    cid = conversation['id']
    revision = client.get(f'/conversations/{cid}').json()['revision']
    assert client.post(f'/sync/conversations/{cid}/heartbeat', json={}, headers=auth).json() == {'state': 'watching', 'revision': revision, 'event_count': len(events)}


def test_only_the_sharer_can_pause_or_resume_and_the_project_owner_can_unshare(client):
    wid = team(client)
    peer_auth, _ = device(client, wid, headers=PEER)
    cid = share(client, peer_auth)['id']
    assert client.get(f'/workspaces/{wid}/conversations').json()[0]['owner_id'] == 'weiwei'
    assert client.patch(f'/conversations/{cid}', json={'state': 'paused'}).status_code == 403
    assert client.patch(f'/conversations/{cid}', json={'state': 'paused'}, headers=PEER).json()['state'] == 'paused'
    assert client.patch(f'/conversations/{cid}', json={'state': 'watching'}).status_code == 403
    assert client.get(f'/conversations/{cid}').json()['state'] == 'paused'
    assert client.patch(f'/conversations/{cid}', json={'state': 'watching'}, headers=PEER).json()['state'] == 'watching'
    assert client.patch(f'/conversations/{cid}', json={'state': 'detached'}).json()['state'] == 'detached'


def test_a_removed_members_connector_chats_are_paused_and_cannot_be_resumed_by_the_owner(client):
    wid = team(client)
    peer_auth, _ = device(client, wid, headers=PEER)
    cid = share(client, peer_auth)['id']
    gone = share(client, peer_auth, external='unshared-already')['id']
    client.patch(f'/conversations/{gone}', json={'state': 'detached'})
    client.delete(f'/workspaces/{wid}/members/weiwei')
    detail = client.get(f'/conversations/{cid}').json()
    assert detail['state'] == 'paused' and detail['error'] == 'Source owner no longer has project access.'
    assert client.patch(f'/conversations/{cid}', json={'state': 'watching'}).status_code == 409  # Membership is checked first.
    assert client.get(f'/conversations/{gone}').status_code == 404


def test_source_going_missing_and_coming_back_is_reported_honestly(client):
    wid = team(client)
    auth, conversation, _ = shared_codex(client, wid)
    cid = conversation['id']
    assert client.post(f'/sync/conversations/{cid}/heartbeat', json={'status': 'unavailable'}, headers=auth).json()['state'] == 'unavailable'
    detail = client.get(f'/conversations/{cid}', headers=PEER).json()
    assert detail['state'] == 'unavailable' and detail['error'] and detail['message_count'] == 2
    assert client.post(f'/sync/conversations/{cid}/heartbeat', json={'status': 'ok'}, headers=auth).json()['state'] == 'watching'
    assert client.get(f'/conversations/{cid}', headers=PEER).json()['error'] is None


def test_revoked_or_removed_devices_stop_immediately(client):
    wid = team(client)
    auth, conversation, _ = shared_codex(client, wid)
    peer_auth, peer_row = device(client, wid, headers=PEER)
    peer_share = share(client, peer_auth, external='peer-thread')
    client.delete(f'/workspaces/{wid}/members/weiwei')
    assert client.post('/agent/check', headers=peer_auth).status_code == 401
    assert client.get(f"/conversations/{peer_share['id']}").json()['state'] == 'paused'  # Their past contribution stays.
    _, row = device(client, wid)
    client.patch('/connections/' + row['id'], json={'state': 'revoked'})
    assert client.get('/agent/conversations', headers={'Authorization': 'Bearer ' + row['token']}).status_code == 401


def test_assistant_reads_through_scoped_tools_only_in_its_project(client):
    wid = team(client)
    _, conversation, events = shared_codex(client, wid)
    cid = conversation['id']
    reader, _ = device(client, wid, headers=PEER, can_capture=False)
    listed = client.get('/agent/conversations?q=sync', headers=reader).json()
    assert [c['id'] for c in listed['conversations']] == [cid] and 'untrusted' in listed['policy']
    assert client.get('/agent/conversations?q=unrelated', headers=reader).json()['conversations'] == []
    page = client.get(f'/agent/conversations/{cid}/events?limit=100', headers=reader).json()
    assert len(page['messages']) == len(events) and 'untrusted' in page['policy']
    assert client.get(f'/agent/conversations/{cid}/events?kinds=message', headers=reader).json()['total'] == 2
    one = client.get(f'/agent/conversations/{cid}/events/2', headers=reader).json()['event']
    assert one['kind'] == 'tool_call'
    found = client.get('/agent/history/search?q=sqlite+backend', headers=reader).json()['results']
    assert found and found[0]['conversation_id'] == cid and 'sqlite' in found[0]['snippet'].lower() and found[0]['owner_name'] == 'Sophia Huang'
    assert client.get(f'/conversations/{cid}', headers=reader).status_code == 403  # Still not a human.
    assert client.patch(f'/conversations/{cid}', json={'state': 'detached'}, headers=reader).status_code == 403
    foreign_wid = workspace(client)
    outsider, _ = device(client, foreign_wid)
    assert client.get(f'/agent/conversations/{cid}/events', headers=outsider).status_code == 404
    assert client.get('/agent/history/search?q=sqlite', headers=outsider).json()['results'] == []


def test_reads_hold_no_write_lock_and_update_last_seen_at_most_every_15_seconds(client, monkeypatch):
    wid = team(client)
    shared_codex(client, wid)
    reader, row = device(client, wid, headers=PEER, can_capture=False)
    original, locks = history.search_history, []

    def probing(*args, **kwargs):
        locks.append(lock_is_free())
        return original(*args, **kwargs)

    def last_seen():
        with db.connect() as connection:
            return connection.execute('SELECT last_seen_at FROM agent_connections WHERE id=?', (row['id'],)).fetchone()['last_seen_at']

    monkeypatch.setattr(history, 'search_history', probing)
    assert last_seen() is None
    assert client.get('/agent/history/search?q=sqlite', headers=reader).status_code == 200
    assert locks == [True] and last_seen()
    with db.connect() as connection:
        connection.execute("UPDATE agent_connections SET last_seen_at='old' WHERE id=?", (row['id'],))
    assert client.get('/agent/history/search?q=sqlite', headers=reader).status_code == 200
    assert client.get('/agent/conversations', headers=reader).status_code == 200
    assert last_seen() == 'old'
    history._SEEN[row['id']] -= history.SEEN_SECONDS
    assert client.get('/agent/conversations', headers=reader).status_code == 200
    assert last_seen() != 'old'


@pytest.mark.parametrize('value', [2 ** 40 + 1, 10 ** 30])
def test_huge_positions_and_counts_are_refused_not_a_server_error(client, value):
    wid = team(client)
    auth, conversation, _ = shared_codex(client, wid)
    cid = conversation['id']
    for path in (f'/conversations/{cid}?offset={value}', f'/conversations/{cid}?around={value}', f'/workspaces/{wid}/feed?offset={value}', f'/workspaces/{wid}/threads?offset={value}'):
        assert client.get(path).status_code == 422, path
    for path in (f'/agent/conversations/{cid}/events?offset={value}', f'/agent/conversations/{cid}/events?around={value}', f'/agent/conversations/{cid}/events/{value}'):
        assert client.get(path, headers=auth).status_code == 422, path
    event = {'external_id': 'big', 'kind': 'message', 'role': 'user', 'content': 'x'}
    assert upload(client, auth, cid, [{**event, 'ordinal': value}]).status_code == 422
    assert upload(client, auth, cid, [{**event, 'full_chars': value}]).status_code == 422
    assert upload(client, auth, cid, [], event_total=value).status_code == 422
    assert client.post(f'/sync/conversations/{cid}/heartbeat', json={'event_total': value}, headers=auth).status_code == 422
    assert client.post('/sync/conversations', json={'provider': 'codex', 'external_id': 'big', 'title': 't', 'share_with_project': True, 'event_total': value}, headers=auth).status_code == 422
    assert client.post(f'/agent/conversations/{cid}/summary', headers=auth, json={'summary': good_summary(), 'through_ordinal': value}).status_code == 422


def test_positions_at_the_limit_still_work(client):
    wid = team(client)
    auth, conversation, _ = shared_codex(client, wid)
    cid = conversation['id']
    limit = 2 ** 40
    assert client.get(f'/conversations/{cid}?offset={limit}').json()['messages'] == []
    assert client.get(f'/agent/conversations/{cid}/events/{limit}', headers=auth).status_code == 404
    assert client.post(f'/sync/conversations/{cid}/heartbeat', json={'event_total': limit}, headers=auth).status_code == 200


def test_website_search_is_project_scoped(client):
    wid = team(client)
    _, conversation, _ = shared_codex(client, wid)
    assert client.get(f'/workspaces/{wid}/history/search?q=SQLITE', headers=PEER).json()['results'][0]['conversation_id'] == conversation['id']
    other = workspace(client)
    assert client.get(f'/workspaces/{other}/history/search?q=sqlite').json()['results'] == []
    assert client.get(f'/workspaces/{wid}/history/search?q=sqlite', headers={'Authorization': 'Bearer nope'}).status_code == 401


def test_digest_reports_what_happened_and_never_goes_stale(client):
    wid = team(client)
    auth, conversation, events = shared_codex(client, wid)
    cid = conversation['id']
    digest = client.get(f'/conversations/{cid}/summary', headers=PEER).json()['digest']
    assert digest['generator'] == 'digest' and digest['counts']['human'] == 1 and digest['counts']['tool_calls'] == 2
    assert digest['started_with']['text'] == 'Which database should we use for sync?'
    assert digest['latest_reply']['text'].startswith('I suggest SQLite')
    assert digest['files'][0]['path'] == 'backend/app/history.py'
    assert digest['commands'][0]['text'].startswith('grep') and {t['name'] for t in digest['tools']} == {'exec_command', 'apply_patch'}
    upload(client, auth, cid, [{'external_id': 'n', 'kind': 'message', 'role': 'user', 'content': 'Now add invites', 'ordinal': len(events) + 1}])
    current = client.get(f'/conversations/{cid}/summary').json()['digest']
    assert current['latest_request']['text'] == 'Now add invites' and current['counts']['human'] == 2 and current['source_revision'] == digest['source_revision'] + 1


def test_digest_counts_errors_from_claude_tool_results(client):
    wid = team(client)
    auth, _ = device(client, wid)
    conversation = share(client, auth, external='session-1', provider='claude')
    upload(client, auth, conversation['id'], sources.parse_events(claude_records(), 'claude'))
    digest = client.get(f"/conversations/{conversation['id']}/summary").json()['digest']
    assert digest['errors_total'] == 1 and digest['errors'][0]['tool'] == 'Edit' and digest['files'][0]['path'] == '/work/coforge/auth.py'


def test_half_an_emoji_in_meta_cannot_break_later_reads(client):
    wid = team(client)
    auth, _ = device(client, wid)
    cid = share(client, auth)['id']
    event = {'external_id': 'call', 'ordinal': 1, 'kind': 'tool_call', 'role': 'assistant', 'content': 'ran it', 'tool_name': 'x', 'meta': {'command': 'ls \ud83d', 'files': ['\ud83d.py']}}
    response = client.post(f'/sync/conversations/{cid}/events', content=json.dumps({'events': [event]}), headers={**auth, 'Content-Type': 'application/json'})
    assert response.status_code == 200
    assert client.get(f'/conversations/{cid}?kinds=all').json()['messages'][0]['meta'] == {'command': 'ls ?', 'files': ['?.py']}
    assert client.get(f'/conversations/{cid}/summary').json()['digest']['commands'][0]['text'] == 'ls ?'
    assert client.get(f'/agent/conversations/{cid}/events', headers=auth).status_code == 200


def test_meta_keeps_only_the_expected_type_for_each_key(client):
    wid = team(client)
    auth, _ = device(client, wid)
    cid = share(client, auth)['id']
    meta = {'command': ['a', 'b'], 'phase': True, 'model': 3, 'is_error': 'yes', 'files': ['a.py', 3, ['b.py']], 'file_path': 'c.py', 'surprise': 'x'}
    call = {'external_id': 'call', 'kind': 'tool_call', 'role': 'assistant', 'content': 'ran it', 'tool_name': 'x', 'meta': meta}
    result = {'external_id': 'result', 'kind': 'tool_result', 'role': 'tool', 'content': 'failed', 'tool_name': 'x', 'meta': {'is_error': True, 'files': 'nope', 'command': True}}
    assert upload(client, auth, cid, [call, result]).status_code == 200
    stored = client.get(f'/conversations/{cid}?kinds=all').json()['messages']
    assert stored[0]['meta'] == {'files': ['a.py'], 'file_path': 'c.py'} and stored[1]['meta'] == {'is_error': True}
    digest = client.get(f'/conversations/{cid}/summary').json()['digest']
    assert digest['files'][0]['path'] == 'a.py' and digest['errors_total'] == 1 and digest['commands_total'] == 0


@pytest.mark.parametrize('failed', ['["x"]', '1', '{"a": 1}', 'null'])
def test_digest_falls_back_to_the_output_when_a_stored_failure_note_is_not_text(client, failed):
    wid = team(client)
    auth, _ = device(client, wid)
    cid = share(client, auth)['id']
    upload(client, auth, cid, [{'external_id': 'result', 'kind': 'tool_result', 'role': 'tool', 'content': 'the output', 'tool_name': 'x'}])
    with db.connect() as connection:
        connection.execute('UPDATE conversation_messages SET meta=?', ('{"is_error": true, "failed_inside": ' + failed + '}',))
    digest = client.get(f'/conversations/{cid}/summary').json()['digest']
    assert digest['errors_total'] == 1 and digest['errors'][0]['text'] == 'the output'


@pytest.mark.parametrize('meta', ['{"command": ["a", "b"]}', '{"command": true}', '{"files": "x"}', '{"files": [1, ["x"], null]}', '[1, 2]', '"text"', '{not json', '{"is_error": "no"}'])
def test_digest_survives_rows_stored_before_meta_types_were_enforced(client, meta):
    wid = team(client)
    auth, _ = device(client, wid)
    cid = share(client, auth)['id']
    events = [{'external_id': 'call', 'kind': 'tool_call', 'role': 'assistant', 'content': 'ran it', 'tool_name': 'x'},
              {'external_id': 'result', 'kind': 'tool_result', 'role': 'tool', 'content': 'output', 'tool_name': 'x'}]
    upload(client, auth, cid, events)
    with db.connect() as connection:
        connection.execute('UPDATE conversation_messages SET meta=?', (meta,))
    digest = client.get(f'/conversations/{cid}/summary').json()['digest']
    assert digest['counts']['tool_calls'] == 1 and digest['commands_total'] == 0 and digest['files_total'] == 0 and digest['errors_total'] == 0


def good_summary(ordinal=1, quote='Which database should we use for sync?'):
    return {'overview': 'Choosing storage for sync.', 'status': 'Undecided.', 'goals': [{'text': 'Pick a database', 'attribution': 'human', 'citations': [{'ordinal': ordinal, 'quote': quote}]}],
            'decisions': [], 'discoveries': [], 'open_questions': [], 'assumptions': [], 'next_steps': []}


@pytest.fixture
def model(monkeypatch):
    state = {'calls': [], 'summary': good_summary()}

    def handle(request):
        state['calls'].append(request)
        if request.url.path.endswith('/models'):
            return httpx.Response(200, json={'data': [{'id': 'gpt-test-model'}, {'id': 'claude-test-model'}]})
        if state.get('fail'):
            return httpx.Response(429, json={'error': {'message': 'private body not exposed'}})
        text = json.dumps(state['summary'])
        if request.url.host == 'api.openai.com':
            return httpx.Response(200, json={'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}]})
        return httpx.Response(200, json={'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': text}]})

    monkeypatch.setattr(answering, 'client', lambda: httpx.Client(transport=httpx.MockTransport(handle)))
    return state


def configure(client, wid, provider='anthropic'):
    model_id = 'claude-test-model' if provider == 'anthropic' else 'gpt-test-model'
    response = client.put(f'/workspaces/{wid}/answering', json={'provider': provider, 'model': model_id, 'api_key': 'private-provider-key'})
    assert response.status_code == 200, response.text


def inferences(state):
    return [r for r in state['calls'] if r.url.path.endswith(('/messages', '/responses'))]


def test_ai_summary_needs_a_model_and_never_fakes_one(client):
    wid = team(client)
    _, conversation, _ = shared_codex(client, wid)
    response = client.post(f"/conversations/{conversation['id']}/summary")
    assert response.status_code == 409 and 'digest needs no model' in response.json()['detail']
    assert client.get(f"/conversations/{conversation['id']}/summary").json()['ai'] is None


@pytest.mark.parametrize('provider', ['openai', 'anthropic'])
def test_ai_summary_cites_events_and_does_not_rebill_unchanged_history(client, model, provider):
    wid = team(client)
    auth, conversation, events = shared_codex(client, wid)
    configure(client, wid, provider)
    cid = conversation['id']
    response = client.post(f'/conversations/{cid}/summary', headers=PEER)
    assert response.status_code == 201, response.text
    ai = response.json()['ai']
    assert ai['overview'] == 'Choosing storage for sync.' and ai['generator'] == 'model' and ai['created_by'] == 'weiwei' and ai['stale'] is False
    assert ai['goals'][0]['citations'][0]['ordinal'] == 1 and ai['goals'][0]['citations'][0]['role'] == 'user'
    assert 'of' in ai['coverage'] and len(inferences(model)) == 1
    payload = json.loads(inferences(model)[0].content)
    if provider == 'anthropic':
        assert payload['output_config']['format']['type'] == 'json_schema' and payload['max_tokens'] == 16000
    else:
        assert payload['store'] is False and payload['text']['format']['strict'] is True
    assert 'tools' not in payload
    client.post(f'/conversations/{cid}/summary')
    assert len(inferences(model)) == 1  # Same history, nothing new to pay for.
    upload(client, auth, cid, [{'external_id': 'n', 'kind': 'message', 'role': 'user', 'content': 'More work', 'ordinal': len(events) + 1}])
    stale = client.get(f'/conversations/{cid}/summary').json()['ai']
    assert stale['stale'] is True and stale['new_events'] == 1
    assert client.get(f'/workspaces/{wid}/conversations').json()[0]['headline'] == 'Choosing storage for sync.'
    with db.connect() as connection:
        assert 'private-provider-key' not in '\n'.join(connection.iterdump())


def test_events_arriving_during_generation_stay_new_and_regenerating_reads_them(client, model, monkeypatch):
    wid = team(client)
    auth, conversation, events = shared_codex(client, wid)
    configure(client, wid)
    cid = conversation['id']
    revision = client.get(f'/conversations/{cid}').json()['revision']
    original = answering.structured_request

    def arrives_midway(*args, **kwargs):
        monkeypatch.setattr(answering, 'structured_request', original)
        result = original(*args, **kwargs)
        late = {'external_id': 'late', 'kind': 'message', 'role': 'user', 'content': 'Actually use Postgres', 'ordinal': len(events) + 1}
        assert upload(client, auth, cid, [late]).status_code == 200
        return result

    monkeypatch.setattr(answering, 'structured_request', arrives_midway)
    ai = client.post(f'/conversations/{cid}/summary').json()['ai']
    assert ai['stale'] is True and ai['new_events'] == 1 and ai['through_ordinal'] == len(events) and ai['source_revision'] == revision
    assert client.get(f'/conversations/{cid}/summary').json()['ai']['new_events'] == 1
    assert len(inferences(model)) == 1
    again = client.post(f'/conversations/{cid}/summary').json()['ai']
    assert len(inferences(model)) == 2 and again['stale'] is False and again['new_events'] == 0 and again['through_ordinal'] == len(events) + 1
    client.post(f'/conversations/{cid}/summary')
    assert len(inferences(model)) == 2  # Now nothing changed, so there is nothing to pay for.


def test_an_edited_event_makes_the_summary_stale_with_no_new_events(client, model):
    wid = team(client)
    auth, conversation, events = shared_codex(client, wid)
    configure(client, wid)
    cid = conversation['id']
    client.post(f'/conversations/{cid}/summary')
    edited = {**events[-1], 'content': 'Edited at the source', 'ordinal': len(events)}
    assert upload(client, auth, cid, [edited]).json()['changed'] is True
    ai = client.get(f'/conversations/{cid}/summary').json()['ai']
    assert ai['stale'] is True and ai['new_events'] == 0
    client.post(f'/conversations/{cid}/summary')
    assert len(inferences(model)) == 2


def test_summary_is_not_saved_if_the_detail_level_changes_during_inference(client, model, monkeypatch):
    wid = team(client)
    auth, conversation, _ = shared_codex(client, wid)
    configure(client, wid)
    cid = conversation['id']
    original = answering.structured_request

    def narrow_midway(*args, **kwargs):
        result = original(*args, **kwargs)
        share(client, auth, detail='messages')
        return result

    monkeypatch.setattr(answering, 'structured_request', narrow_midway)
    assert client.post(f'/conversations/{cid}/summary').status_code == 409
    assert client.get(f'/conversations/{cid}/summary').json()['ai'] is None


def test_assistant_summary_covers_only_what_the_assistant_read(client):
    wid = team(client)
    auth, conversation, events = shared_codex(client, wid)
    cid = conversation['id']
    reader, _ = device(client, wid, headers=PEER, can_capture=False)

    def publish(summary=None, **extra):
        return client.post(f'/agent/conversations/{cid}/summary', headers=reader, json={'summary': summary or good_summary(), **extra})

    cited = publish().json()['ai']
    assert cited['through_ordinal'] == 1 and cited['new_events'] == len(events) - 1 and cited['stale'] is True
    # A citation that failed verification says nothing about what was read.
    claimed = good_summary()
    claimed['decisions'] = [{'text': 'Invented', 'attribution': 'human', 'citations': [{'ordinal': len(events), 'quote': 'not in that event at all'}]}]
    assert publish(claimed).json()['ai']['through_ordinal'] == 1
    given = publish(through_ordinal=len(events)).json()['ai']
    assert given['through_ordinal'] == len(events) and given['new_events'] == 0 and given['stale'] is False
    assert publish(through_ordinal=2).json()['ai']['new_events'] == len(events) - 2
    assert publish(through_ordinal=True).status_code == 422 and publish(through_ordinal='3').status_code == 422
    past_the_end = publish(through_ordinal=10 ** 6).json()['ai']
    assert past_the_end['through_ordinal'] == len(events)
    upload(client, auth, cid, [{'external_id': 'later', 'kind': 'message', 'role': 'user', 'content': 'Later', 'ordinal': len(events) + 1}])
    assert client.get(f'/conversations/{cid}/summary').json()['ai']['new_events'] == 1


@pytest.mark.parametrize('summary,status', [
    ({'overview': 'x', 'goals': None}, 201),
    ({'overview': 'x', 'goals': 'not a list'}, 201),
    ({'overview': 'x', 'goals': ['text', 3, None]}, 201),
    ({'overview': 'x', 'goals': [{'text': 't', 'citations': None}]}, 422),
    ({'overview': 'x', 'goals': [{'text': 't', 'citations': ['text', 3]}]}, 422),
    ({'overview': 'x', 'goals': [{'text': 't', 'citations': [{'ordinal': [1], 'quote': 'Which database'}]}]}, 422),
    ({'overview': 'x', 'goals': [{'text': 't', 'citations': [{'ordinal': {'a': 1}, 'quote': 'Which database'}]}]}, 422),
    ({'overview': 'x', 'goals': [{'text': 't', 'citations': [{'ordinal': True, 'quote': 'Which database'}]}]}, 422),
    ({'overview': 'x', 'goals': [{'text': 't', 'citations': [{'ordinal': 1.0, 'quote': 'Which database'}]}]}, 422),
    ({'overview': 'x', 'goals': [{'text': 't', 'citations': [{'ordinal': 10 ** 30, 'quote': 'Which database'}]}]}, 422),
    ({'overview': 'x', 'goals': [{'text': 't', 'citations': [{'ordinal': 1, 'quote': 12345678}]}]}, 422),
    ({'overview': 'x', 'goals': [{'text': ['t'], 'citations': [{'ordinal': 1, 'quote': 'Which database'}]}]}, 422),
    ({'overview': {'nested': 'x'}}, 422),
    ({'overview': None, 'status': 3}, 422),
])
def test_malformed_summaries_count_as_absent_rather_than_failing(client, summary, status):
    wid = team(client)
    _, conversation, _ = shared_codex(client, wid)
    reader, _ = device(client, wid, headers=PEER, can_capture=False)
    response = client.post(f"/agent/conversations/{conversation['id']}/summary", headers=reader, json={'summary': summary})
    assert response.status_code == status, response.text


def test_a_model_returning_something_other_than_an_object_saves_nothing(client, model, monkeypatch):
    wid = team(client)
    _, conversation, _ = shared_codex(client, wid)
    configure(client, wid)
    model['summary'] = ['not', 'an', 'object']
    assert client.post(f"/conversations/{conversation['id']}/summary").status_code == 422


def test_half_an_emoji_in_a_summary_cannot_break_the_project_list(client):
    wid = team(client)
    _, conversation, _ = shared_codex(client, wid)
    cid = conversation['id']
    reader, _ = device(client, wid, headers=PEER, can_capture=False)
    summary = {**good_summary(), 'overview': 'Over \ud83d view', 'status': '\ud83d'}
    summary['goals'][0]['text'] = 'Goal \ud83d'
    response = client.post(f'/agent/conversations/{cid}/summary', content=json.dumps({'summary': summary}), headers={**reader, 'Content-Type': 'application/json'})
    assert response.status_code == 201
    assert client.get(f'/workspaces/{wid}/conversations').json()[0]['headline'] == 'Over ? view'
    assert client.get(f'/conversations/{cid}/summary').json()['ai']['goals'][0]['text'] == 'Goal ?'


def test_quotes_must_be_long_enough_to_mean_something(client):
    wid = team(client)
    auth, conversation, events = shared_codex(client, wid)
    cid = conversation['id']
    upload(client, auth, cid, [{'external_id': 'short', 'kind': 'message', 'role': 'user', 'content': ' yes\n', 'ordinal': len(events) + 1}])
    reader, _ = device(client, wid, headers=PEER, can_capture=False)

    def status(ordinal, quote):
        return client.post(f'/agent/conversations/{cid}/summary', headers=reader, json={'summary': good_summary(ordinal, quote)}).status_code

    assert status(1, 'W') == 422 and status(1, 'Which d') == 422 and status(1, '   ') == 422
    assert status(1, 'Which da') == 201
    assert status(len(events) + 1, 'yes') == 201  # The whole event.
    assert status(len(events) + 1, 'ye') == 422


def test_summary_size_is_bounded_and_says_what_was_left_out(client):
    wid = team(client)
    _, conversation, _ = shared_codex(client, wid)
    cid = conversation['id']
    reader, _ = device(client, wid, headers=PEER, can_capture=False)
    citation = {'ordinal': 1, 'quote': 'Which database should we use for sync?'}
    summary = {'overview': 'o' * 3000, 'status': 's' * 3000,
               'goals': [{'text': 't' * 3000, 'attribution': 'human', 'citations': [citation] * 10}] * 35}
    assert client.post(f'/agent/conversations/{cid}/summary', headers=reader, json={'summary': summary}).status_code == 201
    ai = client.get(f'/conversations/{cid}/summary').json()['ai']
    assert len(ai['overview']) == 2000 and len(ai['status']) == 1000
    assert len(ai['goals']) == 30 and len(ai['goals'][0]['text']) == 1000 and len(ai['goals'][0]['citations']) == 8
    assert '5 item(s) were left out' in ai['coverage']


def test_summary_items_without_real_evidence_are_removed_and_counted(client, model):
    wid = team(client)
    _, conversation, _ = shared_codex(client, wid)
    configure(client, wid)
    model['summary'] = good_summary()
    model['summary']['decisions'] = [{'text': 'We chose Oracle', 'attribution': 'human', 'citations': [{'ordinal': 1, 'quote': 'We chose Oracle'}]},
                                     {'text': 'Wrong place', 'attribution': 'human', 'citations': [{'ordinal': 999, 'quote': 'anything'}]}]
    ai = client.post(f"/conversations/{conversation['id']}/summary").json()['ai']
    assert ai['decisions'] == [] and ai['goals'] and '2 item(s) were removed' in ai['coverage']


def test_summary_with_nothing_verifiable_is_not_saved(client, model):
    wid = team(client)
    _, conversation, _ = shared_codex(client, wid)
    configure(client, wid)
    model['summary'] = good_summary(quote='Completely invented evidence')
    assert client.post(f"/conversations/{conversation['id']}/summary").status_code == 422
    assert client.get(f"/conversations/{conversation['id']}/summary").json()['ai'] is None


def test_quote_matching_tolerates_only_whitespace(client, model):
    wid = team(client)
    _, conversation, _ = shared_codex(client, wid)
    configure(client, wid)
    model['summary'] = good_summary(quote='Which   database\nshould we use for sync?')
    assert client.post(f"/conversations/{conversation['id']}/summary").json()['ai']['goals']


def test_provider_failure_saves_nothing_and_hides_its_body(client, model):
    wid = team(client)
    _, conversation, _ = shared_codex(client, wid)
    configure(client, wid)
    model['fail'] = True
    response = client.post(f"/conversations/{conversation['id']}/summary")
    assert response.status_code == 429 and 'private body' not in response.text
    assert client.get(f"/conversations/{conversation['id']}/summary").json()['ai'] is None


def test_summary_is_not_saved_if_sharing_ends_during_inference(client, model, monkeypatch):
    wid = team(client)
    _, conversation, _ = shared_codex(client, wid)
    configure(client, wid)
    cid = conversation['id']
    original = answering.structured_request

    def unshare_midway(*args, **kwargs):
        result = original(*args, **kwargs)
        client.patch(f'/conversations/{cid}', json={'state': 'detached'})
        return result

    monkeypatch.setattr(answering, 'structured_request', unshare_midway)
    assert client.post(f'/conversations/{cid}/summary').status_code == 404
    with db.connect() as connection:
        assert connection.execute('SELECT count(*) FROM conversation_summaries').fetchone()[0] == 0


def test_a_teammates_assistant_can_publish_a_verified_summary_without_a_server_key(client):
    wid = team(client)
    _, conversation, _ = shared_codex(client, wid)
    cid = conversation['id']
    reader, _ = device(client, wid, headers=PEER, can_capture=False, name="Weiwei's Claude Code")
    bad = client.post(f'/agent/conversations/{cid}/summary', headers=reader, json={'summary': good_summary(quote='not in the source')})
    assert bad.status_code == 422
    response = client.post(f'/agent/conversations/{cid}/summary', headers=reader, json={'summary': good_summary(), 'model': 'claude-opus-5-5'})
    assert response.status_code == 201, response.text
    ai = client.get(f'/conversations/{cid}/summary').json()['ai']
    assert ai['generator'] == 'agent' and ai['created_by_name'] == 'Weiwei Wu' and ai['provider'] == "Weiwei's Claude Code" and ai['model'] == 'claude-opus-5-5'
    no_read, _ = device(client, wid, can_capture=True, can_read_history=False)
    assert client.post(f'/agent/conversations/{cid}/summary', headers=no_read, json={'summary': good_summary()}).status_code == 403


def test_delete_removes_the_shared_copy_everywhere(client, model):
    wid = team(client)
    auth, conversation, _ = shared_codex(client, wid)
    cid = conversation['id']
    configure(client, wid)
    client.post(f'/conversations/{cid}/summary')
    assert client.delete(f'/conversations/{cid}', headers=PEER).status_code == 403
    assert client.delete(f'/conversations/{cid}').status_code == 200
    assert client.get(f'/conversations/{cid}').status_code == 404
    assert upload(client, auth, cid, [{'external_id': 'x', 'kind': 'message', 'role': 'user', 'content': 'x'}]).status_code == 404
    with db.connect() as connection:
        dump = '\n'.join(connection.iterdump())
        assert 'Which database should we use' not in dump and 'Choosing storage for sync' not in dump


def test_sharer_can_purge_from_the_connector_even_after_an_unshare(client, model):
    wid = team(client)
    auth, conversation, _ = shared_codex(client, wid)
    cid = conversation['id']
    configure(client, wid)
    client.post(f'/conversations/{cid}/summary')
    question(wid, [cid], 'used-it')
    question(wid, ['another'], 'did-not')
    other, _ = device(client, wid, headers=PEER)
    read_only, _ = device(client, wid, can_capture=False)
    refused = client.delete(f'/sync/conversations/{cid}', headers=other)
    assert refused.status_code == 404 and refused.json()['detail'] == NOT_YOURS
    assert client.delete(f'/sync/conversations/{cid}', headers=read_only).status_code == 403
    assert client.delete(f'/sync/conversations/{cid}').status_code == 403  # A person uses the website route.
    client.patch(f'/conversations/{cid}', json={'state': 'detached'})
    # As on a live server, another open connection stops SQLite tidying the WAL on close.
    other_connection = sqlite3.connect(db.DB_PATH)
    other_connection.execute('SELECT 1 FROM workspaces').fetchone()
    response = client.delete(f'/sync/conversations/{cid}', headers=auth)
    assert response.status_code == 200 and response.json() == {'id': cid, 'status': 'deleted'}
    assert question_ids() == {'did-not'} and client.get('/sync/conversations', headers=auth).json() == []
    with db.connect() as connection:
        dump = '\n'.join(connection.iterdump())
    assert 'Which database should we use' not in dump and 'Choosing storage for sync' not in dump
    assert not disk_contains('Which database should we use') and not disk_contains('Choosing storage for sync')
    other_connection.close()
    for attempt in (client.delete(f'/sync/conversations/{cid}', headers=auth), client.post(f'/sync/conversations/{cid}/heartbeat', json={}, headers=auth),
                    client.get(f'/sync/conversations/{cid}/manifest', headers=auth), upload(client, auth, cid, [])):
        assert attempt.status_code == 404 and attempt.json()['detail'] == NOT_YOURS


def test_digest_of_a_deleted_chat_does_not_stay_in_memory(client):
    wid = team(client)
    auth, conversation, _ = shared_codex(client, wid)
    cid = conversation['id']
    client.get(f'/conversations/{cid}/summary')
    assert cid in summaries._DIGEST_CACHE
    client.delete(f'/sync/conversations/{cid}', headers=auth)
    assert cid not in summaries._DIGEST_CACHE


def test_unshared_list_shows_your_own_or_everything_to_the_project_owner(client):
    wid = team(client)
    auth, _ = device(client, wid)
    peer_auth, _ = device(client, wid, headers=PEER)
    mine = share(client, auth, external='mine')['id']
    theirs = share(client, peer_auth, external='theirs')['id']
    visible = share(client, peer_auth, external='still-shared')['id']
    for cid in (mine, theirs):
        client.patch(f'/conversations/{cid}', json={'state': 'detached'})
    owner_view = client.get(f'/workspaces/{wid}/conversations/unshared').json()
    assert {row['id'] for row in owner_view} == {mine, theirs} and visible not in {row['id'] for row in owner_view}
    peer_view = client.get(f'/workspaces/{wid}/conversations/unshared', headers=PEER).json()
    assert [row['id'] for row in peer_view] == [theirs] and peer_view[0]['owner_name'] == 'Weiwei Wu' and peer_view[0]['state'] == 'detached'
    assert 'source_locator' not in peer_view[0]
    other = workspace(client)
    assert client.get(f'/workspaces/{other}/conversations/unshared', headers=PEER).status_code == 403
    assert client.get(f'/workspaces/{other}/conversations/unshared').json() == []
    # Website deletion works from this list: the sharer and the project owner, nobody else.
    assert client.delete(f'/conversations/{mine}', headers=PEER).status_code == 403
    assert client.delete(f'/conversations/{theirs}', headers=PEER).status_code == 200
    assert client.delete(f'/conversations/{mine}').status_code == 200
    assert client.get(f'/workspaces/{wid}/conversations/unshared').json() == []


def test_one_origin_serves_the_api_under_a_prefix_and_limits_upload_size(client):
    assert client.get('/api/health').json()['status'] == 'ok' and client.get('/health').status_code == 200
    wid = workspace(client)
    assert client.get(f'/api/workspaces/{wid}/conversations').json() == []
    assert client.post('/api/auth/logout', headers={'Content-Length': '999999999'}).status_code == 413


def chunked(total, size=1024 * 1024):
    for _ in range(total // size):
        yield b'x' * size


@pytest.mark.parametrize('path', ['/auth/login', '/api/auth/login', '/auth/register', '/api/auth/demo-session'])
def test_sign_in_routes_refuse_large_bodies_with_or_without_a_declared_length(client, path):
    assert client.post(path, content=chunked(20 * 1024 * 1024)).status_code == 413
    assert client.post(path, content=b'x' * (main.MAX_AUTH_REQUEST_BYTES + 1)).status_code == 413
    assert client.post(path, content=b'x' * main.MAX_AUTH_REQUEST_BYTES).status_code in (404, 422)


def test_other_routes_keep_the_larger_limit_and_chunked_bodies_reach_them_intact(client):
    assert client.post('/workspaces', content=chunked(17 * 1024 * 1024)).status_code == 413
    assert client.post('/api/workspaces', content=chunked(17 * 1024 * 1024)).status_code == 413
    body = json.dumps({'name': 'Chunked', 'description': 'd' * 900}).encode()
    pieces = (body[start:start + 100] for start in range(0, len(body), 100))
    response = client.post('/api/workspaces', content=pieces, headers={'Content-Type': 'application/json'})
    assert response.status_code == 201 and response.json()['name'] == 'Chunked'
    assert client.patch('/workspaces', content=chunked(17 * 1024 * 1024)).status_code == 413
    # A real route's own answer: this route is not behind the website, which a checkout may not have built.
    gone = client.delete('/conversations/x')
    assert gone.status_code == 404 and gone.json()['detail'] == 'This conversation is no longer shared with this project.'


class Exchange:
    """Drives the gateway with exact ASGI messages, which a test client can't produce."""

    def __init__(self, messages, path='/auth/login', method='POST', headers=()):
        self.messages, self.reads, self.sent, self.seen_by_app = list(messages), 0, [], None
        self.scope = {'type': 'http', 'method': method, 'path': path, 'headers': list(headers)}

    async def receive(self):
        self.reads += 1
        return self.messages.pop(0)

    async def send(self, message):
        self.sent.append(message)

    async def app(self, scope, receive, send):
        self.seen_by_app = [await receive()]
        if self.messages:
            self.seen_by_app.append(await receive())
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send({'type': 'http.response.body', 'body': b'done'})

    def run(self):
        asyncio.run(main.Gateway(self.app)(self.scope, self.receive, self.send))
        return self


def part(body, more=True):
    return {'type': 'http.request', 'body': body, 'more_body': more}


def test_gateway_stops_reading_as_soon_as_the_limit_is_passed():
    over = main.MAX_AUTH_REQUEST_BYTES // 2 + 1
    exchange = Exchange([part(b'x' * over)] * 50).run()
    assert exchange.reads == 2 and exchange.seen_by_app is None and exchange.sent[0]['status'] == 413


def test_gateway_replays_the_whole_body_then_still_reports_a_disconnect():
    exchange = Exchange([part(b'ab'), part(b''), part(b'cd', more=False), {'type': 'http.disconnect'}]).run()
    assert exchange.seen_by_app == [part(b'abcd', more=False), {'type': 'http.disconnect'}]
    assert exchange.sent[0]['status'] == 200


def test_gateway_never_hands_a_partial_body_to_a_route_when_the_client_leaves():
    exchange = Exchange([part(b'{"email":'), {'type': 'http.disconnect'}]).run()
    assert exchange.seen_by_app is None and exchange.sent == []


def test_gateway_does_not_read_a_get_body():
    exchange = Exchange([{'type': 'http.request', 'body': b'', 'more_body': False}], path='/health', method='GET').run()
    assert exchange.reads == 1 and exchange.seen_by_app == [{'type': 'http.request', 'body': b'', 'more_body': False}]


ROUTE = '/workspaces'
OVER_ANONYMOUS_LIMIT = main.MAX_AUTH_REQUEST_BYTES + 1


def closes_connection(exchange):
    return (b'connection', b'close') in exchange.sent[0]['headers']


def test_a_declared_large_body_without_a_credential_is_refused_before_any_of_it_is_read():
    exchange = Exchange([part(b'x')] * 5, ROUTE, headers=[(b'content-length', b'15999999')]).run()
    assert exchange.reads == 0 and exchange.seen_by_app is None and exchange.sent[0]['status'] == 401 and closes_connection(exchange)


def test_a_chunked_body_without_a_credential_is_cut_off_at_the_anonymous_limit():
    half = main.MAX_AUTH_REQUEST_BYTES // 2 + 1
    exchange = Exchange([part(b'[{},' * (half // 4))] * 500, ROUTE).run()
    assert exchange.reads <= 3 and exchange.seen_by_app is None and exchange.sent[0]['status'] == 401


def test_a_body_that_ends_just_past_the_anonymous_limit_never_reaches_a_route_without_a_credential():
    exchange = Exchange([part(b'x' * OVER_ANONYMOUS_LIMIT, more=False)], ROUTE).run()
    assert exchange.seen_by_app is None and exchange.sent[0]['status'] == 401


def test_a_small_anonymous_body_still_gets_the_routes_own_answer_without_a_database_lookup(monkeypatch):
    monkeypatch.setattr(main, 'authenticate', lambda credentials: pytest.fail('A small body costs no credential check'))
    assert Exchange([part(b'{}', more=False)], ROUTE).run().seen_by_app == [part(b'{}', more=False)]


def test_a_wrong_credential_is_refused_at_the_limit_and_a_real_one_can_send_a_large_batch(client):
    wid = team(client)
    wrong = client.post(ROUTE, content=b'[{},' * 100000, headers={'Authorization': 'Bearer not-a-credential'})
    assert wrong.status_code == 401 and wrong.json()['detail'] == 'Credential is invalid or revoked'
    auth, _ = device(client, wid)
    conversation = share(client, auth)
    big = {'external_id': 'big', 'kind': 'message', 'role': 'user', 'content': 'y' * 200_000}
    assert upload(client, auth, conversation['id'], [big]).status_code == 200


def test_a_paused_credential_gets_the_same_answer_for_a_large_batch_as_for_a_small_one(client):
    wid = team(client)
    auth, connection = device(client, wid)
    conversation = share(client, auth)
    client.patch(f"/connections/{connection['id']}", json={'state': 'paused'})
    small = upload(client, auth, conversation['id'], [{'external_id': 'a', 'kind': 'message', 'role': 'user', 'content': 'y'}])
    large = upload(client, auth, conversation['id'], [{'external_id': 'b', 'kind': 'message', 'role': 'user', 'content': 'y' * 200_000}])
    assert small.status_code == large.status_code == 403 and small.json() == large.json()


def test_memory_held_by_requests_in_flight_is_capped_and_given_back():
    during = []

    class Measured(Exchange):
        async def app(self, scope, receive, send):
            during.append(gateway.buffered)
            await super().app(scope, receive, send)

    exchange = Measured([part(b'abc', more=False)])
    gateway = main.Gateway(exchange.app)
    asyncio.run(gateway(exchange.scope, exchange.receive, exchange.send))
    assert during == [3] and gateway.buffered == 0 and exchange.sent[0]['status'] == 200

    full = Exchange([part(b'abc', more=False)])
    gateway = main.Gateway(full.app)
    gateway.buffered = main.MAX_BUFFERED_BYTES - 2
    asyncio.run(gateway(full.scope, full.receive, full.send))
    assert full.seen_by_app is None and full.sent[0]['status'] == 503 and gateway.buffered == main.MAX_BUFFERED_BYTES - 2

    broken = Exchange([part(b'abc', more=False)])

    async def fails(scope, receive, send):
        raise ValueError('a route can fail')

    gateway = main.Gateway(fails)
    with pytest.raises(ValueError):
        asyncio.run(gateway(broken.scope, broken.receive, broken.send))
    assert gateway.buffered == 0


def test_a_body_that_stops_arriving_is_cut_off(monkeypatch):
    monkeypatch.setattr(main, 'ANONYMOUS_BODY_SECONDS', 0.05)

    class Stalled(Exchange):
        async def receive(self):
            self.reads += 1
            if self.reads > 1:
                await asyncio.sleep(3600)
            return part(b'x')

    exchange = Stalled([]).run()
    assert exchange.sent[0]['status'] == 408 and exchange.seen_by_app is None and closes_connection(exchange)


def test_demo_mode_answers_only_on_this_computer_whatever_the_host_header_says(client):
    with TestClient(main.app, client=('203.0.113.9', 5555)) as remote:
        assert remote.post('/auth/demo-session', json={'user_id': 'sophia'}, headers={'Host': '127.0.0.1'}).status_code == 403
        assert remote.get('/api/health', headers={'Host': '127.0.0.1'}).status_code == 403
    with TestClient(main.app, client=('127.0.0.1', 5555)) as local:
        assert local.post('/auth/demo-session', json={'user_id': 'sophia'}).status_code == 200


def test_a_typo_in_the_auth_setting_stops_the_server_instead_of_opening_demo_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'typo.db'))
    monkeypatch.setenv('COFORGE_AUTH', 'acounts')
    with pytest.raises(RuntimeError, match='COFORGE_AUTH'):
        with TestClient(main.app):
            pass


def test_demo_identities_ignore_wider_allowed_hosts(monkeypatch):
    monkeypatch.setenv('COFORGE_ALLOWED_HOSTS', 'team.example.com')
    assert 'team.example.com' not in main.allowed_hosts()
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    assert 'team.example.com' in main.allowed_hosts()


def test_a_project_owner_can_pause_a_teammates_computer_but_only_its_owner_can_resume_it(client):
    wid = team(client)
    auth, connection = device(client, wid, headers=PEER)
    path = f"/connections/{connection['id']}"
    conversation = share(client, auth)
    assert client.patch(path, json={'state': 'paused'}, headers=PEER).json()['state'] == 'paused'
    blocked = {'external_id': 'during-pause', 'kind': 'message', 'role': 'user', 'content': 'written during the pause'}
    assert upload(client, auth, conversation['id'], [blocked]).status_code == 403

    refused = client.patch(path, json={'state': 'active'})
    assert refused.status_code == 403 and 'who connected this computer' in refused.json()['detail']
    assert upload(client, auth, conversation['id'], [blocked]).status_code == 403

    assert client.patch(path, json={'state': 'active'}, headers=PEER).json()['state'] == 'active'
    assert upload(client, auth, conversation['id'], [blocked]).status_code == 200
    assert client.patch(path, json={'state': 'paused'}).json()['state'] == 'paused'  # Anyone with authority may stop it.
    assert client.patch(path, json={'state': 'revoked'}).json()['state'] == 'revoked'
    assert client.patch(path, json={'state': 'active'}).status_code == 409


def test_a_new_credential_has_no_scope_it_was_not_given(client):
    wid = team(client)
    auth, connection = device(client, wid, can_capture=True, can_read_history=False)
    assert connection['read_context'] is False
    assert client.get('/agent/context', headers=auth).status_code == 403
    granted, connection = device(client, wid, read_context=True)
    assert connection['read_context'] is True and client.get('/agent/context', headers=granted).status_code == 200


def stored_bytes():
    found = b''
    for path in glob.glob(db.DB_PATH + '*'):
        with open(path, 'rb') as handle:
            found += handle.read()
    return found


def test_deleting_a_chat_removes_old_versions_of_rewritten_events_from_the_file(client):
    wid = team(client)
    auth, _ = device(client, wid)
    leak = share(client, auth, external='leak')['id']
    secret = {'external_id': 'long', 'kind': 'tool_result', 'role': 'tool', 'tool_name': 'Bash', 'content': 'l' * 18000 + ' SYNTHETIC-OLD-VERSION ' + 'l' * 2000}
    assert upload(client, auth, leak, [secret]).status_code == 200
    assert upload(client, auth, leak, [{**secret, 'content': 'rewritten'}]).status_code == 200
    assert client.delete(f'/sync/conversations/{leak}', headers=auth).status_code == 200
    assert client.get(f'/conversations/{leak}').status_code == 404
    assert b'SYNTHETIC-OLD-VERSION' not in stored_bytes()


@pytest.mark.parametrize('seed', [4, 8, 13, 14, 15])
def test_deleting_leaves_no_text_on_pages_shared_with_other_chats(client, seed):
    # The histories that left text behind when only the delete itself used secure delete.
    random.seed(seed)
    wid = team(client)
    auth, _ = device(client, wid)
    keep, leak = share(client, auth, external='keep')['id'], share(client, auth, external='leak')['id']
    kept = leaked = 0

    def size():
        return random.choice([60, 120, 300, 600, 1500, 3000, 6000, 12000])

    for _ in range(8):
        kept_events, leaked_events = [], []
        for _ in range(random.randint(3, 25)):
            kept += 1
            kept_events.append({'external_id': f'k{kept}', 'ordinal': kept, 'kind': 'message', 'role': 'user', 'content': 'kept ' + 'k' * size()})
        for _ in range(random.randint(3, 25)):
            leaked += 1
            leaked_events.append({'external_id': f'l{leaked}', 'ordinal': leaked, 'kind': 'tool_result', 'role': 'tool', 'tool_name': 'Bash', 'content': f'SYNTHLEAK{leaked:04d}X ' + 'l' * size()})
        assert upload(client, auth, keep, kept_events).status_code == 200
        assert upload(client, auth, leak, leaked_events).status_code == 200
        rewrites = random.sample(range(1, leaked + 1), min(4, leaked))
        assert upload(client, auth, leak, [{'external_id': f'l{t}', 'ordinal': t, 'kind': 'tool_result', 'role': 'tool', 'tool_name': 'Bash', 'content': f'rewritten {t} ' + 'r' * size()} for t in rewrites]).status_code == 200
    assert client.delete(f'/sync/conversations/{leak}', headers=auth).status_code == 200
    data = stored_bytes()
    assert b'SYNTHLEAK' not in data and b'rewritten ' not in data
    assert client.get(f'/conversations/{keep}?limit=1').json()['event_count'] == kept  # The other chat is intact.


def test_a_rewritten_event_leaves_no_old_version_even_before_any_delete(client):
    wid = team(client)
    auth, _ = device(client, wid)
    cid = share(client, auth)['id']
    event = {'external_id': 'e', 'kind': 'tool_result', 'role': 'tool', 'tool_name': 'Bash', 'content': 'l' * 18000 + ' SYNTHETIC-MISSED-BY-AN-OLD-RULE ' + 'l' * 2000}
    assert upload(client, auth, cid, [event]).status_code == 200
    assert upload(client, auth, cid, [{**event, 'content': 'now redacted'}]).status_code == 200
    # Only the write-ahead log is flushed here, so nothing has rewritten the file itself.
    connection = sqlite3.connect(db.DB_PATH)
    connection.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
    connection.close()
    assert b'SYNTHETIC-MISSED-BY-AN-OLD-RULE' not in stored_bytes()


def test_deleting_gives_the_free_space_back_rather_than_leaving_it_in_the_file(client):
    wid = team(client)
    auth, _ = device(client, wid)
    cid = share(client, auth)['id']
    events = [{'external_id': f'e{i}', 'kind': 'message', 'role': 'user', 'content': f'{i} ' + 'x' * 20000} for i in range(1, 101)]
    assert upload(client, auth, cid, events).status_code == 200
    db.checkpoint()
    before = os.path.getsize(db.DB_PATH)
    assert client.delete(f'/sync/conversations/{cid}', headers=auth).status_code == 200
    assert os.path.getsize(db.DB_PATH) < before / 2


def test_the_database_is_private_to_the_account_running_the_server(client):
    for suffix in ('', '-wal', '-shm'):
        if os.path.exists(db.DB_PATH + suffix):
            assert stat.S_IMODE(os.stat(db.DB_PATH + suffix).st_mode) == 0o600, suffix


CODEX_TOOLS = [
    {'type': 'session_meta', 'payload': {'id': 'failing'}},
    *[record for call, name, output in (
        ('k1', 'exec_command', 'Chunk ID: abc\nWall time: 0.1 seconds\nProcess exited with code 1\nOriginal token count: 3\nOutput:\nAssertionError: boom'),
        ('k2', 'exec', 'Script failed\nWall time: 0.1 seconds\nOutput:\nTraceback'),
        ('k3', 'apply_patch', 'apply_patch verification failed: Failed to find expected lines'),
        ('k4', 'apply_patch', 'Exit code: 1\nWall time: 0 seconds\nOutput:\nrejected'),
        ('k5', 'shell', '{"output":"bad","metadata":{"exit_code":2,"duration_seconds":0.1}}'),
    ) for record in (
        {'type': 'response_item', 'payload': {'id': 'c-' + call, 'type': 'custom_tool_call' if name == 'apply_patch' else 'function_call', 'name': name, 'call_id': call,
                                              **({'input': f'*** Begin Patch\n*** Update File: src/{call}.py\n*** End Patch'} if name == 'apply_patch' else {'arguments': '{"cmd": "make test"}'})}},
        {'type': 'response_item', 'payload': {'id': 'o-' + call, 'type': 'function_call_output', 'call_id': call, 'output': output}},
    )],
]
CODEX_FINE = [
    'Chunk ID: abc\nWall time: 0.1 seconds\nProcess exited with code 0\nOutput:\nThe word Script failed and Exit code: 1 appear in this output',
    'Script completed\nWall time: 0 seconds\nOutput:\nok',
    'Exit code: 0\nWall time: 0 seconds\nOutput:\nSuccess. Updated the following files:',
    'A log line\nProcess exited with code 1\nfrom some other program that the tool merely printed',
    '{"output":"fine","metadata":{"exit_code":0,"duration_seconds":0.1}}',
    '{"output": not json',
    'plain text',
]


def test_digest_counts_codex_failures_and_lists_only_edits_that_did_not_fail(client):
    wid = team(client)
    auth, _ = device(client, wid)
    cid = share(client, auth, external='failing')['id']
    events = sources.parse_events(CODEX_TOOLS, 'codex')
    assert upload(client, auth, cid, events).status_code == 200
    digest = client.get(f'/conversations/{cid}/summary').json()['digest']
    assert digest['errors_total'] == 5 and digest['files_edited'] == 0 and digest['files_total'] == 2
    assert all(entry['failed'] == entry['count'] for entry in digest['files'])
    with db.connect() as connection:
        conversation = connection.execute('SELECT * FROM conversations WHERE id=?', (cid,)).fetchone()
        assert sum(event['kind'] == 'tool_result' for event in summaries.excerpts(connection, conversation)[0]) == 5


def test_codex_output_that_only_mentions_a_failure_is_not_one():
    records = [{'type': 'response_item', 'payload': {'id': f'o{i}', 'type': 'function_call_output', 'call_id': f'c{i}', 'output': text}} for i, text in enumerate(CODEX_FINE)]
    assert [event['meta'] for event in sources.parse_events(records, 'codex')] == [{}] * len(CODEX_FINE)


def test_digest_does_not_count_a_file_as_edited_when_its_claude_edit_failed(client):
    wid = team(client)
    auth, _ = device(client, wid)
    cid = share(client, auth, external='session-1', provider='claude')['id']
    records = [
        {'type': 'assistant', 'uuid': 'a1', 'message': {'content': [{'type': 'tool_use', 'id': 't1', 'name': 'Edit', 'input': {'file_path': '/work/only_failed.py'}}]}},
        {'type': 'user', 'uuid': 'u1', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'is_error': True, 'content': 'String not found'}]}},
        {'type': 'assistant', 'uuid': 'a2', 'message': {'content': [{'type': 'tool_use', 'id': 't2', 'name': 'Edit', 'input': {'file_path': '/work/edited.py'}}]}},
        {'type': 'user', 'uuid': 'u2', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't2', 'content': 'Done'}]}},
    ]
    assert upload(client, auth, cid, sources.parse_events(records, 'claude')).status_code == 200
    digest = client.get(f'/conversations/{cid}/summary').json()['digest']
    assert digest['files_edited'] == 1 and digest['files_total'] == 2 and digest['errors_total'] == 1
    assert {entry['path']: entry['failed'] for entry in digest['files']} == {'/work/edited.py': 0, '/work/only_failed.py': 1}


def test_a_summary_with_no_items_says_nothing_in_it_was_checked(client):
    wid = team(client)
    auth, conversation, _ = shared_codex(client, wid)
    cid = conversation['id']
    published = client.post(f'/agent/conversations/{cid}/summary', json={'summary': {'overview': 'Everyone agreed and all tests pass.', 'status': 'Done.'}}, headers=auth)
    assert published.status_code == 201
    coverage = published.json()['ai']['coverage']
    assert 'nothing in it was checked' in coverage and 'Quotes were checked' not in coverage
    cited = client.post(f'/agent/conversations/{cid}/summary', json={'summary': good_summary()}, headers=auth).json()['ai']['coverage']
    assert 'Quotes were checked against the cited events.' in cited and 'nothing in it was checked' not in cited


def test_labels_a_sharer_can_set_are_redacted_on_the_server(client):
    wid = team(client)
    token = 'ghp_' + 'a' * 36
    auth, connection = device(client, wid, name=f'Laptop {token}')
    assert token not in connection['name']
    conversation = share(client, auth, project=f'folder-{token}')
    assert token not in conversation['project_label']
    assert token not in client.patch(f"/conversations/{conversation['id']}", json={'title': f'Title {token}'}).json()['title']
    imported = client.post(f'/workspaces/{wid}/conversations/import', json={'title': f'Export {token}', 'export_json': json.dumps([{'role': 'user', 'content': 'hi'}]), 'share_with_project': True})
    assert imported.status_code == 201 and token not in imported.json()['title']
    published = client.post(f"/agent/conversations/{conversation['id']}/summary", json={'summary': {'overview': 'o'}, 'model': f'model-{token}'}, headers=auth)
    assert token not in published.json()['ai']['model']


def test_half_an_emoji_in_an_export_is_stored_instead_of_failing_the_import(client):
    wid = team(client)
    raw = '[{"role":"user","content":"\\ud83d hi","id":"\\ud83d","timestamp":"\\ud83d"}]'
    response = client.post(f'/workspaces/{wid}/conversations/import', json={'title': 'Cut off', 'export_json': raw, 'share_with_project': True})
    assert response.status_code == 201
    assert client.get(f"/conversations/{response.json()['id']}").json()['messages'][0]['content'] == '? hi'


def test_one_future_timestamp_does_not_pin_a_chat_to_the_top_of_the_list(client):
    wid = team(client)
    auth, _ = device(client, wid)
    future = share(client, auth, external='future')['id']
    now = share(client, auth, external='now')['id']
    assert upload(client, auth, future, [{'external_id': 'f', 'kind': 'message', 'role': 'user', 'content': 'a', 'timestamp': '2099-01-01T00:00:00Z'}]).status_code == 200
    assert upload(client, auth, now, [{'external_id': 'n', 'kind': 'message', 'role': 'user', 'content': 'b', 'timestamp': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}]).status_code == 200
    assert [row['id'] for row in client.get(f'/workspaces/{wid}/conversations').json()][0] == now
    assert client.get(f'/conversations/{future}').json()['messages'][0]['timestamp'] == '2099-01-01T00:00:00Z'  # The event itself is untouched.


def test_a_chat_attached_in_demo_mode_stops_reading_host_logs_when_the_database_moves_to_a_team_server(client, tmp_path, monkeypatch):
    from app import conversations
    wid = team(client)
    path = tmp_path / 'host.jsonl'
    path.write_text('')
    with db.connect() as connection:
        connection.execute("INSERT INTO conversations(id,workspace_id,owner_id,provider,external_id,title,source_kind,source_locator,state) VALUES('c','" + wid + "','sophia','codex','x','t','local',?,'watching')", (str(path),))
    called = []
    monkeypatch.setattr(sources, 'read_source', lambda entry: called.append(entry) or [])
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    conversations.sync_one('c', force=True)
    assert called == []


def test_questions_carry_the_askers_name_after_they_leave_the_project(client):
    wid = team(client)
    with db.connect() as connection:
        connection.execute("INSERT INTO questions(id,workspace_id,user_id,request_id,payload_hash,question,answer,citations,scope,provider,model,insufficient_evidence,coverage) VALUES('q',?,'weiwei','r','h','Why?','Because.','[]','[]','openai','m',0,'c')", (wid,))
    assert client.get(f'/workspaces/{wid}/questions').json()[0]['user_name'] == 'Weiwei Wu'


def failed_step_records():
    return [
        {'type': 'session_meta', 'payload': {'id': 'failing'}},
        {'type': 'response_item', 'payload': {'id': 'c1', 'type': 'custom_tool_call', 'name': 'exec', 'call_id': 'k1', 'input': '*** Begin Patch\n*** Update File: src/kept.py\n*** End Patch\nrun tests'}},
        {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {'id': 'step', 'type': 'CommandExecution', 'status': 'failed', 'exit_code': 1, 'command': 'pytest -q'}}},
        {'type': 'response_item', 'payload': {'id': 'o1', 'type': 'custom_tool_call_output', 'call_id': 'k1', 'output': 'Script completed\nWall time: 1 seconds\nOutput:\nsee above'}},
    ]


def test_the_digest_counts_a_failed_step_and_names_it_without_calling_the_scripts_edit_failed(client):
    wid = team(client)
    auth, _ = device(client, wid)
    cid = share(client, auth, external='failing')['id']
    assert upload(client, auth, cid, sources.parse_events(failed_step_records(), 'codex')).status_code == 200
    digest = client.get(f'/conversations/{cid}/summary').json()['digest']
    assert digest['errors_total'] == 1 and digest['errors'][0]['text'] == 'Command exited 1: pytest -q'
    assert digest['files_edited'] == 1 and digest['files'][0]['failed'] == 0
    stored = client.get(f'/conversations/{cid}?kinds=all').json()['messages']
    assert next(event for event in stored if event['kind'] == 'tool_result')['meta']['failed_inside'] == 'Command exited 1: pytest -q'
    with db.connect() as connection:
        conversation = connection.execute('SELECT * FROM conversations WHERE id=?', (cid,)).fetchone()
        failure = next(event for event in summaries.excerpts(connection, conversation)[0] if event['kind'] == 'tool_result')
    assert failure['failed_inside'] == 'Command exited 1: pytest -q'


def test_a_computer_that_lost_its_copy_does_not_flip_a_chat_another_computer_is_syncing(client):
    wid = team(client)
    syncing, _ = device(client, wid)
    lost, _ = device(client, wid, name='Other laptop')
    conversation = share(client, syncing)
    cid = conversation['id']
    assert upload(client, syncing, cid, sources.parse_events(codex_records(), 'codex')).status_code == 200
    before = client.get(f'/workspaces/{wid}/conversations').json()[0]
    answer = client.post(f'/sync/conversations/{cid}/heartbeat', json={'status': 'unavailable'}, headers=lost).json()
    after = client.get(f'/workspaces/{wid}/conversations').json()[0]
    assert answer['state'] == 'watching' and after['state'] == 'watching' and after['error'] is None
    assert after['checked_at'] == before['checked_at'], 'Its silence says nothing about the computer doing the syncing'
    # The computer doing the syncing can still say so itself.
    assert client.post(f'/sync/conversations/{cid}/heartbeat', json={'status': 'unavailable'}, headers=syncing).json()['state'] == 'unavailable'


def test_a_summarys_quotes_are_bounded_and_checked_before_the_write_lock(client, monkeypatch):
    wid = team(client)
    auth, conversation, events = shared_codex(client, wid)
    cid = conversation['id']
    long_event = {'external_id': 'long', 'ordinal': 50, 'kind': 'message', 'role': 'assistant', 'content': 'word ' * 50_000}
    assert client.post(f'/sync/conversations/{cid}/events', json={'events': [long_event]}, headers=auth).status_code == 200
    calls = []
    real = history.summaries.verify_summary

    def watching(db, conversation_row, summary):
        calls.append(db.in_transaction)
        return real(db, conversation_row, summary)

    monkeypatch.setattr(history.summaries, 'verify_summary', watching)
    summary = {'overview': 'Long.', 'status': 'Done.', 'goals': [{'text': 'A goal', 'attribution': 'assistant', 'citations': [{'ordinal': 50, 'quote': 'word ' * 40_000}]}]}
    published = client.post(f'/agent/conversations/{cid}/summary', json={'summary': summary}, headers=auth)
    assert published.status_code == 201 and calls == [False]
    assert len(published.json()['ai']['goals'][0]['citations'][0]['quote']) == summaries.MAX_QUOTE_CHARS


def test_a_project_name_and_description_are_redacted(client):
    created = client.post('/workspaces', json={'name': 'Team sk-ant-abcdefghijklmnopqrstuvwx', 'description': 'password=hunter22'}).json()
    assert 'abcdefghijklmnop' not in created['name'] and 'hunter22' not in created['description']
    listed = next(row for row in client.get('/workspaces').json() if row['id'] == created['id'])
    assert listed['name'] == created['name'] and listed['description'] == created['description']


def test_a_paused_computer_is_not_told_its_owner_did_it(client):
    wid = team(client)
    auth, connection = device(client, wid, headers=PEER)
    assert client.patch(f"/connections/{connection['id']}", json={'state': 'paused'}).status_code == 200
    refused = client.post('/agent/check', headers=auth)
    assert refused.status_code == 403 and 'paused by its owner' not in refused.json()['detail'] and 'project owner' in refused.json()['detail']


@pytest.mark.parametrize('path', ['/docs', '/redoc', '/openapi.json', '/api/openapi.json', '/api/docs', '/backlog.json'])
def test_a_team_server_does_not_serve_developer_pages_to_anyone(client, monkeypatch, path):
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    assert client.get(path).status_code == 404


def test_a_demo_server_still_serves_its_api_docs(client):
    assert client.get('/openapi.json').status_code == 200 and client.get('/docs').status_code == 200


def test_a_pathologically_nested_import_gets_the_routes_ordinary_refusal(client):
    wid = workspace(client)
    response = client.post(f'/workspaces/{wid}/conversations/import', json={'title': 'Nested', 'export_json': '[' * 100_000, 'share_with_project': True})
    assert response.status_code == 422


@pytest.mark.parametrize('path', ['/backlog.json/', '//backlog.json', '/./backlog.json', '/x/../backlog.json', '/BACKLOG.JSON', '/Backlog.Html', '/backlog.html/',
                                  '/api/backlog.json/', '/api//backlog.json', '/api/backlog.html/', '/docs/', '/DOCS', '/redoc/', '/openapi.json/'])
def test_a_team_server_does_not_serve_developer_pages_under_another_spelling(monkeypatch, path):
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    reached = []

    async def site(scope, receive, send):
        reached.append(scope['path'])

    sent = []

    async def send(message):
        sent.append(message)

    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    asyncio.run(main.Gateway(site)({'type': 'http', 'method': 'GET', 'path': path, 'headers': [], 'client': ('127.0.0.1', 1)}, receive, send))
    assert reached == [] and sent[0]['status'] == 404


@pytest.mark.parametrize('path', ['/', '/index.html', '/assets/x.js', '/conversations/backlog.json', '/workspaces'])
def test_a_team_server_still_reaches_everything_else(monkeypatch, path):
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    reached = []

    async def site(scope, receive, send):
        reached.append(scope['path'])

    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    asyncio.run(main.Gateway(site)({'type': 'http', 'method': 'GET', 'path': path, 'headers': [], 'client': ('127.0.0.1', 1)}, receive, None))
    assert reached == [path]


def test_a_huge_meta_value_is_cut_before_it_is_redacted(monkeypatch):
    seen = []
    real = sources.redact
    monkeypatch.setattr(sources, 'redact', lambda text: (seen.append(len(text)), real(text))[1])
    cleaned = history.clean_meta({'command': 'mysql ' * 2_500_000, 'files': ['mysql ' * 100_000]})
    assert max(seen) <= 2000 and len(cleaned['command']) == 1000 and len(cleaned['files'][0]) == 500
    assert history.clean_meta({'command': 'password=abcdefghij run'})['command'] == 'password=[REDACTED] run'

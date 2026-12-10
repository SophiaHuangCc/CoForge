"""The website authorizes a source. The device can only fulfill that selection."""

import pytest

from app import db
from test_accounts import founder, project, server
from test_project_context import model, _brief_mock
from test_project_roles import team, promote
from test_workflow import client, workspace


WEIWEI = {'Authorization': 'Bearer local-weiwei-token'}
INSTALLATION = 'a' * 32
CHAT = {'id': 'local-A', 'external_id': 'native-A', 'provider': 'codex',
        'title': 'Demo plan', 'updated_at': '2026-12-10T09:00:00Z'}
PRIVATE_CHAT = {**CHAT, 'id': 'local-B', 'external_id': 'native-B', 'title': 'Unshared idea'}
EVENT = {'external_id': 'turn-1', 'ordinal': 1, 'kind': 'message', 'role': 'user', 'content': 'Share this turn.'}


def headers(token):
    return {'Authorization': 'Bearer ' + token}


def pairing(client, wid, *, account=None, installation=INSTALLATION):
    code = client.post(f'/workspaces/{wid}/agent-pairings', json={'share_device': True},
                       headers=account or {}).json()['code']
    receipt = client.post('/agent/pairings/redeem', json={'code': code, 'device_id': installation})
    receipt.raise_for_status()
    result = receipt.json()
    return headers(result['device_token']), headers(result['token'])


def poll(client, device, **body):
    response = client.post('/device/poll', headers=device, json=body)
    response.raise_for_status()
    return response.json()['shares']


def catalog(client, wid, auth=None):
    response = client.get(f'/workspaces/{wid}/device/chats', headers=auth or {})
    response.raise_for_status()
    assert response.headers['Cache-Control'] == 'no-store'
    return response.json()


def select(client, wid, source, **options):
    return client.post(f'/workspaces/{wid}/device/share',
                       json={'source_id': source, 'share_with_project': True, **options})


def test_titles_are_private_and_capture_and_mcp_are_separate(client):
    wid = workspace(client)
    client.post(f'/workspaces/{wid}/members', json={'user_id': 'weiwei'}).raise_for_status()
    device, assistant = pairing(client, wid)
    device_scopes = client.post('/agent/check', headers=device).json()
    assert device_scopes['can_share_selected_chats'] and not device_scopes['can_capture']
    assert not client.post('/agent/check', headers=assistant).json()['can_share_selected_chats']
    listed = client.get(f'/workspaces/{wid}/connections').json()
    assert [r['id'] for r in listed if r['can_share_selected_chats']] == [device_scopes['connection_id']]
    assert poll(client, device, items=[CHAT, PRIVATE_CHAT]) == []
    my_catalog = catalog(client, wid)
    assert my_catalog['connected'] and {c['title'] for c in my_catalog['items']} == {'Demo plan', 'Unshared idea'}
    assert catalog(client, wid, WEIWEI)['items'] == []
    assert client.post(f'/workspaces/{wid}/device/share', headers=WEIWEI, json={
        'source_id': my_catalog['items'][0]['id'], 'share_with_project': True}).status_code == 404
    assert client.get(f'/workspaces/{wid}/conversations', headers=WEIWEI).json() == []
    assert client.get(f'/workspaces/{wid}/device/chats', headers=assistant).status_code == 403
    for credential in (assistant, WEIWEI):
        assert client.post('/device/poll', headers=credential, json={}).status_code == 403
    for route in ('/sync/conversations', '/agent/history/export', '/agent/context'):
        assert client.get(route, headers=device).status_code == 403
    assert client.post('/device/poll', headers=device, json={'items': [{**CHAT, 'content': 'secret'}]}).status_code == 422
    assert client.post('/device/poll', headers=device, json={'items': [{**CHAT, 'external_id': '/local/path'}]}).status_code == 422
    assert client.post('/device/poll', headers=device, json={'items': [CHAT, CHAT]}).status_code == 422
    assert client.post('/device/shares/not-selected/events?version=1', headers=device,
                       json={'events': [EVENT]}).status_code == 404
    assert poll(client, device, items=[]) == [] and catalog(client, wid)['items'] == []
    readonly = client.post(f'/workspaces/{wid}/agent-pairings').json()['code']
    assert client.post('/agent/pairings/redeem', json={'code': readonly, 'device_id': INSTALLATION}).status_code == 403
    assert 'device_token' not in client.post('/agent/pairings/redeem', json={'code': readonly}).json()


def test_selected_snapshot_retry_pause_resume_revoke_and_delete(client):
    wid = workspace(client)
    device, assistant = pairing(client, wid)
    poll(client, device, items=[CHAT, PRIVATE_CHAT])
    source = next(c['id'] for c in catalog(client, wid)['items'] if c['title'] == CHAT['title'])
    shared = select(client, wid, source, auto_sync=False).json()
    cid = shared['id']
    assert shared['sync_pending'] and shared['synced_at'] is None and 'device_source_id' not in shared
    job, = poll(client, device)
    assert (job['source_id'], job['manual'], job['conversation_id']) == (CHAT['id'], True, cid)
    url = f'/device/shares/{cid}'
    params = {'version': job['version']}
    other, _ = pairing(client, wid, installation='b' * 32)
    assert client.get(url + '/manifest', headers=other, params=params).status_code == 404
    assert client.get(url + '/manifest', headers=device, params=params).json()['events'] == {}
    for changed in (True, False):
        stored = client.post(url + '/events', headers=device, params=params, json={'events': [EVENT], 'event_total': 1}).json()
        assert stored['changed'] is changed and stored['event_count'] == 1
    for _ in range(2):
        client.post(url + '/complete', headers=device, params=params, json={'status': 'ok', 'event_total': 1}).raise_for_status()
    assert poll(client, device) == []
    assert client.post(url + '/events', headers=device, params=params, json={'events': [EVENT]}).status_code == 409
    finished = client.get(f'/conversations/{cid}').json()
    assert not finished['sync_pending'] and finished['synced_at'] and finished['state'] == 'paused'
    assert 'Share this turn.' in client.get('/agent/history/export', headers=assistant).text
    assert 'Unshared idea' not in client.get('/agent/history/export', headers=assistant).text
    # A manual action after the snapshot still targets the selected source only.
    assert select(client, wid, cid, expected_share_id=cid).json()['id'] == cid
    job, = poll(client, device)
    assert job['version'] > params['version']
    client.patch(f'/conversations/{cid}', json={'state': 'paused'}).raise_for_status()
    assert poll(client, device) == []
    assert client.post(url + '/complete', headers=device, params={'version': job['version']},
                       json={'status': 'ok'}).status_code == 409
    client.patch(f'/conversations/{cid}', json={'state': 'watching'}).raise_for_status()
    newjob, = poll(client, device)
    client.post(url + '/complete', headers=device, params={'version': newjob['version']}, json={'status': 'ok'}).raise_for_status()
    assert poll(client, device)[0]['manual'] is False
    client.delete(f'/conversations/{cid}').raise_for_status()
    assert poll(client, device) == []
    assert client.get(url + '/manifest', headers=device, params={'version': newjob['version']}).status_code == 404
    read_id = client.post('/agent/check', headers=assistant).json()['connection_id']
    client.patch(f'/connections/{read_id}', json={'state': 'revoked'}).raise_for_status()
    assert client.post('/device/poll', headers=device, json={}).status_code == 401
    assert client.get('/agent/history/export', headers=assistant).status_code == 401


def test_offline_rotation_and_removed_member_cannot_publish(client):
    wid = workspace(client)
    client.post(f'/workspaces/{wid}/members', json={'user_id': 'weiwei'}).raise_for_status()
    device, assistant = pairing(client, wid, account=WEIWEI)
    poll(client, device, items=[CHAT])
    endpoint = f'/workspaces/{wid}/device/share'
    source = catalog(client, wid, WEIWEI)['items'][0]['id']
    body = {'source_id': source, 'share_with_project': True, 'auto_sync': True}
    cid = client.post(endpoint, json=body, headers=WEIWEI).json()['id']
    with db.connect() as connection:
        connection.execute("UPDATE sharing_devices SET polled_at='2001-01-01T00:00:00Z'")
    offline = catalog(client, wid, WEIWEI)
    assert not offline['connected'] and offline['offline'] and not offline['items']
    assert client.post(endpoint, json=body, headers=WEIWEI).status_code == 409
    # Reuse one installation ID under a different account/project without merging their scopes.
    sibling, _ = pairing(client, wid)
    assert poll(client, sibling) == []
    replacement, new_assistant = pairing(client, wid, account=WEIWEI)
    assert client.post('/device/poll', headers=device, json={}).status_code == 401
    assert client.get('/agent/history/export', headers=assistant).status_code == 401
    jobs = poll(client, replacement, items=[CHAT])
    assert [j['conversation_id'] for j in jobs] == [cid]
    assert client.get('/agent/history/export', headers=new_assistant).status_code == 200
    assert client.patch(f'/conversations/{cid}', json={'state': 'paused'}).status_code == 403
    client.delete(f'/workspaces/{wid}/members/weiwei').raise_for_status()
    assert client.post('/device/poll', headers=replacement, json={}).status_code == 401
    with db.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM sharing_devices WHERE owner_id='weiwei'").fetchone()[0] == 0
    client.delete(f'/workspaces/{wid}').raise_for_status()
    assert client.post('/device/poll', headers=sibling, json={}).status_code == 401
    with db.connect() as connection:
        for table in ('sharing_devices', 'agent_connections', 'conversations', 'agent_pairings'):
            assert connection.execute(f'SELECT COUNT(*) FROM {table} WHERE workspace_id=?', (wid,)).fetchone()[0] == 0
        assert connection.execute('PRAGMA foreign_key_check').fetchall() == []


def test_hosted_account_can_resume_paired_computer_and_delete_project(server):
    owner = founder(server)
    wid = project(server, owner)
    device, assistant = pairing(server, wid, account=owner)
    poll(server, device, items=[CHAT])
    assistant_id = server.post('/agent/check', headers=assistant).json()['connection_id']
    connection = f'/connections/{assistant_id}'
    server.patch(connection, headers=owner, json={'state': 'paused'}).raise_for_status()
    assert server.post('/agent/check', headers=device).status_code == 403
    assert not catalog(server, wid, owner)['items']
    server.patch(connection, headers=owner, json={'state': 'active'}).raise_for_status()
    assert not catalog(server, wid, owner)['connected']
    poll(server, device)  # The running worker only resends the catalog when titles change.
    source, = catalog(server, wid, owner)['items']
    server.post(f'/workspaces/{wid}/device/share', headers=owner, json={
        'source_id': source['id'], 'auto_sync': True, 'share_with_project': True}).raise_for_status()
    job, = poll(server, device)
    params = {'version': job['version']}
    endpoint = '/device/shares/' + job['conversation_id']
    server.post(endpoint + '/events', headers=device, params=params, json={'events': [EVENT]}).raise_for_status()
    server.delete(f'/workspaces/{wid}', headers=owner).raise_for_status()
    assert server.post(endpoint + '/complete', headers=device, params=params, json={'status': 'ok'}).status_code == 401
    assert server.get('/agent/history/export', headers=assistant).status_code == 401
    assert server.get('/me', headers=owner).status_code == 200
    with db.connect() as connection:
        for table in ('sharing_devices', 'conversations', 'conversation_messages', 'agent_connections', 'chat_activity_days'):
            assert connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0


@pytest.mark.parametrize('moderator', ['admin', 'creator'])
def test_removing_chats_keeps_device_and_other_chats_syncing(team, model, moderator):
    site, wid, accounts = team
    promote(site, wid, accounts)
    sharer, peer = accounts['member'], accounts['second-admin']  # second-admin is an ordinary member here.
    device, assistant = pairing(site, wid, account=sharer)
    project_url = f'/workspaces/{wid}'
    entries = [{**CHAT, 'id': key, 'external_id': f'native-{key}', 'title': f'Synthetic chat {key}'}
               for key in ('A', 'B', 'C')]
    assert poll(site, device, items=entries) == []
    choices = {item['external_id']: item['id'] for item in catalog(site, wid, sharer)['items']}
    ids = {}
    for entry in entries:
        receipt = site.post(project_url + '/device/share', headers=sharer, json={
            'source_id': choices[entry['external_id']], 'share_with_project': True, 'auto_sync': True})
        receipt.raise_for_status()
        ids[entry['id']] = receipt.json()['id']
    versions = {job['conversation_id']: job['version'] for job in poll(site, device)}

    def send_turn(cid, text, ordinal=1):
        return site.post(f'/device/shares/{cid}/events', headers=device, params={'version': versions[cid]},
                         json={'events': [{**EVENT, 'external_id': f'turn-{ordinal}', 'ordinal': ordinal, 'content': text}]})

    for key, cid in ids.items():
        send_turn(cid, f'Evidence for {key}.').raise_for_status()
        site.post(f'/device/shares/{cid}/complete', headers=device, params={'version': versions[cid]},
                  json={'status': 'ok'}).raise_for_status()
    a, b, c = ids['A'], ids['B'], ids['C']
    remove = {'state': 'detached'}
    assert site.patch(f'/conversations/{a}', headers=peer, json=remove).status_code == 403
    for cid, actor in ((a, sharer), (b, accounts[moderator])):
        site.patch(f'/conversations/{cid}', headers=actor, json=remove).raise_for_status()
        assert send_turn(cid, 'Late upload.', 2).status_code == 404
        assert site.get(f'/conversations/{cid}', headers=peer).status_code == 404
        assert site.get(f'/agent/conversations/{cid}/summary', headers=assistant).status_code == 404
    assert [(job['conversation_id'], job['version']) for job in poll(site, device)] == [(c, versions[c])]
    send_turn(c, 'Still syncing.', 2).raise_for_status()
    assert site.post('/agent/check', headers=device).json()['can_share_selected_chats']
    assert [row['id'] for row in site.get(project_url + '/conversations', headers=peer).json()] == [c]
    for url, auth in ((project_url + '/history/export', peer), ('/agent/history/export', assistant)):
        history = site.get(url, headers=auth)
        history.raise_for_status()
        assert 'Still syncing.' in history.text and a not in history.text and b not in history.text
        assert 'Evidence for A.' not in history.text and 'Evidence for B.' not in history.text
    _brief_mock(model[1])
    for route in ('brief', 'decisions'):
        if route == 'decisions':
            model[1]['response'] = lambda *_: '{"decisions":[]}'
        report = site.post(f'{project_url}/{route}', headers=peer)
        report.raise_for_status()
        assert [row['id'] for row in report.json()['source_conversations']] == [c]
        assert {event['conversation_id'] for event in model[0][-1]['sources']} == {c}

    # Only the original sharer can explicitly select their private source again.
    choice = {'source_id': choices['native-A'], 'share_with_project': True, 'auto_sync': True}
    assert site.post(project_url + '/device/share', headers=accounts[moderator], json=choice).status_code == 404
    assert site.post(project_url + '/device/share', headers=sharer, json=choice).json()['id'] == a
    assert send_turn(a, 'Obsolete version.', 2).status_code == 409
    jobs = {job['conversation_id']: job['version'] for job in poll(site, device)}
    assert set(jobs) == {a, c} and jobs[a] > versions[a] and jobs[c] == versions[c]

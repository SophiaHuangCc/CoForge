from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier

from app import collaboration, conversation_sources, db
from app.auth import digest
from test_workflow import client, workspace


ANONYMOUS = {'Authorization': ''}
WEIWEI = {'Authorization': 'Bearer local-weiwei-token'}


def issue(client, wid, headers=None):
    response = client.post(f'/workspaces/{wid}/agent-pairings', headers=headers or {})
    assert response.status_code == 201 and response.headers['Cache-Control'] == 'no-store'
    return response.json()


def redeem(client, code):
    return client.post('/api/agent/pairings/redeem', json={'code': code}, headers=ANONYMOUS)


def test_scoped_only_to_member_and_project_and_stored_as_hash(client):
    wid = workspace(client)
    other = workspace(client)
    assert client.post(f'/workspaces/{wid}/agent-pairings', headers=WEIWEI).status_code == 403
    assert client.post(f'/workspaces/{wid}/agent-pairings', headers=ANONYMOUS).status_code == 401
    client.post(f'/workspaces/{wid}/members', json={'user_id': 'weiwei'}).raise_for_status()
    started = datetime.now(timezone.utc)
    issued = issue(client, wid, WEIWEI)
    assert set(issued) == {'code', 'expires_at'}
    expires = datetime.fromisoformat(issued['expires_at'].replace('Z', '+00:00'))
    assert started + timedelta(minutes=10) <= expires <= datetime.now(timezone.utc) + timedelta(minutes=10)
    code = issued['code']
    assert conversation_sources.redact(f'Run setup with {code}') == 'Run setup with [REDACTED CREDENTIAL]'
    with db.connect() as conn:
        assert dict(conn.execute('SELECT * FROM agent_pairings').fetchone()) == {
            'workspace_id': wid, 'user_id': 'weiwei', 'code_hash': digest(code), 'expires_at': issued['expires_at'], 'share_device': 0}
        assert conn.execute('SELECT count(*) FROM agent_connections').fetchone()[0] == 0
    result = redeem(client, code)
    assert result.status_code == 200 and result.headers['Cache-Control'] == 'no-store'
    data = result.json()
    token = data.pop('token')
    assert data == {'workspace_id': wid, 'user_id': 'weiwei', 'workspace_name': 'Test project'}
    headers = {'Authorization': 'Bearer ' + token}
    with db.connect() as conn:
        assert conn.execute('SELECT count(*) FROM agent_pairings').fetchone()[0] == 0
        device = dict(conn.execute('SELECT * FROM agent_connections').fetchone())
        assert device['token_hash'] == digest(token) and token not in str(device)
        assert (device['can_read_history'], device['history_read_only'], device['read_context'], device['can_capture']) == (1, 1, 0, 0)
    check = client.post('/agent/check', headers=headers).json()
    assert check['owner_id'] == 'weiwei' and check['workspace_id'] == wid
    assert check['history_read_only'] and not check['can_publish_summary']
    assert client.get('/agent/conversations', headers=headers).json()['workspace_id'] == wid
    assert client.get('/agent/history/export', headers=headers).status_code == 200
    assert client.get('/agent/context', headers=headers).status_code == 403
    assert client.get('/sync/conversations', headers=headers).status_code == 403
    assert client.post('/agent/updates', headers=headers, json={
        'thread_id': 'x', 'update_id': 'x', 'title': 'test', 'content': 'test'}).status_code == 403
    assert client.post('/agent/conversations/x/summary', headers=headers, json={'summary': {}}).status_code == 403
    assert client.get(f'/workspaces/{other}/members', headers=headers).status_code == 403
    assert client.post(f'/workspaces/{wid}/agent-pairings', headers=headers).status_code == 403
    assert client.get('/client/download', headers=ANONYMOUS).status_code == 401
    assert client.get('/api/client/download', headers=headers).status_code == 200
    client.patch('/connections/' + device['id'], json={'state': 'revoked'}).raise_for_status()
    assert client.get('/client/download', headers=headers).status_code == 401
    assert client.get('/agent/history/export', headers=headers).status_code == 401


def test_only_one_redemption_even_across_concurrent_requests(client):
    wid = workspace(client)
    code = issue(client, wid)['code']
    both = Barrier(2)
    def concurrent_redemption():
        both.wait(timeout=5)
        return redeem(client, code)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [pool.submit(concurrent_redemption) for _ in range(2)]
        results = [r.result() for r in pending]
    assert sorted(r.status_code for r in results) == [200, 403]
    assert all(r.headers['Cache-Control'] == 'no-store' for r in results)
    assert redeem(client, code).status_code == 403
    with db.connect() as conn:
        assert conn.execute('SELECT count(*) FROM agent_connections').fetchone()[0] == 1


def test_expiry_replacement_removal_and_rejoining_invalidate_codes(client):
    wid, other = workspace(client), workspace(client)
    client.post(f'/workspaces/{wid}/members', json={'user_id': 'weiwei'}).raise_for_status()
    expired = issue(client, wid)['code']
    with db.connect() as conn:
        conn.execute("UPDATE agent_pairings SET expires_at='2000-01-01T00:00:00.000000Z'")
    assert redeem(client, expired).status_code == 403
    old = issue(client, wid)['code']
    peer = issue(client, wid, WEIWEI)['code']
    different = issue(client, other)['code']
    replacement = issue(client, wid)['code']
    assert redeem(client, old).status_code == 403
    client.delete(f'/workspaces/{wid}/members/weiwei').raise_for_status()
    client.post(f'/workspaces/{wid}/members', json={'user_id': 'weiwei'}).raise_for_status()
    assert redeem(client, peer).status_code == 403
    client.delete(f'/workspaces/{other}').raise_for_status()
    assert redeem(client, different).status_code == 403
    assert redeem(client, replacement).status_code == 200


def test_public_setup_download_is_fixed_file_and_contains_no_issued_credential(client):
    wid = workspace(client)
    code = issue(client, wid)['code']
    result = client.get('/api/agent/setup.py', headers=ANONYMOUS)
    assert result.status_code == 200 and result.headers['Cache-Control'] == 'no-store'
    assert result.content == (Path(collaboration.CLIENTS) / 'agent_setup.py').read_bytes()
    assert code.encode() not in result.content

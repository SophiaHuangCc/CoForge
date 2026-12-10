"""Project management roles, with synthetic accounts and temporary databases only."""
import concurrent.futures
from contextlib import contextmanager
import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient

from app import accounts, answering, db, main


@pytest.fixture
def team(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'roles.db'))
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    monkeypatch.delenv('COFORGE_SIGNUP_CODE', raising=False)
    monkeypatch.setattr(answering, 'models', lambda provider, key: ['synthetic-model'])
    with TestClient(main.app) as client:
        headers = {}
        with db.connect() as connection:
            for uid in ('creator', 'admin', 'second-admin', 'member', 'outsider'):
                connection.execute('INSERT INTO users(id,name,email,password_hash) VALUES(?,?,?,?)',
                                   (uid, 'Synthetic ' + uid, uid + '@example.test', 'unused-test-password-hash'))
                headers[uid] = {'Authorization': 'Bearer ' + accounts.start_session(connection, uid)}
        created = client.post('/workspaces', headers=headers['creator'], json={'name': 'Synthetic roles project'})
        assert created.status_code == 201, created.text
        wid = created.json()['id']
        with db.connect() as connection:
            for uid in ('admin', 'second-admin', 'member'):
                connection.execute("INSERT INTO memberships VALUES(?,?,'member')", (wid, uid))
        yield client, wid, headers
        answering.forget(wid)


def promote(client, wid, headers, uid='admin'):
    response = client.patch(f'/workspaces/{wid}/members/{uid}', headers=headers['creator'], json={'role': 'admin'})
    assert response.status_code == 200, response.text
    return response


def shared_chat(client, wid, headers):
    device = client.post(f'/workspaces/{wid}/connections', headers=headers, json={
        'name': 'Synthetic computer', 'provider': 'CoForge connector', 'can_capture': True,
    })
    assert device.status_code == 201, device.text
    capture = {'Authorization': 'Bearer ' + device.json()['token']}
    chat = client.post('/sync/conversations', headers=capture, json={
        'provider': 'codex', 'external_id': 'synthetic-chat', 'title': 'Synthetic shared chat', 'share_with_project': True,
    })
    assert chat.status_code == 201, chat.text
    return chat.json()['id'], device.json()['id'], capture


def test_creator_remains_owner_and_only_owner_changes_existing_nonowner_roles(team):
    client, wid, headers = team
    members = {row['user_id']: row['role'] for row in client.get(f'/workspaces/{wid}/members', headers=headers['creator']).json()}
    assert members['creator'] == 'owner'
    assert promote(client, wid, headers).json() == {'user_id': 'admin', 'name': 'Synthetic admin', 'role': 'admin'}
    for actor in ('admin', 'member', 'outsider'):
        assert client.patch(f'/workspaces/{wid}/members/member', headers=headers[actor], json={'role': 'admin'}).status_code == 403
    assert client.patch(f'/workspaces/{wid}/members/creator', headers=headers['creator'], json={'role': 'member'}).status_code == 409
    assert client.patch(f'/workspaces/{wid}/members/admin', headers=headers['creator'], json={'role': 'owner'}).status_code == 422
    assert client.patch(f'/workspaces/{wid}/members/outsider', headers=headers['creator'], json={'role': 'admin'}).status_code == 404
    assert client.patch(f'/workspaces/{wid}/members/admin', headers=headers['creator'], json={'role': 'member'}).json()['role'] == 'member'
    with db.connect() as connection:
        assert connection.execute("SELECT user_id FROM memberships WHERE workspace_id=? AND role='owner'", (wid,)).fetchall()[0]['user_id'] == 'creator'


def test_admin_manages_invitations_and_model_settings_but_loses_access_after_demotion(team):
    client, wid, headers = team
    promote(client, wid, headers)
    invited = client.post(f'/workspaces/{wid}/invites', headers=headers['admin'])
    assert invited.status_code == 201
    assert client.get(f'/workspaces/{wid}/invites', headers=headers['admin']).status_code == 200
    assert client.delete('/invites/' + invited.json()['id'], headers=headers['admin']).status_code == 200
    config = {'provider': 'openai', 'model': 'synthetic-model', 'api_key': 'synthetic-test-key'}
    assert client.put(f'/workspaces/{wid}/answering', headers=headers['member'], json=config).status_code == 403
    assert client.post(f'/workspaces/{wid}/answering/models', headers=headers['admin'], json={
        'provider': config['provider'], 'api_key': config['api_key'],
    }).json() == {'models': ['synthetic-model']}
    assert client.put(f'/workspaces/{wid}/answering', headers=headers['admin'], json=config).status_code == 200
    with db.connect() as connection:
        assert connection.execute('SELECT updated_by FROM answering_settings WHERE workspace_id=?', (wid,)).fetchone()['updated_by'] == 'admin'
        assert config['api_key'] not in '\n'.join(connection.iterdump())
    assert client.delete(f'/workspaces/{wid}/answering', headers=headers['admin']).status_code == 200
    assert client.patch(f'/workspaces/{wid}/members/admin', headers=headers['creator'], json={'role': 'member'}).status_code == 200
    assert client.post(f'/workspaces/{wid}/invites', headers=headers['admin']).status_code == 403
    assert client.put(f'/workspaces/{wid}/answering', headers=headers['admin'], json=config).status_code == 403


def test_admin_removes_members_but_not_owner_or_another_admin_and_owner_can_remove_admin(team):
    client, wid, headers = team
    promote(client, wid, headers)
    promote(client, wid, headers, 'second-admin')
    cid, connection_id, capture = shared_chat(client, wid, headers['member'])
    assert client.delete(f'/workspaces/{wid}/members/creator', headers=headers['admin']).status_code == 409
    assert client.delete(f'/workspaces/{wid}/members/second-admin', headers=headers['admin']).status_code == 403
    assert client.delete(f'/workspaces/{wid}/members/member', headers=headers['member']).status_code == 403
    assert client.delete(f'/workspaces/{wid}/members/member', headers=headers['admin']).status_code == 200
    assert client.get(f'/workspaces/{wid}/conversations', headers=headers['member']).status_code == 403
    assert client.get(f'/conversations/{cid}', headers=headers['creator']).json()['state'] == 'paused'
    assert client.post('/agent/check', headers=capture).status_code == 401
    with db.connect() as connection:
        assert connection.execute('SELECT state FROM agent_connections WHERE id=?', (connection_id,)).fetchone()['state'] == 'revoked'
    assert client.delete(f'/workspaces/{wid}/members/second-admin', headers=headers['creator']).status_code == 200
    assert client.delete(f'/workspaces/{wid}/members/admin', headers=headers['admin']).status_code == 200
    assert client.delete(f'/workspaces/{wid}/members/creator', headers=headers['creator']).status_code == 409


def test_only_chat_owner_controls_auto_sync_while_admin_can_moderate_shares_and_devices(team):
    client, wid, headers = team
    promote(client, wid, headers)
    cid, connection_id, capture = shared_chat(client, wid, headers['member'])
    for state in ('paused', 'watching'):
        for actor in ('creator', 'admin', 'second-admin'):  # project owner, admin, fellow member
            assert client.patch(f'/conversations/{cid}', headers=headers[actor], json={'state': state}).status_code == 403
        changed = client.patch(f'/conversations/{cid}', headers=headers['member'], json={'state': state})
        assert changed.status_code == 200 and changed.json()['state'] == state
    assert client.patch(f'/connections/{connection_id}', headers=headers['admin'], json={'state': 'paused'}).status_code == 200
    assert client.patch(f'/connections/{connection_id}', headers=headers['admin'], json={'state': 'active'}).status_code == 403
    assert client.patch(f'/connections/{connection_id}', headers=headers['member'], json={'state': 'active'}).status_code == 200
    assert client.patch(f'/workspaces/{wid}/members/member', headers=capture, json={'role': 'admin'}).status_code == 403
    assert client.patch(f'/conversations/{cid}', headers=headers['admin'], json={'state': 'detached'}).status_code == 200
    assert [row['id'] for row in client.get(f'/workspaces/{wid}/conversations/unshared', headers=headers['admin']).json()] == [cid]
    assert client.get(f'/workspaces/{wid}/conversations/unshared', headers=headers['second-admin']).json() == []
    assert client.delete(f'/conversations/{cid}', headers=headers['admin']).status_code == 200
    assert client.patch(f'/connections/{connection_id}', headers=headers['admin'], json={'state': 'revoked'}).status_code == 200


@pytest.mark.parametrize('operation', ['invitation after demotion', 'removal after target promotion'])
def test_management_write_rechecks_roles_after_a_concurrent_role_change(team, monkeypatch, operation):
    client, wid, headers = team
    promote(client, wid, headers)
    started = threading.Event()
    original_connect = db.connect

    @contextmanager
    def traced_connect():
        with original_connect() as connection:
            connection.set_trace_callback(lambda statement: started.set() if statement == 'BEGIN IMMEDIATE' else None)
            yield connection

    module = accounts if operation.startswith('invitation') else main
    monkeypatch.setattr(module, 'connect', traced_connect)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        with db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            if operation.startswith('invitation'):
                future = pool.submit(client.post, f'/workspaces/{wid}/invites', headers=headers['admin'])
                target, role = 'admin', 'member'
            else:
                future = pool.submit(client.delete, f'/workspaces/{wid}/members/member', headers=headers['admin'])
                target, role = 'member', 'admin'
            assert started.wait(3), 'The management write must acquire its transaction before checking roles'
            connection.execute('UPDATE memberships SET role=? WHERE workspace_id=? AND user_id=?', (role, wid, target))
        assert future.result(timeout=5).status_code == 403
    with db.connect() as connection:
        assert connection.execute('SELECT role FROM memberships WHERE workspace_id=? AND user_id=?', (wid, target)).fetchone()['role'] == role
        assert connection.execute('SELECT COUNT(*) FROM invites WHERE workspace_id=?', (wid,)).fetchone()[0] == 0


def test_membership_migration_preserves_existing_rows_data_and_foreign_keys_under_concurrent_startup(tmp_path, monkeypatch):
    path = tmp_path / 'legacy.db'
    monkeypatch.setattr(db, 'DB_PATH', str(path))
    with sqlite3.connect(path) as connection:
        connection.executescript("""
          CREATE TABLE workspaces(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT NOT NULL);
          CREATE TABLE memberships(workspace_id TEXT REFERENCES workspaces(id),user_id TEXT,
            role TEXT CHECK(role IN ('owner','member')),PRIMARY KEY(workspace_id,user_id));
          INSERT INTO workspaces VALUES('original','Existing project','Preserved description');
          INSERT INTO memberships VALUES('original','creator','owner');
          INSERT INTO memberships VALUES('original','teammate','member');
          PRAGMA journal_mode=WAL;
          PRAGMA user_version=6;
        """)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: db.initialize(), range(2)))
    with db.connect() as connection:
        assert [tuple(row) for row in connection.execute('SELECT * FROM memberships ORDER BY user_id')] == [
            ('original', 'creator', 'owner'), ('original', 'teammate', 'member'),
        ]
        assert tuple(connection.execute('SELECT * FROM workspaces').fetchone()) == ('original', 'Existing project', 'Preserved description')
        assert connection.execute('PRAGMA foreign_key_check').fetchall() == []
        assert connection.execute('PRAGMA user_version').fetchone()[0] == 9
        connection.execute("UPDATE memberships SET role='admin' WHERE user_id='teammate'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO memberships VALUES('missing-project','outsider','member')")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE memberships SET role='superuser' WHERE user_id='teammate'")
    db.initialize()
    with db.connect() as connection:
        assert connection.execute("SELECT role FROM memberships WHERE user_id='teammate'").fetchone()['role'] == 'admin'

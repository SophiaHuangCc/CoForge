"""Project deletion over synthetic temporary stores; never live data or providers."""
import concurrent.futures
from collections import Counter
from contextlib import contextmanager
import gc
import json
import threading
import weakref

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app import answering, conversations, db, project_admin, summaries, worker
from app.auth import digest
from test_consultation import attach_local, local_file
from test_shared_history import PEER, device, share, upload
from test_workflow import client, submit, workspace


@pytest.fixture
def api(client, monkeypatch):
    monkeypatch.setattr(answering, '_RUNTIME', {})
    monkeypatch.setattr(answering, '_SETTINGS_LOCKS', weakref.WeakValueDictionary())
    monkeypatch.setattr(summaries, '_DIGEST_CACHE', {})
    app = FastAPI()
    app.include_router(project_admin.router)
    with TestClient(app, headers=dict(client.headers), raise_server_exceptions=False) as result:
        yield result


def insert(connection, table, **values):
    connection.execute(f'INSERT INTO {table} ({",".join(values)}) VALUES ({",".join("?" for _ in values)})', tuple(values.values()))


def populated(client, source_path):
    """Cover every project-owned table, including old and currently hidden data."""
    wid = workspace(client)
    ids = {kind: wid + '-' + kind for kind in ('session', 'comment-session', 'knowledge', 'thread', 'comment', 'connection', 'chat')}
    with db.connect() as connection:
        insert(connection, 'agent_connections', id=ids['connection'], workspace_id=wid, owner_id='sophia', name='Synthetic computer', provider='codex', token_hash=digest(wid))
        insert(connection, 'threads', id=ids['thread'], workspace_id=wid, connection_id=ids['connection'], owner_id='sophia', title='Synthetic discussion')
        for sid in (ids['session'], ids['comment-session']):
            insert(connection, 'sessions', id=sid, workspace_id=wid, user_id='sophia', title='Synthetic source', transcript='Decision: Preserve the source.', source='Synthetic fixture')
            insert(connection, 'jobs', session_id=sid)
        insert(connection, 'thread_updates', id=wid+'-update', thread_id=ids['thread'], connection_id=ids['connection'], external_id='update', payload_hash='synthetic', session_id=ids['session'])
        insert(connection, 'comments', id=ids['comment'], thread_id=ids['thread'], user_id='sophia', content='Synthetic comment')
        insert(connection, 'comment_sources', comment_id=ids['comment'], session_id=ids['comment-session'])
        insert(connection, 'knowledge', id=ids['knowledge'], session_id=ids['session'], category='decision', content='Synthetic decision', quote='Preserve the source.')
        insert(connection, 'edits', knowledge_id=ids['knowledge'], user_id='sophia', old_content='Old synthetic decision', new_content='Synthetic decision')
        for state in ('watching', 'paused', 'detached', 'unavailable'):
            cid = ids['chat'] + '-' + state
            insert(connection, 'conversations', id=cid, workspace_id=wid, owner_id='sophia', provider='codex', title='Synthetic chat', source_kind='local', source_locator=str(source_path), state=state)
            for active in (0, 1):
                insert(connection, 'conversation_messages', id=cid+str(active), conversation_id=cid, external_id='event'+str(active), ordinal=active+1, role='user', content='Synthetic shared text', timestamp='', content_hash='synthetic', active=active)
            insert(connection, 'conversation_summaries', id=cid+'-summary', conversation_id=cid, generator='agent', created_by='sophia', source_revision=0, through_ordinal=2, content='{}', coverage='Synthetic coverage')
            summaries._DIGEST_CACHE[cid] = {'source_revision': 0, 'synthetic': True}
        insert(connection, 'answering_settings', workspace_id=wid, provider='openai', model='synthetic-model', updated_by='sophia')
        insert(connection, 'questions', id=wid+'-question', workspace_id=wid, user_id='sophia', request_id='request', payload_hash='synthetic', question='Synthetic question', answer='Synthetic answer', citations='[]', scope='[]', provider='openai', model='synthetic-model', insufficient_evidence=1, coverage='Synthetic coverage')
        insert(connection, 'invites', id=wid+'-invite', workspace_id=wid, code_hash=digest(wid+'invite'), created_by='sophia', expires_at='2099-01-01T00:00:00Z')
    answering.configure(wid, 'openai', 'synthetic-model', 'synthetic-key', validated=True)
    return wid


def snapshot():
    with db.connect() as connection:
        tables = [row['name'] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        # Compare every stored row, including tables with a composite primary
        # key and no SQLite rowid. Duplicate rows must also retain their count.
        return {table: Counter(tuple(row) for row in connection.execute(f'SELECT * FROM "{table}"')) for table in tables}


@pytest.mark.parametrize('role', ['owner', 'admin'])
def test_delete_removes_all_project_children_but_preserves_other_projects_accounts_and_private_sources(client, api, tmp_path, monkeypatch, role):
    source = tmp_path / 'private-synthetic-chat.jsonl'
    source.write_text('Synthetic private original stays untouched.\n')
    with db.connect() as connection:
        insert(connection, 'users', id='sophia', name='Synthetic person', email='synthetic@example.test', password_hash='synthetic')
        insert(connection, 'auth_sessions', token_hash='synthetic-session', user_id='sophia', expires_at='2099-01-01T00:00:00Z')
    kept = populated(client, source)
    expected = snapshot()
    removed = populated(client, source)
    with db.connect() as connection:
        connection.execute('UPDATE memberships SET role=? WHERE workspace_id=?', (role, removed))
    checkpoint = []
    original_checkpoint = project_admin.checkpoint
    monkeypatch.setattr(project_admin, 'checkpoint', lambda: (checkpoint.append(True), original_checkpoint()))
    monkeypatch.setattr(conversations.sources, 'read_source', lambda *_: pytest.fail('Deletion must not read private source logs.'))
    response = api.delete(f'/workspaces/{removed}')
    assert response.status_code == 200, response.text
    assert response.json() == {'id': removed, 'status': 'deleted'}
    assert snapshot() == expected
    assert removed not in answering._RUNTIME and kept in answering._RUNTIME
    assert not any(cid.startswith(removed) for cid in summaries._DIGEST_CACHE)
    assert any(cid.startswith(kept) for cid in summaries._DIGEST_CACHE)
    assert checkpoint == [True]
    assert source.read_text() == 'Synthetic private original stays untouched.\n'
    assert {row['id'] for row in client.get('/workspaces').json()} == {kept}
    with db.connect() as connection:
        assert connection.execute('PRAGMA foreign_key_check').fetchall() == []
    db.initialize()
    assert snapshot() == expected  # Restart/migration does not recreate the project.


@pytest.mark.parametrize('actor,status', [('missing', 401), ('invalid', 401), ('outsider', 403), ('member', 403), ('device', 403)])
def test_delete_requires_a_human_project_manager(client, api, actor, status):
    wid = workspace(client)
    if actor == 'member':
        client.post(f'/workspaces/{wid}/members', json={'user_id': 'weiwei'})
    headers = {'Authorization': ''} if actor == 'missing' else {'Authorization': 'Bearer invalid'} if actor == 'invalid' else device(client, wid)[0] if actor == 'device' else PEER
    expected = snapshot()
    assert api.delete(f'/workspaces/{wid}', headers=headers).status_code == status
    assert snapshot() == expected


def test_a_failed_delete_rolls_back_every_child_and_keeps_the_runtime(client, api, tmp_path, monkeypatch):
    wid = populated(client, tmp_path / 'synthetic-original')
    with db.connect() as connection:
        connection.execute("CREATE TRIGGER synthetic_failed_delete BEFORE DELETE ON workspaces BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
    expected = snapshot()
    checkpoint = []
    monkeypatch.setattr(project_admin, 'checkpoint', lambda: checkpoint.append(True))
    assert api.delete(f'/workspaces/{wid}').status_code == 500
    assert snapshot() == expected
    assert wid in answering._RUNTIME
    assert any(cid.startswith(wid) for cid in summaries._DIGEST_CACHE)
    assert checkpoint == []


def test_old_device_credentials_and_retries_cannot_recreate_a_deleted_project(client, api):
    wid = workspace(client)
    auth, _ = device(client, wid)
    cid = share(client, auth)['id']
    assert api.delete(f'/workspaces/{wid}').status_code == 200
    assert api.delete(f'/workspaces/{wid}').status_code == 403
    assert client.post('/sync/conversations', headers=auth, json={'provider': 'codex', 'external_id': 'old-chat', 'title': 'Synthetic chat', 'share_with_project': True}).status_code == 401
    assert upload(client, auth, cid, [{'external_id': 'late', 'kind': 'message', 'role': 'user', 'content': 'Synthetic late event'}]).status_code == 401
    assert client.post(f'/workspaces/{wid}/sessions', json={'title': 'Retry', 'transcript': 'Synthetic late session'}).status_code == 403
    with db.connect() as connection:
        for table in ('workspaces', 'conversations', 'conversation_messages', 'sessions', 'jobs'):
            assert connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0


def test_an_inflight_worker_cannot_restore_deleted_sessions_or_knowledge(client, api, monkeypatch):
    wid = workspace(client)
    sid = submit(client, wid)
    original = worker.extract
    def extract(transcript):
        assert api.delete(f'/workspaces/{wid}').status_code == 200
        return original(transcript)
    monkeypatch.setattr(worker, 'extract', extract)
    assert worker.process_one() is True
    assert worker.process_one() is False
    assert client.post(f'/sessions/{sid}/retry').status_code == 404
    with db.connect() as connection:
        for table in ('workspaces', 'sessions', 'jobs', 'knowledge', 'edits'):
            assert connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0
        assert connection.execute('PRAGMA foreign_key_check').fetchall() == []


def test_an_authenticated_upload_rechecks_the_device_after_project_deletion(client, api, monkeypatch):
    wid = workspace(client)
    auth, _ = device(client, wid)
    chat = share(client, auth)
    text = 'Synthetic upload already in flight.'
    original_redact = conversations.sources.redact
    deleted = []
    def redact(value):
        if value == text and not deleted:
            deleted.append(True)
            assert api.delete(f'/workspaces/{wid}').status_code == 200
        return original_redact(value)
    monkeypatch.setattr(conversations.sources, 'redact', redact)
    response = upload(client, auth, chat['id'], [{'external_id': 'late', 'kind': 'message', 'role': 'user', 'content': text}])
    assert deleted == [True]
    assert response.status_code == 403  # The in-flight request's membership was removed.
    with db.connect() as connection:
        assert connection.execute('SELECT COUNT(*) FROM conversations').fetchone()[0] == 0
        assert connection.execute('SELECT COUNT(*) FROM conversation_messages').fetchone()[0] == 0


def test_local_sync_finishes_safely_when_deletion_happens_during_a_read(client, api, local_file, monkeypatch):
    wid = workspace(client)
    chat, _ = attach_local(client, wid)
    source = local_file[0]
    original_text = source.read_bytes()
    original_read = conversations.sources.read_source
    def read(entry):
        events = original_read(entry)
        assert api.delete(f'/workspaces/{wid}').status_code == 200
        return events
    monkeypatch.setattr(conversations.sources, 'read_source', read)
    conversations.sync_one(chat['id'], force=True)
    assert source.read_bytes() == original_text
    with db.connect() as connection:
        assert connection.execute('SELECT COUNT(*) FROM conversation_messages').fetchone()[0] == 0


def test_deleted_project_is_rechecked_after_model_validation(client, api, monkeypatch):
    wid = workspace(client)
    def models(*_):
        assert api.delete(f'/workspaces/{wid}').status_code == 200
        return ['synthetic-model']
    monkeypatch.setattr(answering, 'models', models)
    response = client.put(f'/workspaces/{wid}/answering', json={'provider': 'openai', 'model': 'synthetic-model', 'api_key': 'synthetic-test-key'})
    assert response.status_code == 403
    assert wid not in answering._RUNTIME
    with db.connect() as connection:
        assert connection.execute('SELECT COUNT(*) FROM answering_settings').fetchone()[0] == 0


def test_settings_lock_lives_for_its_context_then_releases_its_project_id(api):
    with answering.settings_lock('synthetic-held-project'):
        reference = weakref.ref(answering.settings_lock('synthetic-held-project'))
        gc.collect()
        assert reference() is answering.settings_lock('synthetic-held-project')
        assert len(answering._SETTINGS_LOCKS) == 1
    gc.collect()
    assert reference() is None
    assert len(answering._SETTINGS_LOCKS) == 0


def test_rejected_deletions_do_not_retain_locks_for_arbitrary_project_ids(api):
    for index in range(100):
        assert api.delete(f'/workspaces/synthetic-missing-{index}').status_code == 403
    gc.collect()
    assert len(answering._SETTINGS_LOCKS) == 0


@pytest.mark.parametrize('operation', ['project', 'model'])
def test_delete_serializes_with_key_installation_and_cannot_leave_a_late_key(client, api, monkeypatch, operation):
    wid = workspace(client)
    configured, release, requested = threading.Event(), threading.Event(), threading.Event()
    original_configure, original_lock = answering.configure, answering.settings_lock
    calls = []
    @contextmanager
    def observed_lock(project):
        calls.append(project)
        if len(calls) == 2:
            requested.set()
        with original_lock(project):
            yield
    def configure(*args, **kwargs):
        configured.set()
        assert release.wait(5), 'Synthetic test did not release key installation.'
        original_configure(*args, **kwargs)
    monkeypatch.setattr(answering, 'models', lambda *_: ['synthetic-model'])
    monkeypatch.setattr(answering, 'configure', configure)
    monkeypatch.setattr(answering, 'settings_lock', observed_lock)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        setting = pool.submit(client.put, f'/workspaces/{wid}/answering', json={'provider': 'openai', 'model': 'synthetic-model', 'api_key': 'synthetic-test-key'})
        try:
            assert configured.wait(5)
            deletion = pool.submit(api.delete, f'/workspaces/{wid}') if operation == 'project' else pool.submit(client.delete, f'/workspaces/{wid}/answering')
            assert requested.wait(5)
            assert not deletion.done()
        finally:
            release.set()
        assert setting.result(timeout=5).status_code == 200
        assert deletion.result(timeout=5).status_code == 200
    assert wid not in answering._RUNTIME
    with db.connect() as connection:
        assert connection.execute('SELECT COUNT(*) FROM answering_settings WHERE workspace_id=?', (wid,)).fetchone()[0] == 0


@pytest.mark.parametrize('kind', ['question', 'summary', 'progress'])
def test_inflight_model_results_cannot_recreate_or_return_deleted_project_data(client, api, monkeypatch, kind):
    wid = workspace(client)
    auth, _ = device(client, wid)
    chat = share(client, auth)
    text = 'A synthetic human requested shared project history.'
    assert upload(client, auth, chat['id'], [{'external_id': 'event', 'kind': 'message', 'role': 'user', 'content': text}]).status_code == 200
    with db.connect() as connection:
        insert(connection, 'answering_settings', workspace_id=wid, provider='openai', model='synthetic-model', updated_by='sophia')
    answering.configure(wid, 'openai', 'synthetic-model', 'synthetic-key', validated=True)
    def remove():
        assert api.delete(f'/workspaces/{wid}').status_code == 200
    def answer(*_):
        remove()
        return {'answer': text, 'citations': [], 'insufficient_evidence': False}
    def summary(*_):
        remove()
        return {**{section: [] for section in summaries.SECTIONS}, 'overview': text, 'status': text}, 'Synthetic coverage'
    def progress(*_):
        remove()
        return json.dumps({**{section: [] for section in ('project_goal', 'current_progress', 'completed', 'blockers', 'next_steps')}, 'insufficient_evidence': True})
    monkeypatch.setattr(answering, 'answer', answer)
    monkeypatch.setattr(summaries, 'generate_with_provider', summary)
    monkeypatch.setattr(answering, 'structured_request', progress)
    if kind == 'question':
        response = client.post(f'/workspaces/{wid}/questions', json={'question': 'Synthetic question', 'request_id': 'synthetic-request'})
    elif kind == 'summary':
        response = client.post(f"/conversations/{chat['id']}/summary")
    else:
        response = client.post(f'/workspaces/{wid}/progress')
    assert response.status_code in (403, 404), response.text
    assert text not in response.text
    assert wid not in answering._RUNTIME
    with db.connect() as connection:
        for table in ('workspaces', 'questions', 'conversation_summaries', 'conversation_messages'):
            assert connection.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0

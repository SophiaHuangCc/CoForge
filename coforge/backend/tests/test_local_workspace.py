"""Local browser connector: synthetic files only, separate real account sessions."""
import importlib.util
import json
from pathlib import Path
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app import accounts, db, main


SPEC = importlib.util.spec_from_file_location('local_workspace_test_module', Path(__file__).resolve().parents[2] / 'clients/local_workspace.py')
local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local)


def write_log(path, cwd, text='Synthetic private request', session='synthetic-chat', extra=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {'type': 'session_meta', 'payload': {'id': session, 'cwd': str(cwd), 'source': 'cli'}},
        {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {
            'id': 'u1', 'type': 'UserMessage', 'content': [{'type': 'text', 'text': text}]}}},
        *extra,
    ]
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows))


@pytest.fixture
def local_site(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'workspace.db'))
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    monkeypatch.setenv('COFORGE_SIGNUP_CODE', 'synthetic-code')
    accounts._FAILURES.clear()
    db.initialize()
    approved = tmp_path / 'approved/CoForge'
    approved.mkdir(parents=True)
    roots = {'codex': [tmp_path / 'weiwei/codex/sessions'], 'claude': []}
    source = roots['codex'][0] / 'chat.jsonl'
    write_log(source, approved)
    (source.parent.parent / 'session_index.jsonl').write_text(json.dumps({'id': 'synthetic-chat', 'thread_name': 'Synthetic allowed chat'}) + '\n')
    sophia_root = tmp_path / 'sophia/codex/sessions'
    sophia_project = tmp_path / 'sophia/project'
    sophia_project.mkdir(parents=True)
    write_log(sophia_root / 'chat.jsonl', sophia_project, 'Synthetic Sophia request', session='sophia-chat')
    with db.connect() as connection:
        for uid in ('weiwei', 'sophia', 'stranger'):
            connection.execute('INSERT INTO users(id,name,email,password_hash) VALUES(?,?,?,?)',
                               (uid, uid.title(), uid + '@example.test', accounts.hash_password('synthetic-password')))
        connection.execute("INSERT INTO workspaces(id,name,description) VALUES('team-workspace','Team','Synthetic test')")
        connection.executemany("INSERT INTO memberships(workspace_id,user_id,role) VALUES('team-workspace',?,?)",
                               [('weiwei', 'owner'), ('sophia', 'member')])
    app = FastAPI(lifespan=main.lifespan)
    app.router.routes.extend(main.app.router.routes)
    bridge = local.register_local_workspace(app, workspace_id='team-workspace', directory=tmp_path / 'private', profiles={
        'weiwei': {'roots': roots, 'approved_projects': [approved]},
        'sophia': {'roots': {'codex': [sophia_root], 'claude': []}, 'approved_projects': [sophia_project]},
    })
    # Explicit sync_once calls make assertions independent of wall-clock polling.
    monkeypatch.setattr(bridge, 'start', lambda: None)
    with TestClient(app) as client:
        tokens = {}
        for uid in ('weiwei', 'sophia', 'stranger'):
            response = client.post('/auth/login', json={'email': uid + '@example.test', 'password': 'synthetic-password'})
            assert response.status_code == 200, response.text
            tokens[uid] = {'Authorization': 'Bearer ' + response.json()['token']}
        yield client, bridge, tokens, source, approved


PATH = '/workspaces/team-workspace/device'


def selected(client, auth, wid='team-workspace'):
    response = client.get(f'/workspaces/{wid}/device/chats', headers=auth)
    assert response.status_code == 200, response.text
    return response.json()['items'][0]['id']


def share(client, auth, source, wid='team-workspace', *, auto_sync=None):
    payload = {'source_id': source, 'share_with_project': True}
    if auto_sync is not None:
        payload['auto_sync'] = auto_sync
    return client.post(f'/workspaces/{wid}/device/share', headers=auth, json=payload)


def new_project(client, auth, members=()):
    response = client.post('/workspaces', headers=auth['weiwei'], json={'name': 'Synthetic new project'})
    assert response.status_code == 201, response.text
    wid = response.json()['id']
    for uid in members:
        invitation = client.post(f'/workspaces/{wid}/invites', headers=auth['weiwei'])
        assert invitation.status_code == 201, invitation.text
        accepted = client.post('/invites/accept', headers=auth[uid], json={'code': invitation.json()['code']})
        assert accepted.status_code == 200, accepted.text
    return wid


def append_message(source, message_id):
    with source.open('a') as handle:
        handle.write(json.dumps({'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {
            'id': message_id, 'type': 'UserMessage', 'content': [{'type': 'text', 'text': 'Synthetic ' + message_id}]}}}) + '\n')


def restored_bridge(bridge, *, approved=True):
    return local.LocalWorkspace(bridge.workspace_id, {
        uid: {'roots': profile.sources.ROOTS, 'approved_projects': profile.approved if approved else []}
        for uid, profile in bridge.profiles.items()
    }, bridge.directory)


@pytest.mark.parametrize('launcher_approved', [True, False])
def test_paired_picker_and_sync_latest_work_on_the_local_site(local_site, monkeypatch, launcher_approved):
    client, bridge, auth, _, _ = local_site
    profile = bridge.profiles['weiwei']
    if not launcher_approved:
        monkeypatch.setattr(profile, 'approved', ())
        monkeypatch.setattr(profile, 'catalog', Mock(side_effect=AssertionError('Unapproved folder was scanned')))
    wid = 'team-workspace'
    code = client.post(f'/workspaces/{wid}/agent-pairings', headers=auth['weiwei'], json={'share_device': True}).json()['code']
    device_token = client.post('/agent/pairings/redeem', json={'code': code, 'device_id': 'f' * 32}).json()['device_token']
    device = {'Authorization': 'Bearer ' + device_token}
    chat = {'id': 'from-helper', 'provider': 'claude', 'external_id': 'remote-chat', 'title': 'Paired chat',
            'updated_at': '2026-12-10T10:00:00Z'}
    client.post('/device/poll', headers=device, json={'items': [chat]}).raise_for_status()
    picker = client.get(PATH + '/chats', headers=auth['weiwei']).json()
    assert picker['connected'] and picker['hosted']
    assert {item['title'] for item in picker['items']} == (
        {'Paired chat', 'Synthetic allowed chat'} if launcher_approved else {'Paired chat'})
    selected = next(item['id'] for item in picker['items'] if item.get('hosted'))
    peer = client.get(PATH + '/chats', headers=auth['sophia']).json()
    assert all(item['title'] != 'Paired chat' for item in peer['items'])
    assert share(client, auth['sophia'], selected).status_code == 404
    receipt = share(client, auth['weiwei'], selected, auto_sync=False).json()
    cid = receipt['id']
    assert receipt['sync_pending']
    shortcut = {'source_id': cid, 'expected_share_id': cid, 'share_with_project': True}
    assert client.post(PATH + '/share', headers={**auth['weiwei'], 'Origin': 'https://other.example'}, json=shortcut).status_code == 403
    assert client.post(PATH + '/share', headers=auth['weiwei'], json=shortcut).json()['id'] == cid
    job, = client.post('/device/poll', headers=device, json={}).json()['shares']
    assert job['source_id'] == chat['id'] and job['conversation_id'] == cid
    if launcher_approved:
        local_source = next(item['id'] for item in picker['items'] if not item.get('hosted'))
        assert 'sync_pending' not in share(client, auth['weiwei'], local_source).json()


def test_real_accounts_get_only_their_own_private_catalog_and_index(local_site):
    client, bridge, auth, source, approved = local_site
    weiwei = client.get(PATH + '/chats', headers=auth['weiwei']).json()
    sophia = client.get(PATH + '/chats', headers=auth['sophia']).json()
    assert weiwei['connected'] and sophia['connected']
    assert [row['title'] for row in weiwei['items']] == ['Synthetic allowed chat']
    assert [row['title'] for row in sophia['items']] == ['Synthetic Sophia request']
    assert str(source) not in json.dumps(weiwei) and str(approved) not in json.dumps(weiwei)
    assert client.get('/workspaces/team-workspace/conversations', headers=auth['sophia']).json() == []
    assert client.get(PATH + '/chats').status_code == 401
    assert client.get(PATH + '/chats', headers=auth['stranger']).status_code == 403
    assert client.get('/workspaces/team-workspace/local-conversations', headers=auth['weiwei']).status_code == 404
    assert share(client, auth['sophia'], weiwei['items'][0]['id']).status_code == 404


def test_canonical_scope_excludes_same_basename_and_allows_subfolders(local_site):
    client, bridge, auth, source, approved = local_site
    write_log(source.parent / 'outside.jsonl', approved.parent.parent / 'unapproved/CoForge', session='outside')
    write_log(source.parent / 'inside.jsonl', approved / 'backend', session='inside')
    rows = client.get(PATH + '/chats', headers=auth['weiwei']).json()['items']
    assert {row['external_id'] for row in rows} == {'synthetic-chat', 'inside'}


def test_late_project_switch_is_refused_before_any_history_is_uploaded(local_site):
    client, bridge, auth, source, approved = local_site
    source_id = selected(client, auth['weiwei'])
    with source.open('a') as handle:
        # Beyond the header reader, so a full read must enforce this boundary too.
        for _ in range(45):
            handle.write(json.dumps({'type': 'unused'}) + '\n')
        handle.write(json.dumps({'type': 'turn_context', 'payload': {'cwd': str(approved.parent / 'private')}}) + '\n')
    result = share(client, auth['weiwei'], source_id)
    assert result.status_code == 422 and 'unapproved project' in result.text
    assert client.get('/workspaces/team-workspace/conversations', headers=auth['sophia']).json() == []


def test_selected_share_sync_pause_resume_and_missing_events_are_preserved(local_site):
    client, bridge, auth, source, approved = local_site
    response = share(client, auth['weiwei'], selected(client, auth['weiwei']))
    assert response.status_code == 201, response.text
    cid = response.json()['id']
    assert response.json()['source_kind'] == 'connector'
    assert response.json()['owner_id'] == 'weiwei'
    profile = bridge.profiles['weiwei']
    content = json.loads(profile.file.read_text())
    assert content['shares'][cid]['source_id'] and profile.file.stat().st_mode & 0o777 == 0o600
    assert 'token' not in response.json()
    assert client.get('/conversations/' + cid, headers=auth['sophia']).json()['messages'][0]['content'] == 'Synthetic private request'
    assert client.patch('/conversations/' + cid, headers=auth['sophia'], json={'state': 'paused'}).status_code == 403
    assert client.patch('/conversations/' + cid, headers=auth['weiwei'], json={'state': 'paused'}).status_code == 200
    second = {'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {
        'id': 'u2', 'type': 'UserMessage', 'content': [{'type': 'text', 'text': 'Synthetic new progress'}]}}}
    with source.open('a') as handle:
        handle.write(json.dumps(second) + '\n')
    profile.sync_once()
    assert client.get('/conversations/' + cid, headers=auth['sophia']).json()['total'] == 1
    client.patch('/conversations/' + cid, headers=auth['weiwei'], json={'state': 'watching'})
    profile.sync_once()
    assert client.get('/conversations/' + cid, headers=auth['sophia']).json()['total'] == 2
    write_log(source, approved)
    profile.sync_once()
    result = client.get('/conversations/' + cid, headers=auth['sophia']).json()
    assert result['total'] == 2
    assert result['messages'][-1]['content'] == 'Synthetic new progress'


def test_repeat_shares_update_one_conversation_for_both_accounts(local_site):
    client, bridge, auth, source, approved = local_site
    source_id = selected(client, auth['weiwei'])
    first = share(client, auth['weiwei'], source_id).json()
    append_message(source, 'second-turn')
    for _ in range(2):
        repeated = share(client, auth['weiwei'], source_id)
        assert repeated.status_code == 201
        assert repeated.json()['id'] == first['id']
    for headers in auth['weiwei'], auth['sophia']:
        listed = client.get('/workspaces/team-workspace/conversations', headers=headers).json()
        assert [(row['id'], row['owner_id']) for row in listed] == [(first['id'], 'weiwei')]
        detail = client.get('/conversations/' + first['id'], headers=headers).json()
        assert [row['content'] for row in detail['messages']] == ['Synthetic private request', 'Synthetic second-turn']


def test_manual_and_automatic_chats_sync_independently_after_restart(local_site):
    client, bridge, auth, source, approved = local_site
    owner, peer = auth['weiwei'], auth['sophia']
    other_source = source.with_name('other-chat.jsonl')
    write_log(other_source, approved, session='other-chat')
    items = {row['external_id']: row['id'] for row in client.get(PATH + '/chats', headers=owner).json()['items']}
    manual = share(client, owner, items['synthetic-chat'], auto_sync=False)
    automatic = share(client, owner, items['other-chat'])
    assert manual.status_code == automatic.status_code == 201
    assert manual.json()['state'] == 'paused' and automatic.json()['state'] == 'watching'
    manual_url = '/conversations/' + manual.json()['id']
    automatic_url = '/conversations/' + automatic.json()['id']
    assert client.get(manual_url, headers=peer).json()['total'] == 1

    append_message(source, 'manual-second')
    append_message(other_source, 'automatic-second')
    restored_bridge(bridge).sync_once()
    assert client.get(manual_url, headers=peer).json()['total'] == 1
    assert client.get(automatic_url, headers=peer).json()['total'] == 2

    for mode in (False, None):
        # Explicit Sync latest and older clients omitting the flag preserve the current mode.
        receipt = share(client, owner, items['synthetic-chat'], auto_sync=mode)
        assert receipt.status_code == 201
        assert (receipt.json()['id'], receipt.json()['state']) == (manual.json()['id'], 'paused')
    assert client.get(manual_url, headers=peer).json()['messages'][-1]['content'] == 'Synthetic manual-second'
    append_message(source, 'manual-third')
    bridge.sync_once()
    assert client.get(manual_url, headers=peer).json()['total'] == 2
    assert share(client, owner, items['synthetic-chat'], auto_sync=True).json()['state'] == 'watching'
    append_message(source, 'automatic-fourth')
    bridge.sync_once()
    assert client.get(manual_url, headers=peer).json()['total'] == 4
    switched_off = share(client, owner, items['synthetic-chat'], auto_sync=False)
    assert switched_off.json()['state'] == 'paused'
    append_message(source, 'pending-fifth')
    bridge.sync_once()
    assert client.get(manual_url, headers=peer).json()['total'] == 4


def test_paused_chat_rejects_background_upload_and_stale_sync_after_unshare(local_site):
    client, bridge, auth, source, _ = local_site
    owner = auth['weiwei']
    source_id = selected(client, owner)
    receipt = share(client, owner, source_id, auto_sync=False)
    assert receipt.status_code == 201
    cid = receipt.json()['id']
    capture = {'Authorization': 'Bearer ' + bridge.profiles['weiwei'].state['token']}
    event = {'external_id': 'unrequested', 'ordinal': 2, 'kind': 'message', 'role': 'user', 'content': 'Synthetic pending event'}
    assert client.post(f'/sync/conversations/{cid}/events', headers=capture, json={'events': [event]}).status_code == 409
    append_message(source, 'new-turn')
    assert client.patch('/conversations/' + cid, headers=owner, json={'state': 'detached'}).status_code == 200
    stale = client.post(PATH + '/share', headers=owner, json={
        'source_id': source_id, 'expected_share_id': cid, 'share_with_project': True, 'auto_sync': False})
    assert stale.status_code == 409
    assert client.get('/conversations/' + cid, headers=auth['sophia']).status_code == 404
    assert client.get('/workspaces/team-workspace/conversations', headers=owner).json() == []


def test_failed_manual_snapshot_keeps_prior_history_and_auto_sync_off(local_site):
    client, bridge, auth, source, _ = local_site
    owner = auth['weiwei']
    source_id = selected(client, owner)
    first = share(client, owner, source_id, auto_sync=False)
    assert first.status_code == 201
    cid = first.json()['id']
    # A short remainder of the encoding's ordinal space forces failure late in this snapshot.
    with db.connect() as connection:
        connection.execute('UPDATE conversation_messages SET ordinal=? WHERE conversation_id=?', (db.MAX_INTEGER - 102, cid))
    for index in range(102):
        append_message(source, f'additional-turn-{index}')
    attempt = share(client, owner, source_id, auto_sync=False)
    assert attempt.status_code == 422, attempt.text
    restored_bridge(bridge).sync_once()
    detail = client.get('/conversations/' + cid, headers=auth['sophia']).json()
    assert detail['state'] == 'paused' and detail['total'] == 1
    assert detail['messages'][0]['content'] == 'Synthetic private request'

    # Retry with normal ordinals; the complete snapshot succeeds without switching modes.
    with db.connect() as connection:
        connection.execute('UPDATE conversation_messages SET ordinal=1 WHERE conversation_id=?', (cid,))
    retry = share(client, owner, source_id, auto_sync=False)
    assert retry.status_code == 201 and retry.json()['state'] == 'paused'
    assert client.get('/conversations/' + cid, headers=owner).json()['total'] == 103


def test_manual_sync_does_not_overwrite_a_newer_change_by_the_sharer(local_site, monkeypatch):
    client, bridge, auth, source, _ = local_site
    owner = auth['weiwei']
    source_id = selected(client, owner)
    cid = share(client, owner, source_id, auto_sync=False).json()['id']
    append_message(source, 'awaiting-sync')
    profile = bridge.profiles['weiwei']
    read = profile.read

    def read_while_sharer_resumes(entry, existing=False):
        events = read(entry, existing=existing)
        resumed = client.patch('/conversations/' + cid, headers=owner, json={'state': 'watching'})
        assert resumed.status_code == 200
        return events

    with monkeypatch.context() as patch:
        patch.setattr(profile, 'read', read_while_sharer_resumes)
        assert share(client, owner, source_id, auto_sync=False).status_code == 409
    stored = client.get('/conversations/' + cid, headers=auth['sophia']).json()
    assert stored['state'] == 'watching' and stored['total'] == 1
    profile.sync_once()
    assert client.get('/conversations/' + cid, headers=owner).json()['total'] == 2


def test_rebinding_provider_keeps_earlier_shares_without_opening_new_logs(local_site, monkeypatch):
    client, bridge, auth, source, approved = local_site
    cid = share(client, auth['weiwei'], selected(client, auth['weiwei'])).json()['id']
    original = bridge.profiles['weiwei']
    restored = local.LocalProfile('weiwei', 'team-workspace', {'claude': [approved / 'new-sources']},
                                  [approved], bridge.directory)
    traps = source_read_traps(restored, monkeypatch)
    for _ in range(2):
        restored.sync_once()
    assert restored.state['shares'] == original.state['shares']
    for trap in traps:
        trap.assert_not_called()
    detail = client.get('/conversations/' + cid, headers=auth['sophia']).json()
    assert detail['state'] == 'unavailable' and detail['owner_id'] == 'weiwei' and detail['provider'] == 'codex'
    assert detail['messages'][0]['content'] == 'Synthetic private request'


def test_revocation_or_membership_removal_prevents_further_capture(local_site):
    client, bridge, auth, source, approved = local_site
    response = share(client, auth['sophia'], selected(client, auth['sophia']))
    cid = response.json()['id']
    connection = response.json()['connection_id']
    assert client.patch('/connections/' + connection, headers=auth['sophia'], json={'state': 'revoked'}).status_code == 200
    with pytest.raises(Exception) as error:
        bridge.profiles['sophia'].sync_once()
    assert error.value.status_code == 401
    assert client.get('/conversations/' + cid, headers=auth['weiwei']).status_code == 200
    client.delete('/workspaces/team-workspace/members/sophia', headers=auth['weiwei'])
    assert client.get(PATH + '/chats', headers=auth['sophia']).status_code == 403


def test_host_and_origin_do_not_turn_local_bridge_into_remote_discovery(local_site):
    client, bridge, auth, source, approved = local_site
    assert client.get(PATH + '/chats', headers={**auth['weiwei'], 'Host': 'remote.example'}).status_code == 404
    assert client.get(PATH + '/chats', headers={**auth['weiwei'], 'Origin': 'https://other.example'}).status_code == 403
    assert client.get(PATH + '/chats', headers={**auth['weiwei'], 'Origin': 'http://testserver'}).status_code == 200
    response = client.post(PATH + '/share', headers=auth['weiwei'], json={'source_id': '/arbitrary/path', 'share_with_project': True})
    assert response.status_code == 404


def test_restart_remembers_only_explicit_shares(local_site, tmp_path):
    client, bridge, auth, source, approved = local_site
    cid = share(client, auth['weiwei'], selected(client, auth['weiwei'])).json()['id']
    original = bridge.profiles['weiwei']
    restored = local.LocalProfile('weiwei', 'team-workspace', original.sources.ROOTS, [approved], original.file.parent.parent)
    assert set(restored.state['shares']) == {cid}
    restored.sync_once()
    assert client.get('/conversations/' + cid, headers=auth['sophia']).json()['total'] == 1


def test_an_append_during_initial_upload_is_picked_up_on_the_next_poll(local_site, monkeypatch):
    client, bridge, auth, source, approved = local_site
    profile = bridge.profiles['weiwei']
    upload = profile.upload
    def append_after_upload(cid, events, principal):
        upload(cid, events, principal)
        with source.open('a') as handle:
            handle.write(json.dumps({'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {
                'id': 'during-upload', 'type': 'UserMessage', 'content': [{'type': 'text', 'text': 'Synthetic concurrent append'}]}}}) + '\n')
    monkeypatch.setattr(profile, 'upload', append_after_upload)
    cid = share(client, auth['weiwei'], selected(client, auth['weiwei'])).json()['id']
    monkeypatch.setattr(profile, 'upload', upload)
    profile.sync_once()
    result = client.get('/conversations/' + cid, headers=auth['sophia']).json()
    assert result['total'] == 2 and result['messages'][-1]['content'] == 'Synthetic concurrent append'


def source_read_traps(profile, monkeypatch):
    traps = []
    for name in ('catalog', '_read_index', '_head_records', '_tail_records', '_open_log', 'read_source'):
        trap = Mock(side_effect=AssertionError('Unapproved source access: ' + name))
        monkeypatch.setattr(profile.sources, name, trap)
        traps.append(trap)
    return traps


def test_no_project_approval_blocks_discovery_and_direct_source_reads(local_site, monkeypatch):
    client, bridge, auth, source, approved = local_site
    profile = bridge.profiles['weiwei']
    monkeypatch.setattr(profile, 'approved', ())
    traps = source_read_traps(profile, monkeypatch)

    response = client.get(PATH + '/chats', headers=auth['weiwei'])
    assert response.status_code == 200 and response.json() == {'connected': False, 'items': []}
    assert share(client, auth['weiwei'], 'previously-known-chat').status_code == 404
    with pytest.raises(profile.sources.SourceError, match='No local project is approved'):
        profile.read({'paths': [str(source)], 'provider': 'codex'}, existing=True)

    for trap in traps:
        trap.assert_not_called()
    assert not profile.file.exists(), 'No new connector credential or share receipt is created.'


def test_restart_without_approval_keeps_saved_history_but_never_resumes_source_reads(local_site, monkeypatch):
    client, bridge, auth, source, approved = local_site
    cid = share(client, auth['weiwei'], selected(client, auth['weiwei'])).json()['id']
    original = bridge.profiles['weiwei']
    before = original.file.read_bytes()
    restored = local.LocalProfile('weiwei', 'team-workspace', original.sources.ROOTS, [], original.file.parent.parent)
    traps = source_read_traps(restored, monkeypatch)
    principal = Mock(side_effect=AssertionError('No watcher request is needed without a project grant.'))
    monkeypatch.setattr(restored, 'principal', principal)
    bridge.profiles['weiwei'] = restored

    restored.sync_once()
    assert client.get(PATH + '/chats', headers=auth['weiwei']).json() == {'connected': False, 'items': []}
    assert share(client, auth['weiwei'], restored.state['shares'][cid]['source_id']).status_code == 404
    assert restored.file.read_bytes() == before and set(restored.state['shares']) == {cid}
    stored = client.get('/conversations/' + cid, headers=auth['sophia']).json()
    assert stored['total'] == 1 and stored['messages'][0]['content'] == 'Synthetic private request'
    principal.assert_not_called()
    for trap in traps:
        trap.assert_not_called()


def test_new_project_requires_membership_own_sources_and_separate_explicit_share(local_site):
    client, bridge, auth, source, approved = local_site
    source_id = selected(client, auth['weiwei'])
    original = share(client, auth['weiwei'], source_id).json()
    original_state = bridge.profiles['weiwei'].file.read_bytes()
    wid = new_project(client, auth)
    path = f'/workspaces/{wid}/device'

    for uid in ('sophia', 'stranger'):
        assert client.get(path + '/chats', headers=auth[uid]).status_code == 403
        assert share(client, auth[uid], source_id, wid).status_code == 403
        assert (wid, uid) not in bridge.project_profiles
    assert client.get('/workspaces/missing/device/chats', headers=auth['weiwei']).status_code == 403
    assert ('missing', 'weiwei') not in bridge.project_profiles
    assert selected(client, auth['weiwei'], wid) == source_id
    profile = bridge.profile_for(wid, 'weiwei')
    assert not profile.file.exists() and not profile.state['shares']
    assert client.get(f'/workspaces/{wid}/connections', headers=auth['weiwei']).json() == []
    assert client.get(f'/workspaces/{wid}/conversations', headers=auth['weiwei']).json() == []

    invitation = client.post(f'/workspaces/{wid}/invites', headers=auth['weiwei']).json()
    assert client.post('/invites/accept', headers=auth['sophia'], json={'code': invitation['code']}).status_code == 200
    sophia_rows = client.get(path + '/chats', headers=auth['sophia']).json()['items']
    assert [row['title'] for row in sophia_rows] == ['Synthetic Sophia request']
    assert share(client, auth['sophia'], source_id, wid).status_code == 404

    response = share(client, auth['weiwei'], source_id, wid)
    assert response.status_code == 201, response.text
    shared = response.json()
    assert shared['workspace_id'] == wid and shared['owner_id'] == 'weiwei'
    assert shared['id'] != original['id'] and shared['connection_id'] != original['connection_id']
    assert profile.state['token'] != bridge.profiles['weiwei'].state['token']
    assert profile.principal().workspace_id == wid
    assert set(profile.state['shares']) == {shared['id']}
    assert profile.file.stat().st_mode & 0o777 == 0o600
    assert profile.file != bridge.profiles['weiwei'].file
    assert bridge.profiles['weiwei'].file.read_bytes() == original_state
    assert client.get('/conversations/' + shared['id'], headers=auth['sophia']).json()['total'] == 1


def test_watcher_keeps_each_projects_shares_and_revocation_independent(local_site):
    client, bridge, auth, source, approved = local_site
    source_id = selected(client, auth['weiwei'])
    old = share(client, auth['weiwei'], source_id).json()
    wid = new_project(client, auth)
    new = share(client, auth['weiwei'], source_id, wid).json()
    assert client.patch('/conversations/' + old['id'], headers=auth['weiwei'], json={'state': 'paused'}).status_code == 200
    append_message(source, 'new-project-progress')
    bridge.sync_once()
    assert client.get('/conversations/' + old['id'], headers=auth['weiwei']).json()['total'] == 1
    assert client.get('/conversations/' + new['id'], headers=auth['weiwei']).json()['total'] == 2

    assert client.patch('/connections/' + new['connection_id'], headers=auth['weiwei'], json={'state': 'revoked'}).status_code == 200
    assert client.patch('/conversations/' + old['id'], headers=auth['weiwei'], json={'state': 'watching'}).status_code == 200
    append_message(source, 'original-project-progress')
    bridge.sync_once()
    assert client.get('/conversations/' + old['id'], headers=auth['weiwei']).json()['total'] == 3
    assert client.get('/conversations/' + new['id'], headers=auth['weiwei']).json()['total'] == 2


def test_restart_resumes_new_project_selection_without_opening_that_project(local_site, monkeypatch):
    client, bridge, auth, source, approved = local_site
    source_id = selected(client, auth['weiwei'])
    old = share(client, auth['weiwei'], source_id).json()
    wid = new_project(client, auth)
    new = share(client, auth['weiwei'], source_id, wid).json()
    unused_wid = new_project(client, auth)
    selected(client, auth['weiwei'], unused_wid)
    originals = {profile.file: profile.file.read_bytes() for profile in (
        bridge.profiles['weiwei'], bridge.profile_for(wid, 'weiwei'))}
    append_message(source, 'after-restart')

    restored = restored_bridge(bridge)
    # Run the actual startup restore, with the polling thread disabled; then
    # trigger its normal watch pass directly instead of relying on a timer.
    monkeypatch.setattr(local.threading, 'Thread', Mock())
    restored.start()
    assert set(restored.project_profiles) == {(wid, 'weiwei')}
    restored.sync_once()
    for receipt in (old, new):
        assert client.get('/conversations/' + receipt['id'], headers=auth['weiwei']).json()['total'] == 2
    for path, saved in originals.items():
        assert path.read_bytes() == saved
    assert not restored.state_file(unused_wid, 'weiwei').exists()


def test_new_project_restart_without_approval_does_not_read_saved_sources(local_site, monkeypatch):
    client, bridge, auth, source, approved = local_site
    wid = new_project(client, auth)
    cid = share(client, auth['weiwei'], selected(client, auth['weiwei']), wid).json()['id']
    saved_file = bridge.profile_for(wid, 'weiwei').file
    saved = saved_file.read_bytes()
    restored = restored_bridge(bridge, approved=False)
    restored.restore_projects()
    bridge.profiles, bridge.project_profiles = restored.profiles, restored.project_profiles
    traps = []
    for profile in [*bridge.profiles.values(), *bridge.project_profiles.values()]:
        traps.extend(source_read_traps(profile, monkeypatch))
    bridge.sync_once()
    assert client.get(f'/workspaces/{wid}/device/chats', headers=auth['weiwei']).json() == {'connected': False, 'items': []}
    assert share(client, auth['weiwei'], 'previously-known-chat', wid).status_code == 404
    assert saved_file.read_bytes() == saved
    assert client.get('/conversations/' + cid, headers=auth['weiwei']).json()['total'] == 1
    for trap in traps:
        trap.assert_not_called()


def test_removed_member_cannot_resume_new_project_sources_after_restart(local_site, monkeypatch):
    client, bridge, auth, source, approved = local_site
    wid = new_project(client, auth, members=('sophia',))
    receipt = share(client, auth['sophia'], selected(client, auth['sophia'], wid), wid).json()
    profile = bridge.profile_for(wid, 'sophia')
    saved = profile.file.read_bytes()
    traps = source_read_traps(profile, monkeypatch)
    assert client.delete(f'/workspaces/{wid}/members/sophia', headers=auth['weiwei']).status_code == 200
    bridge.sync_once()
    assert client.get(f'/workspaces/{wid}/device/chats', headers=auth['sophia']).status_code == 403
    restored = restored_bridge(bridge)
    restored.restore_projects()
    assert (wid, 'sophia') not in restored.project_profiles
    assert profile.file.read_bytes() == saved
    assert client.get('/conversations/' + receipt['id'], headers=auth['weiwei']).json()['total'] == 1
    for trap in traps:
        trap.assert_not_called()


@pytest.mark.parametrize('starter_project', [False, True])
def test_deleted_project_cannot_resume_capture_or_read_original_logs(local_site, monkeypatch, starter_project):
    client, bridge, auth, source, approved = local_site
    wid = 'team-workspace' if starter_project else new_project(client, auth)
    receipt = share(client, auth['weiwei'], selected(client, auth['weiwei']), wid).json()
    profile = bridge.profile_for(wid, 'weiwei')
    source_before = source.read_bytes()
    state_before = profile.file.read_bytes()
    traps = source_read_traps(profile, monkeypatch)

    deleted = client.delete(f'/workspaces/{wid}', headers=auth['weiwei'])
    assert deleted.status_code == 200, deleted.text
    bridge.sync_once()
    assert client.get(f'/workspaces/{wid}/device/chats', headers=auth['weiwei']).status_code == 403
    assert share(client, auth['weiwei'], receipt['external_id'], wid).status_code == 403

    restored = restored_bridge(bridge)
    restored.restore_projects()
    for restored_profile in [*restored.profiles.values(), *restored.project_profiles.values()]:
        traps.extend(source_read_traps(restored_profile, monkeypatch))
    restored.sync_once()
    assert (wid, 'weiwei') not in restored.project_profiles
    with db.connect() as connection:
        assert not connection.execute('SELECT 1 FROM workspaces WHERE id=?', (wid,)).fetchone()
        assert not connection.execute('SELECT 1 FROM agent_connections WHERE workspace_id=?', (wid,)).fetchone()
        assert not connection.execute('SELECT 1 FROM conversations WHERE workspace_id=?', (wid,)).fetchone()
    assert source.read_bytes() == source_before
    assert profile.file.read_bytes() == state_before
    for trap in traps:
        trap.assert_not_called()

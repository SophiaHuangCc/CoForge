"""Local two-account setup uses real auth and never resets existing work."""
import importlib.util
import json
from pathlib import Path
import stat

import pytest
from fastapi.testclient import TestClient

from app import accounts, conversation_sources as sources, db
from app.main import app


SPEC = importlib.util.spec_from_file_location('coforge_workspace', Path(__file__).resolve().parents[2] / 'scripts/workspace.py')
workspace = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workspace)


def test_summary_model_reads_only_the_literal_key(tmp_path, capsys):
    assert workspace.load_summary_model(tmp_path) is None
    source = tmp_path / 'course.env'
    source.write_text('OTHER_KEY=ignore-me\nexport OPENROUTER_API_KEY="sk-or-synthetic" # fixture\n')
    (tmp_path / 'summary-model.json').write_text(json.dumps({'env_file': str(source), 'model': 'example/test'}))
    model = workspace.load_summary_model(tmp_path)
    assert (model.provider, model.model, model.key) == ('openrouter', 'example/test', 'sk-or-synthetic')
    source.write_text('OPENROUTER_API_KEY=${OTHER_KEY}\n')
    assert workspace.load_summary_model(tmp_path) is None
    logs = capsys.readouterr()
    assert 'sk-or-synthetic' not in repr(model) + logs.out + logs.err


@pytest.fixture
def local_workspace(tmp_path, monkeypatch):
    directory = tmp_path / 'private-workspace'
    monkeypatch.setattr(db, 'DB_PATH', str(directory / 'workspace.db'))
    monkeypatch.setenv('COFORGE_AUTH', 'accounts')
    monkeypatch.delenv('COFORGE_SIGNUP_CODE', raising=False)
    accounts._FAILURES.clear()
    credentials = workspace.create_workspace(db, directory)
    return directory, json.loads(credentials.read_text())


def test_seeded_accounts_use_real_independent_sessions_and_no_shared_chats(local_workspace):
    directory, records = local_workspace
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE((directory / 'accounts.txt').stat().st_mode) == 0o600
    assert records['weiwei']['password'] != records['sophia']['password']
    with db.connect() as connection:
        rows = connection.execute('SELECT * FROM users').fetchall()
        assert {row['id'] for row in rows} == {'weiwei', 'sophia'}
        for row in rows:
            assert row['password_hash'].startswith('scrypt$')
            assert row['password_hash'] != records[row['id']]['password']
        assert connection.execute('SELECT count(*) FROM conversations').fetchone()[0] == 0
    with TestClient(app) as client:
        tokens = {}
        for uid, record in records.items():
            response = client.post('/auth/login', json={'email': record['email'], 'password': record['password']})
            assert response.status_code == 200, response.text
            assert response.json()['user_id'] == uid
            tokens[uid] = response.json()['token']
        assert tokens['weiwei'] != tokens['sophia']
        assert client.post('/auth/demo-session', json={'user_id': 'weiwei'}).status_code == 404
        assert client.post('/auth/login', json={'email': records['sophia']['email'], 'password': records['weiwei']['password']}).status_code == 401
        for uid, token in tokens.items():
            auth = {'Authorization': 'Bearer ' + token}
            assert client.get('/me', headers=auth).json()['id'] == uid
            projects = client.get('/workspaces', headers=auth).json()
            assert [project['id'] for project in projects] == [workspace.WORKSPACE_ID]
        assert client.post('/auth/logout', headers={'Authorization': 'Bearer ' + tokens['weiwei']}).status_code == 200
        assert client.get('/me', headers={'Authorization': 'Bearer ' + tokens['weiwei']}).status_code == 401
        assert client.get('/me', headers={'Authorization': 'Bearer ' + tokens['sophia']}).status_code == 200


def test_restart_preserves_passwords_memberships_names_and_history(local_workspace):
    directory, records = local_workspace
    before = (directory / 'accounts.txt').read_bytes()
    changed_hash = accounts.hash_password('changed-by-the-owner')
    with db.connect() as connection:
        connection.execute('UPDATE users SET password_hash=? WHERE id=?', (changed_hash, 'weiwei'))
        connection.execute('DELETE FROM memberships WHERE user_id=?', ('sophia',))
        connection.execute('UPDATE workspaces SET name=? WHERE id=?', ('Renamed project', workspace.WORKSPACE_ID))
        connection.execute("INSERT INTO conversations(id,workspace_id,owner_id,provider,title,source_kind,state) VALUES(?,?,?,?,?,?,?)",
                           ('kept-chat', workspace.WORKSPACE_ID, 'weiwei', 'codex', 'Kept synthetic chat', 'export', 'snapshot'))
    workspace.create_workspace(db, directory)
    assert (directory / 'accounts.txt').read_bytes() == before
    with db.connect() as connection:
        assert connection.execute('SELECT password_hash FROM users WHERE id=?', ('weiwei',)).fetchone()[0] == changed_hash
        assert connection.execute('SELECT count(*) FROM memberships').fetchone()[0] == 1
        assert connection.execute('SELECT name FROM workspaces').fetchone()[0] == 'Renamed project'
        assert connection.execute('SELECT id FROM conversations').fetchone()[0] == 'kept-chat'


def test_interrupted_first_setup_reuses_saved_generated_passwords(tmp_path, monkeypatch):
    directory = tmp_path / 'setup'
    directory.mkdir()
    monkeypatch.setattr(db, 'DB_PATH', str(directory / 'workspace.db'))
    records = {uid: {'name': person['name'], 'email': person['email'], 'password': 'saved-private-' + uid + '-password'}
               for uid, person in workspace.PEOPLE.items()}
    workspace._write_accounts(directory / 'accounts.txt', records)
    workspace.create_workspace(db, directory)
    assert json.loads((directory / 'accounts.txt').read_text()) == records
    with db.connect() as connection:
        for row in connection.execute('SELECT * FROM users'):
            assert accounts.verify_password(records[row['id']]['password'], row['password_hash'])


def test_failed_account_write_does_not_commit_initial_setup_receipt(tmp_path, monkeypatch):
    directory = tmp_path / 'interrupted-setup'
    monkeypatch.setattr(db, 'DB_PATH', str(directory / 'workspace.db'))
    save_accounts = workspace._write_accounts

    def cannot_save(*args):
        raise OSError('Synthetic account write failure')

    monkeypatch.setattr(workspace, '_write_accounts', cannot_save)
    with pytest.raises(OSError, match='Synthetic account write failure'):
        workspace.create_workspace(db, directory)
    with db.connect() as connection:
        assert connection.execute('SELECT count(*) FROM users').fetchone()[0] == 0
        assert connection.execute('SELECT count(*) FROM workspaces').fetchone()[0] == 0
        assert not connection.execute("SELECT 1 FROM sqlite_master WHERE name='local_launcher_state'").fetchone()
    monkeypatch.setattr(workspace, '_write_accounts', save_accounts)
    workspace.create_workspace(db, directory)
    with db.connect() as connection:
        assert connection.execute('SELECT count(*) FROM memberships').fetchone()[0] == 2
        assert connection.execute("SELECT 1 FROM local_launcher_state WHERE key='workspace_seeded'").fetchone()


def test_missing_password_file_does_not_reset_existing_accounts(local_workspace):
    directory, _ = local_workspace
    (directory / 'accounts.txt').unlink()
    with db.connect() as connection:
        before = [tuple(row) for row in connection.execute('SELECT id,password_hash FROM users ORDER BY id')]
    workspace.create_workspace(db, directory)
    assert not (directory / 'accounts.txt').exists()
    with db.connect() as connection:
        after = [tuple(row) for row in connection.execute('SELECT id,password_hash FROM users ORDER BY id')]
    assert after == before


@pytest.mark.parametrize('sample_chats', [False, True])
@pytest.mark.parametrize('legacy_database', [False, True])
def test_deleted_starter_project_stays_deleted_in_both_modes(tmp_path, monkeypatch, sample_chats, legacy_database):
    monkeypatch.setattr(workspace, 'ROOT', tmp_path)
    directory = workspace.runtime_directory(sample_chats)
    monkeypatch.setattr(db, 'DB_PATH', str(directory / 'workspace.db'))
    account_file = workspace.create_workspace(db, directory)
    accounts_before = account_file.read_bytes()
    sample = workspace.sample_profile(directory / 'sources/sophia', 'sophia')
    source = sample['roots']['codex'][0] / 'rollout-sophia-sample.jsonl'
    original_log = source.read_bytes()
    with db.connect() as connection:
        hashes = [tuple(row) for row in connection.execute('SELECT id,password_hash FROM users ORDER BY id')]
        if legacy_database:
            connection.execute('DROP TABLE local_launcher_state')
        connection.execute('DELETE FROM memberships WHERE workspace_id=?', (workspace.WORKSPACE_ID,))
        connection.execute('DELETE FROM workspaces WHERE id=?', (workspace.WORKSPACE_ID,))
    for _ in range(2):
        workspace.create_workspace(db, directory)
    assert account_file.read_bytes() == accounts_before
    assert source.read_bytes() == original_log
    with db.connect() as connection:
        assert connection.execute('SELECT count(*) FROM workspaces').fetchone()[0] == 0
        assert connection.execute('SELECT count(*) FROM memberships').fetchone()[0] == 0
        assert [tuple(row) for row in connection.execute('SELECT id,password_hash FROM users ORDER BY id')] == hashes
        assert connection.execute("SELECT key FROM local_launcher_state").fetchall()[0][0] == 'workspace_seeded'


def test_legacy_setup_receipt_preserves_removed_members(local_workspace):
    directory, records = local_workspace
    with db.connect() as connection:
        connection.execute('DROP TABLE local_launcher_state')
        connection.execute('DELETE FROM memberships WHERE user_id=?', ('sophia',))
    workspace.create_workspace(db, directory)
    with db.connect() as connection:
        assert [tuple(row) for row in connection.execute('SELECT user_id,role FROM memberships')] == [('weiwei', 'owner')]
        assert connection.execute("SELECT 1 FROM local_launcher_state WHERE key='workspace_seeded'").fetchone()


def test_credentials_symlink_is_refused_without_changing_target(tmp_path, monkeypatch):
    directory = tmp_path / 'setup'
    directory.mkdir()
    target = tmp_path / 'unrelated.txt'
    target.write_text('keep me')
    (directory / 'accounts.txt').symlink_to(target)
    monkeypatch.setattr(db, 'DB_PATH', str(directory / 'workspace.db'))
    with pytest.raises(SystemExit, match='symbolic link'):
        workspace.create_workspace(db, directory)
    assert target.read_text() == 'keep me'
    assert not (directory / 'workspace.db').exists()


def test_one_mac_accounts_use_only_their_own_provider_in_the_approved_folder(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(workspace.ROOT))
    from clients.local_workspace import LocalWorkspace

    project = tmp_path / 'demo'
    demo = workspace.prepare_profiles(sources, tmp_path / 'fixtures', True)
    # Both providers' logs record the exact same approved directory. Each
    # account still sees only its own source. All files live under tmp_path.
    project.mkdir()
    roots = {}
    for profile in demo.values():
        roots.update(profile['roots'])
        original = str(profile['approved_projects'][0])
        for paths in profile['roots'].values():
            for root in paths:
                for path in root.rglob('*.jsonl'):
                    path.write_text(path.read_text().replace(original, str(project)))
    monkeypatch.setattr(sources, 'default_roots', lambda: roots)
    profiles = workspace.prepare_profiles(sources, tmp_path / 'normal', False, project)
    bridge = LocalWorkspace(workspace.WORKSPACE_ID, profiles, tmp_path / 'normal')
    for uid, provider in [('weiwei', 'claude'), ('sophia', 'codex')]:
        assert profiles[uid] == {'roots': {provider: roots[provider]}, 'approved_projects': [project]}
        items = bridge.profiles[uid].catalog()
        assert [(r['external_id'], r['provider']) for r in items] == [('workspace-synthetic-' + uid, provider)]
        assert bridge.profiles[uid].read(items[0])


def test_samples_use_the_right_providers_without_consulting_real_roots(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(workspace.ROOT))
    from clients.local_workspace import LocalWorkspace

    monkeypatch.setattr(sources, 'default_roots', lambda: pytest.fail('Sample mode must not read real roots'))
    samples = workspace.prepare_profiles(sources, tmp_path, True)
    bridge = LocalWorkspace(workspace.WORKSPACE_ID, samples, tmp_path)
    for uid, provider in [('weiwei', 'claude'), ('sophia', 'codex')]:
        catalog = bridge.profiles[uid].catalog()
        assert [row['provider'] for row in catalog] == [provider]
        assert 'synthetic' in catalog[0]['title'].lower()
        assert Path(catalog[0]['path']).is_relative_to(tmp_path / 'sources' / uid)
        assert bridge.profiles[uid].read(catalog[0])
    assert workspace.runtime_directory(True) != workspace.runtime_directory(False)


def test_no_project_means_no_real_log_access(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, 'default_roots', lambda: pytest.fail('No project must not discover real source roots'))
    profiles = workspace.prepare_profiles(sources, tmp_path, False)
    assert profiles['weiwei'] == {'roots': {'claude': []}, 'approved_projects': []}
    assert profiles['sophia'] == {'roots': {'codex': []}, 'approved_projects': []}
    assert not (tmp_path / 'sources').exists()


def test_course_project_and_missing_folder_are_not_accepted(tmp_path):
    with pytest.raises(workspace.argparse.ArgumentTypeError, match='CS146S project is excluded'):
        workspace.approved_project(workspace.ROOT.parent)
    with pytest.raises(workspace.argparse.ArgumentTypeError, match='CS146S project is excluded'):
        workspace.approved_project(workspace.ROOT.parent.parent)
    with pytest.raises(workspace.argparse.ArgumentTypeError, match='CS146S project is excluded'):
        workspace.approved_project(workspace.ROOT)
    alias = tmp_path / 'course-alias'
    alias.symlink_to(workspace.ROOT.parent, target_is_directory=True)
    with pytest.raises(workspace.argparse.ArgumentTypeError, match='CS146S project is excluded'):
        workspace.approved_project(alias)
    with pytest.raises(workspace.argparse.ArgumentTypeError, match='existing folder'):
        workspace.approved_project(tmp_path / 'missing')


def test_sample_sources_preserve_appended_rehearsal_turns(tmp_path):
    profile = workspace.sample_profile(tmp_path, 'sophia')
    log = profile['roots']['codex'][0] / 'rollout-sophia-sample.jsonl'
    with log.open('a') as stream:
        stream.write('{"note":"preserve this rehearsal record"}\n')
    workspace.sample_profile(tmp_path, 'sophia')
    assert log.read_text().endswith('{"note":"preserve this rehearsal record"}\n')

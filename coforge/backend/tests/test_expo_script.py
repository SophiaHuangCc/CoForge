"""The solo shortcut must keep its database, sources, and listener isolated."""
import importlib.util
from pathlib import Path

import pytest

from app import conversation_sources as sources, db


SPEC = importlib.util.spec_from_file_location('coforge_expo', Path(__file__).resolve().parents[2] / 'scripts/expo.py')
expo = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(expo)


def test_workspace_starts_empty_and_restart_preserves_work(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'isolated-expo.db'))
    expo.create_workspace(db)
    with db.connect() as connection:
        assert connection.execute('SELECT count(*) FROM conversations').fetchone()[0] == 0
        assert {row['user_id']: row['role'] for row in connection.execute('SELECT * FROM memberships')} == {
            'weiwei': 'owner', 'sophia': 'member'}
        connection.execute('UPDATE workspaces SET name=? WHERE id=?', ('My rehearsal', expo.WORKSPACE_ID))
        connection.execute('DELETE FROM memberships WHERE user_id=?', ('sophia',))
    expo.create_workspace(db)
    with db.connect() as connection:
        assert connection.execute('SELECT name FROM workspaces').fetchone()[0] == 'My rehearsal'
        assert connection.execute('SELECT count(*) FROM memberships').fetchone()[0] == 1


@pytest.mark.parametrize('sample_chats', [False, True])
@pytest.mark.parametrize('legacy_database', [False, True])
def test_deleted_expo_project_stays_deleted_after_restart(tmp_path, monkeypatch, sample_chats, legacy_database):
    monkeypatch.setattr(expo, 'ROOT', tmp_path)
    directory = expo.runtime_directory(sample_chats)
    monkeypatch.setattr(db, 'DB_PATH', str(directory / 'expo.db'))
    expo.create_workspace(db)
    with db.connect() as connection:
        if legacy_database:
            connection.execute('DROP TABLE local_launcher_state')
        connection.execute('DELETE FROM memberships WHERE workspace_id=?', (expo.WORKSPACE_ID,))
        connection.execute('DELETE FROM workspaces WHERE id=?', (expo.WORKSPACE_ID,))
    for _ in range(2):
        expo.create_workspace(db)
    with db.connect() as connection:
        assert connection.execute('SELECT count(*) FROM workspaces').fetchone()[0] == 0
        assert connection.execute('SELECT count(*) FROM memberships').fetchone()[0] == 0
        assert connection.execute("SELECT 1 FROM local_launcher_state WHERE key='expo_seeded'").fetchone()


def test_legacy_expo_setup_preserves_removed_members(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'legacy.db'))
    expo.create_workspace(db)
    with db.connect() as connection:
        connection.execute('DROP TABLE local_launcher_state')
        connection.execute('DELETE FROM memberships WHERE user_id=?', ('sophia',))
    expo.create_workspace(db)
    with db.connect() as connection:
        assert [tuple(row) for row in connection.execute('SELECT user_id,role FROM memberships')] == [('weiwei', 'owner')]


def test_sample_catalog_uses_only_sample_roots_and_preserves_appended_turns(tmp_path, monkeypatch):
    # Save these module attributes so this test cannot change subsequent parsers.
    monkeypatch.setattr(sources, 'ROOTS', sources.ROOTS)
    monkeypatch.setattr(sources, 'default_roots', sources.default_roots)
    roots = expo.prepare_sample_sources(tmp_path / 'sample')
    expo.configure_sample_sources(sources, roots)
    catalog = sources.catalog(force=True)
    assert {item['provider'] for item in catalog} == {'codex', 'claude'}
    assert len(catalog) == 2
    for item in catalog:
        assert Path(item['path']).is_relative_to(tmp_path / 'sample')
        assert 'synthetic' in item['title'].lower()
        events = sources.read_source(item)
        assert events and any(event['role'] == 'user' for event in events)
    assert sources.default_roots() == roots
    assert not sources.allowed(tmp_path / 'unrelated/private-chat.jsonl', 'codex')
    log = Path(next(item['path'] for item in catalog if item['provider'] == 'codex'))
    original = log.read_text()
    log.write_text(original + '{"rehearsal_note":"keep this appended record"}\n')
    expo.prepare_sample_sources(tmp_path / 'sample')
    assert log.read_text().endswith('{"rehearsal_note":"keep this appended record"}\n')
    assert expo.runtime_directory(True) != expo.runtime_directory(False)


def test_an_occupied_port_is_left_alone():
    with expo.reserve_port(0) as listener:
        port = listener.getsockname()[1]
        with pytest.raises(SystemExit, match='No process was stopped'):
            expo.reserve_port(port)
        assert listener.getsockname() == ('127.0.0.1', port)

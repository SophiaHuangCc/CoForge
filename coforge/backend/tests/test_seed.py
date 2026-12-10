"""Development fixtures respect deletion and migrate old temporary stores once."""
import pytest

from app import conversations, db, seed
from test_workflow import client, workspace


@pytest.mark.parametrize('legacy_database', [False, True])
def test_deleted_demo_is_not_reseeded_even_when_deleted_before_first_updated_seed(client, legacy_database):
    kept = workspace(client)
    seed.main()
    if legacy_database:
        with db.connect() as connection:
            connection.execute('DROP TABLE fixture_seed_state')
    response = client.delete('/workspaces/demo-workspace')
    assert response.status_code == 200, response.text
    for _ in range(2):
        seed.main()
    assert [row['id'] for row in client.get('/workspaces').json()] == [kept]
    with db.connect() as connection:
        assert connection.execute('SELECT count(*) FROM sessions').fetchone()[0] == 0
        assert connection.execute('SELECT count(*) FROM conversations').fetchone()[0] == 0
        assert connection.execute('SELECT count(*) FROM agent_connections').fetchone()[0] == 0
        assert [row['id'] for row in connection.execute('SELECT id FROM fixture_seed_state')] == ['demo-workspace']


def test_seed_restart_preserves_changed_project_removed_members_and_deleted_examples(client):
    seed.main()
    with db.connect() as connection:
        connection.execute("UPDATE workspaces SET name='Renamed by a person' WHERE id='demo-workspace'")
        connection.execute("DELETE FROM memberships WHERE workspace_id='demo-workspace' AND user_id='weiwei'")
        connection.execute("UPDATE conversations SET title='Edited example title' WHERE id='example-auth-conversation'")
    assert client.delete('/conversations/example-context-conversation').status_code == 200
    seed.main()
    with db.connect() as connection:
        assert connection.execute("SELECT name FROM workspaces WHERE id='demo-workspace'").fetchone()[0] == 'Renamed by a person'
        assert [row['user_id'] for row in connection.execute("SELECT user_id FROM memberships WHERE workspace_id='demo-workspace'")] == ['sophia']
        assert [tuple(row) for row in connection.execute('SELECT id,title FROM conversations')] == [('example-auth-conversation', 'Edited example title')]


def test_first_seed_migrates_legacy_fixture_sessions_without_rewriting_user_work(client):
    legacy = ('Developer: How should we get conversations into a shared workspace?\n'
              'Goal: Give teammates useful context without requiring direct agent integrations.\n'
              'Decision: Start with manually pasted transcripts through a single ingestion API.\n'
              'Discovery: Separating ingestion from extraction keeps the interface responsive.\n'
              'Question: Which transcript export formats should we support next?')
    with db.connect() as connection:
        connection.execute("INSERT INTO workspaces VALUES('demo-workspace','Custom legacy name','Preserve description')")
        connection.execute("INSERT INTO memberships VALUES('demo-workspace','sophia','owner')")
        connection.execute("INSERT INTO sessions(id,workspace_id,user_id,title,transcript,source,status) VALUES(?,?,?,?,?,?,'completed')",
                           ('legacy-fixture', 'demo-workspace', 'sophia', 'Old fixture title', legacy, 'Synthetic fixture'))
        connection.execute("INSERT INTO sessions(id,workspace_id,user_id,title,transcript,source,status) VALUES(?,?,?,?,?,?,'queued')",
                           ('user-report', 'demo-workspace', 'sophia', seed.EXAMPLES[0][1], 'Actual user work.', 'Manual upload'))
        connection.execute("INSERT INTO jobs(session_id,status) VALUES('user-report','queued')")
    seed.main()
    seed.main()
    with db.connect() as connection:
        assert [row['session_id'] for row in connection.execute('SELECT session_id FROM thread_updates')] == ['legacy-fixture']
        assert connection.execute('SELECT count(*) FROM conversations').fetchone()[0] == 2
        assert connection.execute('SELECT count(*) FROM sessions').fetchone()[0] == 2
        assert connection.execute("SELECT transcript FROM sessions WHERE id='legacy-fixture'").fetchone()[0] == legacy
        assert connection.execute("SELECT status FROM jobs WHERE session_id='user-report'").fetchone()[0] == 'queued'
        assert tuple(connection.execute("SELECT name,description FROM workspaces WHERE id='demo-workspace'").fetchone()) == ('Custom legacy name', 'Preserve description')
        assert [row['user_id'] for row in connection.execute('SELECT user_id FROM memberships')] == ['sophia']


def test_seed_failure_rolls_back_fixture_receipt_and_all_partial_examples(client, monkeypatch):
    original = conversations.apply_messages

    def fail(*args):
        raise RuntimeError('Synthetic failure during fixture messages')

    monkeypatch.setattr(conversations, 'apply_messages', fail)
    with pytest.raises(RuntimeError, match='Synthetic failure'):
        seed.main()
    with db.connect() as connection:
        for table in ('workspaces', 'sessions', 'knowledge', 'threads', 'conversations', 'agent_connections'):
            assert connection.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == 0
        assert not connection.execute("SELECT 1 FROM sqlite_master WHERE name='fixture_seed_state'").fetchone()
    monkeypatch.setattr(conversations, 'apply_messages', original)
    seed.main()
    with db.connect() as connection:
        assert connection.execute('SELECT count(*) FROM conversations').fetchone()[0] == 2
        assert connection.execute('SELECT count(*) FROM sessions').fetchone()[0] == 3


def test_failed_delete_does_not_record_legacy_fixture_as_deleted(client):
    with db.connect() as connection:
        connection.execute("INSERT INTO workspaces VALUES('demo-workspace','Legacy demo','Synthetic')")
        connection.execute("INSERT INTO memberships VALUES('demo-workspace','sophia','member')")
    assert client.delete('/workspaces/demo-workspace').status_code == 403
    with db.connect() as connection:
        assert not connection.execute("SELECT 1 FROM sqlite_master WHERE name='fixture_seed_state'").fetchone()
    seed.main()
    with db.connect() as connection:
        assert connection.execute('SELECT count(*) FROM conversations').fetchone()[0] == 2

import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

DB_PATH = os.getenv('DATABASE_PATH', 'shared-context.db')
# Upper bound for any client-supplied position or count; far past 2**63 SQLite raises.
MAX_INTEGER = 2 ** 40


def check_readable():
    """Probe the real workspace schema without creating a missing database."""
    uri = Path(DB_PATH).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        db.execute('SELECT id FROM workspaces LIMIT 1').fetchone()


@contextmanager
def connect():
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    db.execute('PRAGMA busy_timeout = 30000')
    # On every write, not just deletes: the bytes of an event rewritten earlier also have to go.
    db.execute('PRAGMA secure_delete = ON')
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

def checkpoint():
    """Best effort: rewrite the file and flush the WAL so a committed purge's bytes leave the disk now.
    Secure delete alone is not enough: moving rows between pages can leave text behind."""
    for statement in ('VACUUM', 'PRAGMA wal_checkpoint(TRUNCATE)'):
        try:
            with connect() as db:
                db.execute('PRAGMA busy_timeout = 1000')
                db.execute(statement).fetchone()
        except sqlite3.OperationalError:
            pass


def add_columns(db, table, columns):
    existing = {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}
    for name, definition in columns.items():
        if name not in existing:
            db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {definition}')


def initialize():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    # Holds every shared chat and password hash. SQLite gives its WAL files the same mode.
    Path(DB_PATH).touch(mode=0o600, exist_ok=True)
    for suffix in ('', '-wal', '-shm'):
        if Path(DB_PATH + suffix).exists():
            os.chmod(DB_PATH + suffix, 0o600)
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS memberships(workspace_id TEXT REFERENCES workspaces(id),user_id TEXT,role TEXT CHECK(role IN ('owner','admin','member')),PRIMARY KEY(workspace_id,user_id));
        CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,workspace_id TEXT REFERENCES workspaces(id),user_id TEXT,title TEXT,transcript TEXT,source TEXT,status TEXT DEFAULT 'queued',summary TEXT,error TEXT,created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE TABLE IF NOT EXISTS jobs(session_id TEXT PRIMARY KEY REFERENCES sessions(id),status TEXT DEFAULT 'queued',attempts INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS knowledge(id TEXT PRIMARY KEY,session_id TEXT REFERENCES sessions(id),category TEXT,content TEXT,quote TEXT,status TEXT DEFAULT 'proposed',edited_by TEXT,updated_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE TABLE IF NOT EXISTS edits(id INTEGER PRIMARY KEY,knowledge_id TEXT REFERENCES knowledge(id),user_id TEXT,old_content TEXT,new_content TEXT,old_status TEXT,new_status TEXT,created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE TABLE IF NOT EXISTS agent_connections(
          id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id), owner_id TEXT NOT NULL,
          name TEXT NOT NULL, provider TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
          read_context INTEGER NOT NULL DEFAULT 1, state TEXT NOT NULL DEFAULT 'active',
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), last_seen_at TEXT,
          revoked_at TEXT);
        CREATE TABLE IF NOT EXISTS threads(
          id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id),
          connection_id TEXT REFERENCES agent_connections(id), owner_id TEXT NOT NULL,
          external_id TEXT, title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
          coverage TEXT NOT NULL DEFAULT 'published_updates',
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
          updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
          UNIQUE(connection_id,external_id));
        CREATE TABLE IF NOT EXISTS thread_updates(
          id TEXT PRIMARY KEY,thread_id TEXT NOT NULL REFERENCES threads(id),
          connection_id TEXT NOT NULL REFERENCES agent_connections(id),
          external_id TEXT NOT NULL,payload_hash TEXT NOT NULL,
          session_id TEXT NOT NULL UNIQUE REFERENCES sessions(id),
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
          UNIQUE(thread_id,external_id));
        CREATE TABLE IF NOT EXISTS comments(
          id TEXT PRIMARY KEY,thread_id TEXT NOT NULL REFERENCES threads(id),user_id TEXT NOT NULL,
          content TEXT NOT NULL,kind TEXT NOT NULL DEFAULT 'comment',
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE TABLE IF NOT EXISTS comment_sources(
          comment_id TEXT PRIMARY KEY REFERENCES comments(id),
          session_id TEXT NOT NULL UNIQUE REFERENCES sessions(id));
        CREATE TABLE IF NOT EXISTS conversations(
          id TEXT PRIMARY KEY,workspace_id TEXT NOT NULL REFERENCES workspaces(id),owner_id TEXT NOT NULL,
          provider TEXT NOT NULL,external_id TEXT,title TEXT NOT NULL,source_kind TEXT NOT NULL,
          source_locator TEXT,state TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 0,
          source_mtime REAL,source_size INTEGER,synced_at TEXT,checked_at TEXT,error TEXT,
          message_count INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE TABLE IF NOT EXISTS conversation_messages(
          id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL REFERENCES conversations(id),external_id TEXT NOT NULL,
          ordinal INTEGER NOT NULL,role TEXT NOT NULL,content TEXT NOT NULL,timestamp TEXT NOT NULL,
          content_hash TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,UNIQUE(conversation_id,external_id));
        CREATE TABLE IF NOT EXISTS answering_settings(
          workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id),provider TEXT NOT NULL,model TEXT NOT NULL,
          updated_by TEXT NOT NULL,updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE TABLE IF NOT EXISTS questions(
          id TEXT PRIMARY KEY,workspace_id TEXT NOT NULL REFERENCES workspaces(id),user_id TEXT NOT NULL,
          request_id TEXT NOT NULL,payload_hash TEXT NOT NULL,question TEXT NOT NULL,answer TEXT NOT NULL,
          citations TEXT NOT NULL,scope TEXT NOT NULL,provider TEXT NOT NULL,model TEXT NOT NULL,
          insufficient_evidence INTEGER NOT NULL,coverage TEXT NOT NULL,
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
          UNIQUE(workspace_id,request_id));
        CREATE TABLE IF NOT EXISTS users(
          id TEXT PRIMARY KEY,name TEXT NOT NULL,email TEXT NOT NULL UNIQUE COLLATE NOCASE,password_hash TEXT NOT NULL,
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE TABLE IF NOT EXISTS auth_sessions(
          token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),expires_at TEXT NOT NULL,
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE TABLE IF NOT EXISTS invites(
          id TEXT PRIMARY KEY,workspace_id TEXT NOT NULL REFERENCES workspaces(id),code_hash TEXT NOT NULL UNIQUE,
          created_by TEXT NOT NULL,expires_at TEXT NOT NULL,used_by TEXT,used_at TEXT,revoked_at TEXT,
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE TABLE IF NOT EXISTS conversation_summaries(
          id TEXT PRIMARY KEY,conversation_id TEXT NOT NULL REFERENCES conversations(id),
          generator TEXT NOT NULL CHECK(generator IN ('model','agent')),provider TEXT,model TEXT,created_by TEXT NOT NULL,
          source_revision INTEGER NOT NULL,through_ordinal INTEGER NOT NULL,content TEXT NOT NULL,coverage TEXT NOT NULL,
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE INDEX IF NOT EXISTS conversation_summaries_source ON conversation_summaries(conversation_id,created_at);
        CREATE INDEX IF NOT EXISTS conversations_workspace ON conversations(workspace_id,state);
        CREATE INDEX IF NOT EXISTS conversation_messages_source ON conversation_messages(conversation_id,active,ordinal);
        CREATE INDEX IF NOT EXISTS questions_workspace ON questions(workspace_id,created_at);
        CREATE INDEX IF NOT EXISTS threads_workspace ON threads(workspace_id,updated_at);
        CREATE INDEX IF NOT EXISTS sessions_workspace ON sessions(workspace_id,created_at);
        CREATE INDEX IF NOT EXISTS knowledge_session ON knowledge(session_id);
        CREATE INDEX IF NOT EXISTS updates_thread ON thread_updates(thread_id,created_at);
        CREATE INDEX IF NOT EXISTS comments_thread ON comments(thread_id,created_at);
        ''')

        db.execute('PRAGMA journal_mode=WAL')
        # v2 migration: idempotency is per connected thread, not globally per
        # agent. Rebuilding this internal table preserves all sources and IDs.
        db.execute('BEGIN IMMEDIATE')
        # SQLite cannot alter a CHECK constraint. Rebuild the old membership
        # table before creating any tables that reference its composite key.
        # Concurrent startup rechecks the schema only after obtaining that lock.
        membership_schema = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='memberships'").fetchone()['sql']
        if "'admin'" not in membership_schema:
            db.execute("""CREATE TABLE memberships_v7(
              workspace_id TEXT REFERENCES workspaces(id),user_id TEXT,
              role TEXT CHECK(role IN ('owner','admin','member')),PRIMARY KEY(workspace_id,user_id))""")
            db.execute('INSERT INTO memberships_v7 SELECT workspace_id,user_id,role FROM memberships')
            db.execute('DROP TABLE memberships')
            db.execute('ALTER TABLE memberships_v7 RENAME TO memberships')
        db.execute("""CREATE TABLE IF NOT EXISTS agent_pairings(
            code_hash TEXT NOT NULL UNIQUE,workspace_id TEXT NOT NULL,user_id TEXT NOT NULL,expires_at TEXT NOT NULL,
            PRIMARY KEY(workspace_id,user_id),
            FOREIGN KEY(workspace_id,user_id) REFERENCES memberships(workspace_id,user_id) ON DELETE CASCADE)""")
        add_columns(db, 'agent_pairings', {'share_device': 'INTEGER NOT NULL DEFAULT 0'})
        db.execute("""CREATE TABLE IF NOT EXISTS sharing_devices(
            connection_id TEXT PRIMARY KEY REFERENCES agent_connections(id) ON DELETE CASCADE,
            assistant_id TEXT NOT NULL UNIQUE REFERENCES agent_connections(id) ON DELETE CASCADE,
            installation_id TEXT NOT NULL,workspace_id TEXT NOT NULL,owner_id TEXT NOT NULL,
            catalog TEXT NOT NULL DEFAULT '[]',polled_at TEXT,
            UNIQUE(workspace_id,owner_id,installation_id),
            FOREIGN KEY(workspace_id,owner_id) REFERENCES memberships(workspace_id,user_id) ON DELETE CASCADE)""")
        legacy = False
        for index in db.execute('PRAGMA index_list(thread_updates)').fetchall():
            columns = [r['name'] for r in db.execute('PRAGMA index_info("' + index['name'].replace('"','""') + '")').fetchall()]
            if index['unique'] and columns == ['connection_id','external_id']:
                legacy = True
        if legacy:
            db.execute("""CREATE TABLE thread_updates_v2(
              id TEXT PRIMARY KEY,thread_id TEXT NOT NULL REFERENCES threads(id),
              connection_id TEXT NOT NULL REFERENCES agent_connections(id),
              external_id TEXT NOT NULL,payload_hash TEXT NOT NULL,
              session_id TEXT NOT NULL UNIQUE REFERENCES sessions(id),
              created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
              UNIQUE(thread_id,external_id))""")
            db.execute('INSERT INTO thread_updates_v2 SELECT * FROM thread_updates')
            db.execute('DROP TABLE thread_updates')
            db.execute('ALTER TABLE thread_updates_v2 RENAME TO thread_updates')
            db.execute('CREATE INDEX updates_thread ON thread_updates(thread_id,created_at)')
        columns = {r['name'] for r in db.execute('PRAGMA table_info(knowledge)').fetchall()}
        if 'revision' not in columns:
            db.execute('ALTER TABLE knowledge ADD COLUMN revision INTEGER NOT NULL DEFAULT 0')
        # Additive: shared history stores typed events and which computer sent them.
        add_columns(db, 'conversations', {
            'device_source_id': 'TEXT', 'device_version': 'INTEGER NOT NULL DEFAULT 0',
            'sync_pending': 'INTEGER NOT NULL DEFAULT 0',
            'connection_id': 'TEXT', 'device_name': 'TEXT', 'project_label': 'TEXT',
            'event_count': 'INTEGER NOT NULL DEFAULT 0', 'tool_count': 'INTEGER NOT NULL DEFAULT 0',
            'last_event_at': 'TEXT', 'detail': "TEXT NOT NULL DEFAULT 'messages'", 'source_event_total': 'INTEGER'})
        add_columns(db, 'conversation_messages', {
            'kind': "TEXT NOT NULL DEFAULT 'message'", 'tool_name': 'TEXT', 'call_id': 'TEXT', 'meta': 'TEXT',
            'truncated': 'INTEGER NOT NULL DEFAULT 0', 'full_chars': 'INTEGER'})
        add_columns(db, 'agent_connections', {
            'can_capture': 'INTEGER NOT NULL DEFAULT 0', 'can_read_history': 'INTEGER NOT NULL DEFAULT 0',
            'history_read_only': 'INTEGER NOT NULL DEFAULT 0'})
        add_columns(db, 'questions', {'used_conversations': 'TEXT'})
        db.execute('CREATE INDEX IF NOT EXISTS conversations_sharing_device ON conversations(connection_id) WHERE device_source_id IS NOT NULL')
        db.execute('CREATE INDEX IF NOT EXISTS conversation_messages_kind ON conversation_messages(conversation_id,active,kind,ordinal)')
        db.execute("UPDATE conversations SET event_count=message_count WHERE event_count=0 AND message_count>0")
        db.execute("UPDATE workspaces SET name='CoForge' WHERE id='demo-workspace' AND name='Shared Context'")
        if db.execute('PRAGMA user_version').fetchone()[0] < 9:
            db.execute("""CREATE TABLE chat_activity_days(
                conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                day TEXT NOT NULL, PRIMARY KEY(conversation_id,day)) WITHOUT ROWID""")
            # Older databases know when a chat was first shared. A last poll is
            # not proof the content changed, so do not invent prior sync dates.
            db.execute("""INSERT INTO chat_activity_days SELECT id,date(created_at)
                          FROM conversations WHERE date(created_at) IS NOT NULL""")
            db.execute("""CREATE TRIGGER activity_on_share AFTER INSERT ON conversations
                BEGIN INSERT OR IGNORE INTO chat_activity_days VALUES(NEW.id,date(NEW.created_at)); END""")
            db.execute("""CREATE TRIGGER activity_on_sync AFTER UPDATE OF synced_at ON conversations
                WHEN NEW.revision > OLD.revision AND NEW.synced_at IS NOT NULL
                BEGIN INSERT OR IGNORE INTO chat_activity_days VALUES(NEW.id,date(NEW.synced_at)); END""")
            db.execute('PRAGMA user_version=9')

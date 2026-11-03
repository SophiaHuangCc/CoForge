import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DB_PATH = os.getenv('DATABASE_PATH', 'shared-context.db')

@contextmanager
def connect():
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

def initialize():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS memberships(workspace_id TEXT REFERENCES workspaces(id),user_id TEXT,role TEXT CHECK(role IN ('owner','member')),PRIMARY KEY(workspace_id,user_id));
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
        CREATE INDEX IF NOT EXISTS conversations_workspace ON conversations(workspace_id,state);
        CREATE INDEX IF NOT EXISTS conversation_messages_source ON conversation_messages(conversation_id,active,ordinal);
        CREATE INDEX IF NOT EXISTS questions_workspace ON questions(workspace_id,created_at);
        CREATE INDEX IF NOT EXISTS threads_workspace ON threads(workspace_id,updated_at);
        CREATE INDEX IF NOT EXISTS sessions_workspace ON sessions(workspace_id,created_at);
        CREATE INDEX IF NOT EXISTS knowledge_session ON knowledge(session_id);
        CREATE INDEX IF NOT EXISTS updates_thread ON thread_updates(thread_id,created_at);
        CREATE INDEX IF NOT EXISTS comments_thread ON comments(thread_id,created_at);
        ''')

        # v2 migration: idempotency is per connected thread, not globally per
        # agent. Rebuilding this internal table preserves all sources and IDs.
        db.execute('BEGIN IMMEDIATE')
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
        db.execute("UPDATE workspaces SET name='CoForge' WHERE id='demo-workspace' AND name='Shared Context'")
        db.execute('PRAGMA user_version=4')

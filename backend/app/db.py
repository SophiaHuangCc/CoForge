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
        CREATE TABLE IF NOT EXISTS pending_questions(
          id TEXT PRIMARY KEY,workspace_id TEXT NOT NULL REFERENCES workspaces(id),user_id TEXT NOT NULL,
          request_id TEXT NOT NULL,payload_hash TEXT NOT NULL,question TEXT NOT NULL,scope TEXT NOT NULL,
          sources TEXT NOT NULL,spec TEXT NOT NULL,coverage TEXT NOT NULL,
          state TEXT NOT NULL DEFAULT 'pending',error TEXT,question_id TEXT,device_id TEXT,claimed_at TEXT,
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
          UNIQUE(workspace_id,request_id));
        CREATE TABLE IF NOT EXISTS users(
          id TEXT PRIMARY KEY,email TEXT NOT NULL UNIQUE,name TEXT NOT NULL,password_hash TEXT NOT NULL,
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE TABLE IF NOT EXISTS user_sessions(
          token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),expires_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS invites(
          id TEXT PRIMARY KEY,code_hash TEXT NOT NULL UNIQUE,workspace_id TEXT NOT NULL REFERENCES workspaces(id),
          created_by TEXT NOT NULL,expires_at TEXT NOT NULL,revoked_at TEXT,
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE TABLE IF NOT EXISTS pairing_codes(
          code_hash TEXT PRIMARY KEY,workspace_id TEXT NOT NULL REFERENCES workspaces(id),user_id TEXT NOT NULL,
          expires_at TEXT NOT NULL,used_at TEXT,api_base TEXT,
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE TABLE IF NOT EXISTS devices(
          id TEXT PRIMARY KEY,workspace_id TEXT NOT NULL REFERENCES workspaces(id),user_id TEXT NOT NULL,
          name TEXT NOT NULL,folder TEXT NOT NULL,token_hash TEXT NOT NULL UNIQUE,
          created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
          last_seen_at TEXT,last_sync_at TEXT,revoked_at TEXT);
        CREATE TABLE IF NOT EXISTS conversation_summaries(
          conversation_id TEXT PRIMARY KEY REFERENCES conversations(id),revision INTEGER NOT NULL,
          kind TEXT NOT NULL,data TEXT NOT NULL,model TEXT,error TEXT,
          generated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
        CREATE TABLE IF NOT EXISTS commits(
          workspace_id TEXT NOT NULL REFERENCES workspaces(id),sha TEXT NOT NULL,user_id TEXT NOT NULL,
          author TEXT NOT NULL,subject TEXT NOT NULL,committed_at TEXT NOT NULL,files TEXT NOT NULL,
          branch TEXT NOT NULL DEFAULT '',
          received_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
          PRIMARY KEY(workspace_id,sha));
        CREATE TABLE IF NOT EXISTS workspace_visits(
          workspace_id TEXT NOT NULL REFERENCES workspaces(id),user_id TEXT NOT NULL,seen_at TEXT NOT NULL,
          PRIMARY KEY(workspace_id,user_id));
        CREATE TABLE IF NOT EXISTS summary_history(
          id INTEGER PRIMARY KEY AUTOINCREMENT,conversation_id TEXT NOT NULL REFERENCES conversations(id),
          generated_at TEXT NOT NULL,from_message INTEGER NOT NULL,to_message INTEGER NOT NULL,
          update_text TEXT NOT NULL,headline TEXT NOT NULL,status TEXT NOT NULL,decisions TEXT NOT NULL,model TEXT);
        CREATE INDEX IF NOT EXISTS summary_history_conversation ON summary_history(conversation_id,id);
        CREATE TABLE IF NOT EXISTS held_chats(
          device_id TEXT NOT NULL REFERENCES devices(id),workspace_id TEXT NOT NULL,user_id TEXT NOT NULL,
          provider TEXT NOT NULL,external_id TEXT NOT NULL,title TEXT NOT NULL,message_count INTEGER NOT NULL,
          decision TEXT,updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
          PRIMARY KEY(device_id,provider,external_id));
        CREATE INDEX IF NOT EXISTS commits_workspace ON commits(workspace_id,committed_at);
        CREATE INDEX IF NOT EXISTS devices_workspace ON devices(workspace_id,user_id);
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
        db.execute("UPDATE workspaces SET name='CoTaste' WHERE id='demo-workspace' AND name='Shared Context'")
        # v5: device-synced conversations carry metadata (folder, files changed).
        columns = {r['name'] for r in db.execute('PRAGMA table_info(conversations)').fetchall()}
        for name, ddl in (('device_id', 'TEXT'), ('project', "TEXT NOT NULL DEFAULT ''"),
                          ('files_touched', "TEXT NOT NULL DEFAULT '[]'"), ('last_activity_at', 'TEXT'),
                          ('title_locked', 'INTEGER NOT NULL DEFAULT 0')):
            if name not in columns:
                db.execute(f'ALTER TABLE conversations ADD COLUMN {name} {ddl}')
        db.execute('CREATE INDEX IF NOT EXISTS conversations_device ON conversations(workspace_id,device_id,external_id)')
        # A connected computer that can answer questions with its owner's Claude Code checks in here.
        if 'agent_seen_at' not in {r['name'] for r in db.execute('PRAGMA table_info(devices)').fetchall()}:
            db.execute('ALTER TABLE devices ADD COLUMN agent_seen_at TEXT')
        if 'tour' not in {r['name'] for r in db.execute('PRAGMA table_info(users)').fetchall()}:
            db.execute("ALTER TABLE users ADD COLUMN tour TEXT NOT NULL DEFAULT '[]'")
        if 'google_sub' not in {r['name'] for r in db.execute('PRAGMA table_info(users)').fetchall()}:
            db.execute('ALTER TABLE users ADD COLUMN google_sub TEXT')
        db.execute('PRAGMA user_version=5')

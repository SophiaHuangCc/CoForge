#!/usr/bin/env python3
"""Run the solo expo on this computer. No installer, account setup, or remote server.

    python3 scripts/expo.py
    python3 scripts/expo.py --sample-chats

The two identities are a local demonstration. Selected conversations are stored
in an isolated database; no conversation is shared just by starting this script.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ID = 'expo-workspace'


def runtime_directory(sample_chats):
    return ROOT / '.expo' / 'sample' if sample_chats else ROOT / '.expo'


def reserve_port(port):
    """Keep the port reserved through setup; never stop whatever already owns it."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind(('127.0.0.1', port))
        listener.listen(128)
    except OSError:
        listener.close()
        raise SystemExit(f'Port {port} is unavailable. Choose another with --port. No process was stopped.') from None
    return listener


def build_frontend(no_build):
    frontend = ROOT / 'frontend'
    if no_build:
        if not (frontend / 'dist/index.html').is_file():
            raise SystemExit('No frontend build exists. Run again without --no-build.')
        return
    candidates = [
        shutil.which('node'),
        ROOT.parent / '.tools/node-v22.23.3-darwin-arm64/bin/node',
        Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node',
    ]
    node = next((str(path) for path in candidates if path and Path(path).is_file()), None)
    scripts = [frontend / 'node_modules/typescript/bin/tsc', frontend / 'node_modules/vite/bin/vite.js']
    if not node or not all(path.is_file() for path in scripts):
        raise SystemExit('Frontend dependencies are missing. Run scripts/setup.sh first.')
    print('Building the expo interface…', flush=True)
    subprocess.run([node, str(scripts[0]), '--noEmit'], cwd=frontend, check=True)
    subprocess.run([node, str(scripts[1]), 'build'], cwd=frontend, check=True)


def create_workspace(database):
    """Add the empty demo workspace once. Preserve all later sharing and edits."""
    # Legacy demo databases have no accounts to prove prior setup. Treat an
    # existing database as established even if its project has been deleted.
    existing_database = Path(database.DB_PATH).is_file() and Path(database.DB_PATH).stat().st_size > 0
    database.initialize()
    with database.connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        connection.execute('CREATE TABLE IF NOT EXISTS local_launcher_state(key TEXT PRIMARY KEY)')
        initialized = connection.execute("SELECT 1 FROM local_launcher_state WHERE key='expo_seeded'").fetchone()
        if not initialized and not existing_database:
            connection.execute('INSERT INTO workspaces(id,name,description) VALUES(?,?,?)',
                               (WORKSPACE_ID, 'CS146S team', 'Solo expo: Weiwei and a simulated Sophia on one computer.'))
            connection.executemany('INSERT INTO memberships(workspace_id,user_id,role) VALUES(?,?,?)',
                                   [(WORKSPACE_ID, 'weiwei', 'owner'), (WORKSPACE_ID, 'sophia', 'member')])
        connection.execute("INSERT OR IGNORE INTO local_launcher_state(key) VALUES('expo_seeded')")


def write_sample(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open('x', encoding='utf-8') as stream:
            for record in records:
                stream.write(json.dumps(record) + '\n')
    except FileExistsError:
        pass  # A rehearsal may have appended turns. Starting again never erases them.


def prepare_sample_sources(directory):
    """Two small, explicitly synthetic logs, using the real conversation parsers."""
    codex = directory / 'codex/sessions'
    claude = directory / 'claude/projects'
    timestamp = '2026-11-23T10:00:00.000Z'
    write_sample(codex / 'rollout-expo-sharing.jsonl', [
        {'type': 'session_meta', 'timestamp': timestamp,
         'payload': {'id': 'expo-synthetic-codex', 'cwd': '/synthetic/CoForge', 'source': 'cli'}},
        {'type': 'event_msg', 'timestamp': timestamp, 'payload': {'type': 'item_completed', 'item': {
            'id': 'sample-user-1', 'type': 'UserMessage', 'content': [{'type': 'text',
            'text': 'Synthetic rehearsal: choose one chat and share it with the team.'}]}}},
        {'type': 'response_item', 'timestamp': timestamp, 'payload': {'id': 'sample-answer-1',
         'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text',
         'text': 'Keep the other conversations private. Store the selected history so a teammate can read it from the team workspace.'}]}},
        {'type': 'event_msg', 'timestamp': timestamp, 'payload': {'type': 'item_completed', 'item': {
            'id': 'sample-user-2', 'type': 'UserMessage', 'content': [{'type': 'text',
            'text': 'Agreed. Keep the original history available beside any summary.'}]}}},
        {'type': 'response_item', 'timestamp': timestamp, 'payload': {'id': 'sample-answer-2',
         'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text',
         'text': 'The demo can show the shared copy from Sophia’s simulated view. This is sample content, not actual teammate activity.'}]}},
    ])
    write_sample(codex.parent / 'session_index.jsonl', [{'id': 'expo-synthetic-codex',
                 'thread_name': 'Choose a chat to share · synthetic rehearsal', 'updated_at': timestamp}])
    common = {'sessionId': 'expo-synthetic-claude', 'cwd': '/synthetic/CoForge', 'timestamp': timestamp}
    write_sample(claude / 'coforge/expo-summary.jsonl', [
        {**common, 'type': 'user', 'uuid': 'sample-claude-user-1', 'message': {'role': 'user',
         'content': 'Synthetic rehearsal: how should a teammate catch up on a shared conversation?'}},
        {**common, 'type': 'assistant', 'uuid': 'sample-claude-answer-1', 'message': {'role': 'assistant',
         'content': [{'type': 'text', 'text': 'Start with the activity overview, then open the stored history. A generated summary should link back to its evidence.'}]}},
        {**common, 'type': 'user', 'uuid': 'sample-claude-user-2', 'message': {'role': 'user',
         'content': 'Use the activity overview for this rehearsal. We have not generated an AI summary.'}},
    ])
    return {'codex': [codex], 'claude': [claude]}


def configure_sample_sources(sources, roots):
    sources.ROOTS = roots
    # The Codex name index must also come from the sample directory, not the
    # presenter's real .codex. No HOME or agent configuration is changed.
    sources.default_roots = lambda: roots
    sources._CACHE.update(at=0, items=[], unread=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--port', type=int, default=8020, help='Local port (default: 8020).')
    parser.add_argument('--sample-chats', action='store_true', help='Use only synthetic chats and a separate rehearsal database.')
    parser.add_argument('--no-build', action='store_true', help='Reuse an already checked frontend build.')
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error('--port must be between 1 and 65535')
    python = ROOT / '.venv/bin/python'
    if not python.is_file():
        raise SystemExit('Python dependencies are missing. Run scripts/setup.sh first.')
    if Path(sys.prefix).resolve() != (ROOT / '.venv').resolve():
        os.execv(str(python), [str(python), str(Path(__file__).resolve()), *sys.argv[1:]])

    with reserve_port(args.port) as listener:
        build_frontend(args.no_build)
        directory = runtime_directory(args.sample_chats)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.environ['COFORGE_AUTH'] = 'demo'
        os.environ['DATABASE_PATH'] = str(directory / 'expo.db')
        sys.path.insert(0, str(ROOT / 'backend'))
        from app import db, conversation_sources
        if args.sample_chats:
            configure_sample_sources(conversation_sources, prepare_sample_sources(directory))
        create_workspace(db)
        from app.main import app
        import uvicorn
        print(f'\nOpen http://127.0.0.1:{args.port}/?expo=1', flush=True)
        print('Solo expo: Weiwei + simulated Sophia. Only this computer can connect.', flush=True)
        print('Synthetic chats only.' if args.sample_chats else 'Your local chat list is available. Share only a chat you select.', flush=True)
        print(f'Data: {directory / "expo.db"}\nCtrl-C stops the server; shared history is kept.\n', flush=True)
        uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=args.port, access_log=False)).run(sockets=[listener])


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('\nStopped. Stored history is kept.')
        raise SystemExit(130) from None
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode) from None

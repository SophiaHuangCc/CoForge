#!/usr/bin/env python3
"""Open the local CoForge workspace with two independent account logins.

    python3 scripts/workspace.py
    python3 scripts/workspace.py --project /path/to/demo-project
    python3 scripts/workspace.py --sample-chats

Real chat access is off unless a project folder is explicitly provided.
Weiwei uses Claude Code and Sophia uses Codex. Each selects the chats to share.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ID = 'team-workspace'
PEOPLE = {
    'weiwei': {'name': 'Weiwei Wu', 'email': 'weiwei@coforge.local', 'role': 'owner', 'provider': 'claude'},
    'sophia': {'name': 'Sophia Huang', 'email': 'sophia@coforge.local', 'role': 'member', 'provider': 'codex'},
}


def runtime_directory(sample_chats):
    return ROOT / '.workspace' / 'sample' if sample_chats else ROOT / '.workspace'


def load_summary_model(directory):
    """Read a literal OpenRouter credential from the operator's existing env file."""
    from app.answering import Runtime

    config_file = directory / 'summary-model.json'
    if not config_file.is_file():
        return None
    try:
        config = json.loads(config_file.read_text(encoding='utf-8'))
        model = config['model']
        if not re.fullmatch(r'[a-zA-Z0-9._-]+/[a-zA-Z0-9._:-]+', model):
            raise ValueError
        env_file = Path(config['env_file'])
        if not env_file.is_absolute():
            raise ValueError
        with env_file.open(encoding='utf-8') as lines:
            for line in lines:
                match = re.fullmatch(r'''\s*(?:export\s+)?OPENROUTER_API_KEY\s*=\s*(["']?)(sk-or-[A-Za-z0-9_-]+)\1(?:\s+#.*)?\s*''', line)
                if match:
                    return Runtime('openrouter', model, match.group(2))
    except (OSError, ValueError, TypeError, KeyError):
        pass
    print('Project summary model unavailable. Check summary-model.json and the referenced OpenRouter key.', file=sys.stderr)
    return None


def _expo_helpers():
    spec = importlib.util.spec_from_file_location('coforge_workspace_helpers', ROOT / 'scripts/expo.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_accounts(path):
    if path.is_symlink():
        raise SystemExit('The local account file must not be a symbolic link. Nothing was reset.')
    if not path.exists():
        return {}
    try:
        rows = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(rows, dict):
            raise ValueError('Expected account records')
        for uid, row in rows.items():
            if uid not in PEOPLE or not isinstance(row, dict) or row.get('email') != PEOPLE[uid]['email'] \
                    or not isinstance(row.get('password'), str) or not 16 <= len(row['password']) <= 200:
                raise ValueError('Unexpected account record')
        os.chmod(path, 0o600)
        return rows
    except (OSError, ValueError) as error:
        raise SystemExit('The local account file could not be read. Existing accounts were not changed.') from error


def _write_accounts(path, rows):
    """Keep generated local passwords out of logs and source control."""
    temporary = path.with_name(f'.accounts-{os.getpid()}-{secrets.token_hex(4)}.tmp')
    try:
        with os.fdopen(os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as stream:
            json.dump(rows, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def create_workspace(database, directory):
    """Seed once; never rotate a password, restore removed members or reset chats."""
    from app.accounts import hash_password

    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(directory, 0o700)
    account_file = directory / 'accounts.txt'
    records = _read_accounts(account_file)
    database.initialize()
    with database.connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        # This is a setup receipt, not project data: deleting the starter
        # project must not turn the next launch into another first run.
        connection.execute('CREATE TABLE IF NOT EXISTS local_launcher_state(key TEXT PRIMARY KEY)')
        initialized = bool(connection.execute("SELECT 1 FROM local_launcher_state WHERE key='workspace_seeded'").fetchone())
        existing_workspace = connection.execute('SELECT 1 FROM workspaces WHERE id=?', (WORKSPACE_ID,)).fetchone()
        initialized = initialized or bool(existing_workspace)
        changed = False
        for uid, person in PEOPLE.items():
            existing = connection.execute('SELECT id,email FROM users WHERE id=? OR email=?', (uid, person['email'])).fetchall()
            if existing:
                if len(existing) != 1 or existing[0]['id'] != uid or existing[0]['email'].lower() != person['email']:
                    raise SystemExit('A local account name is already used by a different account. Nothing was reset.')
                # Older launches have no receipt. Their existing local accounts
                # establish setup even when the starter project was deleted.
                initialized = True
                continue
            password = records.get(uid, {}).get('password') or secrets.token_urlsafe(18)
            records[uid] = {'name': person['name'], 'email': person['email'], 'password': password}
            connection.execute('INSERT INTO users(id,name,email,password_hash) VALUES(?,?,?,?)',
                               (uid, person['name'], person['email'], hash_password(password)))
            changed = True
        if not initialized:
            connection.execute('INSERT INTO workspaces(id,name,description) VALUES(?,?,?)',
                               (WORKSPACE_ID, 'CS146S', 'Shared coding conversations.'))
            connection.executemany('INSERT INTO memberships(workspace_id,user_id,role) VALUES(?,?,?)',
                                   [(WORKSPACE_ID, uid, person['role']) for uid, person in PEOPLE.items()])
        connection.execute("INSERT OR IGNORE INTO local_launcher_state(key) VALUES('workspace_seeded')")
        if changed:
            # Write before committing so a write failure cannot leave new accounts
            # whose passwords were never saved. A restart can reuse this file if
            # the process stops after writing but before the database commits.
            _write_accounts(account_file, records)
    return account_file


def _write_sample(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False) + '\n')
    except FileExistsError:
        pass  # Preserve sample turns appended in a rehearsal.


def sample_profile(directory, uid):
    """Small, honest fixtures; each account gets a separate source directory."""
    project = (directory / 'project').resolve()
    project.mkdir(parents=True, exist_ok=True, mode=0o700)
    provider = PEOPLE[uid]['provider']
    timestamp = '2026-12-07T17:00:00.000Z'
    if provider == 'codex':
        log_root = directory / 'codex' / 'sessions'
        title = 'Synthetic — sharing project context'
        _write_sample(log_root / 'rollout-sophia-sample.jsonl', [
            {'type': 'session_meta', 'timestamp': timestamp, 'payload': {
                'id': 'workspace-synthetic-sophia', 'cwd': str(project), 'source': 'cli'}},
            {'type': 'event_msg', 'timestamp': timestamp, 'payload': {'type': 'item_completed', 'item': {
                'id': 'synthetic-sophia-user-1', 'type': 'UserMessage', 'content': [{'type': 'text',
                'text': 'Synthetic example: CoForge lets teammates select coding chats and share their context in one project.'}]}}},
            {'type': 'response_item', 'timestamp': timestamp, 'payload': {
                'id': 'synthetic-sophia-reply-1', 'type': 'message', 'role': 'assistant',
                'content': [{'type': 'output_text', 'text': 'The next check is whether the other account can read this selected chat and its original messages.'}]}},
            {'type': 'event_msg', 'timestamp': timestamp, 'payload': {'type': 'item_completed', 'item': {
                'id': 'synthetic-sophia-user-2', 'type': 'UserMessage', 'content': [{'type': 'text',
                'text': 'Keep the original shared history available beside the project progress summary.'}]}}},
        ])
        _write_sample(log_root.parent / 'session_index.jsonl', [{
            'id': 'workspace-synthetic-sophia', 'thread_name': title, 'updated_at': timestamp}])
    else:
        log_root = directory / 'claude' / 'projects'
        common = {'sessionId': 'workspace-synthetic-weiwei', 'cwd': str(project), 'timestamp': timestamp}
        _write_sample(log_root / 'coforge' / 'weiwei-sample.jsonl', [
            {**common, 'type': 'user', 'uuid': 'synthetic-weiwei-user-1', 'message': {
                'role': 'user', 'content': 'Synthetic example for Weiwei: check the shared project history and its source references.'}},
            {**common, 'type': 'assistant', 'uuid': 'synthetic-weiwei-reply-1', 'message': {
                'role': 'assistant', 'content': [{'type': 'text', 'text': 'The checklist is to sign in separately, open the selected shared chat, and verify a new message arrives.'}]}},
            {**common, 'type': 'custom-title', 'customTitle': 'Synthetic — reviewing shared context'},
        ])
    return {'roots': {provider: [log_root]}, 'approved_projects': [project]}


def approved_project(value):
    project = Path(value).expanduser().resolve()
    if not project.is_dir():
        raise argparse.ArgumentTypeError('The demo project must be an existing folder.')
    course_folder = ROOT.parent.resolve()
    if course_folder.is_relative_to(project) or project.is_relative_to(course_folder):
        raise argparse.ArgumentTypeError('The CS146S project is excluded. Choose the separate demo folder.')
    return project


def prepare_profiles(sources, directory, sample_chats, project=None):
    if sample_chats:
        return {uid: sample_profile(directory / 'sources' / uid, uid) for uid in PEOPLE}
    project = approved_project(project) if project else None
    roots = sources.default_roots() if project else {}
    return {uid: {'roots': {person['provider']: roots.get(person['provider'], [])},
                  'approved_projects': [project] if project else []}
            for uid, person in PEOPLE.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--port', type=int, default=8020, help='Local port (default: 8020).')
    parser.add_argument('--no-build', action='store_true', help='Reuse an existing checked frontend build.')
    parser.add_argument('--sample-chats', action='store_true', help='Use isolated synthetic chats for both accounts.')
    parser.add_argument('--project', type=approved_project, help='Explicit demo folder for Codex and Claude Code chats; omitted means no real chat access.')
    args = parser.parse_args()
    if args.sample_chats and args.project:
        parser.error('--project and --sample-chats cannot be combined')
    if not 1 <= args.port <= 65535:
        parser.error('--port must be between 1 and 65535')
    python = ROOT / '.venv/bin/python'
    if not python.is_file():
        raise SystemExit('Python dependencies are missing. Run scripts/setup.sh first.')
    if Path(sys.prefix).resolve() != (ROOT / '.venv').resolve():
        os.execv(str(python), [str(python), str(Path(__file__).resolve()), *sys.argv[1:]])

    helpers = _expo_helpers()
    with helpers.reserve_port(args.port) as listener:
        helpers.build_frontend(args.no_build)
        directory = runtime_directory(args.sample_chats)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.environ['COFORGE_AUTH'] = 'accounts'
        os.environ['DATABASE_PATH'] = str(directory / 'workspace.db')
        os.environ.pop('COFORGE_SIGNUP_CODE', None)  # Only the two provisioned accounts.
        os.environ.pop('COFORGE_ALLOWED_HOSTS', None)
        sys.path.insert(0, str(ROOT))
        sys.path.insert(0, str(ROOT / 'backend'))
        from app import db, conversation_sources
        account_file = create_workspace(db, directory)
        from app.main import app
        from clients.local_workspace import register_local_workspace
        summary_model = load_summary_model(directory)
        app.state.project_brief_models = {WORKSPACE_ID: summary_model} if summary_model else {}
        register_local_workspace(app, workspace_id=WORKSPACE_ID,
                                 profiles=prepare_profiles(conversation_sources, directory, args.sample_chats, args.project),
                                 directory=directory)
        import uvicorn
        print(f'\nWeiwei: http://127.0.0.1:{args.port}/?account=weiwei', flush=True)
        print(f'Sophia: http://127.0.0.1:{args.port}/?account=sophia', flush=True)
        print(f'Local account passwords: {account_file}', flush=True)
        print('Each tab signs in separately. Select a chat before sharing.', flush=True)
        print('Synthetic chats only.' if args.sample_chats else
              f'Weiwei uses Claude Code. Sophia uses Codex. Demo folder: {args.project or "none connected"}.', flush=True)
        print('Ctrl-C stops the server; accounts and shared history are kept.\n', flush=True)
        uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=args.port, access_log=False)).run(sockets=[listener])


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('\nStopped. Accounts and shared history are kept.')
        raise SystemExit(130) from None
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode) from None

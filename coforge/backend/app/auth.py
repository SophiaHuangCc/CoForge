"""Human identities and revocable project-scoped device credentials.

Two modes, chosen by the person running the server:
  demo      (default) two selectable local identities on a loopback-only server.
  accounts  real sign-in and invitations; required before binding beyond loopback.

Device credentials never grant human review or membership administration rights.
"""
import hashlib
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from .db import connect

bearer = HTTPBearer(auto_error=False)
DEMO_USERS = {'sophia': 'Sophia Huang', 'weiwei': 'Weiwei Wu'}
MANAGER_ROLES = frozenset(('owner', 'admin'))


@dataclass(frozen=True)
class Principal:
    user_id: str
    connection_id: str | None = None
    workspace_id: str | None = None
    read_context: bool = False
    can_capture: bool = False
    can_read_history: bool = False
    device_name: str | None = None
    history_read_only: bool = False


def auth_mode():
    return 'accounts' if os.getenv('COFORGE_AUTH', 'demo').strip().lower() == 'accounts' else 'demo'


def accounts_mode():
    return auth_mode() == 'accounts'


def check_auth_setting():
    # A typo must not silently turn a team server into demo mode, whose identities are public.
    value = os.getenv('COFORGE_AUTH', 'demo').strip().lower()
    if value not in ('', 'demo', 'accounts'):
        raise RuntimeError(f'COFORGE_AUTH must be "accounts" or "demo", not "{value}". Nothing was started.')


def human_tokens():
    return {
        'sophia': os.getenv('DEMO_API_TOKEN', 'local-demo-token'),
        'weiwei': os.getenv('DEMO_WEIWEI_TOKEN', 'local-weiwei-token'),
    }


def digest(token: str):
    return hashlib.sha256(token.encode()).hexdigest()


def now_iso():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def authenticate(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if not credentials:
        raise HTTPException(401, 'Connect with a valid credential')
    token = credentials.credentials
    if not accounts_mode():
        for uid, expected in human_tokens().items():
            if secrets.compare_digest(token.encode(), expected.encode()):
                return Principal(user_id=uid)
    with connect() as db:
        if token.startswith('cf_session_'):
            session = db.execute('SELECT user_id,expires_at FROM auth_sessions WHERE token_hash=?', (digest(token),)).fetchone()
            if not session or session['expires_at'] < now_iso():
                raise HTTPException(401, 'Your sign-in has expired. Sign in again.')
            return Principal(user_id=session['user_id'])
        agent = db.execute('SELECT * FROM agent_connections WHERE token_hash=?', (digest(token),)).fetchone()
        if not agent or agent['state'] == 'revoked':
            raise HTTPException(401, 'Credential is invalid or revoked')
        if agent['state'] == 'paused':
            raise HTTPException(403, 'This connection is paused. Its owner, the project owner or an admin paused it, and its owner can resume it under Computers.')
        membership(db, agent['workspace_id'], agent['owner_id'])
        return Principal(agent['owner_id'], agent['id'], agent['workspace_id'], bool(agent['read_context']),
                         bool(agent['can_capture']), bool(agent['can_read_history']), agent['name'], bool(agent['history_read_only']))


def user(principal: Principal = Depends(authenticate)):
    if principal.connection_id:
        raise HTTPException(403, 'This action requires a human identity')
    return principal.user_id


def membership(db, workspace_id, user_id, owner=False):
    # The legacy owner=True argument protects project-management operations.
    # Ownership itself is immutable; only explicit owner checks may change roles.
    row = db.execute('SELECT role FROM memberships WHERE workspace_id=? AND user_id=?', (workspace_id, user_id)).fetchone()
    if not row or (owner and row['role'] not in MANAGER_ROLES):
        raise HTTPException(403, 'Workspace access denied')
    return row['role']


def display_name(db, user_id):
    row = db.execute('SELECT name FROM users WHERE id=?', (user_id,)).fetchone()
    return row['name'] if row else DEMO_USERS.get(user_id, user_id)

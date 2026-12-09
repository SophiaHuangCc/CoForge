"""Human accounts, device credentials and revocable project-scoped agent credentials.

Accepted bearer tokens, in order:
- local demo identity tokens (only when COTASTE_MODE=local),
- account session tokens from sign-up / sign-in,
- device tokens issued by a one-time pairing code (connector on a teammate's computer),
- legacy agent connection tokens.
Device and agent credentials never grant human review or membership administration rights.
"""
import hashlib
import os
import secrets
from dataclasses import dataclass
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from . import config
from .db import connect

bearer = HTTPBearer(auto_error=False)
DEMO_USERS = {'sophia': 'Sophia Huang', 'weiwei': 'Weiwei Wu'}

@dataclass(frozen=True)
class Principal:
    user_id: str
    connection_id: str | None = None
    workspace_id: str | None = None
    read_context: bool = False
    device_id: str | None = None


def human_tokens():
    return {
        'sophia': os.getenv('DEMO_API_TOKEN', 'local-demo-token'),
        'weiwei': os.getenv('DEMO_WEIWEI_TOKEN', 'local-weiwei-token'),
    }


def digest(token: str):
    return hashlib.sha256(token.encode()).hexdigest()


def authenticate(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if not credentials:
        raise HTTPException(401, 'Sign in to continue')
    token = credentials.credentials
    if config.demo_enabled():
        for uid, expected in human_tokens().items():
            if secrets.compare_digest(token, expected):
                return Principal(user_id=uid)
    hashed = digest(token)
    with connect() as db:
        session = db.execute("SELECT user_id FROM user_sessions WHERE token_hash=? AND expires_at>strftime('%Y-%m-%dT%H:%M:%fZ','now')", (hashed,)).fetchone()
        if session:
            return Principal(user_id=session['user_id'])
        device = db.execute('SELECT * FROM devices WHERE token_hash=?', (hashed,)).fetchone()
        if device:
            if device['revoked_at']:
                raise HTTPException(401, 'This computer was disconnected from the project. Run the connect command again.')
            membership(db, device['workspace_id'], device['user_id'])
            db.execute("UPDATE devices SET last_seen_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?", (device['id'],))
            return Principal(device['user_id'], workspace_id=device['workspace_id'], read_context=True, device_id=device['id'])
        agent = db.execute('SELECT * FROM agent_connections WHERE token_hash=?', (hashed,)).fetchone()
        if not agent:
            raise HTTPException(401, 'Your session expired. Sign in again.')
        if agent['state'] == 'revoked':
            raise HTTPException(401, 'Agent credential is invalid or revoked')
        if agent['state'] == 'paused':
            raise HTTPException(403, 'This connection is paused by its owner')
        membership(db, agent['workspace_id'], agent['owner_id'])
        return Principal(agent['owner_id'], agent['id'], agent['workspace_id'], bool(agent['read_context']))


def user(principal: Principal = Depends(authenticate)):
    if principal.connection_id or principal.device_id:
        raise HTTPException(403, 'This action requires a signed-in person')
    return principal.user_id


def device(principal: Principal = Depends(authenticate)):
    if not principal.device_id:
        raise HTTPException(403, 'This endpoint is for a connected computer')
    return principal


def membership(db, workspace_id, user_id, owner=False):
    row = db.execute('SELECT role FROM memberships WHERE workspace_id=? AND user_id=?', (workspace_id, user_id)).fetchone()
    if not row or (owner and row['role'] != 'owner'):
        raise HTTPException(403, 'Workspace access denied')
    return row['role']


def names(db, ids):
    """Display names for user IDs: accounts first, then demo identities."""
    ids = list(dict.fromkeys(i for i in ids if i))
    result = {i: DEMO_USERS.get(i, i) for i in ids}
    if ids:
        placeholders = ','.join('?' for _ in ids)
        for row in db.execute(f'SELECT id,name FROM users WHERE id IN ({placeholders})', ids):
            result[row['id']] = row['name']
    return result


def display_name(db, uid):
    return names(db, [uid])[uid]

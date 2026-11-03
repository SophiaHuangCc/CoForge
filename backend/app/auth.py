"""Local human identities and revocable project-scoped agent credentials.

Local identity selection is explicitly a demo facility, not production authentication.
Agent credentials never grant human review or membership administration rights.
"""
import hashlib
import os
import secrets
from dataclasses import dataclass
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from .db import connect

bearer = HTTPBearer(auto_error=False)
DEMO_USERS = {'sophia': 'Sophia Huang', 'weiwei': 'Weiwei Wu'}

@dataclass(frozen=True)
class Principal:
    user_id: str
    connection_id: str | None = None
    workspace_id: str | None = None
    read_context: bool = False


def human_tokens():
    return {
        'sophia': os.getenv('DEMO_API_TOKEN', 'local-demo-token'),
        'weiwei': os.getenv('DEMO_WEIWEI_TOKEN', 'local-weiwei-token'),
    }


def digest(token: str):
    return hashlib.sha256(token.encode()).hexdigest()


def authenticate(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if not credentials:
        raise HTTPException(401, 'Connect with a valid credential')
    token = credentials.credentials
    for uid, expected in human_tokens().items():
        if secrets.compare_digest(token, expected):
            return Principal(user_id=uid)
    with connect() as db:
        agent = db.execute('SELECT * FROM agent_connections WHERE token_hash=?', (digest(token),)).fetchone()
        if not agent or agent['state'] == 'revoked':
            raise HTTPException(401, 'Agent credential is invalid or revoked')
        if agent['state'] == 'paused':
            raise HTTPException(403, 'This connection is paused by its owner')
        membership(db, agent['workspace_id'], agent['owner_id'])
        return Principal(agent['owner_id'], agent['id'], agent['workspace_id'], bool(agent['read_context']))


def user(principal: Principal = Depends(authenticate)):
    if principal.connection_id:
        raise HTTPException(403, 'This action requires a human identity')
    return principal.user_id


def membership(db, workspace_id, user_id, owner=False):
    row = db.execute('SELECT role FROM memberships WHERE workspace_id=? AND user_id=?', (workspace_id, user_id)).fetchone()
    if not row or (owner and row['role'] != 'owner'):
        raise HTTPException(403, 'Workspace access denied')
    return row['role']

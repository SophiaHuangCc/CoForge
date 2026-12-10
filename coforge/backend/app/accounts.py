"""Team sign-in: accounts, sessions and project invitations.

Active only in accounts mode. The first account needs COFORGE_SIGNUP_CODE, set by
whoever runs the server; everyone after that joins through a project invitation.
"""
import hashlib
import hmac
import os
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field
from .auth import accounts_mode, auth_mode, bearer, digest, display_name, membership, now_iso, user
from .db import connect

router = APIRouter()
SESSION_DAYS = 30
INVITE_DAYS = 7
MAX_FAILURES = 5
LOCKOUT_SECONDS = 60
MAX_TRACKED_ATTEMPTS = 50_000
_FAILURES = {}
_FAILURES_LOCK = threading.Lock()
SIGNUP_ATTEMPTS = '\0sign-up code'  # One count for the whole server: the code is one shared secret.
SIGNUP_PLACEHOLDER = 'pick-something-private'  # The README's example, which anyone can read.


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class RegisterInput(Input):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=3, max_length=200, pattern=r'^[^@\s]+@[^@\s]+$')
    password: str = Field(min_length=8, max_length=200, repr=False)
    invite_code: str | None = Field(default=None, max_length=200, repr=False)
    signup_code: str | None = Field(default=None, max_length=200, repr=False)


class LoginInput(Input):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200, repr=False)


class AcceptInput(Input):
    code: str = Field(min_length=8, max_length=200, repr=False)


def hash_password(password):
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return 'scrypt$' + salt.hex() + '$' + derived.hex()


# Compared against when an email is unknown, so timing doesn't reveal who has an account.
_UNKNOWN_ACCOUNT = hash_password(secrets.token_urlsafe(16))


def verify_password(password, stored):
    try:
        _, salt, expected = stored.split('$')
        derived = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
    except ValueError:
        return False
    return hmac.compare_digest(derived.hex(), expected)


def reserve_attempt(key):
    # Counted before hashing, so concurrent guesses cannot all pass the check at once.
    # A lockout is stored as (0, until), so once it expires the count starts again from zero.
    now = time.monotonic()
    with _FAILURES_LOCK:
        count, until = _FAILURES.get(key, (0, 0))
        if until > now:
            raise HTTPException(429, 'Too many failed attempts. Wait a minute and try again.')
        count += 1
        _FAILURES[key] = (0, now + LOCKOUT_SECONDS) if count >= MAX_FAILURES else (count, 0)
        # Guessing with endless made-up emails must not grow this forever. The oldest entries go first.
        while len(_FAILURES) > MAX_TRACKED_ATTEMPTS:
            _FAILURES.pop(next(iter(_FAILURES)))


def require_accounts():
    if not accounts_mode():
        raise HTTPException(404, 'Account sign-in is not enabled on this server.')


def signup_code():
    # Stripped because what people type is, and a code with a stray space could never match.
    return os.getenv('COFORGE_SIGNUP_CODE', '').strip()


def check_signup_setting():
    # Left unset is fine: then people join only by invitation. serve.sh also requires one.
    if not accounts_mode() or os.getenv('COFORGE_SIGNUP_CODE') is None:
        return
    if not signup_code():
        raise RuntimeError('COFORGE_SIGNUP_CODE is blank, so nobody could create the first account. Set it to a private code. Nothing was started.')
    if signup_code() == SIGNUP_PLACEHOLDER:
        raise RuntimeError(f'COFORGE_SIGNUP_CODE is still the README\'s example, "{SIGNUP_PLACEHOLDER}". Choose your own private code. Nothing was started.')


def start_session(db, user_id):
    token = 'cf_session_' + secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).strftime('%Y-%m-%dT%H:%M:%S.%fZ')
    db.execute('INSERT INTO auth_sessions(token_hash,user_id,expires_at) VALUES(?,?,?)', (digest(token), user_id, expires))
    return token


def open_invite(db, code):
    invite = db.execute('SELECT * FROM invites WHERE code_hash=?', (digest(code),)).fetchone()
    if not invite or invite['revoked_at'] or invite['used_at'] or invite['expires_at'] < now_iso():
        raise HTTPException(403, 'This invitation is invalid, expired or already used.')
    return invite


def redeem_invite(db, invite, user_id):
    db.execute("INSERT OR IGNORE INTO memberships VALUES(?,?,'member')", (invite['workspace_id'], user_id))
    db.execute('UPDATE invites SET used_by=?,used_at=? WHERE id=?', (user_id, now_iso(), invite['id']))


@router.get('/auth/config')
def config():
    return {'mode': auth_mode(), 'signup_code_required': accounts_mode()}


@router.post('/auth/register', status_code=201)
def register(data: RegisterInput):
    require_accounts()
    expected = signup_code()
    if data.signup_code and not data.invite_code:
        reserve_attempt(SIGNUP_ATTEMPTS)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        invite = open_invite(db, data.invite_code) if data.invite_code else None
        if not invite and not (expected and data.signup_code and secrets.compare_digest(data.signup_code.encode(), expected.encode())):
            raise HTTPException(403, 'Joining this server needs a project invitation or its sign-up code.')
        if not invite:
            with _FAILURES_LOCK:
                _FAILURES.pop(SIGNUP_ATTEMPTS, None)
        if db.execute('SELECT 1 FROM users WHERE email=?', (data.email,)).fetchone():
            raise HTTPException(409, 'An account with this email already exists. Sign in instead.')
        user_id = 'u_' + uuid.uuid4().hex[:12]
        db.execute('INSERT INTO users(id,name,email,password_hash) VALUES(?,?,?,?)', (user_id, data.name, data.email, hash_password(data.password)))
        if invite:
            redeem_invite(db, invite, user_id)
        return {'user_id': user_id, 'name': data.name, 'token': start_session(db, user_id),
                'workspace_id': invite['workspace_id'] if invite else None, 'mode': 'accounts'}


@router.post('/auth/login')
def login(data: LoginInput):
    require_accounts()
    key = data.email.lower()
    reserve_attempt(key)
    with connect() as db:
        row = db.execute('SELECT * FROM users WHERE email=?', (data.email,)).fetchone()
        if not verify_password(data.password, row['password_hash'] if row else _UNKNOWN_ACCOUNT) or not row:
            raise HTTPException(401, 'That email and password do not match.')
        with _FAILURES_LOCK:
            _FAILURES.pop(key, None)
        return {'user_id': row['id'], 'name': row['name'], 'token': start_session(db, row['id']), 'mode': 'accounts'}


@router.post('/auth/logout')
def logout(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if credentials:
        with connect() as db:
            db.execute('DELETE FROM auth_sessions WHERE token_hash=?', (digest(credentials.credentials),))
    return {'status': 'signed_out'}


@router.post('/workspaces/{wid}/invites', status_code=201)
def create_invite(wid: str, uid=Depends(user)):
    code = secrets.token_urlsafe(18)
    expires = (datetime.now(timezone.utc) + timedelta(days=INVITE_DAYS)).strftime('%Y-%m-%dT%H:%M:%S.%fZ')
    invite_id = str(uuid.uuid4())
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        membership(db, wid, uid, owner=True)
        db.execute('INSERT INTO invites(id,workspace_id,code_hash,created_by,expires_at) VALUES(?,?,?,?,?)', (invite_id, wid, digest(code), uid, expires))
    return {'id': invite_id, 'code': code, 'link': '/?invite=' + code, 'expires_at': expires}


@router.get('/workspaces/{wid}/invites')
def invites(wid: str, uid=Depends(user)):
    with connect() as db:
        membership(db, wid, uid, owner=True)
        rows = db.execute('SELECT id,created_by,created_at,expires_at,used_by,used_at,revoked_at FROM invites WHERE workspace_id=? ORDER BY created_at DESC LIMIT 50', (wid,)).fetchall()
        return [{**dict(row), 'used_by_name': display_name(db, row['used_by']) if row['used_by'] else None} for row in rows]


@router.delete('/invites/{invite_id}')
def revoke_invite(invite_id: str, uid=Depends(user)):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM invites WHERE id=?', (invite_id,)).fetchone()
        if not row:
            raise HTTPException(404, 'Invitation not found')
        membership(db, row['workspace_id'], uid, owner=True)
        if row['used_at']:
            raise HTTPException(409, 'This invitation was already used, so there is nothing to revoke.')
        db.execute('UPDATE invites SET revoked_at=? WHERE id=?', (now_iso(), invite_id))
    return {'id': invite_id, 'status': 'revoked'}


@router.post('/invites/accept')
def accept_invite(data: AcceptInput, uid=Depends(user)):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        # The invitation is often the only link someone has, so opening theirs again is not an error. Someone already
        # in the project spends nothing either: an owner checking a new link must leave it for the teammate it's for.
        # Only while they are a member, because being removed must not leave them a way back in.
        joined = db.execute("""SELECT i.workspace_id FROM invites i JOIN memberships m ON m.workspace_id=i.workspace_id AND m.user_id=?
                               WHERE i.code_hash=? AND (i.used_by=? OR (i.used_at IS NULL AND i.revoked_at IS NULL AND i.expires_at>=?))""", (uid, digest(data.code), uid, now_iso())).fetchone()
        if joined:
            return {**dict(db.execute('SELECT * FROM workspaces WHERE id=?', (joined['workspace_id'],)).fetchone()), 'already_member': True}
        invite = open_invite(db, data.code)
        redeem_invite(db, invite, uid)
        workspace = db.execute('SELECT * FROM workspaces WHERE id=?', (invite['workspace_id'],)).fetchone()
        return dict(workspace)

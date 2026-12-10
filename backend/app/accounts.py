"""Accounts, invite links, one-command computer pairing and device sync.

Flow for a teammate:
1. Sign up, or open an invite link and join the project.
2. Click "Connect this computer"; the site shows one command to paste in the repo folder.
3. The command downloads the connector with a one-time pairing code (30 minutes),
   exchanges it for a device token stored only on that computer, and from then on
   uploads Codex / Claude Code chats whose working folder is inside that repo folder.
No API key or agent credential is ever copied by hand.
"""
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from . import config
from .auth import DEMO_USERS, Principal, authenticate, device, digest, membership, names, user
from .conversation_sources import redact
from .db import connect

router = APIRouter()
CONNECTOR = Path(__file__).resolve().parents[2] / 'clients' / 'cotaste_connector.py'
_FAILURES = defaultdict(list)
_GUESTS = defaultdict(list)
_FAILURE_LOCK = threading.Lock()


def now(delta=None):
    value = datetime.now(timezone.utc) + (delta or timedelta())
    return value.strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class SignupInput(Input):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=8, max_length=200, repr=False)


class LoginInput(Input):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200, repr=False)


class GoogleInput(Input):
    credential: str = Field(min_length=20, max_length=5000, repr=False)


class GuestInput(Input):
    name: str | None = Field(default=None, max_length=80)


TOUR_STEPS = ('sample', 'source', 'ask', 'project', 'connect', 'summaries', 'invite', 'caughtup')


class TourInput(Input):
    step: Literal['sample', 'source', 'ask', 'project', 'connect', 'summaries', 'invite', 'caughtup']


class PairInput(Input):
    api_base: str | None = Field(default=None, max_length=300)


class DeviceExchange(Input):
    code: str = Field(min_length=10, max_length=100)
    device_name: str = Field(min_length=1, max_length=80)
    folder: str = Field(min_length=1, max_length=120)


class SyncMessage(Input):
    external_id: str = Field(min_length=1, max_length=200)
    role: Literal['user', 'assistant']
    content: str = Field(min_length=1, max_length=200_000)
    timestamp: str = Field(default='', max_length=80)


class SyncConversation(Input):
    provider: Literal['codex', 'claude']
    external_id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=300)
    project: str = Field(default='', max_length=120)
    updated_at: str = Field(default='', max_length=80)
    files_touched: list[str] = Field(default_factory=list, max_length=500)
    messages: list[SyncMessage] = Field(min_length=1, max_length=10_000)


class SyncCommit(Input):
    sha: str = Field(min_length=7, max_length=64, pattern=r'^[0-9a-f]+$')
    author: str = Field(default='', max_length=120)
    subject: str = Field(min_length=1, max_length=500)
    committed_at: str = Field(min_length=1, max_length=80)
    files: list[str] = Field(default_factory=list, max_length=200)
    branch: str = Field(default='', max_length=200)


class SyncInput(Input):
    conversations: list[SyncConversation] = Field(default_factory=list, max_length=25)
    commits: list[SyncCommit] = Field(default_factory=list, max_length=200)


# ---------- passwords and sessions ----------

def hash_password(password):
    salt = secrets.token_bytes(16)
    value = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return 'scrypt$' + salt.hex() + '$' + value.hex()


def check_password(password, stored):
    try:
        kind, salt, expected = stored.split('$')
        value = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
        return kind == 'scrypt' and hmac.compare_digest(value.hex(), expected)
    except (ValueError, TypeError):
        return False


def issue_session(db, uid):
    token = 'cf_session_' + secrets.token_urlsafe(32)
    db.execute('INSERT INTO user_sessions(token_hash,user_id,expires_at) VALUES(?,?,?)', (digest(token), uid, now(timedelta(days=30))))
    return token


def throttle(key):
    with _FAILURE_LOCK:
        recent = [t for t in _FAILURES[key] if time.monotonic() - t < 900]
        _FAILURES[key] = recent
        if len(recent) >= 10:
            raise HTTPException(429, 'Too many sign-in attempts. Wait 15 minutes and try again.')


def record_failure(key):
    with _FAILURE_LOCK:
        _FAILURES[key].append(time.monotonic())


def normal_email(value):
    email = value.strip().lower()
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        raise HTTPException(422, 'Enter a valid email address.')
    return email


@router.get('/auth/config')
def auth_config():
    return {'mode': config.mode(), 'demo': config.demo_enabled(), 'signup': config.signup_open(), 'google': config.google_client_id() or None}


@router.post('/auth/signup', status_code=201)
def signup(data: SignupInput):
    if not config.signup_open():
        raise HTTPException(403, 'Sign-up is closed on this server. Ask a project owner for an invite.')
    email = normal_email(data.email)
    uid = 'u_' + uuid.uuid4().hex[:16]
    with connect() as db:
        if db.execute('SELECT 1 FROM users WHERE email=?', (email,)).fetchone():
            raise HTTPException(409, 'An account with this email already exists. Sign in instead.')
        db.execute('INSERT INTO users(id,email,name,password_hash) VALUES(?,?,?,?)', (uid, email, data.name, hash_password(data.password)))
        token = issue_session(db, uid)
    return {'token': token, 'user': {'id': uid, 'name': data.name, 'email': email}}


def verify_google(credential):
    """Check a Google sign-in token with Google and return the person it names.

    Google's tokeninfo endpoint checks the signature and expiry; we check that the token was
    issued for this site (aud) and that Google has verified the email address.
    """
    try:
        url = 'https://oauth2.googleapis.com/tokeninfo?' + urllib.parse.urlencode({'id_token': credential})
        with urllib.request.urlopen(url, timeout=10) as response:
            claims = json.loads(response.read())
    except urllib.error.HTTPError:
        raise HTTPException(401, 'Google did not accept this sign-in. Try again.')
    except (OSError, ValueError):
        raise HTTPException(502, 'Could not reach Google to check the sign-in. Try again.')
    if (claims.get('aud') != config.google_client_id()
            or claims.get('iss') not in ('accounts.google.com', 'https://accounts.google.com')
            or str(claims.get('email_verified')).lower() != 'true'
            or not claims.get('sub') or not claims.get('email')
            or int(claims.get('exp') or 0) < time.time()):
        raise HTTPException(401, 'Google did not accept this sign-in. Try again.')
    return {'sub': str(claims['sub']), 'email': claims['email'].strip().lower(), 'name': (claims.get('name') or claims['email'].split('@')[0])[:80]}


@router.post('/auth/google')
def google(data: GoogleInput):
    if not config.google_client_id():
        raise HTTPException(404, 'Google sign-in is not set up on this server.')
    who = verify_google(data.credential)
    with connect() as db:
        # Same Google account as before; else an existing account with the same (Google-verified) email; else new.
        row = (db.execute('SELECT * FROM users WHERE google_sub=?', (who['sub'],)).fetchone()
               or db.execute('SELECT * FROM users WHERE email=? AND google_sub IS NULL', (who['email'],)).fetchone())
        if row:
            uid, name = row['id'], row['name']
            if not row['google_sub']:
                db.execute('UPDATE users SET google_sub=? WHERE id=?', (who['sub'], uid))
        else:
            if db.execute('SELECT 1 FROM users WHERE email=?', (who['email'],)).fetchone():
                raise HTTPException(409, 'This email belongs to an account linked to a different Google account.')
            if not config.signup_open():
                raise HTTPException(403, 'Sign-up is closed on this server. Ask a project owner for an invite.')
            uid, name = 'u_' + uuid.uuid4().hex[:16], who['name']
            db.execute('INSERT INTO users(id,email,name,password_hash,google_sub) VALUES(?,?,?,?,?)',
                       (uid, who['email'], name, hash_password(secrets.token_urlsafe(24)), who['sub']))
        token = issue_session(db, uid)
    return {'token': token, 'user': {'id': uid, 'name': name, 'email': who['email']}}


@router.post('/auth/guest', status_code=201)
def guest(data: GuestInput, request: Request):
    """A throwaway account with no email or password, for trying CoTaste or running a demo.

    It works like any account while the browser stays signed in; after signing out it cannot be reopened.
    """
    if not config.signup_open():
        raise HTTPException(403, 'Sign-up is closed on this server. Ask a project owner for an invite.')
    address = request.client.host if request.client else 'unknown'
    with _FAILURE_LOCK:
        recent = [t for t in _GUESTS[address] if time.monotonic() - t < 3600]
        if len(recent) >= 20:
            raise HTTPException(429, 'Too many guest accounts from this address. Try again in an hour.')
        _GUESTS[address] = recent + [time.monotonic()]
    uid = 'u_' + uuid.uuid4().hex[:16]
    name = data.name or 'Guest ' + str(secrets.randbelow(9000) + 1000)
    with connect() as db:
        # The password is random and never shown, so nobody can sign in to this account later.
        db.execute('INSERT INTO users(id,email,name,password_hash) VALUES(?,?,?,?)',
                   (uid, f'guest-{uid[2:]}@guest.invalid', name, hash_password(secrets.token_urlsafe(24))))
        token = issue_session(db, uid)
    return {'token': token, 'user': {'id': uid, 'name': name, 'guest': True}}


def tour_state(db, uid):
    """Guide steps this person finished, kept with the account so they follow them to any browser or link."""
    row = db.execute('SELECT tour FROM users WHERE id=?', (uid,)).fetchone()
    done = set(json.loads(row['tour'])) if row else set()
    found = set()
    if db.execute('SELECT 1 FROM devices WHERE user_id=? AND revoked_at IS NULL LIMIT 1', (uid,)).fetchone():
        found.add('connect')
    if db.execute('SELECT 1 FROM devices WHERE user_id=? AND revoked_at IS NULL AND agent_seen_at IS NOT NULL LIMIT 1', (uid,)).fetchone():
        found.add('summaries')
    if row and not found <= done:
        done |= found
        db.execute('UPDATE users SET tour=? WHERE id=?', (json.dumps(sorted(done)), uid))
    return {'steps': [s for s in TOUR_STEPS if s in done | found]}


@router.get('/me/tour')
def get_tour(uid=Depends(user)):
    with connect() as db:
        return tour_state(db, uid)


@router.post('/me/tour')
def set_tour(data: TourInput, uid=Depends(user)):
    with connect() as db:
        row = db.execute('SELECT tour FROM users WHERE id=?', (uid,)).fetchone()
        if row:
            db.execute('UPDATE users SET tour=? WHERE id=?', (json.dumps(sorted(set(json.loads(row['tour'])) | {data.step})), uid))
        return tour_state(db, uid)


@router.post('/auth/login')
def login(data: LoginInput):
    email = data.email.strip().lower()
    throttle(email)
    with connect() as db:
        row = db.execute('SELECT * FROM users WHERE email=?', (email,)).fetchone()
        if not row or not check_password(data.password, row['password_hash']):
            record_failure(email)
            raise HTTPException(401, 'Email or password is incorrect.')
        token = issue_session(db, row['id'])
    return {'token': token, 'user': {'id': row['id'], 'name': row['name'], 'email': row['email']}}


@router.post('/auth/logout')
def logout(request: Request, uid=Depends(user)):
    token = request.headers.get('authorization', '').removeprefix('Bearer ').strip()
    with connect() as db:
        db.execute('DELETE FROM user_sessions WHERE token_hash=?', (digest(token),))
    return {'signed_out': True}


# ---------- invites ----------

@router.post('/workspaces/{wid}/invites', status_code=201)
def create_invite(wid: str, uid=Depends(user)):
    code = secrets.token_urlsafe(16)
    with connect() as db:
        membership(db, wid, uid)
        db.execute('INSERT INTO invites(id,code_hash,workspace_id,created_by,expires_at) VALUES(?,?,?,?,?)',
                   (str(uuid.uuid4()), digest(code), wid, uid, now(timedelta(days=7))))
    return {'code': code, 'expires_at': now(timedelta(days=7))}


def find_invite(db, code):
    row = db.execute("SELECT i.*,w.name AS workspace_name FROM invites i JOIN workspaces w ON w.id=i.workspace_id WHERE code_hash=? AND revoked_at IS NULL AND expires_at>?", (digest(code), now())).fetchone()
    if not row:
        raise HTTPException(404, 'This invite link is invalid or expired. Ask a teammate for a new one.')
    return row


@router.get('/invites/{code}')
def invite_info(code: str):
    with connect() as db:
        row = find_invite(db, code)
        return {'workspace_id': row['workspace_id'], 'workspace_name': row['workspace_name'], 'invited_by': names(db, [row['created_by']])[row['created_by']]}


@router.post('/invites/{code}/accept')
def accept_invite(code: str, uid=Depends(user)):
    with connect() as db:
        row = find_invite(db, code)
        db.execute("INSERT OR IGNORE INTO memberships VALUES(?,?,'member')", (row['workspace_id'], uid))
        # Reconnect previously paused sources if this person returns.
        return {'workspace_id': row['workspace_id'], 'workspace_name': row['workspace_name']}


# ---------- pairing a computer ----------

def safe_api_base(request, supplied):
    if config.hosted() or not supplied:
        base = config.public_url(request)
        return base + '/api' if config.hosted() and not base.endswith('/api') else base
    parsed = urlparse(supplied)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.hostname not in config.allowed_hosts() or parsed.query or parsed.fragment:
        raise HTTPException(422, 'The server address for this computer is not allowed.')
    return supplied.rstrip('/')


@router.post('/workspaces/{wid}/devices/pair', status_code=201)
def pair_code(wid: str, request: Request, data: PairInput | None = None, uid=Depends(user)):
    api_base = safe_api_base(request, data.api_base if data else None)
    code = 'cfp_' + secrets.token_urlsafe(18)
    expires = now(timedelta(minutes=30))
    with connect() as db:
        membership(db, wid, uid)
        db.execute('INSERT INTO pairing_codes(code_hash,workspace_id,user_id,expires_at,api_base) VALUES(?,?,?,?,?)', (digest(code), wid, uid, expires, api_base))
    command = f"curl -fsSL '{api_base}/connect/{code}' | python3 -"
    return {'code': code, 'command': command, 'expires_at': expires, 'api_base': api_base}



@router.get('/connect/{code}', response_class=PlainTextResponse)
def connector_script(code: str, request: Request):
    """The connector, preconfigured with the server address and a one-time code.

    Served to `curl | python3 -`, so failures are also valid Python that explains itself.
    """
    with connect() as db:
        row = db.execute('SELECT * FROM pairing_codes WHERE code_hash=?', (digest(code),)).fetchone()
    if not row or row['used_at'] or row['expires_at'] <= now() or not re.fullmatch(r'cfp_[A-Za-z0-9_-]+', code):
        return PlainTextResponse('raise SystemExit("CoTaste: this connect command expired or was already used. '
                                 'Open the project website and click Connect this computer for a new one.")\n',
                                 headers={'Cache-Control': 'no-store'})
    api_base = row['api_base'] or safe_api_base(request, None)
    source = CONNECTOR.read_text(encoding='utf-8')
    source = source.replace('__COTASTE_SERVER__', json.dumps(api_base)[1:-1]).replace('__COTASTE_PAIRING_CODE__', code)
    return PlainTextResponse(source, media_type='text/x-python', headers={'Cache-Control': 'no-store'})


@router.get('/connector.py', response_class=PlainTextResponse)
def connector_download():
    """The same connector without a pairing code, for `cotaste.py update`."""
    return PlainTextResponse(CONNECTOR.read_text(encoding='utf-8'), media_type='text/x-python', headers={'Cache-Control': 'no-store'})


@router.post('/device/pair', status_code=201)
def exchange_code(data: DeviceExchange):
    token = 'cf_device_' + secrets.token_urlsafe(32)
    did = str(uuid.uuid4())
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM pairing_codes WHERE code_hash=?', (digest(data.code),)).fetchone()
        if not row or row['used_at'] or row['expires_at'] <= now():
            raise HTTPException(410, 'This connect command expired or was already used. Get a new one from the project website.')
        membership(db, row['workspace_id'], row['user_id'])
        db.execute('UPDATE pairing_codes SET used_at=? WHERE code_hash=?', (now(), digest(data.code)))
        db.execute('INSERT INTO devices(id,workspace_id,user_id,name,folder,token_hash) VALUES(?,?,?,?,?,?)',
                   (did, row['workspace_id'], row['user_id'], redact(data.device_name)[:80], redact(data.folder)[:120], digest(token)))
        workspace = db.execute('SELECT name FROM workspaces WHERE id=?', (row['workspace_id'],)).fetchone()
        person = names(db, [row['user_id']])[row['user_id']]
    return {'token': token, 'device_id': did, 'workspace_id': row['workspace_id'], 'workspace_name': workspace['name'], 'user_name': person}


def public_device(row, people, shared=0):
    return {'id': row['id'], 'user_id': row['user_id'], 'user_name': people.get(row['user_id'], row['user_id']), 'name': row['name'],
            'folder': row['folder'], 'created_at': row['created_at'], 'last_seen_at': row['last_seen_at'], 'last_sync_at': row['last_sync_at'],
            'revoked': bool(row['revoked_at']), 'shared_conversations': shared,
            # Checked in within the last minute to answer and summarize with its owner's Claude Code.
            'claude_code': bool(row['agent_seen_at'] and row['agent_seen_at'] > now(timedelta(seconds=-60)))}


@router.get('/workspaces/{wid}/devices')
def list_devices(wid: str, uid=Depends(user)):
    with connect() as db:
        membership(db, wid, uid)
        rows = db.execute('SELECT * FROM devices WHERE workspace_id=? AND revoked_at IS NULL ORDER BY created_at DESC', (wid,)).fetchall()
        people = names(db, [r['user_id'] for r in rows])
        counts = {r['device_id']: r['n'] for r in db.execute("SELECT device_id,COUNT(*) AS n FROM conversations WHERE workspace_id=? AND state!='detached' AND device_id IS NOT NULL GROUP BY device_id", (wid,))}
        return [public_device(r, people, counts.get(r['id'], 0)) for r in rows]


@router.delete('/devices/{did}')
def revoke_device(did: str, uid=Depends(user)):
    with connect() as db:
        row = db.execute('SELECT * FROM devices WHERE id=?', (did,)).fetchone()
        if not row:
            raise HTTPException(404, 'Computer not found')
        role = membership(db, row['workspace_id'], uid)
        if row['user_id'] != uid and role != 'owner':
            raise HTTPException(403, 'Only the person who connected this computer or the project owner can disconnect it.')
        db.execute('UPDATE devices SET revoked_at=? WHERE id=?', (now(), did))
    return {'id': did, 'revoked': True, 'history': 'preserved'}


@router.delete('/device')
def disconnect_self(principal: Principal = Depends(device)):
    with connect() as db:
        db.execute('UPDATE devices SET revoked_at=? WHERE id=?', (now(), principal.device_id))
    return {'revoked': True}


# ---------- device sync ----------

def clean_path(value):
    value = value.replace('\\', '/').strip()
    if not value or value.startswith('/') or '..' in value.split('/') or len(value) > 300:
        return None
    return redact(value)


@router.post('/device/sync')
def device_sync(data: SyncInput, principal: Principal = Depends(device)):
    from .conversations import apply_messages  # local import avoids a cycle
    wid, uid = principal.workspace_id, principal.user_id
    accepted, excluded, paused = [], [], []
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        membership(db, wid, uid)
        for item in data.conversations:
            messages = [{'external_id': m.external_id, 'role': m.role, 'content': redact(m.content), 'timestamp': m.timestamp} for m in item.messages]
            messages = [m for m in messages if m['content'].strip()]
            files = sorted({p for p in (clean_path(f) for f in item.files_touched) if p})[:500]
            title = redact(item.title)[:160]
            row = db.execute('SELECT * FROM conversations WHERE workspace_id=? AND owner_id=? AND provider=? AND external_id=? AND source_kind=? ORDER BY created_at DESC LIMIT 1',
                             (wid, uid, item.provider, item.external_id, 'device')).fetchone()
            if row and row['state'] == 'detached':
                excluded.append(item.external_id)
                continue
            if row and row['state'] == 'paused':
                paused.append(item.external_id)
                continue
            if not messages:
                continue
            if not row:
                cid = str(uuid.uuid4())
                db.execute("INSERT INTO conversations(id,workspace_id,owner_id,provider,external_id,title,source_kind,state,device_id,project) VALUES(?,?,?,?,?,?,'device','watching',?,?)",
                           (cid, wid, uid, item.provider, item.external_id, title, principal.device_id, redact(item.project)[:120]))
            else:
                cid = row['id']
                # Keep a title a person renamed; otherwise follow the tool's latest title.
                if not row['title_locked'] and row['title'] != title:
                    db.execute('UPDATE conversations SET title=? WHERE id=?', (title, cid))
            apply_messages(db, cid, messages)
            db.execute("UPDATE conversations SET device_id=?,files_touched=?,last_activity_at=?,checked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
                       (principal.device_id, json.dumps(files), item.updated_at or now(), cid))
            accepted.append(item.external_id)
        for commit in data.commits:
            files = [p for p in (clean_path(f) for f in commit.files) if p][:200]
            db.execute('INSERT OR IGNORE INTO commits(workspace_id,sha,user_id,author,subject,committed_at,files,branch) VALUES(?,?,?,?,?,?,?,?)',
                       (wid, commit.sha, uid, redact(commit.author)[:120], redact(commit.subject)[:500], commit.committed_at, json.dumps(files), redact(commit.branch)[:200]))
        db.execute('UPDATE devices SET last_sync_at=? WHERE id=?', (now(), principal.device_id))
    return {'accepted': accepted, 'excluded': excluded, 'paused': paused}


@router.get('/device/status')
def device_status(principal: Principal = Depends(device)):
    with connect() as db:
        row = db.execute('SELECT * FROM devices WHERE id=?', (principal.device_id,)).fetchone()
        workspace = db.execute('SELECT name FROM workspaces WHERE id=?', (principal.workspace_id,)).fetchone()
        excluded = [r['external_id'] for r in db.execute("SELECT external_id FROM conversations WHERE workspace_id=? AND owner_id=? AND source_kind='device' AND state='detached'", (principal.workspace_id, principal.user_id))]
        shared = db.execute("SELECT COUNT(*) AS n FROM conversations WHERE workspace_id=? AND owner_id=? AND source_kind='device' AND state!='detached'", (principal.workspace_id, principal.user_id)).fetchone()['n']
        return {'workspace_id': principal.workspace_id, 'workspace_name': workspace['name'], 'device': row['name'], 'folder': row['folder'],
                'user_name': names(db, [principal.user_id])[principal.user_id], 'excluded': excluded, 'shared_conversations': shared}


# ---------- chats waiting for their owner's OK ----------
# A chat started in a folder above the repo may also contain other projects' work. The connector
# keeps it on the owner's computer and reports only its title here, visible only to that owner.

class HeldChat(Input):
    provider: Literal['codex', 'claude']
    external_id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=300)
    message_count: int = Field(ge=0)


class HeldInput(Input):
    chats: list[HeldChat] = Field(default_factory=list, max_length=500)


class Decision(Input):
    provider: Literal['codex', 'claude']
    external_id: str = Field(min_length=1, max_length=200)
    decision: Literal['share', 'skip']


@router.post('/device/held')
def report_held(data: HeldInput, principal: Principal = Depends(device)):
    share, skip = [], []
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for chat in data.chats:
            key = chat.provider + ':' + chat.external_id
            already = db.execute("SELECT 1 FROM conversations WHERE workspace_id=? AND owner_id=? AND provider=? AND external_id=? AND source_kind='device' AND state!='detached'",
                                 (principal.workspace_id, principal.user_id, chat.provider, chat.external_id)).fetchone()
            row = db.execute('SELECT decision FROM held_chats WHERE device_id=? AND provider=? AND external_id=?',
                             (principal.device_id, chat.provider, chat.external_id)).fetchone()
            decision = 'share' if already else row['decision'] if row else None
            if decision == 'share':
                share.append(key)
                db.execute('DELETE FROM held_chats WHERE device_id=? AND provider=? AND external_id=?', (principal.device_id, chat.provider, chat.external_id))
                continue
            if decision == 'skip':
                skip.append(key)
                continue
            db.execute('''INSERT INTO held_chats(device_id,workspace_id,user_id,provider,external_id,title,message_count) VALUES(?,?,?,?,?,?,?)
                          ON CONFLICT(device_id,provider,external_id) DO UPDATE SET title=excluded.title,message_count=excluded.message_count,
                          updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')''',
                       (principal.device_id, principal.workspace_id, principal.user_id, chat.provider, chat.external_id, redact(chat.title)[:160], chat.message_count))
    return {'share': share, 'skip': skip}


@router.get('/workspaces/{wid}/held')
def list_held(wid: str, uid=Depends(user)):
    with connect() as db:
        membership(db, wid, uid)
        rows = db.execute('''SELECT h.*,d.name AS device_name,d.folder FROM held_chats h JOIN devices d ON d.id=h.device_id
                             WHERE h.workspace_id=? AND h.user_id=? AND h.decision IS NULL AND d.revoked_at IS NULL ORDER BY h.updated_at DESC''',
                          (wid, uid)).fetchall()
    return [{'provider': r['provider'], 'external_id': r['external_id'], 'title': r['title'], 'message_count': r['message_count'],
             'device': r['device_name'], 'folder': r['folder'], 'updated_at': r['updated_at']} for r in rows]


@router.post('/workspaces/{wid}/held/decide')
def decide_held(wid: str, data: Decision, uid=Depends(user)):
    with connect() as db:
        membership(db, wid, uid)
        changed = db.execute('UPDATE held_chats SET decision=? WHERE workspace_id=? AND user_id=? AND provider=? AND external_id=?',
                             (data.decision, wid, uid, data.provider, data.external_id)).rowcount
    if not changed:
        raise HTTPException(404, 'No chat of yours is waiting with that ID.')
    return {'decision': data.decision}

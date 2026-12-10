import os
import asyncio
import posixpath
import sqlite3
import uuid
from contextlib import asynccontextmanager
from typing import Literal
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.security.utils import get_authorization_scheme_param
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field
from .conversation_sources import redact
from .db import MAX_INTEGER, check_readable, connect, initialize
from .auth import accounts_mode, auth_mode, authenticate, check_auth_setting, display_name, user, membership
from .accounts import check_signup_setting, router as accounts_router
from .collaboration import router as collaboration_router
from .conversations import router as conversations_router, watch_conversations
from .history import router as history_router
from .project_context import router as project_context_router
from .project_admin import router as project_admin_router
from .sharing_devices import router as sharing_devices_router

@asynccontextmanager
async def lifespan(app):
    check_auth_setting()
    check_signup_setting()
    initialize()
    # A team server never reads its own host's logs, even from a database first used in demo mode.
    if accounts_mode():
        yield
        return
    watcher=asyncio.create_task(watch_conversations())
    try:
        yield
    finally:
        watcher.cancel()
        try:await watcher
        except asyncio.CancelledError:pass

MAX_REQUEST_BYTES = 16_000_000
# Reachable without signing in, and nothing there is large. It is also all anyone gets without a
# credential on other routes: FastAPI parses a body before a route's auth check can refuse it.
MAX_AUTH_REQUEST_BYTES = 64 * 1024
MAX_BUFFERED_BYTES = 64_000_000  # Every request together, from its first byte until its reply.
ANONYMOUS_BODY_SECONDS = 20
BODY_SECONDS = 120  # The connector gives up on an upload after this long.
BODY_METHODS = {'POST', 'PUT', 'PATCH', 'DELETE'}
LOOPBACK_PEERS = {'127.0.0.1', '::1', '::ffff:127.0.0.1', 'testclient'}


def refusal(status, detail, **headers):
    # Closes the connection: the rest of this request's body is never going to be read.
    return JSONResponse(status_code=status, content={'detail': detail}, headers={'Connection': 'close', **headers})


TOO_LARGE = refusal(413, 'This upload is too large. Send it in smaller batches.')
TOO_SLOW = refusal(408, 'This upload took too long. Try again.')
BUSY = refusal(503, 'The server is handling too many uploads. Try again shortly.', **{'Retry-After': '5'})
DEMO_IS_LOCAL = refusal(403, 'This server runs in demo mode, which only answers on its own computer.')
# For developers on their own computer. The docs page also runs a script from a CDN on the origin that holds sign-in.
DEVELOPER_ONLY = {'/docs', '/docs/oauth2-redirect', '/redoc', '/openapi.json', '/backlog.json', '/backlog.html'}
NOT_ON_A_TEAM_SERVER = JSONResponse(status_code=404, content={'detail': 'Not Found'})


def site_path(path):
    # StaticFiles normalizes a path after the gateway has looked at it, and a disk may ignore case.
    return posixpath.normpath('/' + path.lstrip('/')).lower()


def credential_refusal(headers):
    """The answer the route's own auth check would give, before the body is read or parsed."""
    scheme, token = get_authorization_scheme_param(headers.get(b'authorization', b'').decode('latin-1'))
    try:
        authenticate(HTTPAuthorizationCredentials(scheme=scheme, credentials=token) if scheme.lower() == 'bearer' and token else None)
    except HTTPException as error:
        return refusal(error.status_code, error.detail)
    return None


def replayed(body, receive):
    sent = False

    async def replay():
        nonlocal sent
        if sent:
            return await receive()  # Still reports a client that disconnects later.
        sent = True
        return {'type': 'http.request', 'body': body, 'more_body': False}

    return replay


class Gateway:
    """One public origin: the website calls /api/*, connectors may use either path.

    Also what stands between an anonymous caller and the server's memory. The credential is
    checked before a large body is read, and a slow or excessive body is cut off.
    """

    def __init__(self, inner):
        self.inner = inner
        self.buffered = 0  # Only touched on the event loop, so it needs no lock.

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.inner(scope, receive, send)
        peer = scope.get('client')
        if peer and peer[0] not in LOOPBACK_PEERS and not accounts_mode():
            return await DEMO_IS_LOCAL(scope, receive, send)
        path = scope.get('path', '')
        if path == '/api' or path.startswith('/api/'):
            path = path[4:] or '/'
            scope = {**scope, 'path': path, 'raw_path': path.encode()}
        if site_path(path) in DEVELOPER_ONLY and accounts_mode():
            return await NOT_ON_A_TEAM_SERVER(scope, receive, send)
        small_body = path in ('/auth', '/agent/pairings/redeem') or path.startswith('/auth/')
        limit = MAX_AUTH_REQUEST_BYTES if small_body else MAX_REQUEST_BYTES
        headers = dict(scope.get('headers') or [])
        length = headers.get(b'content-length', b'0')
        declared = int(length) if length.isdigit() else 0
        if declared > limit:
            return await TOO_LARGE(scope, receive, send)
        if scope.get('method') not in BODY_METHODS:
            return await self.inner(scope, receive, send)
        loop = asyncio.get_running_loop()
        started = loop.time()
        verified, more = False, True
        chunks, size, held = [], 0, 0
        try:
            # A chunked request declares no length, so the body itself has to be counted.
            while True:
                if not verified and max(declared, size) > MAX_AUTH_REQUEST_BYTES:
                    refused = await asyncio.to_thread(credential_refusal, headers)
                    if refused:
                        return await refused(scope, receive, send)
                    verified = True
                if not more:
                    break
                allowed = (BODY_SECONDS if verified else ANONYMOUS_BODY_SECONDS) - (loop.time() - started)
                try:
                    message = await asyncio.wait_for(receive(), max(allowed, 0))
                except TimeoutError:
                    return await TOO_SLOW(scope, receive, send)
                if message['type'] != 'http.request':
                    return  # The client left: no one to answer, and a partial body must not reach a route.
                chunk = message.get('body', b'')
                size += len(chunk)
                if size > limit:
                    return await TOO_LARGE(scope, receive, send)
                if self.buffered + len(chunk) > MAX_BUFFERED_BYTES:
                    return await BUSY(scope, receive, send)
                self.buffered += len(chunk)
                held += len(chunk)
                chunks.append(chunk)
                more = message.get('more_body', False)
            body = b''.join(chunks)
            chunks.clear()
            await self.inner(scope, replayed(body, receive), send)
        finally:
            self.buffered -= held


def host_problem(host):
    """Why one entry of COFORGE_ALLOWED_HOSTS could never match. scripts/serve.sh makes the same checks first."""
    if '/' in host:
        return 'has a scheme or a path'
    if ':' in host:
        return 'has a port'
    if '*' in host and not (host.startswith('*.') and len(host) > 2 and '*' not in host[1:]):
        return 'is a malformed wildcard'
    return None


def allowed_hosts():
    # Demo identities are public, so demo mode ignores any wider address it is given.
    extra = [host.strip().lower() for host in os.getenv('COFORGE_ALLOWED_HOSTS', '').split(',') if host.strip()] if accounts_mode() else []
    for host in extra:
        problem = host_problem(host)
        if problem:
            # Stops the import, because the host check is built too late for start-up to fail: a wildcard it refuses is an HTTP 500 on every request.
            raise SystemExit(f'COFORGE_ALLOWED_HOSTS: "{host}" {problem}. List only the names or IP addresses teammates will use, such as team.example.com or *.example.com. Nothing was started.')
    return ['127.0.0.1', 'localhost', 'testserver', *extra]


app = FastAPI(title='CoForge', lifespan=lifespan)
# The last one added runs first. A wrong Host is refused before anything of its body is read.
app.add_middleware(Gateway)
app.add_middleware(CORSMiddleware, allow_origins=['http://127.0.0.1:5173','http://localhost:5173'], allow_methods=['GET','POST','PATCH','PUT','DELETE'], allow_headers=['Authorization','Content-Type'])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts())
@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Do not echo keys, private exports or other request input in validation errors.
    return JSONResponse(status_code=422,content={'detail':'Check the required fields, supported format and input limits.'})

app.include_router(accounts_router)
app.include_router(collaboration_router)
app.include_router(conversations_router)
app.include_router(history_router)
app.include_router(project_context_router)
app.include_router(project_admin_router)
app.include_router(sharing_devices_router)

class WorkspaceInput(BaseModel):
    name: str = Field(min_length=1,max_length=100)
    description: str = Field(default='',max_length=1000)

class SessionInput(BaseModel):
    title: str = Field(min_length=1,max_length=160)
    transcript: str = Field(min_length=1,max_length=100000)
    source: str = Field(default='Manual upload',max_length=100)

class MemberInput(BaseModel):
    user_id: Literal['sophia','weiwei']
    role: Literal['member'] = 'member'

class MemberRoleInput(BaseModel):
    role: Literal['admin','member']

class KnowledgeInput(BaseModel):
    content: str | None = Field(default=None,min_length=1,max_length=2000)
    status: Literal['proposed','confirmed','dismissed'] | None = None
    expected_revision: int | None = Field(default=None,ge=0)

@app.get('/health')
def health():
    return {'status':'ok','extractor':'mock','authentication':'accounts' if accounts_mode() else 'local-demo-identities','mode':auth_mode(),'version':'0.4.0'}


@app.get('/ready')
def readiness():
    try:
        check_readable()
        with (_SITE / 'index.html').open('rb') as index:
            ready = bool(index.read(1))
    except (OSError, sqlite3.Error):
        ready = False
    return JSONResponse({'status': 'ready' if ready else 'unavailable'},
                        status_code=200 if ready else 503, headers={'Cache-Control': 'no-store'})


@app.get('/workspaces')
def workspaces(uid=Depends(user)):
    with connect() as db:
        return [dict(r) for r in db.execute('SELECT w.* FROM workspaces w JOIN memberships m ON m.workspace_id=w.id WHERE m.user_id=? ORDER BY w.rowid',(uid,))]

@app.post('/workspaces',status_code=201)
def create_workspace(data: WorkspaceInput,uid=Depends(user)):
    wid = str(uuid.uuid4())
    # Shown to every member and printed by every connector, and someone may paste the wrong thing.
    name,description = redact(data.name)[:100],redact(data.description)[:1000]
    with connect() as db:
        db.execute('INSERT INTO workspaces VALUES(?,?,?)',(wid,name,description))
        db.execute('INSERT INTO memberships VALUES(?,?,?)',(wid,uid,'owner'))
    return {'id':wid,'name':name,'description':description}

@app.post('/workspaces/{wid}/members',status_code=201)
def add_member(wid: str,data: MemberInput,uid=Depends(user)):
    if accounts_mode():
        raise HTTPException(409,'On a team server, add people with a project invitation.')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        membership(db,wid,uid,owner=True)
        db.execute('INSERT OR IGNORE INTO memberships VALUES(?,?,?)',(wid,data.user_id,data.role))
    return {'user_id':data.user_id,'status':'member'}

@app.post('/workspaces/{wid}/sessions',status_code=202)
def ingest(wid: str,data: SessionInput,uid=Depends(user)):
    sid = str(uuid.uuid4())
    with connect() as db:
        membership(db,wid,uid)
        db.execute('INSERT INTO sessions(id,workspace_id,user_id,title,transcript,source) VALUES(?,?,?,?,?,?)',(sid,wid,uid,data.title,data.transcript,data.source))
        db.execute('INSERT INTO jobs(session_id) VALUES(?)',(sid,))
    return {'id':sid,'status':'queued'}

@app.get('/sessions/{sid}')
def session(sid: str,uid=Depends(user)):
    with connect() as db:
        row = db.execute('SELECT * FROM sessions WHERE id=?',(sid,)).fetchone()
        if not row:
            raise HTTPException(404,'Session not found')
        membership(db,row['workspace_id'],uid)
        result = dict(row)
        result['items'] = [dict(r) for r in db.execute('SELECT * FROM knowledge WHERE session_id=?',(sid,))]
        return result

@app.post('/sessions/{sid}/retry',status_code=202)
def retry(sid: str,uid=Depends(user)):
    with connect() as db:
        row = db.execute('SELECT * FROM sessions WHERE id=?',(sid,)).fetchone()
        if not row:
            raise HTTPException(404,'Session not found')
        membership(db,row['workspace_id'],uid)
        if row['status'] != 'failed':
            raise HTTPException(409,'Only failed sessions can be retried')
        db.execute("UPDATE sessions SET status='queued',error=NULL WHERE id=?",(sid,))
        db.execute("UPDATE jobs SET status='queued' WHERE session_id=?",(sid,))
    return {'id':sid,'status':'queued'}

@app.get('/workspaces/{wid}/feed')
def feed(wid: str,limit: int=30,offset: int=0,uid=Depends(user)):
    if not 1 <= limit <= 100 or not 0 <= offset <= MAX_INTEGER:
        raise HTTPException(422,'Invalid pagination')
    with connect() as db:
        membership(db,wid,uid)
        return [dict(r) for r in db.execute('SELECT id,user_id,title,source,status,summary,error,created_at FROM sessions WHERE workspace_id=? ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?',(wid,limit,offset))]

@app.get('/workspaces/{wid}/knowledge')
def knowledge(wid: str,category: str | None=None,status: str | None=None,uid=Depends(user)):
    with connect() as db:
        membership(db,wid,uid)
        return [dict(r) for r in db.execute('SELECT k.*,s.title AS session_title,s.user_id,COALESCE(u.thread_id,hc.thread_id) AS thread_id,t.title AS thread_title FROM knowledge k JOIN sessions s ON s.id=k.session_id LEFT JOIN thread_updates u ON u.session_id=s.id LEFT JOIN comment_sources cs ON cs.session_id=s.id LEFT JOIN comments hc ON hc.id=cs.comment_id LEFT JOIN threads t ON t.id=COALESCE(u.thread_id,hc.thread_id) WHERE s.workspace_id=? AND (? IS NULL OR k.category=?) AND (? IS NULL OR k.status=?) ORDER BY k.updated_at DESC',(wid,category,category,status,status))]

@app.patch('/knowledge/{kid}')
def edit(kid: str,data: KnowledgeInput,uid=Depends(user)):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT k.*,s.workspace_id FROM knowledge k JOIN sessions s ON s.id=k.session_id WHERE k.id=?',(kid,)).fetchone()
        if not row:
            raise HTTPException(404,'Knowledge item not found')
        membership(db,row['workspace_id'],uid)
        if data.expected_revision is not None and data.expected_revision != row['revision']:
            raise HTTPException(409,'Another person updated this item. Load the latest content and review it before saving again.')
        content = data.content if data.content is not None else row['content']
        status = data.status if data.status is not None else row['status']
        db.execute('INSERT INTO edits(knowledge_id,user_id,old_content,new_content,old_status,new_status) VALUES(?,?,?,?,?,?)',(kid,uid,row['content'],content,row['status'],status))
        db.execute("UPDATE knowledge SET content=?,status=?,edited_by=?,revision=revision+1,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",(content,status,uid,kid))
        return dict(db.execute('SELECT * FROM knowledge WHERE id=?',(kid,)).fetchone())

@app.get('/knowledge/{kid}/history')
def history(kid: str,uid=Depends(user)):
    with connect() as db:
        row = db.execute('SELECT s.workspace_id FROM knowledge k JOIN sessions s ON s.id=k.session_id WHERE k.id=?',(kid,)).fetchone()
        if not row:
            raise HTTPException(404,'Knowledge item not found')
        membership(db,row['workspace_id'],uid)
        return [dict(r) for r in db.execute('SELECT * FROM edits WHERE knowledge_id=? ORDER BY id DESC',(kid,))]


@app.get('/knowledge/{kid}')
def knowledge_item(kid: str,uid=Depends(user)):
    with connect() as db:
        row=db.execute('SELECT k.*,s.workspace_id FROM knowledge k JOIN sessions s ON s.id=k.session_id WHERE k.id=?',(kid,)).fetchone()
        if not row:
            raise HTTPException(404,'Knowledge item not found')
        membership(db,row['workspace_id'],uid)
        return dict(row)


@app.patch('/workspaces/{wid}/members/{member_id}')
def change_member_role(wid: str,member_id: str,data: MemberRoleInput,uid=Depends(user)):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if membership(db,wid,uid) != 'owner':
            raise HTTPException(403,'Only the project owner can change member roles.')
        target=db.execute('SELECT role FROM memberships WHERE workspace_id=? AND user_id=?',(wid,member_id)).fetchone()
        if not target:
            raise HTTPException(404,'Project member not found')
        if target['role']=='owner':
            raise HTTPException(409,'The project creator remains its owner. Ownership cannot be changed.')
        db.execute('UPDATE memberships SET role=? WHERE workspace_id=? AND user_id=?',(data.role,wid,member_id))
        return {'user_id':member_id,'name':display_name(db,member_id),'role':data.role}


@app.delete('/workspaces/{wid}/members/{member_id}')
def remove_member(wid: str,member_id: str,uid=Depends(user)):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        role=membership(db,wid,uid,owner=True)
        target=db.execute('SELECT role FROM memberships WHERE workspace_id=? AND user_id=?',(wid,member_id)).fetchone()
        if not target:
            raise HTTPException(404,'Project member not found')
        if target['role']=='owner':
            raise HTTPException(409,'The project creator remains its owner and cannot be removed.')
        if target['role']=='admin' and role!='owner' and member_id!=uid:
            raise HTTPException(403,'Only the project owner can remove another admin.')
        db.execute('DELETE FROM memberships WHERE workspace_id=? AND user_id=?',(wid,member_id))
        db.execute("UPDATE conversations SET state='paused',sync_pending=0,device_version=device_version+1,error='Source owner no longer has project access.' WHERE workspace_id=? AND owner_id=? AND source_kind IN ('local','connector') AND state!='detached'",(wid,member_id))
        db.execute("UPDATE agent_connections SET state='revoked',revoked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE workspace_id=? AND owner_id=?",(wid,member_id))
    return {'user_id':member_id,'status':'removed','agent_credentials':'revoked','history':'preserved'}


# Served last so every API route wins. The site needs no Node.js at runtime.
_SITE = Path(__file__).resolve().parents[2] / 'frontend' / 'dist'
if _SITE.is_dir():
    app.mount('/', StaticFiles(directory=_SITE, html=True), name='site')

import os
import asyncio
import uuid
from contextlib import asynccontextmanager
from typing import Literal
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field
from .db import connect, initialize
from .auth import user, membership
from . import config
from .accounts import router as accounts_router
from .collaboration import router as collaboration_router
from .conversations import router as conversations_router, watch_conversations
from .summaries import router as summaries_router, summary_loop
from .sample import router as sample_router

@asynccontextmanager
async def lifespan(app):
    initialize()
    tasks=[asyncio.create_task(summary_loop())]
    if not config.hosted():
        # Server-side discovery only makes sense when the server is this computer.
        tasks.append(asyncio.create_task(watch_conversations()))
    try:
        yield
    finally:
        for task in tasks:task.cancel()
        for task in tasks:
            try:await task
            except asyncio.CancelledError:pass

app = FastAPI(title='CoTaste', lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.allowed_hosts())
app.add_middleware(CORSMiddleware, allow_origins=['http://127.0.0.1:5173','http://localhost:5173'], allow_methods=['GET','POST','PATCH','PUT','DELETE'], allow_headers=['Authorization','Content-Type'])
@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Do not echo keys, private exports or other request input in validation errors.
    return JSONResponse(status_code=422,content={'detail':'Check the required fields, supported format and input limits.'})

app.include_router(accounts_router)
app.include_router(collaboration_router)
app.include_router(conversations_router)
app.include_router(summaries_router)
app.include_router(sample_router)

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

class KnowledgeInput(BaseModel):
    content: str | None = Field(default=None,min_length=1,max_length=2000)
    status: Literal['proposed','confirmed','dismissed'] | None = None
    expected_revision: int | None = Field(default=None,ge=0)

@app.get('/health')
def health():
    return {'status':'ok','mode':config.mode(),'authentication':'accounts+local-demo' if config.demo_enabled() else 'accounts','version':'0.4.0'}

@app.get('/workspaces')
def workspaces(uid=Depends(user)):
    with connect() as db:
        return [dict(r) for r in db.execute('SELECT w.* FROM workspaces w JOIN memberships m ON m.workspace_id=w.id WHERE m.user_id=?',(uid,))]

@app.post('/workspaces',status_code=201)
def create_workspace(data: WorkspaceInput,uid=Depends(user)):
    wid = str(uuid.uuid4())
    with connect() as db:
        db.execute('INSERT INTO workspaces VALUES(?,?,?)',(wid,data.name,data.description))
        db.execute('INSERT INTO memberships VALUES(?,?,?)',(wid,uid,'owner'))
    return {'id':wid,'name':data.name,'description':data.description}

@app.post('/workspaces/{wid}/members',status_code=201)
def add_member(wid: str,data: MemberInput,uid=Depends(user)):
    with connect() as db:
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
    if not 1 <= limit <= 100 or offset < 0:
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


@app.delete('/workspaces/{wid}/members/{member_id}')
def remove_member(wid: str,member_id: str,uid=Depends(user)):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        membership(db,wid,uid,owner=True)
        target=db.execute('SELECT role FROM memberships WHERE workspace_id=? AND user_id=?',(wid,member_id)).fetchone()
        if not target:
            raise HTTPException(404,'Project member not found')
        if target['role']=='owner':
            raise HTTPException(409,'The project owner cannot be removed. Ownership transfer is not implemented in this alpha.')
        db.execute('DELETE FROM memberships WHERE workspace_id=? AND user_id=?',(wid,member_id))
        db.execute("UPDATE conversations SET state='paused',error='Source owner no longer has project access.' WHERE workspace_id=? AND owner_id=? AND source_kind='local' AND state!='detached'",(wid,member_id))
        db.execute("UPDATE agent_connections SET state='revoked',revoked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE workspace_id=? AND owner_id=?",(wid,member_id))
        db.execute("UPDATE devices SET revoked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE workspace_id=? AND user_id=? AND revoked_at IS NULL",(wid,member_id))
    return {'user_id':member_id,'status':'removed','agent_credentials':'revoked','history':'preserved'}

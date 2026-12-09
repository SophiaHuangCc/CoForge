"""Attach an identified conversation, keep its visible messages current, and ask it."""
import asyncio
import hashlib
import json
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from .auth import Principal,device,membership,names,user
from .db import connect
from . import conversation_sources as sources
from . import answering
from . import config

router=APIRouter()
_SYNC_LOCK=threading.Lock()
_CONVERSATION_LOCKS={}


def identifier():return str(uuid.uuid4())


def server_disk_allowed():
    # On a hosted server, "this computer" is the server: never let accounts browse its files.
    if config.hosted():raise HTTPException(404,'Use Connect this computer to share chats from your own machine.')

class Input(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)

class AttachInput(Input):
    source_id:str=Field(min_length=1,max_length=100)
    title:str|None=Field(default=None,min_length=1,max_length=160)
    share_with_project:Literal[True]

class ImportInput(Input):
    title:str=Field(min_length=1,max_length=160)
    provider:Literal['codex','claude','other']='other'
    export_json:str=Field(min_length=1,max_length=5_000_000)
    share_with_project:Literal[True]

class ChangeInput(Input):
    state:Literal['watching','paused','detached']|None=None
    title:str|None=Field(default=None,min_length=1,max_length=160)

class ModelInput(Input):
    provider:Literal['openai','anthropic']
    api_key:str=Field(min_length=10,max_length=1000,repr=False)

class ConfigureInput(ModelInput):
    model:str=Field(min_length=1,max_length=160)

class QuestionInput(Input):
    question:str=Field(min_length=1,max_length=6000)
    conversation_ids:list[str]=Field(default_factory=list,max_length=50)
    previous_question_id:str|None=Field(default=None,max_length=100)
    request_id:str=Field(min_length=1,max_length=100)


def public(row):
    return {k:row[k] for k in row.keys() if k not in ('source_locator','source_mtime','source_size')}


def access(db,cid,uid,manage=False):
    row=db.execute('SELECT * FROM conversations WHERE id=?',(cid,)).fetchone()
    if not row or row['state']=='detached':raise HTTPException(404,'This conversation is no longer shared with this project.')
    role=membership(db,row['workspace_id'],uid)
    if manage and uid!=row['owner_id'] and role!='owner':raise HTTPException(403,'Only the person who attached this conversation or the project owner can manage it.')
    return row


def apply_messages(db,cid,messages):
    previous={r['external_id']:dict(r) for r in db.execute('SELECT * FROM conversation_messages WHERE conversation_id=?',(cid,))}
    incoming=[];seen=set()
    for ordinal,message in enumerate(messages,1):
        external=message['external_id']
        if external in seen:continue
        seen.add(external)
        digest=hashlib.sha256((message['role']+'\0'+message['content']).encode()).hexdigest()
        old=previous.get(external)
        incoming.append((old['id'] if old else identifier(),cid,external,ordinal,message['role'],message['content'],message['timestamp'],digest))
    changed=len([p for p in previous.values() if p['active']])!=len(incoming)
    for row in incoming:
        old=previous.get(row[2])
        if not old or not old['active'] or old['content_hash']!=row[7] or old['ordinal']!=row[3]:changed=True
    db.execute('UPDATE conversation_messages SET active=0 WHERE conversation_id=?',(cid,))
    for row in incoming:
        db.execute('''INSERT INTO conversation_messages(id,conversation_id,external_id,ordinal,role,content,timestamp,content_hash,active)
                      VALUES(?,?,?,?,?,?,?,?,1) ON CONFLICT(conversation_id,external_id) DO UPDATE SET
                      ordinal=excluded.ordinal,role=excluded.role,content=excluded.content,timestamp=excluded.timestamp,
                      content_hash=excluded.content_hash,active=1''',row)
    db.execute("UPDATE conversations SET revision=revision+?,message_count=?,synced_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),checked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),error=NULL WHERE id=?",(int(changed),len(incoming),cid))


def sync_one(cid,force=False):
    with _SYNC_LOCK:lock=_CONVERSATION_LOCKS.setdefault(cid,threading.Lock())
    if not lock.acquire(blocking=False):return
    try:
        with connect() as db:row=db.execute('SELECT * FROM conversations WHERE id=?',(cid,)).fetchone()
        if not row or row['source_kind']!='local' or row['state'] in ('paused','detached'):return
        with connect() as db:
            if not db.execute('SELECT 1 FROM memberships WHERE workspace_id=? AND user_id=?',(row['workspace_id'],row['owner_id'])).fetchone():
                db.execute("UPDATE conversations SET state='paused',error='Source owner no longer has project access.' WHERE id=? AND state!='detached'",(cid,))
                return
        path=Path(row['source_locator'])
        try:
            if not sources.allowed(path,row['provider']) or not path.is_file():raise sources.SourceError('The selected local log is unavailable. Answers can use the last imported version; new updates are not arriving.')
            stat=path.stat()
            if not force and row['source_mtime']==stat.st_mtime and row['source_size']==stat.st_size:
                with connect() as db:db.execute("UPDATE conversations SET checked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",(cid,))
                return
            messages=sources.read_source({'path':str(path),'provider':row['provider']})
            with connect() as db:
                db.execute('BEGIN IMMEDIATE')
                current=db.execute('SELECT state FROM conversations WHERE id=?',(cid,)).fetchone()
                if current['state'] in ('paused','detached'):return
                if not db.execute('SELECT 1 FROM memberships WHERE workspace_id=? AND user_id=?',(row['workspace_id'],row['owner_id'])).fetchone():return
                apply_messages(db,cid,messages)
                db.execute("UPDATE conversations SET state='watching',source_mtime=?,source_size=? WHERE id=?",(stat.st_mtime,stat.st_size,cid))
        except (OSError,sources.SourceError):
            with connect() as db:
                db.execute("UPDATE conversations SET state='unavailable',error=?,checked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=? AND state NOT IN ('paused','detached')",('Local source unavailable or unsupported. The last imported messages are preserved; retry or attach a supported export.',cid))
    finally:lock.release()


async def watch_conversations():
    while True:
        await asyncio.sleep(3)
        def sweep():
            with connect() as db:rows=db.execute("SELECT id FROM conversations WHERE source_kind='local' AND state IN ('watching','unavailable')").fetchall()
            for row in rows:sync_one(row['id'])
        try:await asyncio.to_thread(sweep)
        except sqlite3.Error:
            # A transient database failure must not kill future source refreshes.
            continue


@router.get('/workspaces/{wid}/local-conversations')
def local_catalog(wid:str,refresh:bool=False,q:str=Query(default='',max_length=200),uid=Depends(user)):
    server_disk_allowed()
    with connect() as db:membership(db,wid,uid)
    entries=sources.catalog(force=refresh)
    return {'items':[{k:v for k,v in e.items() if k!='path'} for e in entries if q.lower() in (e['title']+' '+e['project']+' '+e['external_id']).lower()],
            'device':'This computer','limit':500,'coverage':'Visible user and assistant text only. Tools, images, attachments and hidden reasoning are excluded.'}


@router.get('/workspaces/{wid}/local-conversations/{source_id}/preview')
def preview(wid:str,source_id:str,offset:int=Query(default=0,ge=0),limit:int=Query(default=30,ge=1,le=100),uid=Depends(user)):
    server_disk_allowed()
    with connect() as db:membership(db,wid,uid)
    try:
        entry=sources.find_source(source_id);messages=sources.read_source(entry)
    except sources.SourceError as error:raise HTTPException(422,str(error)) from None
    except OSError:raise HTTPException(422,'The local conversation is unavailable. Refresh the list and try again.') from None
    return {'source':{k:v for k,v in entry.items() if k!='path'},'message_count':len(messages),'messages':messages[offset:offset+limit],
            'offset':offset,'has_more':offset+limit<len(messages),'redaction':'Common credential patterns are redacted. Review the messages before sharing; detection is best effort.'}


@router.post('/workspaces/{wid}/conversations/attach',status_code=201)
def attach(wid:str,data:AttachInput,uid=Depends(user)):
    server_disk_allowed()
    with connect() as db:membership(db,wid,uid)
    try:entry=sources.find_source(data.source_id);messages=sources.read_source(entry)
    except sources.SourceError as error:raise HTTPException(422,str(error)) from None
    except OSError:raise HTTPException(422,'The local conversation is unavailable. Refresh the list and try again.') from None
    cid=identifier();stat=Path(entry['path']).stat()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');membership(db,wid,uid)
        old=db.execute("SELECT * FROM conversations WHERE workspace_id=? AND source_locator=? AND state!='detached'",(wid,entry['path'])).fetchone()
        if old:raise HTTPException(409,'This conversation is already attached to the project. Open its existing entry.')
        db.execute("INSERT INTO conversations(id,workspace_id,owner_id,provider,external_id,title,source_kind,source_locator,state,source_mtime,source_size) VALUES(?,?,?,?,?,?,'local',?,'watching',?,?)",(cid,wid,uid,entry['provider'],entry['external_id'],data.title or entry['title'],entry['path'],stat.st_mtime,stat.st_size))
        apply_messages(db,cid,messages)
        return public(db.execute('SELECT * FROM conversations WHERE id=?',(cid,)).fetchone())


@router.post('/workspaces/{wid}/conversations/import',status_code=201)
def import_conversation(wid:str,data:ImportInput,uid=Depends(user)):
    with connect() as db:membership(db,wid,uid)
    try:messages=sources.parse_export(data.export_json)
    except sources.SourceError as error:raise HTTPException(422,str(error)) from None
    except OSError:raise HTTPException(422,'The local conversation is unavailable. Refresh the list and try again.') from None
    cid=identifier()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');membership(db,wid,uid)
        db.execute("INSERT INTO conversations(id,workspace_id,owner_id,provider,title,source_kind,state) VALUES(?,?,?,?,?,'export','snapshot')",(cid,wid,uid,data.provider,data.title))
        apply_messages(db,cid,messages)
        return public(db.execute('SELECT * FROM conversations WHERE id=?',(cid,)).fetchone())


@router.get('/workspaces/{wid}/conversations')
def conversations(wid:str,uid=Depends(user)):
    with connect() as db:
        membership(db,wid,uid)
        return [public(row) for row in db.execute("SELECT * FROM conversations WHERE workspace_id=? AND state!='detached' ORDER BY created_at DESC,id",(wid,))]


@router.get('/conversations/{cid}')
def conversation(cid:str,offset:int=Query(default=0,ge=0),limit:int=Query(default=50,ge=1,le=100),uid=Depends(user)):
    with connect() as db:
        row=access(db,cid,uid)
        messages=[dict(m) for m in db.execute('SELECT id,ordinal,role,content,timestamp,content_hash FROM conversation_messages WHERE conversation_id=? AND active=1 ORDER BY ordinal LIMIT ? OFFSET ?',(cid,limit,offset))]
        return {**public(row),'messages':messages,'has_more':offset+limit<row['message_count'],'offset':offset}


@router.get('/conversations/{cid}/messages/{mid}')
def source_message(cid:str,mid:str,uid=Depends(user)):
    with connect() as db:
        row=access(db,cid,uid)
        message=db.execute('SELECT * FROM conversation_messages WHERE id=? AND conversation_id=?',(mid,cid)).fetchone()
        if not message:raise HTTPException(404,'Source message not found')
        return {'conversation':public(row),'message':dict(message)}


@router.post('/conversations/{cid}/refresh')
def refresh_conversation(cid:str,uid=Depends(user)):
    with connect() as db:access(db,cid,uid,manage=True)
    sync_one(cid,force=True)
    with connect() as db:return public(access(db,cid,uid))


@router.patch('/conversations/{cid}')
def change_conversation(cid:str,data:ChangeInput,uid=Depends(user)):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');row=access(db,cid,uid,manage=True)
        if data.state=='watching' and row['source_kind'] not in ('local','device'):raise HTTPException(422,'An imported export is a snapshot. Attach a local conversation to watch for updates.')
        if data.state=='watching' and not db.execute('SELECT 1 FROM memberships WHERE workspace_id=? AND user_id=?',(row['workspace_id'],row['owner_id'])).fetchone():raise HTTPException(409,'The source owner must have project access before updates can resume.')
        if data.title:db.execute('UPDATE conversations SET title=?,title_locked=1 WHERE id=?',(data.title,cid))
        if data.state:db.execute('UPDATE conversations SET state=?,error=NULL WHERE id=?',(data.state,cid))
        return public(db.execute('SELECT * FROM conversations WHERE id=?',(cid,)).fetchone())


@router.get('/workspaces/{wid}/answering')
def answering_status(wid:str,uid=Depends(user)):
    with connect() as db:
        membership(db,wid,uid);settings=db.execute('SELECT * FROM answering_settings WHERE workspace_id=?',(wid,)).fetchone()
    runtime=answering.runtime(wid,settings)
    server=not settings and runtime is not None
    with connect() as db:own=own_agent(db,uid)
    if own:
        # The asker's own Claude Code answers (their subscription), ahead of any project API key.
        return {'configured':True,'provider':'claude-code','model':'your own Claude Code','source':'own_agent','own_agent':True,
                'key_storage':'No API key: your connected computer answers with your Claude subscription.','mode':'own_agent'}
    return {'own_agent':False,'configured':runtime is not None,'provider':runtime.provider if runtime else settings['provider'] if settings else None,
            'model':runtime.model if runtime else settings['model'] if settings else None,'source':'server' if server else 'project' if settings else None,
            'key_storage':'Configured by the server operator; no one in the project handles a key.' if server else 'Server memory only; re-enter after a server restart unless configured through server environment.',
            'mode':'provider_api' if runtime else 'not_configured'}


@router.post('/workspaces/{wid}/answering/models')
def available_models(wid:str,data:ModelInput,uid=Depends(user)):
    with connect() as db:membership(db,wid,uid,owner=True)
    try:return {'models':answering.models(data.provider,data.api_key)}
    except answering.ProviderError as error:raise HTTPException(error.status,error.message) from None


@router.put('/workspaces/{wid}/answering')
def setup_answering(wid:str,data:ConfigureInput,uid=Depends(user)):
    with connect() as db:membership(db,wid,uid,owner=True)
    try:
        if data.model not in answering.models(data.provider,data.api_key):raise answering.ProviderError('Choose a model ID returned by this provider account.',422)
    except answering.ProviderError as error:raise HTTPException(error.status,error.message) from None
    with connect() as db:
        membership(db,wid,uid,owner=True)
        db.execute("INSERT INTO answering_settings(workspace_id,provider,model,updated_by) VALUES(?,?,?,?) ON CONFLICT(workspace_id) DO UPDATE SET provider=excluded.provider,model=excluded.model,updated_by=excluded.updated_by,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')",(wid,data.provider,data.model,uid))
    answering.configure(wid,data.provider,data.model,data.api_key,validated=True)
    return {'configured':True,'provider':data.provider,'model':data.model,'key_storage':'memory_only'}


@router.delete('/workspaces/{wid}/answering')
def disconnect_answering(wid:str,uid=Depends(user)):
    with connect() as db:
        membership(db,wid,uid,owner=True);db.execute('DELETE FROM answering_settings WHERE workspace_id=?',(wid,))
    answering.forget(wid)
    return {'configured':False}


# ---------------- answers by the asker's own Claude Code (their subscription, no API key) ----------------

AGENT_FRESH="strftime('%Y-%m-%dT%H:%M:%fZ','now','-60 seconds')"
ANSWER_WAIT="strftime('%Y-%m-%dT%H:%M:%fZ','now','-300 seconds')"


def own_agent(db,uid):
    """True while one of this person's connected computers is checking in to answer with their Claude Code."""
    return bool(db.execute(f'SELECT 1 FROM devices WHERE user_id=? AND revoked_at IS NULL AND agent_seen_at>{AGENT_FRESH} LIMIT 1',(uid,)).fetchone())


def pending_status(db,row):
    if row['state'] in ('pending','running') and db.execute(f'SELECT created_at<{ANSWER_WAIT} AS late FROM pending_questions WHERE id=?',(row['id'],)).fetchone()['late']:
        db.execute("UPDATE pending_questions SET state='failed',error=? WHERE id=?",('Your computer did not answer in time. Check that it is on and connected, then ask again.',row['id']))
        row=db.execute('SELECT * FROM pending_questions WHERE id=?',(row['id'],)).fetchone()
    result={'id':row['id'],'status':row['state'],'error':row['error'],'question':None}
    if row['state']=='done':
        saved=db.execute('SELECT * FROM questions WHERE id=?',(row['question_id'],)).fetchone()
        result['question']=serialize_question(saved) if saved else None
    return result


@router.get('/workspaces/{wid}/questions/pending/{pid}')
def pending_question(wid:str,pid:str,uid=Depends(user)):
    with connect() as db:
        membership(db,wid,uid)
        row=db.execute('SELECT * FROM pending_questions WHERE id=? AND workspace_id=? AND user_id=?',(pid,wid,uid)).fetchone()
        if not row:raise HTTPException(404,'Question not found')
        return pending_status(db,row)


class DeviceAnswer(Input):
    id:str=Field(min_length=1,max_length=100)
    model:str=Field(default='Claude Code',max_length=80)
    answer:dict|None=None
    error:str|None=Field(default=None,max_length=500)


@router.get('/device/questions')
def device_questions(principal:Principal=Depends(device)):
    """A connected computer asks for its owner's waiting questions. Checking in is also how the server knows
    this person's Claude Code is available. Only the asker's own computer ever receives the excerpts."""
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("UPDATE devices SET agent_seen_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",(principal.device_id,))
        row=db.execute("SELECT * FROM pending_questions WHERE user_id=? AND state='pending' ORDER BY created_at LIMIT 1",(principal.user_id,)).fetchone()
        if not row:return {'questions':[]}
        if not db.execute('SELECT 1 FROM memberships WHERE workspace_id=? AND user_id=?',(row['workspace_id'],principal.user_id)).fetchone():
            db.execute("UPDATE pending_questions SET state='failed',error='You no longer have access to this project.' WHERE id=?",(row['id'],))
            return {'questions':[]}
        db.execute("UPDATE pending_questions SET state='running',device_id=?,claimed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",(principal.device_id,row['id']))
        return {'questions':[{'id':row['id'],**json.loads(row['spec'])}]}


@router.post('/device/answer')
def device_answer(data:DeviceAnswer,principal:Principal=Depends(device)):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute("SELECT * FROM pending_questions WHERE id=? AND user_id=? AND state='running'",(data.id,principal.user_id)).fetchone()
        if not row:raise HTTPException(404,'This question is no longer waiting for an answer.')
        def fail(message):
            db.execute("UPDATE pending_questions SET state='failed',error=? WHERE id=?",(message[:500],row['id']))
            return {'saved':False,'error':message}
        if data.answer is None:return fail(sources.redact(data.error or 'Your Claude Code could not answer.'))
        try:result=answering.finish(json.dumps(data.answer),json.loads(row['sources']))
        except answering.ProviderError as error:return fail(error.message)
        selected=json.loads(row['scope'])
        membership(db,row['workspace_id'],principal.user_id)
        live={r['id'] for r in db.execute("SELECT id FROM conversations WHERE workspace_id=? AND state!='detached'",(row['workspace_id'],))}
        if not set(selected).issubset(live):return fail('A source was unshared while the answer was being generated. The answer was not saved.')
        qid=identifier()
        db.execute('INSERT INTO questions(id,workspace_id,user_id,request_id,payload_hash,question,answer,citations,scope,provider,model,insufficient_evidence,coverage) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
          (qid,row['workspace_id'],row['user_id'],row['request_id'],row['payload_hash'],row['question'],result['answer'],json.dumps(result['citations']),row['scope'],'claude-code',sources.redact(data.model),int(result['insufficient_evidence']),row['coverage']))
        db.execute("UPDATE pending_questions SET state='done',question_id=? WHERE id=?",(qid,row['id']))
        return {'saved':True}


def serialize_question(row):
    result=dict(row)
    result['citations']=json.loads(row['citations']);result['scope']=json.loads(row['scope'])
    result['insufficient_evidence']=bool(row['insufficient_evidence'])
    return result


@router.get('/workspaces/{wid}/questions')
def question_history(wid:str,uid=Depends(user)):
    with connect() as db:
        membership(db,wid,uid)
        visible={r['id'] for r in db.execute("SELECT id FROM conversations WHERE workspace_id=? AND state!='detached'",(wid,))}
        rows=db.execute('SELECT * FROM questions WHERE workspace_id=? ORDER BY created_at DESC,rowid DESC LIMIT 100',(wid,)).fetchall()
        return [serialize_question(r) for r in rows if set(json.loads(r['scope'])).issubset(visible)]


@router.post('/workspaces/{wid}/questions',status_code=201)
def ask(wid:str,data:QuestionInput,request:Request,uid=Depends(user)):
    fingerprint=hashlib.sha256(json.dumps({'question':data.question,'scope':sorted(set(data.conversation_ids)),'previous':data.previous_question_id},sort_keys=True).encode()).hexdigest()
    with connect() as db:membership(db,wid,uid)
    lock=answering.ask_lock(wid)
    if not lock.acquire(blocking=False):raise HTTPException(409,'An answer is already being generated for this project. Wait for it to finish.')
    try:
        with connect() as db:
            membership(db,wid,uid)
            visible={r['id']:dict(r) for r in db.execute("SELECT * FROM conversations WHERE workspace_id=? AND state!='detached'",(wid,))}
            selected=list(dict.fromkeys(data.conversation_ids)) or list(visible)
            if len(selected)>50:raise HTTPException(422,'Choose up to 50 conversations for one question.')
            if not selected:raise HTTPException(409,'Attach at least one conversation before asking CoTaste.')
            if not set(selected).issubset(visible):raise HTTPException(403,'A selected conversation is not shared with this project.')
            old=db.execute('SELECT * FROM questions WHERE workspace_id=? AND request_id=?',(wid,data.request_id)).fetchone()
            if old:
                if old['payload_hash']!=fingerprint:raise HTTPException(409,'This question request ID already has different content.')
                if not set(json.loads(old['scope'])).issubset(visible):raise HTTPException(404,'An answer source is no longer shared.')
                return serialize_question(old)
            settings=db.execute('SELECT * FROM answering_settings WHERE workspace_id=?',(wid,)).fetchone()
            try:personal=answering.personal_runtime(request)
            except answering.ProviderError as failure:raise HTTPException(failure.status,failure.message) from None
            # Who answers: the asker's own key, else their own connected Claude Code, else the project's key.
            via_agent=not personal and own_agent(db,uid)
            runtime=personal or (None if via_agent else answering.runtime(wid,settings))
            if not runtime and not via_agent:raise HTTPException(409,'No AI model is available. Connect this computer with "Let my own Claude Code write AI summaries" ticked (your Claude subscription answers, no API key), add your own Claude API key under AI summaries, or ask the project owner to set one in Model settings.')
            if via_agent:
                waiting=db.execute('SELECT * FROM pending_questions WHERE workspace_id=? AND request_id=?',(wid,data.request_id)).fetchone()
                if waiting:
                    if waiting['payload_hash']!=fingerprint:raise HTTPException(409,'This question request ID already has different content.')
                    status=pending_status(db,waiting)
                    if status['status']!='failed':return JSONResponse(status,status_code=202)
                    db.execute('DELETE FROM pending_questions WHERE id=?',(waiting['id'],))  # asking again retries
            history=[];previous_question=''
            if data.previous_question_id:
                previous=db.execute('SELECT * FROM questions WHERE id=? AND workspace_id=?',(data.previous_question_id,wid)).fetchone()
                if not previous or not set(json.loads(previous['scope'])).issubset(visible):raise HTTPException(404,'The prior question or its sources are no longer available.')
                if not set(json.loads(previous['scope'])).issubset(selected):raise HTTPException(422,'A follow-up must include its previous source scope. Start a new question to narrow sources.')
                previous_question=previous['question']
                history=[{'question':previous['question'],'answer':previous['answer']}]
        # Import fresh selected content locally before any provider call; paused
        # and unavailable sources retain their explicitly labeled last snapshot.
        for cid in selected:sync_one(cid)
        with connect() as db:
            membership(db,wid,uid)
            placeholders=','.join('?' for _ in selected)
            rows=db.execute(f'''SELECT m.*,c.title,c.provider,c.owner_id,c.revision FROM conversation_messages m
                JOIN conversations c ON c.id=m.conversation_id WHERE c.workspace_id=? AND c.state!='detached'
                AND c.id IN ({placeholders}) AND m.active=1 ORDER BY c.created_at,m.ordinal LIMIT 20000''',(wid,*selected)).fetchall()
            still_visible={r['id']:r for r in db.execute("SELECT * FROM conversations WHERE workspace_id=? AND state!='detached'",(wid,))}
            if not set(selected).issubset(still_visible):raise HTTPException(409,'Conversation sharing changed. Select the available sources again.')
        with connect() as db:people=names(db,[r['owner_id'] for r in rows])
        excerpts=answering.retrieve(rows,data.question,previous_question)
        if not excerpts:raise HTTPException(409,'No supported messages are available in the selected conversations.')
        stale=[r['title'] for cid,r in still_visible.items() if cid in selected and r['state'] in ('paused','unavailable')]
        coverage=f"Used {len(excerpts)} excerpts from {len({s['conversation_id'] for s in excerpts})} conversations; {len(rows)} visible messages considered. Selected excerpts may omit relevant context."
        if stale:coverage+=' Not receiving new updates: '+', '.join(stale)+'.'
        if via_agent:
            spec={'instructions':answering.INSTRUCTIONS,'schema':answering.SCHEMA,'input':json.loads(answering.prepare(data.question,excerpts,history,people))}
            pid=identifier()
            with connect() as db:
                membership(db,wid,uid)
                db.execute('INSERT INTO pending_questions(id,workspace_id,user_id,request_id,payload_hash,question,scope,sources,spec,coverage) VALUES(?,?,?,?,?,?,?,?,?,?)',
                  (pid,wid,uid,data.request_id,fingerprint,sources.redact(data.question),json.dumps(selected),json.dumps(excerpts),json.dumps(spec),coverage))
                return JSONResponse(pending_status(db,db.execute('SELECT * FROM pending_questions WHERE id=?',(pid,)).fetchone()),status_code=202)
        try:result=answering.answer(runtime,data.question,excerpts,history,people)
        except answering.ProviderError as error:raise HTTPException(error.status,error.message) from None
        qid=identifier()
        with connect() as db:
            db.execute('BEGIN IMMEDIATE');membership(db,wid,uid)
            live={r['id'] for r in db.execute("SELECT id FROM conversations WHERE workspace_id=? AND state!='detached'",(wid,))}
            if not set(selected).issubset(live):raise HTTPException(409,'A source was unshared while the answer was being generated. The answer was not saved.')
            db.execute('INSERT INTO questions(id,workspace_id,user_id,request_id,payload_hash,question,answer,citations,scope,provider,model,insufficient_evidence,coverage) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
              (qid,wid,uid,data.request_id,fingerprint,sources.redact(data.question),result['answer'],json.dumps(result['citations']),json.dumps(selected),runtime.provider,runtime.model,int(result['insufficient_evidence']),coverage))
            return serialize_question(db.execute('SELECT * FROM questions WHERE id=?',(qid,)).fetchone())
    finally:lock.release()

"""Shared conversations: storage of typed events, local attachment, reading and questions."""
import asyncio
import hashlib
import json
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from .auth import MANAGER_ROLES,accounts_mode,display_name,membership,user
from .db import MAX_INTEGER,checkpoint,connect
from . import conversation_sources as sources
from . import answering,summaries

router=APIRouter()
TOOL_NAMES={'codex':'Codex','claude':'Claude Code'}
_SYNC_LOCK=threading.Lock()
_CONVERSATION_LOCKS={}


def identifier():return str(uuid.uuid4())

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
    provider:Literal['openai','anthropic','openrouter']
    api_key:str=Field(min_length=10,max_length=1000,repr=False)

class ConfigureInput(ModelInput):
    model:str=Field(min_length=1,max_length=160)

class QuestionInput(Input):
    question:str=Field(min_length=1,max_length=6000)
    conversation_ids:list[str]=Field(default_factory=list,max_length=50)
    previous_question_id:str|None=Field(default=None,max_length=100)
    request_id:str=Field(min_length=1,max_length=100)


def public(row):
    result = {k:row[k] for k in row.keys() if k not in ('source_locator','source_mtime','source_size','device_source_id','device_version','sync_pending')}
    if row['device_source_id'] is not None:
        result['sync_pending'] = bool(row['sync_pending'])
    return result


def local_only():
    # A shared server must never let members browse the host's own chat logs.
    if accounts_mode():raise HTTPException(404,'On a team server, share conversations with the CoForge connector on your own computer.')


def source_locator(entry):
    paths=entry.get('paths') or [entry['path']]
    return paths[0] if len(paths)==1 else json.dumps(paths)


def locator_paths(locator):
    return [Path(p) for p in json.loads(locator)] if locator.startswith('[') else [Path(locator)]


def fingerprint(paths):
    stats=[p.stat() for p in paths]
    return max(s.st_mtime for s in stats),sum(s.st_size for s in stats)


KINDS={'message':('message',),'tool':('tool_call','tool_result'),'event':('event',),'all':('message','tool_call','tool_result','event')}


def event_view(row,max_chars=None):
    event=dict(row)
    event['meta']=json.loads(row['meta']) if row['meta'] else {}
    event['truncated']=bool(row['truncated'])
    event['clipped']=False
    if max_chars and len(event['content'])>max_chars:
        event['content_chars']=len(event['content'])
        event['content']=event['content'][:max_chars]
        event['clipped']=True
    return event


def read_events(db,cid,kinds='message',offset=0,limit=50,tail=False,around=None,max_chars=None):
    selected=KINDS.get(kinds,KINDS['message']);marks=','.join('?' for _ in selected)
    where=f'conversation_id=? AND active=1 AND kind IN ({marks})'
    total=db.execute(f'SELECT count(*) AS n FROM conversation_messages WHERE {where}',(cid,*selected)).fetchone()['n']
    if around is not None:
        before=db.execute(f'SELECT count(*) AS n FROM conversation_messages WHERE {where} AND ordinal<?',(cid,*selected,around)).fetchone()['n']
        offset=max(0,before-limit//2)
    elif tail:
        offset=max(0,total-limit)
    rows=db.execute(f'SELECT id,ordinal,role,kind,content,timestamp,content_hash,tool_name,call_id,meta,truncated,full_chars FROM conversation_messages WHERE {where} ORDER BY ordinal LIMIT ? OFFSET ?',(cid,*selected,limit,offset)).fetchall()
    return {'messages':[event_view(r,max_chars) for r in rows],'offset':offset,'total':total,'has_more':offset+limit<total,'kinds':kinds}


def refresh_counts(db,cid):
    counts={r['kind']:r['n'] for r in db.execute('SELECT kind,count(*) AS n FROM conversation_messages WHERE conversation_id=? AND active=1 GROUP BY kind',(cid,))}
    # Timestamps come from the sharing computer. One from the future must not pin this chat to the top of every list.
    last=db.execute("SELECT MAX(timestamp) AS t FROM conversation_messages WHERE conversation_id=? AND active=1 AND timestamp!='' AND timestamp<=strftime('%Y-%m-%dT%H:%M:%fZ','now','+1 day')",(cid,)).fetchone()['t']
    db.execute('UPDATE conversations SET message_count=?,event_count=?,tool_count=?,last_event_at=? WHERE id=?',(counts.get('message',0),sum(counts.values()),counts.get('tool_call',0),last,cid))
    return counts


def access(db,cid,uid,manage=False):
    row=db.execute('SELECT * FROM conversations WHERE id=?',(cid,)).fetchone()
    if not row or row['state']=='detached':raise HTTPException(404,'This conversation is no longer shared with this project.')
    role=membership(db,row['workspace_id'],uid)
    if manage and uid!=row['owner_id'] and role not in MANAGER_ROLES:raise HTTPException(403,'Only the person who attached this conversation or a project owner or admin can manage it.')
    return row


UPSERT='''INSERT INTO conversation_messages(id,conversation_id,external_id,ordinal,role,content,timestamp,content_hash,active,kind,tool_name,call_id,meta,truncated,full_chars)
           VALUES(?,?,?,?,?,?,?,?,1,?,?,?,?,?,?) ON CONFLICT(conversation_id,external_id) DO UPDATE SET
           ordinal=excluded.ordinal,role=excluded.role,content=excluded.content,timestamp=excluded.timestamp,
           content_hash=excluded.content_hash,active=1,kind=excluded.kind,tool_name=excluded.tool_name,call_id=excluded.call_id,
           meta=excluded.meta,truncated=excluded.truncated,full_chars=excluded.full_chars'''


def event_row(identifier_value,cid,event,ordinal,digest):
    meta=event.get('meta')
    return (identifier_value,cid,event['external_id'],ordinal,event['role'],event['content'],event.get('timestamp') or '',digest,
            event.get('kind') or 'message',event.get('tool_name'),event.get('call_id'),json.dumps(meta) if meta else None,
            int(bool(event.get('truncated'))),event.get('full_chars'))


def answer_sources(question):
    """The chats whose excerpts an answer read, the only ones it depends on. Its scope can be far wider,
    because asking about everything lists every chat shared at that moment. A row saved before this was
    recorded can't say, so its whole scope counts."""
    return set(json.loads(question['used_conversations'] or question['scope']))


def clear_stored(db,row):
    """Remove a chat's events and everything derived from them, inside the caller's transaction."""
    cid=row['id']
    for question in db.execute('SELECT id,scope,used_conversations FROM questions WHERE workspace_id=?',(row['workspace_id'],)).fetchall():
        if cid in answer_sources(question):db.execute('DELETE FROM questions WHERE id=?',(question['id'],))
    db.execute('DELETE FROM conversation_summaries WHERE conversation_id=?',(cid,))
    db.execute('DELETE FROM conversation_messages WHERE conversation_id=?',(cid,))


def purge(db,row):
    clear_stored(db,row)
    db.execute('DELETE FROM conversations WHERE id=?',(row['id'],))


def after_purge(cid):
    # Called once the deletion has committed.
    summaries.forget_digest(cid)
    checkpoint()


def apply_messages(db,cid,messages):
    """Replace a conversation's active events with a complete list from its source."""
    previous={r['external_id']:dict(r) for r in db.execute('SELECT id,external_id,ordinal,content_hash,active FROM conversation_messages WHERE conversation_id=?',(cid,))}
    incoming=[];seen=set()
    for ordinal,message in enumerate(messages,1):
        external=message['external_id']
        if external in seen:continue
        seen.add(external)
        digest=sources.event_hash(message)
        old=previous.get(external)
        incoming.append(event_row(old['id'] if old else identifier(),cid,message,ordinal,digest))
    changed=len([p for p in previous.values() if p['active']])!=len(incoming)
    for row in incoming:
        old=previous.get(row[2])
        if not old or not old['active'] or old['content_hash']!=row[7] or old['ordinal']!=row[3]:changed=True
    db.execute('UPDATE conversation_messages SET active=0 WHERE conversation_id=?',(cid,))
    db.executemany(UPSERT,incoming)
    db.execute("UPDATE conversations SET revision=revision+?,synced_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),checked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),error=NULL WHERE id=?",(int(changed),cid))
    refresh_counts(db,cid)


def sync_one(cid,force=False):
    if accounts_mode():return  # A team server never reads its own host's logs, even for a chat attached in demo mode.
    with _SYNC_LOCK:lock=_CONVERSATION_LOCKS.setdefault(cid,threading.Lock())
    if not lock.acquire(blocking=False):return
    try:
        with connect() as db:row=db.execute('SELECT * FROM conversations WHERE id=?',(cid,)).fetchone()
        if not row or row['source_kind']!='local' or row['state'] in ('paused','detached'):return
        with connect() as db:
            if not db.execute('SELECT 1 FROM memberships WHERE workspace_id=? AND user_id=?',(row['workspace_id'],row['owner_id'])).fetchone():
                db.execute("UPDATE conversations SET state='paused',error='Source owner no longer has project access.' WHERE id=? AND state!='detached'",(cid,))
                return
        paths=locator_paths(row['source_locator'])
        try:
            if not all(sources.allowed(p,row['provider']) and p.is_file() for p in paths):raise sources.SourceError('The selected local log is unavailable. Answers can use the last imported version; new updates are not arriving.')
            # Read the fingerprint first: anything appended later simply triggers another pass.
            mtime,size=fingerprint(paths)
            if not force and row['source_mtime']==mtime and row['source_size']==size:
                with connect() as db:db.execute("UPDATE conversations SET state=CASE WHEN state='unavailable' THEN 'watching' ELSE state END,error=CASE WHEN state='unavailable' THEN NULL ELSE error END,checked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=? AND state NOT IN ('paused','detached')",(cid,))
                return
            messages=sources.read_source({'paths':[str(p) for p in paths],'path':str(paths[0]),'provider':row['provider'],'detail':row['detail']})
            with connect() as db:
                db.execute('BEGIN IMMEDIATE')
                current=db.execute('SELECT state FROM conversations WHERE id=?',(cid,)).fetchone()
                if not current or current['state'] in ('paused','detached'):return
                if not db.execute('SELECT 1 FROM memberships WHERE workspace_id=? AND user_id=?',(row['workspace_id'],row['owner_id'])).fetchone():return
                apply_messages(db,cid,messages)
                db.execute("UPDATE conversations SET state='watching',source_mtime=?,source_size=? WHERE id=?",(mtime,size,cid))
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
    local_only()
    with connect() as db:membership(db,wid,uid)
    entries=sources.catalog(force=refresh)
    return {'items':[sources.public_entry(e) for e in entries if q.lower() in (e['title']+' '+e['project']+' '+e['external_id']).lower()],
            'device':'This computer','limit':500,'coverage':sources.COVERAGE}


@router.get('/workspaces/{wid}/local-conversations/{source_id}/preview')
def preview(wid:str,source_id:str,offset:int=Query(default=0,ge=0,le=MAX_INTEGER),limit:int=Query(default=30,ge=1,le=100),uid=Depends(user)):
    local_only()
    with connect() as db:membership(db,wid,uid)
    try:
        entry=sources.find_source(source_id);events=sources.read_source(entry)
    except sources.SourceError as error:raise HTTPException(422,str(error)) from None
    except OSError:raise HTTPException(422,'The local conversation is unavailable. Refresh the list and try again.') from None
    messages=[e for e in events if e['kind']=='message']
    return {'source':sources.public_entry(entry),'message_count':len(messages),'event_count':len(events),'tool_count':sum(e['kind']=='tool_call' for e in events),
            'messages':messages[offset:offset+limit],'offset':offset,'has_more':offset+limit<len(messages),'coverage':sources.COVERAGE,
            'redaction':'Common credential patterns are redacted. Review the messages before sharing; detection is best effort.'}


@router.post('/workspaces/{wid}/conversations/attach',status_code=201)
def attach(wid:str,data:AttachInput,uid=Depends(user)):
    local_only()
    with connect() as db:membership(db,wid,uid)
    try:
        entry=sources.find_source(data.source_id)
        # Fingerprint before reading: an append during the read is caught by the next sweep.
        mtime,size=fingerprint(sources.source_paths(entry))
        messages=sources.read_source(entry)
    except sources.SourceError as error:raise HTTPException(422,str(error)) from None
    except OSError:raise HTTPException(422,'The local conversation is unavailable. Refresh the list and try again.') from None
    cid=identifier();locator=source_locator(entry)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');membership(db,wid,uid)
        old=db.execute("SELECT * FROM conversations WHERE workspace_id=? AND source_locator=? AND state!='detached'",(wid,locator)).fetchone()
        if old:raise HTTPException(409,'This conversation is already attached to the project. Open its existing entry.')
        db.execute("INSERT INTO conversations(id,workspace_id,owner_id,provider,external_id,title,source_kind,source_locator,state,source_mtime,source_size,detail,project_label) VALUES(?,?,?,?,?,?,'local',?,'watching',?,?,'full',?)",(cid,wid,uid,entry['provider'],entry['external_id'],sources.redact(data.title or entry['title']),locator,mtime,size,entry.get('project')))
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
        db.execute("INSERT INTO conversations(id,workspace_id,owner_id,provider,title,source_kind,state) VALUES(?,?,?,?,?,'export','snapshot')",(cid,wid,uid,data.provider,sources.redact(data.title)))
        apply_messages(db,cid,messages)
        return public(db.execute('SELECT * FROM conversations WHERE id=?',(cid,)).fetchone())


def with_headline(db,row):
    summary=db.execute('SELECT id,content,source_revision FROM conversation_summaries WHERE conversation_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1',(row['id'],)).fetchone()
    headline=json.loads(summary['content']).get('overview') if summary else None
    if not headline:
        first=db.execute("SELECT substr(content,1,220) AS text FROM conversation_messages WHERE conversation_id=? AND active=1 AND kind='message' AND role='user' ORDER BY ordinal LIMIT 1",(row['id'],)).fetchone()
        headline=' '.join(first['text'].split()) if first else ''
    return {**public(row),'headline':headline[:280],'headline_kind':'summary' if summary else 'first_request','summary_id':summary['id'] if summary else None,'owner_name':display_name(db,row['owner_id'])}


def matching(items,query):
    """The listed chats a query finds. The stored tool is `claude`, and people and tools call it Claude Code."""
    needle=query.strip().lower()
    if not needle:return items
    def searched(item):
        fields=[item.get(key) for key in ('title','owner_name','provider','project_label','device_name','external_id','headline')]
        return ' '.join(str(field or '') for field in [*fields,TOOL_NAMES.get(item.get('provider'))]).lower()
    return [item for item in items if needle in searched(item)]


@router.get('/workspaces/{wid}/conversations')
def conversations(wid:str,q:str=Query(default='',max_length=200),uid=Depends(user)):
    with connect() as db:
        membership(db,wid,uid)
        return matching([with_headline(db,row) for row in db.execute("SELECT * FROM conversations WHERE workspace_id=? AND state!='detached' ORDER BY COALESCE(last_event_at,created_at) DESC,id",(wid,)).fetchall()],q)


@router.get('/workspaces/{wid}/conversations/unshared')
def unshared_conversations(wid:str,uid=Depends(user)):
    """Still stored but hidden from everyone: what can be permanently deleted after a leak."""
    with connect() as db:
        everyone=membership(db,wid,uid) in MANAGER_ROLES
        rows=db.execute("SELECT * FROM conversations WHERE workspace_id=? AND state='detached' AND (? OR owner_id=?) ORDER BY COALESCE(last_event_at,created_at) DESC,id",(wid,int(everyone),uid)).fetchall()
        return [{**public(row),'owner_name':display_name(db,row['owner_id'])} for row in rows]


@router.get('/conversations/{cid}')
def conversation(cid:str,offset:int=Query(default=0,ge=0,le=MAX_INTEGER),limit:int=Query(default=50,ge=1,le=100),
                 kinds:Literal['message','tool','event','all']='message',tail:bool=False,around:int|None=Query(default=None,ge=0,le=MAX_INTEGER),
                 max_chars:int|None=Query(default=None,ge=200,le=300000),uid=Depends(user)):
    with connect() as db:
        row=access(db,cid,uid)
        return {**public(row),'owner_name':display_name(db,row['owner_id']),**read_events(db,cid,kinds,offset,limit,tail,around,max_chars)}


@router.get('/conversations/{cid}/messages/{mid}')
def source_message(cid:str,mid:str,uid=Depends(user)):
    with connect() as db:
        row=access(db,cid,uid)
        message=db.execute('SELECT * FROM conversation_messages WHERE id=? AND conversation_id=?',(mid,cid)).fetchone()
        if not message:raise HTTPException(404,'Source message not found')
        return {'conversation':public(row),'message':event_view(message)}


@router.post('/conversations/{cid}/refresh')
def refresh_conversation(cid:str,uid=Depends(user)):
    with connect() as db:access(db,cid,uid,manage=True)
    sync_one(cid,force=True)
    with connect() as db:return public(access(db,cid,uid))


@router.patch('/conversations/{cid}')
def change_conversation(cid:str,data:ChangeInput,uid=Depends(user)):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');row=access(db,cid,uid,manage=True)
        if data.state=='watching' and row['source_kind'] not in ('local','connector'):raise HTTPException(422,'An imported export is a snapshot. Attach a local conversation to watch for updates.')
        if data.state=='watching' and not db.execute('SELECT 1 FROM memberships WHERE workspace_id=? AND user_id=?',(row['workspace_id'],row['owner_id'])).fetchone():raise HTTPException(409,'The source owner must have project access before updates can resume.')
        # Auto-sync is the sharer's choice. Project moderation can still remove a share.
        if data.state in ('paused','watching') and uid!=row['owner_id']:raise HTTPException(403,'Only the person who shared this conversation can change auto-sync.')
        if data.title:db.execute('UPDATE conversations SET title=? WHERE id=?',(sources.redact(data.title),cid))
        if data.state:
            if row['device_source_id'] is not None:
                db.execute('UPDATE conversations SET device_version=device_version+1,sync_pending=? WHERE id=?',
                           (int(data.state=='watching'),cid))
            db.execute('UPDATE conversations SET state=?,error=NULL WHERE id=?',(data.state,cid))
        return public(db.execute('SELECT * FROM conversations WHERE id=?',(cid,)).fetchone())


@router.delete('/conversations/{cid}')
def delete_conversation(cid:str,uid=Depends(user)):
    """Permanently remove the shared copy. The original chat stays on its owner's computer."""
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT * FROM conversations WHERE id=?',(cid,)).fetchone()
        if not row:raise HTTPException(404,'This conversation is no longer shared with this project.')
        role=membership(db,row['workspace_id'],uid)
        if uid!=row['owner_id'] and role not in MANAGER_ROLES:raise HTTPException(403,'Only the person who shared this conversation or a project owner or admin can delete it.')
        purge(db,row)
    after_purge(cid)
    return {'id':cid,'status':'deleted'}


@router.get('/workspaces/{wid}/answering')
def answering_status(wid:str,request:Request,uid=Depends(user)):
    with connect() as db:
        membership(db,wid,uid);settings=db.execute('SELECT * FROM answering_settings WHERE workspace_id=?',(wid,)).fetchone()
    runtime=answering.runtime(wid,settings)
    brief=answering.project_brief_model(request,wid) if settings is None else None
    return {**({'brief_provider':brief.provider,'brief_model':brief.model} if brief else {}),
            'configured':runtime is not None,'provider':settings['provider'] if settings else None,'model':settings['model'] if settings else None,
            'key_storage':'Server memory only; re-enter after a server restart unless configured through server environment.','mode':'provider_api' if runtime else 'not_configured'}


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
    with answering.settings_lock(wid):
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            membership(db,wid,uid,owner=True)
            db.execute("INSERT INTO answering_settings(workspace_id,provider,model,updated_by) VALUES(?,?,?,?) ON CONFLICT(workspace_id) DO UPDATE SET provider=excluded.provider,model=excluded.model,updated_by=excluded.updated_by,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')",(wid,data.provider,data.model,uid))
        answering.configure(wid,data.provider,data.model,data.api_key,validated=True)
    return {'configured':True,'provider':data.provider,'model':data.model,'key_storage':'memory_only'}


@router.delete('/workspaces/{wid}/answering')
def disconnect_answering(wid:str,uid=Depends(user)):
    with answering.settings_lock(wid):
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            membership(db,wid,uid,owner=True);db.execute('DELETE FROM answering_settings WHERE workspace_id=?',(wid,))
        answering.forget(wid)
    return {'configured':False}


def serialize_question(row):
    result=dict(row)
    result['citations']=json.loads(row['citations']);result['scope']=json.loads(row['scope']);result['used_conversations']=sorted(answer_sources(row))
    result['insufficient_evidence']=bool(row['insufficient_evidence'])
    return result


@router.get('/workspaces/{wid}/questions')
def question_history(wid:str,uid=Depends(user)):
    with connect() as db:
        membership(db,wid,uid)
        visible={r['id'] for r in db.execute("SELECT id FROM conversations WHERE workspace_id=? AND state!='detached'",(wid,))}
        rows=db.execute('SELECT * FROM questions WHERE workspace_id=? ORDER BY created_at DESC,rowid DESC LIMIT 100',(wid,)).fetchall()
        # With the name: someone removed from the project is no longer among its members.
        return [{**serialize_question(r),'user_name':display_name(db,r['user_id'])} for r in rows if answer_sources(r).issubset(visible)]


@router.post('/workspaces/{wid}/questions',status_code=201)
def ask(wid:str,data:QuestionInput,uid=Depends(user)):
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
            if not selected:raise HTTPException(409,'Attach at least one conversation before asking CoForge.')
            if not set(selected).issubset(visible):raise HTTPException(403,'A selected conversation is not shared with this project.')
            old=db.execute('SELECT * FROM questions WHERE workspace_id=? AND request_id=?',(wid,data.request_id)).fetchone()
            if old:
                if old['payload_hash']!=fingerprint:raise HTTPException(409,'This question request ID already has different content.')
                if not answer_sources(old).issubset(visible):raise HTTPException(404,'An answer source is no longer shared.')
                return serialize_question(old)
            settings=db.execute('SELECT * FROM answering_settings WHERE workspace_id=?',(wid,)).fetchone()
            runtime=answering.runtime(wid,settings)
            if not runtime:raise HTTPException(409,'Configure an answering model in Model settings. A conversation connection does not provide model access.')
            history=[];previous_question='';previous_sources=set()
            if data.previous_question_id:
                previous=db.execute('SELECT * FROM questions WHERE id=? AND workspace_id=?',(data.previous_question_id,wid)).fetchone()
                if not previous or not answer_sources(previous).issubset(visible):raise HTTPException(404,'The prior question or its sources are no longer available.')
                previous_sources=answer_sources(previous)
                if not previous_sources.issubset(selected):raise HTTPException(422,'A follow-up must include its previous source scope. Start a new question to narrow sources.')
                previous_question=previous['question']
                history=[{'question':previous['question'],'answer':previous['answer']}]
        # Import fresh selected content locally before any provider call; paused
        # and unavailable sources retain their explicitly labeled last snapshot.
        for cid in selected:sync_one(cid)
        with connect() as db:
            membership(db,wid,uid)
            placeholders=','.join('?' for _ in selected)
            names={r['user_id']:display_name(db,r['user_id']) for r in db.execute('SELECT user_id FROM memberships WHERE workspace_id=?',(wid,)).fetchall()}
            rows=db.execute(f'''SELECT m.*,c.title,c.provider,c.owner_id,c.revision FROM conversation_messages m
                JOIN conversations c ON c.id=m.conversation_id WHERE c.workspace_id=? AND c.state!='detached'
                AND c.id IN ({placeholders}) AND m.active=1 ORDER BY c.created_at,m.ordinal LIMIT 20000''',(wid,*selected)).fetchall()
            rows=[{**dict(r),'owner_name':names.get(r['owner_id'],r['owner_id'])} for r in rows]
            still_visible={r['id']:r for r in db.execute("SELECT * FROM conversations WHERE workspace_id=? AND state!='detached'",(wid,))}
            if not set(selected).issubset(still_visible):raise HTTPException(409,'Conversation sharing changed. Select the available sources again.')
        excerpts=answering.retrieve(rows,data.question,previous_question)
        if not excerpts:raise HTTPException(409,'No supported messages are available in the selected conversations.')
        try:result=answering.answer(runtime,data.question,excerpts,history)
        except answering.ProviderError as error:raise HTTPException(error.status,error.message) from None
        # A follow-up also reads the previous answer, which came from its own sources.
        used=sorted({s['conversation_id'] for s in excerpts}|previous_sources)
        stale=[r['title'] for cid,r in still_visible.items() if cid in selected and r['state'] in ('paused','unavailable')]
        coverage=f"Used {len(excerpts)} excerpts from {len({s['conversation_id'] for s in excerpts})} conversations; {len(rows)} shared events considered. Selected excerpts may omit relevant context."
        if stale:coverage+=' Not receiving new updates: '+', '.join(stale)+'.'
        qid=identifier()
        with connect() as db:
            db.execute('BEGIN IMMEDIATE');membership(db,wid,uid)
            live={r['id']:r['detail'] for r in db.execute("SELECT id,detail FROM conversations WHERE workspace_id=? AND state!='detached'",(wid,))}
            if not set(used).issubset(live):raise HTTPException(409,'A source was unshared while the answer was being generated. The answer was not saved.')
            # A narrowed share may have removed events this answer quotes.
            if any(live[cid]!=still_visible[cid]['detail'] for cid in used):raise HTTPException(409,'A source changed what it shares while the answer was being generated. The answer was not saved.')
            db.execute('INSERT INTO questions(id,workspace_id,user_id,request_id,payload_hash,question,answer,citations,scope,used_conversations,provider,model,insufficient_evidence,coverage) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
              (qid,wid,uid,data.request_id,fingerprint,sources.redact(data.question),result['answer'],json.dumps(result['citations']),json.dumps(selected),json.dumps(used),runtime.provider,runtime.model,int(result['insufficient_evidence']),coverage))
            return serialize_question(db.execute('SELECT * FROM questions WHERE id=?',(qid,)).fetchone())
    finally:lock.release()

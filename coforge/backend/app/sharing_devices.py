"""Outbound device polling. Only a person's website session can select a chat."""

import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import Field, StrictBool, field_validator

from . import history
from .auth import Principal, authenticate, membership, user
from .conversation_sources import redact
from .conversations import identifier, public
from .db import MAX_INTEGER, connect


router = APIRouter()
ONLINE_SECONDS = 90
NOW = history.NOW


class CatalogItem(history.Exact):
    id: str = Field(pattern=r'^[A-Za-z0-9_-]{1,100}$')
    provider: Literal['codex', 'claude']
    external_id: str = Field(pattern=r'^[A-Za-z0-9_.:-]{1,300}$')
    title: str = Field(min_length=1, max_length=160)
    updated_at: str = Field(max_length=80)

    @field_validator('title')
    @classmethod
    def clean_title(cls, value):
        return redact(value)[:160]


class Poll(history.Exact):
    # An omitted catalog is a heartbeat. An empty list retracts all local titles.
    items: list[CatalogItem] | None = Field(default=None, max_length=1000)

    @field_validator('items')
    @classmethod
    def unique_items(cls, items):
        if items is not None and (len({x.id for x in items}) != len(items)
                                  or len({(x.provider, x.external_id) for x in items}) != len(items)):
            raise ValueError('Duplicate chat in catalog')
        return items


class Selection(history.Exact):
    source_id: str = Field(min_length=1, max_length=150)
    share_with_project: Literal[True]
    auto_sync: StrictBool | None = None
    expected_share_id: str | None = Field(default=None, min_length=1, max_length=100)


def owned_device(db, principal):
    history.active_connection(db, principal)
    device = db.execute('''SELECT connection_id FROM sharing_devices
        WHERE connection_id=? AND workspace_id=? AND owner_id=?''',
        (principal.connection_id, principal.workspace_id, principal.user_id)).fetchone()
    if not device:
        raise HTTPException(403, 'Use the chat-sharing credential for this computer.')


def private_devices(db, wid, uid):
    # last_seen_at is also touched by the generic credential check. Only an
    # actual worker poll establishes that a computer can execute a selection.
    return db.execute('''SELECT d.connection_id,d.catalog,
               julianday(d.polled_at) >= julianday('now',?) AS online
        FROM sharing_devices d JOIN agent_connections a ON a.id=d.connection_id
        WHERE d.workspace_id=? AND d.owner_id=? AND a.state='active'
        ORDER BY d.polled_at DESC,d.connection_id''', (f'-{ONLINE_SECONDS} seconds', wid, uid)).fetchall()


@router.get('/workspaces/{wid}/device/chats')
def device_chats(wid: str, response: Response, uid=Depends(user)):
    with connect() as db:
        membership(db, wid, uid)
        devices = private_devices(db, wid, uid)
    response.headers['Cache-Control'] = 'no-store'
    online = [device for device in devices if device['online']]
    items = [{**item, 'id': device['connection_id'] + ':' + item['id'], 'project': '', 'hosted': True}
             for device in online for item in json.loads(device['catalog'])]
    items.sort(key=lambda item: item['updated_at'], reverse=True)
    return {'hosted': True, 'connected': bool(online), 'offline': bool(devices) and not online,
            'items': items, 'label': 'Your computer'}


@router.post('/workspaces/{wid}/device/share', status_code=201)
def request_share(wid: str, data: Selection, uid=Depends(user)):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        membership(db, wid, uid)
        source = data.source_id
        previous = None
        if data.expected_share_id is not None:
            previous = db.execute("""SELECT * FROM conversations WHERE id=? AND owner_id=? AND workspace_id=?
                AND source_kind='connector' AND state!='detached'""", (data.expected_share_id, uid, wid)).fetchone()
            if not previous:
                raise HTTPException(409, 'This chat is no longer shared as selected. Select it again.')
            if source == previous['id'] and previous['device_source_id']:
                source = previous['connection_id'] + ':' + previous['device_source_id']
        device_id, _, item_id = source.partition(':')
        device = next((d for d in private_devices(db, wid, uid) if d['connection_id'] == device_id), None)
        if not device:
            raise HTTPException(404, 'This chat is not available from your computer.')
        if not device['online']:
            raise HTTPException(409, 'Your sharing computer is offline.')
        item = next((entry for entry in json.loads(device['catalog']) if entry['id'] == item_id), None)
        if not item:
            raise HTTPException(404, 'This chat is no longer listed by your computer.')
        existing = db.execute("""SELECT * FROM conversations WHERE workspace_id=? AND owner_id=?
            AND source_kind='connector' AND provider=? AND external_id=?""", (wid, uid, item['provider'], item['external_id'])).fetchone()
        if previous and (not existing or existing['id'] != previous['id']):
            raise HTTPException(409, 'The selected chat changed. Select it again.')
        if existing and existing['detail'] != 'full':
            raise HTTPException(409, 'This chat already has different sharing settings.')
        auto = data.auto_sync if data.auto_sync is not None else not existing or existing['state'] != 'paused'
        state = 'watching' if auto else 'paused'
        if existing:
            cid = existing['id']
            db.execute("""UPDATE conversations SET title=?,state=?,device_source_id=?,connection_id=?,device_name='Chat sharing',
                device_version=device_version+1,sync_pending=1,error=NULL WHERE id=?""",
                (item['title'], state, item_id, device_id, cid))
        else:
            cid = identifier()
            db.execute("""INSERT INTO conversations(id,workspace_id,owner_id,provider,external_id,title,source_kind,state,
                detail,connection_id,device_name,device_source_id,device_version,sync_pending)
                VALUES(?,?,?,?,?,?,'connector',?,'full',?,'Chat sharing',?,1,1)""",
                (cid, wid, uid, item['provider'], item['external_id'], item['title'], state, device_id, item_id))
        return public(db.execute('SELECT * FROM conversations WHERE id=?', (cid,)).fetchone())


@router.post('/device/poll')
def poll_device(data: Poll, response: Response, principal: Principal = Depends(authenticate)):
    catalog = None if data.items is None else json.dumps([item.model_dump() for item in data.items])
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        owned_device(db, principal)
        db.execute(f'UPDATE sharing_devices SET catalog=COALESCE(?,catalog),polled_at={NOW} WHERE connection_id=?',
                   (catalog, principal.connection_id))
        history.seen(db, principal)
        rows = db.execute("""SELECT id,device_source_id,device_version,sync_pending FROM conversations
            WHERE connection_id=? AND device_source_id IS NOT NULL AND state!='detached'
            AND (sync_pending=1 OR state IN ('watching','unavailable')) ORDER BY created_at,id""", (principal.connection_id,))
        response.headers['Cache-Control'] = 'no-store'
        return {'shares': [{'source_id': r['device_source_id'], 'conversation_id': r['id'],
                            'version': r['device_version'], 'manual': bool(r['sync_pending'])} for r in rows]}


def selected(db, principal, cid, version, *, completing=False):
    owned_device(db, principal)
    row = db.execute("""SELECT * FROM conversations WHERE id=? AND workspace_id=? AND owner_id=?
        AND connection_id=? AND device_source_id IS NOT NULL""", (cid, principal.workspace_id, principal.user_id, principal.connection_id)).fetchone()
    if not row or row['state'] == 'detached':
        raise HTTPException(404, 'This computer no longer shares this chat.')
    if row['device_version'] != version or (row['state'] == 'paused' and not row['sync_pending'] and not completing):
        raise HTTPException(409, 'Sharing has changed. Check for a new request.')
    return row


@router.get('/device/shares/{cid}/manifest')
def manifest(cid: str, version: int = Query(ge=1, le=MAX_INTEGER), principal: Principal = Depends(authenticate)):
    with connect() as db:
        db.execute('BEGIN')
        row = selected(db, principal, cid, version)
        return history.share_manifest(db, row)


@router.post('/device/shares/{cid}/events')
def upload(cid: str, data: history.BatchInput, version: int = Query(ge=1, le=MAX_INTEGER),
           principal: Principal = Depends(authenticate)):
    with connect() as db:
        selected(db, principal, cid, version)
    events = history.clean_events(data.events)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = selected(db, principal, cid, version)
        state = 'paused' if row['state'] == 'paused' else 'watching'
        return history.store_events(db, cid, principal, row['detail'], state, events, data.event_total)


@router.post('/device/shares/{cid}/complete')
def complete(cid: str, data: history.HeartbeatInput, version: int = Query(ge=1, le=MAX_INTEGER),
             principal: Principal = Depends(authenticate)):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = selected(db, principal, cid, version, completing=True)
        state = row['state']
        if state != 'paused' or row['sync_pending']:
            available = data.status == 'ok'
            if state != 'paused':
                state = 'watching' if available else 'unavailable'
            error = None if available else 'The sharing computer could not read this chat. Previously shared messages are still available.'
            db.execute(f'''UPDATE conversations SET state=?,error=?,sync_pending=0,checked_at={NOW},
                synced_at=CASE WHEN ? AND sync_pending THEN {NOW} ELSE synced_at END,
                source_event_total=COALESCE(?,source_event_total) WHERE id=?''',
                (state, error, available, data.event_total, cid))
        return {'state': state, 'version': version}

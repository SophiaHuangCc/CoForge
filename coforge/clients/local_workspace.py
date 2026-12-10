"""Local website-to-connector bridge, installed only by scripts/workspace.py.

The regular account server never installs these routes. Each profile is an
explicit binding between one local source collection, approved project folders,
and one human account. Shared data still goes through the ordinary scoped
connector capture handlers; local paths and credentials never reach the UI.
"""
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import threading
from urllib.parse import urlsplit
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials

from app import collaboration, conversation_sources, history, sharing_devices
from app.auth import accounts_mode, authenticate, membership, user
from app.db import connect


def _projects(rows):
    """Only session metadata is authoritative for a chat's project association."""
    for row in rows:
        if not isinstance(row, dict):
            continue
        cwd = row.get('cwd')
        if row.get('type') in ('session_meta', 'turn_context'):
            payload = row.get('payload')
            if isinstance(payload, dict):
                cwd = payload.get('cwd') or cwd
        if isinstance(cwd, str) and cwd:
            path = Path(cwd)
            yield str(path.resolve()) if path.is_absolute() else ''


def _fingerprint(entry):
    result = []
    for raw in entry['paths']:
        path = Path(raw)
        stat = path.stat()
        result.append((str(path.resolve()), stat.st_dev, stat.st_ino, stat.st_size,
                       stat.st_mtime_ns, stat.st_ctime_ns))
    return tuple(result)


class LocalProfile:
    def __init__(self, uid, wid, roots, approved_projects, directory, *, state_file=None):
        self.uid, self.wid = uid, wid
        self.approved = tuple(Path(path).resolve() for path in approved_projects)
        self.lock = threading.RLock()
        self.path_projects = {}
        self.fingerprints = {}
        self.file = Path(state_file) if state_file is not None else Path(directory) / 'local-connector' / (uid + '.json')
        self.state = self._load()
        spec = importlib.util.spec_from_file_location('_local_sources_' + uuid.uuid4().hex, conversation_sources.__file__)
        self.sources = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.sources)
        # Each account has its own roots, Codex name index, and metadata caches.
        normalized = {kind: [Path(p).resolve() for p in roots.get(kind, [])] for kind in ('codex', 'claude')}
        self.sources.ROOTS = normalized
        self.sources.default_roots = lambda: normalized
        read_head, read_tail = self.sources._head_records, self.sources._tail_records

        def head(path, *args, **kwargs):
            rows = read_head(path, *args, **kwargs)
            self.path_projects[str(Path(path).resolve())] = set(_projects(rows))
            return rows

        def tail(path, *args, **kwargs):
            rows = read_tail(path, *args, **kwargs)
            self.path_projects.setdefault(str(Path(path).resolve()), set()).update(_projects(rows))
            return rows

        self.sources._head_records, self.sources._tail_records = head, tail
        # The source helper expects one Codex root to locate its optional index.
        # An empty Codex collection must not fall back to the real user's index.
        if not normalized['codex']:
            self.sources._read_index = lambda: {}

    def _load(self):
        try:
            saved = json.loads(self.file.read_text())
        except (OSError, ValueError):
            return {'owner_id': self.uid, 'workspace_id': self.wid, 'shares': {}}
        if saved.get('owner_id') != self.uid or saved.get('workspace_id') != self.wid:
            raise RuntimeError('The local connector belongs to another account or project.')
        return saved

    def _save(self):
        self.file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = self.file.with_suffix('.' + uuid.uuid4().hex + '.tmp')
        try:
            with os.fdopen(os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as handle:
                json.dump(self.state, handle)
            os.replace(temporary, self.file)
        finally:
            temporary.unlink(missing_ok=True)

    def permits(self, raw):
        if not raw:
            return False
        path = Path(raw).resolve()
        return any(path == parent or path.is_relative_to(parent) for parent in self.approved)

    def eligible(self, entry):
        # Every rollout must identify an approved folder. A display basename is
        # never an authorization key, and an unreadable/missing scope fails shut.
        return bool(entry.get('paths')) and all(
            self.path_projects.get(str(Path(path).resolve()))
            and all(self.permits(project) for project in self.path_projects[str(Path(path).resolve())])
            for path in entry['paths']
        )

    def catalog(self):
        with self.lock:
            # No approval means no discovery at all, including private titles
            # and headers. Filtering after a scan would already be too late.
            if not self.approved:
                return []
            rows = self.sources.catalog(force=True, limit=5000)
            return [row for row in rows if self.eligible(row)]

    def read(self, entry, existing=False):
        # Check every explicit cwd, including a late turn outside the initial
        # project. Validate before sending any events, not one upload at a time.
        parse = self.sources.parse_events

        def scoped(records, provider, detail='full'):
            def checked():
                for record in records:
                    if any(not self.permits(path) for path in _projects([record])):
                        raise self.sources.SourceError('This chat includes an unapproved project folder. Choose a chat contained in the approved project.')
                    yield record
            return parse(checked(), provider, detail)

        with self.lock:
            if not self.approved:
                raise self.sources.SourceError('No local project is approved. Choose a project before reading its chats.')
            self.sources.parse_events = scoped
            try:
                return self.sources.read_source({**entry, 'detail': 'full', 'past_limits': existing})
            finally:
                self.sources.parse_events = parse

    def principal(self, create=False):
        token = self.state.get('token')
        if not token and create:
            record = collaboration.create_connection(self.wid, collaboration.ConnectionInput(
                name='This computer', provider='CoForge connector', can_capture=True), uid=self.uid)
            self.state['token'] = token = record['token']
            self._save()
        if not token:
            raise HTTPException(409, 'Share a chat to connect this computer.')
        principal = authenticate(HTTPAuthorizationCredentials(scheme='Bearer', credentials=token))
        if principal.user_id != self.uid or principal.workspace_id != self.wid:
            raise HTTPException(403, 'The local connector belongs to another account or project.')
        return history.capture_scope(principal)

    def changed_events(self, manifest, events):
        # Same hashes, append-only manifest reconciliation, limits and upload
        # handlers as the portable connector. Missing local events stay stored.
        next_ordinal = max((value[1] for value in manifest.values()), default=0) + 1
        changed = []
        for event in events:
            known = manifest.get(event['external_id'])
            if not known:
                if next_ordinal > history.MAX_INTEGER:
                    raise HTTPException(422, 'This chat has no event positions left.')
                changed.append({**event, 'ordinal': next_ordinal})
                next_ordinal += 1
            elif known[0] != self.sources.event_hash(event):
                if event.get('kind') == 'tool_result' and event.get('call_id') and not event.get('tool_name'):
                    continue
                changed.append({**event, 'ordinal': known[1]})
        return changed

    def upload(self, cid, events, principal):
        changed = self.changed_events(history.manifest(cid, principal)['events'], events)
        for start in range(0, len(changed), 100):
            history.upload(cid, history.BatchInput(events=changed[start:start + 100], event_total=len(events)), principal)
        history.heartbeat(cid, history.HeartbeatInput(event_total=len(events)), principal)

    def share(self, source_id, auto_sync=None, expected_share_id=None):
        with self.lock:
            entry = next((row for row in self.catalog() if row['id'] == source_id), None)
            if not entry:
                raise HTTPException(404, 'This chat is not available in your approved project.')
            principal = self.principal(create=True)
            previous = next((row for row in history.my_shares(principal)
                             if row['provider'] == entry['provider'] and row['external_id'] == entry['external_id']), None)
            if expected_share_id is not None and (not previous or previous['id'] != expected_share_id or previous['state'] == 'detached'):
                raise HTTPException(409, 'This chat is no longer shared as selected. Select it again.')
            if previous and 'sync_pending' in previous:
                raise HTTPException(409, 'This chat syncs from its paired computer. Reconnect that computer to update it.')
            if previous and previous['detail'] != 'full':
                raise HTTPException(409, 'This chat was shared with different detail settings. Manage its sharing before changing those settings.')
            signature = _fingerprint(entry)
            events = self.read(entry, existing=previous is not None)
            if auto_sync is None:
                auto_sync = not previous or previous['state'] != 'paused'
            snapshot = None
            if not auto_sync:
                manifest = history.manifest(previous['id'], principal)['events'] if previous else {}
                changed = self.changed_events(manifest, events)
                snapshot = history.clean_events(history.EventInput.model_validate(event) for event in changed)
            receipt = history.register_share(history.ShareInput(provider=entry['provider'], external_id=entry['external_id'],
                title=entry['title'][:160], project=entry['project'] or None, detail='full',
                share_with_project=True, event_total=len(events)), principal, expected=previous, snapshot=snapshot)
            cid = receipt['id']
            self.state.setdefault('shares', {})[cid] = {'source_id': source_id,
                'provider': entry['provider'], 'external_id': entry['external_id']}
            self._save()
            if auto_sync:
                self.upload(cid, events, principal)
            # The stamp belongs to the read's start. An append during upload
            # must remain detectable on the next watcher pass.
            self.fingerprints[cid] = signature
            return next(row for row in history.my_shares(principal) if row['id'] == cid)

    def sync_once(self, stop=None):
        with self.lock:
            # A saved selection is not a current project grant. Keep its stored
            # history and local receipt, but do not inspect or resume its source.
            if not self.approved or not self.state.get('shares') or (stop and stop.is_set()):
                return
            principal = self.principal()
            rows = {row['id']: row for row in history.my_shares(principal)}
            entries = None
            for cid, selection in list(self.state['shares'].items()):
                if stop and stop.is_set():
                    return
                row = rows.get(cid)
                if not row or row['state'] == 'detached' or 'sync_pending' in row:
                    del self.state['shares'][cid]
                    self.fingerprints.pop(cid, None)
                    self._save()
                    continue
                if row['state'] == 'paused':
                    continue
                # A saved receipt may belong to this account's old provider.
                # Preserve its shared history without opening any local logs.
                if not self.sources.ROOTS.get(selection['provider']):
                    if row['state'] != 'unavailable':
                        history.heartbeat(cid, history.HeartbeatInput(status='unavailable'), principal)
                    continue
                if entries is None:
                    entries = {entry['id']: entry for entry in self.catalog()}
                entry = entries.get(selection['source_id'])
                if not entry:
                    history.heartbeat(cid, history.HeartbeatInput(status='unavailable'), principal)
                    continue
                try:
                    signature = _fingerprint(entry)
                    if self.fingerprints.get(cid) != signature:
                        events = self.read(entry, existing=True)
                        if stop and stop.is_set():
                            return
                        self.upload(cid, events, principal)
                        self.fingerprints[cid] = signature
                    else:
                        history.heartbeat(cid, history.HeartbeatInput(), principal)
                except (self.sources.SourceError, OSError):
                    history.heartbeat(cid, history.HeartbeatInput(status='unavailable'), principal)
                except HTTPException as error:
                    if error.status_code not in (404, 409, 410):
                        raise


class LocalWorkspace:
    def __init__(self, workspace_id, profiles, directory):
        self.workspace_id = workspace_id
        self.directory = Path(directory)
        self.lock = threading.RLock()
        self.profiles = {uid: LocalProfile(uid, workspace_id, profile['roots'], profile['approved_projects'], directory)
                         for uid, profile in profiles.items()}
        self.project_profiles = {}
        self.stop = threading.Event()
        self.thread = None

    def state_file(self, wid, uid):
        # Preserve the original seeded project's receipts without migrating or
        # copying its sharing consent into any newly created project.
        if wid == self.workspace_id:
            return self.directory / 'local-connector' / (uid + '.json')
        project_key = hashlib.sha256(wid.encode()).hexdigest()
        return self.directory / 'local-connector' / 'projects' / project_key / (uid + '.json')

    def profile_for(self, wid, uid):
        original = self.profiles.get(uid)
        if not original or wid == self.workspace_id:
            return original
        with self.lock:
            key = (wid, uid)
            if key not in self.project_profiles:
                self.project_profiles[key] = LocalProfile(uid, wid, original.sources.ROOTS,
                    original.approved, self.directory, state_file=self.state_file(wid, uid))
            return self.project_profiles[key]

    def restore_projects(self):
        # Only resume existing selections in projects the owner still belongs
        # to. Creating/joining a project alone never creates a device credential.
        with connect() as db:
            projects = [(row['workspace_id'], uid) for uid in self.profiles
                        for row in db.execute('SELECT workspace_id FROM memberships WHERE user_id=?', (uid,))]
        for wid, uid in projects:
            if wid != self.workspace_id and self.state_file(wid, uid).is_file():
                self.profile_for(wid, uid)

    def sync_once(self):
        with self.lock:
            profiles = [*self.profiles.values(), *self.project_profiles.values()]
        for profile in profiles:
            try:
                profile.sync_once(self.stop)
            except (HTTPException, OSError, ValueError):
                # Revocation/member removal halts capture. A later explicit
                # action shows the precise error; never recreate credentials.
                continue

    def start(self):
        self.restore_projects()

        def watch():
            while not self.stop.wait(3):
                self.sync_once()
        self.thread = threading.Thread(target=watch, daemon=True, name='coforge-local-connector')
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=10)

    def authorize(self, wid, uid, request):
        host = urlsplit('http://' + request.headers.get('host', '')).hostname
        if not accounts_mode() or host not in ('127.0.0.1', 'localhost', '::1', 'testserver'):
            raise HTTPException(404, 'Not found')
        if request.client and request.client.host not in ('127.0.0.1', '::1', '::ffff:127.0.0.1', 'testclient'):
            raise HTTPException(404, 'Not found')
        origin = request.headers.get('origin')
        if origin and origin != f'{request.url.scheme}://{request.headers.get("host", "")}':
            raise HTTPException(403, 'Open this connection from the local CoForge website.')
        with connect() as db:
            membership(db, wid, uid)
        return self.profile_for(wid, uid)


def register_local_workspace(app, *, workspace_id, profiles, directory):
    """Called only by the loopback launcher with explicit local profile bindings."""
    bridge = LocalWorkspace(workspace_id, profiles, directory)
    router = APIRouter()

    @router.get('/workspaces/{wid}/device/chats')
    def chats(wid: str, request: Request, response: Response, uid=Depends(user)):
        profile = bridge.authorize(wid, uid, request)
        paired = sharing_devices.device_chats(wid, response, uid)
        has_device = paired['connected'] or paired['offline']
        if not profile or not profile.approved:
            return paired if has_device else {'connected': False, 'items': []}
        try:
            items = [{key: row[key] for key in ('id', 'provider', 'external_id', 'title', 'project', 'updated_at')}
                     for row in profile.catalog()]
        except (profile.sources.SourceError, OSError):
            if paired['connected']:
                return paired
            raise HTTPException(503, 'The local chat list could not be read. Try again.') from None
        if has_device:
            # The same native chat can be available through both the local
            # launcher and its paired helper. Present a single picker choice.
            paired_keys = {(item['provider'], item['external_id']) for item in paired['items']}
            items = paired['items'] + [item for item in items if (item['provider'], item['external_id']) not in paired_keys]
            items.sort(key=lambda item: item['updated_at'], reverse=True)
            return {**paired, 'items': items, 'connected': True, 'offline': False}
        return {'connected': True, 'items': items, 'label': ', '.join(p.name for p in profile.approved)}

    @router.post('/workspaces/{wid}/device/share', status_code=201)
    def share(wid: str, data: sharing_devices.Selection, request: Request, uid=Depends(user)):
        profile = bridge.authorize(wid, uid, request)
        if ':' in data.source_id or data.source_id == data.expected_share_id:
            return sharing_devices.request_share(wid, data, uid)
        if not profile:
            raise HTTPException(409, 'Connect this computer before sharing a chat.')
        try:
            return profile.share(data.source_id, data.auto_sync, data.expected_share_id)
        except (profile.sources.SourceError, OSError) as error:
            raise HTTPException(422, str(error)) from None

    # The loopback launcher supplies its own picker ahead of the hosted picker and static mount.
    app.router.routes[0:0] = router.routes
    original_lifespan = app.router.lifespan_context

    @contextlib.asynccontextmanager
    async def lifespan(application):
        async with original_lifespan(application):
            bridge.start()
            try:
                yield
            finally:
                bridge.close()
    app.router.lifespan_context = lifespan
    return bridge

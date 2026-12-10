"""Publish the paired project's private picker and sync only website-selected chats."""
import json
import os
from pathlib import Path
import re
import ssl
import stat
import sys
import time
from urllib.parse import urlsplit

# The service starts Python in isolated mode. Its own installed modules are trusted.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import coforge  # noqa: E402
from context_agent import Client, ClientError  # noqa: E402


POLL_SECONDS = 4
CATALOG_SECONDS = 15
HEARTBEAT_SECONDS = 30
MAX_ITEMS = 1000
ID = re.compile(r'[A-Za-z0-9_-]{1,100}')
EXTERNAL_ID = re.compile(r'[A-Za-z0-9_.:-]{1,300}')


class BindingChanged(Exception):
    """The local profile or its server-side grant was replaced or revoked."""


def stamp(status):
    return (status.st_dev, status.st_ino, status.st_mtime_ns, status.st_ctime_ns, status.st_size)


def profile(path):
    if not path.is_absolute() or path.parent.is_symlink():
        raise ValueError('Invalid local sharing profile.')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as handle:
        status = os.fstat(handle.fileno())
        if not stat.S_ISREG(status.st_mode) or status.st_uid != os.getuid() or status.st_mode & 0o077:
            raise ValueError('The sharing credential must be private to this account.')
        config = json.loads(handle.read(16385))
    if (not isinstance(config, dict) or config.get('assistant') not in ('codex', 'claude')
            or not re.fullmatch(r'cf_agent_[A-Za-z0-9_-]{43}', str(config.get('token')))
            or not all(isinstance(config.get(k), str) and config[k] for k in ('workspace_id', 'user_id', 'project', 'server'))):
        raise ValueError('Incomplete local sharing profile.')
    url = urlsplit(config['server'])
    if (url.path not in ('', '/') or url.query or url.fragment or url.username is not None or url.password is not None
            or not url.hostname or '\\' in config['server'] or any(ord(c) < 33 for c in config['server'])
            or (url.scheme != 'https' and not (url.scheme == 'http' and url.hostname in ('localhost', '127.0.0.1', '::1')))):
        raise ValueError('Invalid sharing server origin.')
    project = Path(config['project'])
    home = Path.home().resolve()
    if (not project.is_absolute() or project != project.resolve() or project == home or project in home.parents
            or project.is_relative_to(home / '.coforge')):
        raise ValueError('A dedicated project folder is required.')
    if 'assistant_home' in config:
        home_path = config['assistant_home']
        if not isinstance(home_path, str) or not Path(home_path).is_absolute() or Path(home_path).resolve() != Path(home_path):
            raise ValueError('Invalid assistant configuration directory.')
    return config, stamp(status)


class DeviceClient(Client):
    def __init__(self, path, config, identity):
        # profile() validated this origin. Only the paired credential is applicable
        # here, even on a machine that also has an old interactive connector.
        self.base_url = config['server'].rstrip('/') + '/api'
        self.token = config['token']
        self.path = path
        self.identity = identity

    def request(self, *args, **kwargs):
        try:
            current = stamp(self.path.lstat())
        except OSError:
            current = None
        if self.identity != current:
            raise BindingChanged()
        return super().request(*args, **kwargs)


class LocalChats:
    def __init__(self, project, assistant, assistant_home=None):
        self.project = project
        self.parser = coforge._load_sources()
        if assistant_home is None:
            roots = self.parser.default_roots()[assistant]
        else:
            home = Path(assistant_home)
            roots = [home / 'sessions', home / 'archived_sessions'] if assistant == 'codex' else [home / 'projects']
        self.parser.ROOTS = {assistant: roots}
        self.parser.default_roots = lambda: self.parser.ROOTS

    def available(self):
        return self.project.is_dir() and self.project == self.project.resolve()

    def catalog(self):
        if not self.available():
            return {}
        return {row['id']: row for row in self.parser.catalog(force=True, project=self.project, limit=coforge.CATALOG_LIMIT)}

    def item(self, row):
        native = row['external_id']
        # Some export formats derive their native identity from a filename. Never send a path.
        identity = native if not row.get('file_identity') and EXTERNAL_ID.fullmatch(native) else row['id']
        title = row['title']
        if re.search(r'''(?:^|[\s"'=:(])[/~]|[\\]''', title) or str(self.project) in title:
            title = f"{row['provider'].title()} conversation · {row['id'][:8]}"
        return dict(id=row['id'], provider=row['provider'], external_id=identity, title=title[:160], updated_at=row['updated_at'])

    def signature(self, entry):
        if not self.available():
            raise self.parser.SourceError('Project folder unavailable.')
        return tuple((name, stamp(Path(name).stat())) for name in entry['paths'])

    def read(self, entry, detail, existing):
        return self.parser.read_source({**entry, 'detail': detail, 'past_limits': existing}, project=self.project)


class Worker:
    def __init__(self, local, client):
        self.local, self.client = local, client
        self.entries = {}
        self.items = []
        self.sent = None
        self.next_scan = 0
        self.completed = {}

    def poll(self, now):
        if now >= self.next_scan:
            self.entries = self.local.catalog()
            self.items = [self.local.item(row) for row in list(self.entries.values())[:MAX_ITEMS]]
            self.next_scan = now + CATALOG_SECONDS
        body = {} if self.items == self.sent else {'items': self.items}
        answer = self.client.request('POST', '/device/poll', body)
        shares = answer.get('shares') if isinstance(answer, dict) else None
        if not isinstance(shares, list):
            raise ClientError('Invalid device response.')
        self.sent = self.items
        active = set()
        for share in shares:
            if not isinstance(share, dict):
                continue
            cid, source, version = share.get('conversation_id'), share.get('source_id'), share.get('version')
            if (not isinstance(cid, str) or not ID.fullmatch(cid) or not isinstance(source, str) or not ID.fullmatch(source)
                    or type(version) is not int or version < 1 or type(share.get('manual')) is not bool):
                continue
            active.add(cid)
            try:
                self.sync(cid, source, version, share['manual'], now)
            except ClientError as exc:
                # A website action raced this poll. Only a fresh selection can authorize another write.
                if exc.status not in (404, 409, 410):
                    raise
        self.completed = {cid: state for cid, state in self.completed.items() if cid in active}

    def sync(self, cid, source, version, manual, now):
        def endpoint(op):
            return f'/device/shares/{cid}/{op}?version={version}'

        entry = self.entries.get(source)
        signature = None
        try:
            if entry:
                signature = self.local.signature(entry)
            previous = self.completed.get(cid)
            key = (version, source, signature)
            if previous and previous[0] == key and not manual and now - previous[1] < HEARTBEAT_SECONDS:
                return
            if not entry:
                raise self.local.parser.SourceError('Source unavailable.')
            result = {'status': 'ok'}
            if manual or not previous or previous[0] != key or not previous[2]:
                receipt = self.client.request('GET', endpoint('manifest'))
                manifest = receipt['events']
                detail = receipt['detail']
                if not isinstance(manifest, dict) or detail not in ('messages', 'full'):
                    raise ClientError('Invalid sync manifest.')
                events = self.local.read(entry, detail, existing=bool(manifest))
                result['event_total'] = len(events)
                for batch in coforge.batches(coforge.to_upload(events, manifest)):
                    if not batch:
                        continue
                    self.client.request('POST', endpoint('events'), {'events': batch, 'event_total': len(events)},
                                        timeout=coforge.UPLOAD_TIMEOUT)
        except (self.local.parser.SourceError, OSError):
            result = {'status': 'unavailable'}
        self.client.request('POST', endpoint('complete'), result)
        self.completed[cid] = ((version, source, signature), now, result['status'] == 'ok')


def run(path):
    config, identity = profile(path)
    if sys.platform == 'darwin' and not ssl.get_default_verify_paths().cafile and Path('/etc/ssl/cert.pem').is_file():
        os.environ.setdefault('SSL_CERT_FILE', '/etc/ssl/cert.pem')
    client = DeviceClient(path, config, identity)
    worker = Worker(LocalChats(Path(config['project']), config['assistant'], config.get('assistant_home')), client)
    verified = False
    delay = POLL_SECONDS
    while True:
        try:
            if not verified:
                grant = client.request('POST', '/agent/check', {})
                if (grant.get('workspace_id') != config['workspace_id'] or grant.get('owner_id') != config['user_id']
                        or grant.get('can_share_selected_chats') is not True or grant.get('can_capture') is not False
                        or grant.get('can_read_history') is not False
                        or grant.get('can_read_context') is not False):
                    return
                verified = True
            worker.poll(time.monotonic())
            delay = POLL_SECONDS
        except BindingChanged:
            return
        except ClientError as exc:
            if exc.status in (401, 410):
                return
            if exc.status == 403:
                verified = False
                worker.sent = None
                worker.next_scan = 0
                worker.completed.clear()
            delay = min(60, delay * 2)
        except OSError:
            delay = min(60, delay * 2)
        time.sleep(delay)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('Expected the installed project sharing profile.')
    try:
        run(Path(sys.argv[1]))
    except (ValueError, OSError, ClientError):
        sys.exit('Could not open the private project sharing profile.')

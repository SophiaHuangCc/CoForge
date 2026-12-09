"""Opt-in private durable outbox, isolated by endpoint AND credential fingerprint."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile
from datetime import datetime, timezone

class OutboxError(Exception):
    pass

class Outbox:
    def __init__(self,root,endpoint,token):
        scope=hashlib.sha256((endpoint+'\0'+token).encode()).hexdigest()
        self.directory=Path(root).expanduser().resolve()/scope
        self.directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        os.chmod(self.directory,0o700)
        # A scope created inside a checkout must not accidentally stage reports.
        try:
            descriptor=os.open(self.directory/'.gitignore',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(descriptor,'w') as ignore:ignore.write('*\n')

    def enqueue(self,payload):
        name=hashlib.sha256(json.dumps([payload['thread_id'],payload['update_id']]).encode()).hexdigest()+'.json'
        path=self.directory/name
        with open(self.directory/'.queue.lock','a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            if path.exists():
                if json.loads(path.read_text())['payload']!=payload:
                    raise OutboxError('This pending update ID already has different content. Keep the original or choose a new update ID.')
                return name
            with tempfile.NamedTemporaryFile(mode='w',dir=self.directory,prefix='.pending-',delete=False) as temp:
                try:
                    os.chmod(temp.name,0o600)
                    json.dump({'queued_at':datetime.now(timezone.utc).isoformat(),'payload':payload},temp)
                    temp.flush();os.fsync(temp.fileno())
                    os.replace(temp.name,path)
                finally:
                    if os.path.exists(temp.name):os.unlink(temp.name)
        return name

    def flush(self,send):
        results={}
        with open(self.directory/'.flush.lock','a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise OutboxError('Another flush is running. Pending updates are preserved.') from None
            pending=[]
            for path in self.directory.glob('*.json'):
                try:
                    data=json.loads(path.read_text())
                    if not isinstance(data.get('payload'),dict):raise ValueError()
                    pending.append((data['queued_at'],path,data['payload']))
                except (ValueError,KeyError,AttributeError):
                    raise OutboxError('An outbox record is invalid. It was preserved for manual inspection.') from None
            for _,path,payload in sorted(pending,key=lambda p:(p[0],p[1].name)):
                # Failure keeps this and every later update. Ambiguous success is
                # safe to retry because the server deduplicates update IDs.
                results[path.name]=send(payload)
                path.unlink()
        return results

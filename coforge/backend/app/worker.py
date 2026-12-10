"""Separate durable processor. Only one worker per database is supported."""
import fcntl
import os
import time
import uuid
from . import db as database
from .db import connect, initialize
from .extraction import Extraction, extract


def process_one():
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        job = db.execute("SELECT session_id FROM jobs WHERE status='queued' ORDER BY rowid LIMIT 1").fetchone()
        if not job:
            return False
        session_id = job['session_id']
        db.execute("UPDATE jobs SET status='processing',attempts=attempts+1 WHERE session_id=?", (session_id,))
        db.execute("UPDATE sessions SET status='processing',error=NULL WHERE id=?", (session_id,))
        transcript = db.execute('SELECT transcript FROM sessions WHERE id=?', (session_id,)).fetchone()['transcript']
    try:
        # Validate the contract and evidence at the persistence boundary, even if
        # a future provider adapter returns an invalid or unsupported result.
        result = Extraction.model_validate(extract(transcript))
        if any(item.quote not in transcript for item in result.items):
            raise ValueError('Unsupported source quote')
        with connect() as db:
            # This commit is all-or-nothing. Failed attempts never create partial
            # knowledge, and completed sessions are never automatically requeued.
            db.execute('DELETE FROM knowledge WHERE session_id=?', (session_id,))
            for item in result.items:
                db.execute('INSERT INTO knowledge(id,session_id,category,content,quote) VALUES(?,?,?,?,?)', (str(uuid.uuid4()),session_id,item.category,item.content,item.quote))
            db.execute("UPDATE sessions SET status='completed',summary=?,error=NULL WHERE id=?", (result.summary,session_id))
            db.execute("UPDATE jobs SET status='completed' WHERE session_id=?", (session_id,))
    except Exception:
        with connect() as db:
            db.execute("UPDATE sessions SET status='failed',error='Extraction failed. The original update is preserved; retry processing.' WHERE id=?", (session_id,))
            db.execute("UPDATE jobs SET status='failed' WHERE session_id=?", (session_id,))
    return True


def recover_interrupted():
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("UPDATE jobs SET status='queued' WHERE status='processing'")
        db.execute("UPDATE sessions SET status='queued' WHERE status='processing'")


def main():
    initialize()
    # Keep this descriptor open for the process lifetime. Kernel releases the lock
    # after a crash; a second worker cannot reset the live worker's jobs.
    descriptor = os.open(database.DB_PATH + '.worker.lock', os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        raise SystemExit('A worker already owns this database. Stop it before starting another.')
    try:
        recover_interrupted()
        print('Local extraction worker ready (single worker; durable recovery enabled)', flush=True)
        while True:
            if not process_one():
                time.sleep(0.5)
    finally:
        os.close(descriptor)

if __name__ == '__main__':
    main()

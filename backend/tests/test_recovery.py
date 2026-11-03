from app import db, worker
from app.extraction import Extraction, ExtractedItem
from test_workflow import client, workspace, submit


def test_restart_recovers_only_interrupted_jobs_preserving_confirmed_edits(client):
    wid=workspace(client); first=submit(client,wid); worker.process_one()
    item=client.get('/sessions/'+first).json()['items'][0]
    client.patch('/knowledge/'+item['id'],json={'status':'confirmed','content':'Human-reviewed correction.'})
    second=submit(client,wid)
    with db.connect() as connection:
        connection.execute("UPDATE jobs SET status='processing',attempts=attempts+1 WHERE session_id=?",(second,))
        connection.execute("UPDATE sessions SET status='processing' WHERE id=?",(second,))
    worker.recover_interrupted()
    assert client.get('/sessions/'+first).json()['status']=='completed'
    assert client.get('/sessions/'+second).json()['status']=='queued'
    worker.process_one()
    after=client.get('/sessions/'+first).json()['items'][0]
    assert after['status']=='confirmed' and after['content']=='Human-reviewed correction.'
    assert client.get('/sessions/'+second).json()['status']=='completed'


def test_provider_cannot_persist_unsupported_quotes(client,monkeypatch):
    wid=workspace(client);sid=submit(client,wid)
    monkeypatch.setattr(worker,'extract',lambda _:Extraction(summary='Invalid',items=[ExtractedItem(category='decision',content='Unsupported claim',quote='Not in this transcript')]))
    worker.process_one()
    result=client.get('/sessions/'+sid).json()
    assert result['status']=='failed' and result['items']==[]
    assert 'Use workspace membership' in result['transcript']


def test_provider_malformed_output_is_rejected_without_losing_source(client,monkeypatch):
    wid=workspace(client);sid=submit(client,wid)
    monkeypatch.setattr(worker,'extract',lambda _:{'summary':'x','items':[{'category':'invented','content':'x','quote':'x'}]})
    worker.process_one()
    assert client.get('/sessions/'+sid).json()['status']=='failed'
    assert client.get('/sessions/'+sid).json()['items']==[]

def test_legacy_idempotency_schema_migrates_without_losing_reviews(client):
    from test_collaboration import connection,publish
    wid=workspace(client);agent=connection(client,wid);result=publish(client,agent['token']).json();worker.process_one()
    item=client.get('/threads/'+result['thread_id']).json()['knowledge'][0]
    client.patch('/knowledge/'+item['id'],json={'status':'confirmed'})
    with db.connect() as connection_db:
        sql=connection_db.execute("SELECT sql FROM sqlite_master WHERE name='thread_updates'").fetchone()[0]
        old=sql.replace('thread_updates','legacy_updates',1).replace('UNIQUE(thread_id,external_id)','UNIQUE(connection_id,external_id)')
        connection_db.execute(old)
        connection_db.execute('INSERT INTO legacy_updates SELECT * FROM thread_updates')
        connection_db.execute('DROP TABLE thread_updates')
        connection_db.execute('ALTER TABLE legacy_updates RENAME TO thread_updates')
    db.initialize();db.initialize()
    after=client.get('/threads/'+result['thread_id']).json()
    assert len(after['updates'])==1 and after['knowledge'][0]['status']=='confirmed'
    assert publish(client,agent['token']).json()['duplicate'] is True
    assert publish(client,agent['token'],thread_id='another-thread').status_code==201


def test_second_worker_cannot_requeue_an_active_workers_jobs(client):
    import fcntl,os,subprocess,sys
    from pathlib import Path
    wid=workspace(client);sid=submit(client,wid)
    with db.connect() as connection_db:
        connection_db.execute("UPDATE jobs SET status='processing' WHERE session_id=?",(sid,))
        connection_db.execute("UPDATE sessions SET status='processing' WHERE id=?",(sid,))
    with open(db.DB_PATH+'.worker.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        result=subprocess.run([sys.executable,'-m','app.worker'],cwd=Path(__file__).resolve().parents[1],env={**os.environ,'DATABASE_PATH':db.DB_PATH},capture_output=True,text=True,timeout=5)
        assert result.returncode!=0 and 'already owns' in result.stderr
    assert client.get('/sessions/'+sid).json()['status']=='processing'

def test_seed_preserves_queued_user_work_and_does_not_fabricate_connections(client):
    from app import seed
    wid=workspace(client);sid=submit(client,wid)
    seed.main()
    assert client.get('/sessions/'+sid).json()['status']=='queued'
    count=len(client.get('/workspaces/demo-workspace/threads').json())
    assert count==3
    real=client.post('/workspaces/demo-workspace/sessions',json={'title':seed.EXAMPLES[0][1],'transcript':'Actual user report with a fixture-shaped title.'}).json()['id']
    seed.main()
    assert len(client.get('/workspaces/demo-workspace/threads').json())==count
    with db.connect() as connection_db:
        assert connection_db.execute('SELECT count(*) FROM thread_updates WHERE session_id=?',(real,)).fetchone()[0]==0
        assert connection_db.execute("SELECT count(*) FROM jobs WHERE status='queued'").fetchone()[0]==2

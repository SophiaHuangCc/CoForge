import concurrent.futures
import hashlib
import json
from pathlib import Path
from fastapi.testclient import TestClient
from app import db, worker
from app.main import app
from test_workflow import client, workspace

WEIWEI = {'Authorization': 'Bearer local-weiwei-token'}

def connection(client, wid, read=True, headers=None):
    r = client.post(f'/workspaces/{wid}/connections', headers=headers or {}, json={'name':'Development agent','provider':'Common client','read_context':read})
    assert r.status_code == 201, r.text
    return r.json()

def publish(client, token, update_id='turn-1', thread_id='external-thread', content='Decision: Keep original evidence.', **extra):
    return client.post('/agent/updates', headers={'Authorization':'Bearer '+token}, json={'thread_id':thread_id,'update_id':update_id,'title':'Authentication implementation','content':content,**extra})

def test_a_non_ascii_bearer_token_is_a_wrong_token(client):
    assert client.get('/me',headers={'Authorization':'Bearer caf\u00e9'.encode('latin-1')}).status_code==401

def test_two_humans_publish_discuss_review_retrieve(client):
    wid=workspace(client)
    assert client.get(f'/workspaces/{wid}/threads',headers=WEIWEI).status_code==403
    client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'})
    agent=connection(client,wid); result=publish(client,agent['token'])
    assert result.status_code==201
    tid,sid=result.json()['thread_id'],result.json()['session_id']
    assert worker.process_one()
    thread=client.get(f'/threads/{tid}',headers=WEIWEI).json()
    assert thread['updates'][0]['content']=='Decision: Keep original evidence.'
    item=thread['knowledge'][0];auth={'Authorization':'Bearer '+agent['token']}
    assert client.get('/agent/context',headers=auth).json()['items']==[]
    r=client.post(f'/threads/{tid}/comments',headers=WEIWEI,json={'content':'Agreed. Keep the source.'})
    assert r.status_code==201 and r.json()['user_id']=='weiwei'
    assert client.patch('/knowledge/'+item['id'],headers=WEIWEI,json={'status':'confirmed'}).status_code==200
    context=client.get('/agent/context?q=evidence',headers=auth).json()['items']
    assert len(context)==1 and context[0]['edited_by']=='weiwei'
    assert context[0]['thread_id']==tid and context[0]['session_id']==sid
    client.patch(f'/threads/{tid}',headers=WEIWEI,json={'status':'resolved'})
    assert client.get(f'/threads/{tid}').json()['comments'][-1]['kind']=='status'
    assert client.get(f'/workspaces/{wid}/threads?status=resolved').json()[0]['id']==tid
    assert client.get('/agent/context?q=unmatched',headers=auth).json()['items']==[]

def test_incremental_updates_idempotency_evidence_and_restart(client):
    wid=workspace(client);agent=connection(client,wid);original='  Decision: Preserve whitespace in evidence.\n\n'
    first=publish(client,agent['token'],content=original).json()
    duplicate=publish(client,agent['token'],content=original)
    assert duplicate.status_code==200 and duplicate.json()['duplicate']
    assert duplicate.json()['session_id']==first['session_id']
    assert publish(client,agent['token'],content='Changed content').status_code==409
    second=publish(client,agent['token'],update_id='turn-2',content='Question: What next?').json()
    assert first['thread_id']==second['thread_id'] and first['session_id']!=second['session_id']
    thread=client.get('/threads/'+first['thread_id']).json()
    assert len(thread['updates'])==2 and thread['updates'][0]['content']==original
    while worker.process_one(): pass
    db.initialize()
    assert len(client.get('/threads/'+first['thread_id']).json()['updates'])==2

def test_agent_cannot_review_impersonate_or_cross_projects(client):
    wid=workspace(client);other=workspace(client);agent=connection(client,wid);auth={'Authorization':'Bearer '+agent['token']}
    result=publish(client,agent['token']).json();worker.process_one()
    kid=client.get('/threads/'+result['thread_id']).json()['knowledge'][0]['id']
    for path in ['/workspaces',f'/workspaces/{other}/feed','/threads/'+result['thread_id'],'/me']:
        assert client.get(path,headers=auth).status_code==403
    assert client.patch('/knowledge/'+kid,headers=auth,json={'status':'confirmed'}).status_code==403
    assert client.post(f'/workspaces/{wid}/members',headers=auth,json={'user_id':'weiwei'}).status_code==403
    assert client.post('/threads/'+result['thread_id']+'/comments',headers=auth,json={'content':'Impersonation'}).status_code==403
    assert publish(client,agent['token'],workspace_id=other).status_code==422
    assert publish(client,agent['token'],owner_id='weiwei').status_code==422
    assert client.get(f'/workspaces/{other}/threads').json()==[]

def test_pause_revoke_membership_and_credential_secrecy(client):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'})
    agent=connection(client,wid);auth={'Authorization':'Bearer '+agent['token']}
    listing=client.get(f'/workspaces/{wid}/connections',headers=WEIWEI)
    assert 'token' not in listing.text and 'cf_agent_' not in listing.text
    assert client.patch('/connections/'+agent['id'],headers=WEIWEI,json={'state':'revoked'}).status_code==403
    assert client.post('/agent/check',headers=auth).status_code==200
    assert client.get(f'/workspaces/{wid}/connections').json()[0]['sync_status']=='recent'
    client.patch('/connections/'+agent['id'],json={'state':'paused'})
    assert publish(client,agent['token']).status_code==403
    client.patch('/connections/'+agent['id'],json={'state':'active'})
    assert publish(client,agent['token']).status_code==201
    client.patch('/connections/'+agent['id'],json={'state':'revoked'})
    assert client.post('/agent/check',headers=auth).status_code==401
    assert client.patch('/connections/'+agent['id'],json={'state':'active'}).status_code==409
    another=connection(client,wid)
    with db.connect() as connection_db: connection_db.execute('DELETE FROM memberships WHERE workspace_id=?',(wid,))
    assert publish(client,another['token']).status_code==403

def test_write_only_and_owner_controls(client):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'})
    agent=connection(client,wid,headers=WEIWEI)
    assert client.patch('/connections/'+agent['id'],json={'state':'revoked'}).status_code==200
    agent=connection(client,wid,read=False);auth={'Authorization':'Bearer '+agent['token']}
    assert client.get('/agent/context',headers=auth).status_code==403
    refused=publish(client,agent['token'])
    assert refused.status_code==403 and 'read_context' in refused.json()['detail']
    assert client.get(f'/workspaces/{wid}/threads').json()==[]

def test_every_credential_a_person_makes_for_a_computer_cannot_post_updates(client):
    wid=workspace(client)
    # What the website sends, what scripts/demo.py sends, and the same with the scope left out.
    for body in [{'read_context':False,'can_capture':True,'can_read_history':True},{'read_context':False,'can_capture':False,'can_read_history':True},{'can_capture':True,'can_read_history':True},{}]:
        made=client.post(f'/workspaces/{wid}/connections',json={'name':'Laptop','provider':'CoForge connector',**body})
        assert made.status_code==201 and made.json()['read_context'] is False
        assert publish(client,made.json()['token']).status_code==403
    root=Path(__file__).resolve().parents[2]
    assert "'read_context': False" in (root/'scripts/demo.py').read_text()
    assert '/connections' not in (root/'clients/coforge.py').read_text(),'The connector takes a credential from Computers and never makes one'

def test_a_published_update_is_redacted_on_the_server(client):
    wid=workspace(client);agent=connection(client,wid)
    content='  Decision: Rotate it. API_TOKEN=abc123456789 and sk-abcdefghijklmnopqrstuvwxyz012345\n'
    result=publish(client,agent['token'],content=content,title='Rotating password=hunter2hunter2')
    assert result.status_code==201
    thread=client.get('/threads/'+result.json()['thread_id']).json()
    session=client.get('/sessions/'+result.json()['session_id']).json()
    for shown in (thread['updates'][0]['content'],session['transcript']):
        assert 'abc123456789' not in shown and 'sk-abcdefgh' not in shown and shown.startswith('  Decision: Rotate it. API_TOKEN=[REDACTED]') and shown.endswith('\n')
    for shown in (thread['title'],session['title']):
        assert 'hunter2' not in shown and '[REDACTED]' in shown
    with db.connect() as connection_db:
        dump='\n'.join(connection_db.iterdump())
    raw=hashlib.sha256(json.dumps({'thread_id':'external-thread','update_id':'turn-1','title':'Rotating password=hunter2hunter2','content':content},sort_keys=True).encode()).hexdigest()
    assert 'abc123456789' not in dump and 'hunter2' not in dump and raw not in dump,'Not even a hash of the removed text'
    # Retrying the same update is still safe, and a real change still conflicts.
    assert publish(client,agent['token'],content=content,title='Rotating password=hunter2hunter2').json()['duplicate'] is True
    assert publish(client,agent['token'],content='Changed content',title='Rotating password=hunter2hunter2').status_code==409

def test_a_long_title_is_cut_after_redaction_grows_it(client):
    wid=workspace(client);agent=connection(client,wid)
    result=publish(client,agent['token'],title='password=abc123 '*10)
    assert result.status_code==201 and len(client.get('/threads/'+result.json()['thread_id']).json()['title'])<=160

def test_human_discussion_validation_and_identity(client):
    assert client.post('/auth/demo-session',json={'user_id':'weiwei'}).json()['user_id']=='weiwei'
    assert client.get('/me',headers=WEIWEI).json()['id']=='weiwei'
    wid=workspace(client);thread=client.post(f'/workspaces/{wid}/threads',json={'title':'Design discussion'}).json()
    assert thread['coverage']=='human_discussion'
    tid=thread['id']
    assert client.post(f'/threads/{tid}/comments',json={'content':'What should we build next?'}).status_code==201
    for path in [f'/threads/{tid}',f'/workspaces/{wid}/connections',f'/workspaces/{wid}/members']:
        assert client.get(path,headers=WEIWEI).status_code==403
    assert client.patch(f'/threads/{tid}',headers=WEIWEI,json={'status':'resolved'}).status_code==403
    agent=connection(client,wid)
    assert publish(client,agent['token'],content='   ').status_code==422
    assert client.post(f'/workspaces/{wid}/connections',json={'name':'   ','provider':'x'}).status_code==422
    assert client.get('/agent/context?limit=1000',headers={'Authorization':'Bearer '+agent['token']}).status_code==422
    assert client.get('/threads/unknown').status_code==404

def test_simultaneous_publication_is_atomic(client):
    wid=workspace(client);agent=connection(client,wid)
    def send(_):
        with TestClient(app,headers={'Authorization':'Bearer '+agent['token']}) as c:
            return c.post('/agent/updates',json={'thread_id':'t','update_id':'same','title':'Concurrent','content':'Decision: Publish once.'}).status_code
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor: statuses=list(executor.map(send,range(4)))
    assert statuses.count(201)==1 and statuses.count(200)==3
    assert client.get(f'/workspaces/{wid}/threads').json()[0]['update_count']==1

def test_human_decision_keeps_comment_evidence_and_requires_review(client):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'})
    thread=client.post(f'/workspaces/{wid}/threads',json={'title':'Human architectural decision'}).json()
    comment=client.post('/threads/'+thread['id']+'/comments',headers=WEIWEI,json={'content':'We agreed to retain source evidence for every shared decision.'}).json()
    payload={'category':'decision','content':'Retain evidence with every decision.','quote':'retain source evidence'}
    r=client.post('/comments/'+comment['id']+'/knowledge',json=payload)
    assert r.status_code==201 and r.json()['status']=='proposed'
    assert client.post('/comments/'+comment['id']+'/knowledge',json=payload).status_code==200
    kid=r.json()['id'];sid=r.json()['session_id']
    assert client.get('/sessions/'+sid).json()['user_id']=='weiwei'
    assert client.get('/threads/'+thread['id']).json()['knowledge'][0]['id']==kid
    knowledge=client.get(f'/workspaces/{wid}/knowledge').json()[0]
    assert knowledge['thread_id']==thread['id'] and knowledge['thread_title']==thread['title']
    agent=connection(client,wid);auth={'Authorization':'Bearer '+agent['token']}
    assert client.get('/agent/context',headers=auth).json()['items']==[]
    client.patch('/knowledge/'+kid,headers=WEIWEI,json={'status':'confirmed'})
    assert client.get('/agent/context',headers=auth).json()['items'][0]['thread_id']==thread['id']
    assert client.post('/comments/'+comment['id']+'/knowledge',headers=auth,json=payload).status_code==403
    assert client.post('/comments/'+comment['id']+'/knowledge',json={**payload,'quote':'not in the comment'}).status_code==422
    assert client.post('/comments/unknown/knowledge',json=payload).status_code==404

def test_update_ids_are_scoped_to_each_connected_thread(client):
    wid=workspace(client);agent=connection(client,wid)
    first=publish(client,agent['token'],thread_id='task-one',update_id='turn-1')
    second=publish(client,agent['token'],thread_id='task-two',update_id='turn-1')
    assert first.status_code==201 and second.status_code==201
    assert first.json()['thread_id']!=second.json()['thread_id']
    assert publish(client,agent['token'],thread_id='task-one',update_id='turn-1').json()['duplicate'] is True
    assert publish(client,agent['token'],thread_id='task-two',update_id='turn-1').json()['duplicate'] is True

def test_client_bundle_is_portable_and_contains_no_credentials(client):
    import io,zipfile
    result=client.get('/client/download')
    assert result.status_code==200 and result.headers['content-type']=='application/zip'
    with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
        assert set(archive.namelist())=={'coforge-client/coforge.py','coforge-client/conversation_sources.py','coforge-client/context_agent.py','coforge-client/context_mcp.py','coforge-client/outbox.py','coforge-client/sharing_worker.py','coforge-client/sharing_service.py','coforge-client/README.txt','coforge-client/example-update.txt','coforge-client/skills/coforge-project-context/SKILL.md'}
        assert all(not name.startswith('/') and '..' not in name for name in archive.namelist())
        assert b'local-demo-token' not in b''.join(archive.read(name) for name in archive.namelist())
        readme=archive.read('coforge-client/README.txt').decode()
        skill=archive.read('coforge-client/skills/coforge-project-context/SKILL.md')
        assert b'name: coforge-project-context' in skill and b'download_project_context' in skill
        for command in ('connect','list','preview','share','watch','status','pause','resume','unshare','delete','mcp-setup','install-skill'):
            assert f'coforge.py {command}' in readme
    agent=connection(client,workspace(client))
    assert client.get('/client/download',headers={'Authorization':'Bearer '+agent['token']}).status_code==403

def test_local_api_rejects_untrusted_hosts(client):
    assert client.get('/health',headers={'Host':'attacker.example'}).status_code==400
    assert client.post('/auth/demo-session',headers={'Host':'attacker.example'},json={'user_id':'sophia'}).status_code==400
    assert client.get('/health',headers={'Host':'127.0.0.1:8010'}).status_code==200

def test_concurrent_human_corrections_do_not_silently_overwrite(client):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'})
    agent=connection(client,wid);tid=publish(client,agent['token']).json()['thread_id'];worker.process_one()
    item=client.get('/threads/'+tid).json()['knowledge'][0]
    revision=item['revision']
    first=client.patch('/knowledge/'+item['id'],json={'content':'Keep the original evidence.','expected_revision':revision})
    assert first.status_code==200 and first.json()['revision']==revision+1
    stale=client.patch('/knowledge/'+item['id'],headers=WEIWEI,json={'content':'Overwriting another review.','expected_revision':revision})
    assert stale.status_code==409
    latest=client.get('/knowledge/'+item['id']).json()
    assert latest['content']=='Keep the original evidence.'
    retried=client.patch('/knowledge/'+item['id'],headers=WEIWEI,json={'status':'confirmed','expected_revision':latest['revision']})
    assert retried.status_code==200 and retried.json()['edited_by']=='weiwei'
    assert client.get('/knowledge/'+item['id'],headers={'Authorization':'Bearer '+agent['token']}).status_code==403

def test_removing_teammate_revokes_their_connections_and_preserves_history(client):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'})
    agent=connection(client,wid,headers=WEIWEI)
    tid=publish(client,agent['token']).json()['thread_id'];worker.process_one()
    assert client.delete(f'/workspaces/{wid}/members/sophia',headers=WEIWEI).status_code==403
    assert client.delete(f'/workspaces/{wid}/members/sophia').status_code==409
    removed=client.delete(f'/workspaces/{wid}/members/weiwei')
    assert removed.status_code==200 and removed.json()['history']=='preserved'
    assert client.get('/threads/'+tid,headers=WEIWEI).status_code==403
    assert publish(client,agent['token'],update_id='later').status_code==401
    assert len(client.get('/threads/'+tid).json()['updates'])==1
    assert client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'}).status_code==201
    assert publish(client,agent['token'],update_id='later').status_code==401

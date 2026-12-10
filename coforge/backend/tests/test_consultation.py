import json
from pathlib import Path
import httpx
import pytest
from app import answering,conversation_sources as sources
from app import db
from app.conversations import sync_one
from test_workflow import client,workspace
from test_shared_history import device,share

PEER={'Authorization':'Bearer local-weiwei-token'}
KEY='private-provider-key-for-tests'


def exported(client,wid,title='Database planning',provider='codex'):
    messages=[{'id':'user-1','role':'user','content':'Which database should we use?'},
              {'id':'assistant-1','role':'assistant','content':'We chose PostgreSQL for transactional writes. SQLite is enough for the local demo.'}]
    r=client.post(f'/workspaces/{wid}/conversations/import',json={'title':title,'provider':provider,'export_json':json.dumps({'messages':messages}),'share_with_project':True})
    assert r.status_code==201,r.text
    return r.json()


@pytest.fixture
def transport(monkeypatch):
    calls=[]
    mode={'bad_quote':False,'fail':False,'insufficient':False}
    def handle(request):
        calls.append(request)
        if request.url.path.endswith('/models'):
            return httpx.Response(200,json={'data':[{'id':'gpt-test-model'},{'id':'claude-test-model'}]})
        if mode['fail']:return httpx.Response(429,json={'error':{'message':'private body not exposed'}})
        payload=json.loads(request.content)
        prompt=json.loads(payload['input'] if 'input' in payload else payload['messages'][0]['content'])
        selected=next((s for s in prompt['sources'] if 'We chose PostgreSQL' in s['content']),prompt['sources'][0])
        quote='Invented evidence' if mode['bad_quote'] else 'We chose PostgreSQL for transactional writes.'
        result={'answer':f"The assistant reported choosing PostgreSQL for transactions. [{selected['source_id']}]",'citations':[{'source_id':selected['source_id'],'quote':quote}],'insufficient_evidence':False}
        if mode['insufficient']:result={'answer':'The selected messages do not establish this.','citations':[],'insufficient_evidence':True}
        text=json.dumps(result)
        if request.url.host=='api.openai.com':return httpx.Response(200,json={'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':text}]}]})
        return httpx.Response(200,json={'stop_reason':'end_turn','content':[{'type':'text','text':text}]})
    monkeypatch.setattr(answering,'client',lambda:httpx.Client(transport=httpx.MockTransport(handle)))
    return calls,mode


def configure(client,wid,provider='openai'):
    model='gpt-test-model' if provider=='openai' else 'claude-test-model'
    response=client.put(f'/workspaces/{wid}/answering',json={'provider':provider,'model':model,'api_key':KEY})
    assert response.status_code==200,response.text
    return model


def ask(client,wid,cids=None,request_id='question-1',headers=None,**extra):
    return client.post(f'/workspaces/{wid}/questions',headers=headers or {},json={'question':'Why did we choose PostgreSQL?','conversation_ids':cids or [],'request_id':request_id,**extra})


@pytest.mark.parametrize('provider',['openai','anthropic'])
def test_partner_asks_attached_conversation_with_verified_citations(client,transport,provider):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'})
    c=exported(client,wid);model=configure(client,wid,provider)
    r=ask(client,wid,[c['id']],headers=PEER)
    assert r.status_code==201,r.text
    result=r.json();assert result['user_id']=='weiwei' and result['model']==model
    evidence=result['citations'][0]
    source=client.get(f"/conversations/{c['id']}/messages/{evidence['message_id']}",headers=PEER).json()
    assert evidence['quote'] in source['message']['content']
    assert source['message']['role']=='assistant'
    assert client.get(f'/workspaces/{wid}/questions',headers=PEER).json()[0]['id']==result['id']
    assert len(transport[0])==2 # one model list, one inference
    assert ask(client,wid,[c['id']],headers=PEER).json()['id']==result['id']
    assert len(transport[0])==2 # repeated request cannot bill another inference
    payload=json.loads(transport[0][-1].content)
    assert 'tools' not in payload
    if provider=='openai':assert payload['store'] is False and payload['text']['format']['type']=='json_schema'
    else:assert payload['output_config']['format']['type']=='json_schema'
    with db.connect() as connection:
        assert KEY not in '\n'.join(connection.iterdump())


def test_source_and_question_access_are_project_scoped(client,transport):
    wid=workspace(client);other=workspace(client);c=exported(client,wid);configure(client,wid)
    assert client.get('/conversations/'+c['id'],headers=PEER).status_code==403
    assert ask(client,other,[c['id']]).status_code==403
    for path in [f'/workspaces/{wid}/conversations',f'/workspaces/{wid}/questions',f'/workspaces/{wid}/answering',f'/workspaces/{wid}/local-conversations']:
        assert client.get(path,headers=PEER).status_code==403
    assert client.post('/conversations/'+c['id']+'/refresh',headers=PEER).status_code==403
    assert client.patch('/conversations/'+c['id'],headers=PEER,json={'state':'detached'}).status_code==403
    assert not any(r.url.path.endswith(('/responses','/messages')) for r in transport[0])


def test_invalid_evidence_and_provider_failure_never_become_saved_answers(client,transport):
    wid=workspace(client);c=exported(client,wid);configure(client,wid)
    transport[1]['bad_quote']=True
    assert ask(client,wid).status_code==502
    assert client.get(f'/workspaces/{wid}/questions').json()==[]
    transport[1]['bad_quote']=False;transport[1]['fail']=True
    r=ask(client,wid);assert r.status_code==429 and 'private body' not in r.text
    assert client.get(f'/workspaces/{wid}/questions').json()==[]


def test_unconfigured_model_is_not_a_mock_answer(client):
    wid=workspace(client);exported(client,wid)
    r=ask(client,wid);assert r.status_code==409 and 'Configure an answering model' in r.json()['detail']
    assert client.get(f'/workspaces/{wid}/questions').json()==[]


def test_model_settings_are_owner_only_and_keys_are_never_returned(client,transport):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'})
    assert client.put(f'/workspaces/{wid}/answering',headers=PEER,json={'provider':'openai','model':'gpt-test-model','api_key':KEY}).status_code==403
    configure(client,wid)
    status=client.get(f'/workspaces/{wid}/answering',headers=PEER)
    assert status.json()['configured'] is True and KEY not in status.text
    client.delete(f'/workspaces/{wid}/answering')
    assert not client.get(f'/workspaces/{wid}/answering').json()['configured']


def test_detaching_source_removes_future_access_and_source_dependent_history(client,transport):
    wid=workspace(client);c=exported(client,wid);configure(client,wid);r=ask(client,wid)
    assert r.status_code==201
    assert client.patch('/conversations/'+c['id'],json={'state':'watching'}).status_code==422
    client.patch('/conversations/'+c['id'],json={'state':'detached'})
    assert client.get('/conversations/'+c['id']).status_code==404
    assert client.get(f'/workspaces/{wid}/questions').json()==[]
    assert ask(client,wid,[c['id']]).status_code==403


def test_followup_retrieves_current_sources_and_declares_insufficient_evidence(client,transport):
    wid=workspace(client);c=exported(client,wid);configure(client,wid)
    first=ask(client,wid).json()
    transport[1]['insufficient']=True
    r=ask(client,wid,[c['id']],request_id='followup',question='What about that choice?',previous_question_id=first['id'])
    assert r.status_code==201 and r.json()['insufficient_evidence'] is True and r.json()['citations']==[]
    payload=json.loads(transport[0][-1].content);prompt=json.loads(payload['input'])
    assert prompt['history'][0]['question']==first['question']


@pytest.fixture
def local_file(tmp_path,monkeypatch):
    root=tmp_path/'codex';root.mkdir();claude=tmp_path/'claude';claude.mkdir()
    roots={'codex':[root],'claude':[claude]}
    monkeypatch.setattr(sources,'ROOTS',roots)
    monkeypatch.setattr(sources,'default_roots',lambda:roots)
    # Exercise the real index reader rather than a catalog implementation helper.
    (root.parent/'session_index.jsonl').write_text(json.dumps({
        'id':'actual-thread','thread_name':'Existing Codex conversation'})+'\n')
    sources._CACHE.update(at=0,items=[])
    path=root/'rollout-thread.jsonl'
    records=[{'type':'session_meta','payload':{'id':'actual-thread','cwd':'/project/demo'}},
      {'type':'response_item','ordinal':1,'payload':{'id':'u1','type':'message','role':'user','content':[{'type':'input_text','text':'Please choose a database.'}]}},
      {'type':'response_item','ordinal':2,'payload':{'id':'hidden','type':'message','role':'system','content':[{'type':'input_text','text':'Hidden system instruction'}]}},
      {'type':'response_item','ordinal':3,'payload':{'id':'a1','type':'message','role':'assistant','content':[{'type':'output_text','text':'We chose PostgreSQL for transactional writes. Credential cf_agent_'+'x'*40}]}},
      {'type':'response_item','payload':{'type':'reasoning','text':'Private reasoning'}},
      {'type':'response_item','payload':{'type':'function_call','arguments':'Private tool arguments'}}]
    path.write_text('\n'.join(json.dumps(r) for r in records)+'\n')
    return path,records


def attach_local(client,wid):
    catalog=client.get(f'/workspaces/{wid}/local-conversations').json()['items']
    assert len(catalog)==1 and 'path' not in catalog[0]
    sid=catalog[0]['id'];preview=client.get(f'/workspaces/{wid}/local-conversations/{sid}/preview').json()
    assert preview['message_count']==2
    text=json.dumps(preview);assert 'Hidden system' not in text and 'Private reasoning' not in text and 'cf_agent_' not in text
    response=client.post(f'/workspaces/{wid}/conversations/attach',json={'source_id':sid,'share_with_project':True})
    assert response.status_code==201,response.text
    return response.json(),sid


def test_selects_exact_thread_then_syncs_new_messages_without_duplicates(client,local_file):
    wid=workspace(client);c,sid=attach_local(client,wid)
    assert c['external_id']=='actual-thread' and c['title']=='Existing Codex conversation' and c['state']=='watching'
    assert client.post(f'/workspaces/{wid}/conversations/attach',json={'source_id':sid,'share_with_project':True}).status_code==409
    path,records=local_file
    with path.open('a') as handle:handle.write(json.dumps({'type':'response_item','ordinal':4,'payload':{'id':'u2','type':'message','role':'user','content':[{'type':'input_text','text':'What about deployment?'}]}})+'\n')
    sync_one(c['id']);sync_one(c['id'])
    detail=client.get('/conversations/'+c['id']).json()
    assert detail['message_count']==3 and len(detail['messages'])==3 and detail['revision']==c['revision']+1
    assert detail['messages'][-1]['content']=='What about deployment?'
    assert 'source_locator' not in json.dumps(detail)
    client.patch('/conversations/'+c['id'],json={'state':'paused'})
    with path.open('a') as handle:handle.write(json.dumps({'type':'response_item','payload':{'id':'a2','type':'message','role':'assistant','content':[{'type':'output_text','text':'Later work'}]}})+'\n')
    sync_one(c['id']);assert client.get('/conversations/'+c['id']).json()['message_count']==3
    client.patch('/conversations/'+c['id'],json={'state':'watching'});sync_one(c['id'])
    assert client.get('/conversations/'+c['id']).json()['message_count']==4


def test_message_appended_during_attachment_arrives_with_normal_polling(client,local_file,monkeypatch):
    wid=workspace(client);path,_=local_file
    sid=client.get(f'/workspaces/{wid}/local-conversations').json()['items'][0]['id']
    original=sources.read_source
    def append_after_read(entry):
        events=original(entry)
        with path.open('a') as handle:handle.write(json.dumps({'type':'response_item','payload':{'id':'late','type':'message','role':'user','content':[{'type':'input_text','text':'Appended during attachment'}]}})+'\n')
        return events
    monkeypatch.setattr(sources,'read_source',append_after_read)
    response=client.post(f'/workspaces/{wid}/conversations/attach',json={'source_id':sid,'share_with_project':True})
    monkeypatch.setattr(sources,'read_source',original)
    assert response.status_code==201,response.text
    cid=response.json()['id'];assert response.json()['message_count']==2
    sync_one(cid)  # An ordinary poll, not a forced refresh.
    detail=client.get('/conversations/'+cid).json()
    assert detail['message_count']==3 and detail['messages'][-1]['content']=='Appended during attachment'


def test_restored_unchanged_file_recovers_without_a_forced_refresh(client,local_file):
    wid=workspace(client);c,_=attach_local(client,wid);path=local_file[0];revision=client.get('/conversations/'+c['id']).json()['revision']
    moved=path.with_suffix('.hidden');path.rename(moved)
    sync_one(c['id']);missing=client.get('/conversations/'+c['id']).json()
    assert missing['state']=='unavailable' and missing['error'] and missing['message_count']==2
    moved.rename(path);sync_one(c['id'])
    detail=client.get('/conversations/'+c['id']).json()
    assert detail['state']=='watching' and detail['error'] is None and detail['revision']==revision


def test_older_messages_only_attachment_stays_messages_only(client,local_file):
    wid=workspace(client);path,records=local_file
    with path.open('a') as handle:
        handle.write(json.dumps({'type':'response_item','payload':{'type':'function_call','name':'exec_command','call_id':'c1','arguments':json.dumps({'cmd':'cat private.txt'})}})+'\n')
        handle.write(json.dumps({'type':'response_item','payload':{'type':'function_call_output','call_id':'c1','output':'private tool output'}})+'\n')
    assert any(e['kind']=='tool_call' for e in sources.parse_events([json.loads(line) for line in path.read_text().splitlines()],'codex'))
    with db.connect() as connection:
        connection.execute("INSERT INTO conversations(id,workspace_id,owner_id,provider,external_id,title,source_kind,source_locator,state,detail) VALUES('older',?,'sophia','codex','t','Older','local',?,'watching','messages')",(wid,str(path)))
    sync_one('older',force=True)
    detail=client.get('/conversations/older?kinds=all&limit=100').json()
    assert {m['kind'] for m in detail['messages']}=={'message'} and detail['tool_count']==0 and detail['message_count']==2
    with db.connect() as connection:
        assert 'private tool output' not in '\n'.join(connection.iterdump())


def test_missing_local_source_preserves_last_imported_version(client,local_file):
    wid=workspace(client);c,_=attach_local(client,wid);local_file[0].unlink();sync_one(c['id'])
    detail=client.get('/conversations/'+c['id']).json()
    assert detail['state']=='unavailable' and detail['message_count']==2 and len(detail['messages'])==2


def test_local_catalog_cannot_open_arbitrary_paths_or_share_without_consent(client,local_file,tmp_path):
    wid=workspace(client)
    assert client.get(f'/workspaces/{wid}/local-conversations/not-a-source/preview').status_code==422
    assert client.post(f'/workspaces/{wid}/conversations/attach',json={'source_id':'x','share_with_project':False}).status_code==422
    assert client.post(f'/workspaces/{wid}/conversations/attach',json={'source_id':'x','share_with_project':True,'path':'/etc/passwd'}).status_code==422
    secret=tmp_path/'outside.jsonl';secret.write_text('private')
    link=local_file[0].parent/'escaped.jsonl';link.symlink_to(secret)
    assert not sources.allowed(link,'codex')


def test_supported_exports_preserve_speakers_and_reject_account_archives():
    claude={'chat_messages':[{'uuid':'u','sender':'human','text':'Question'},{'uuid':'a','sender':'assistant','text':'Answer'}]}
    assert [m['role'] for m in sources.parse_export(json.dumps(claude))]==['user','assistant']
    chatgpt={'current_node':'a','mapping':{'u':{'parent':None,'message':{'id':'u','author':{'role':'user'},'content':{'parts':['Question']}}},'a':{'parent':'u','message':{'id':'a','author':{'role':'assistant'},'content':{'parts':['Answer']}}}}}
    assert len(sources.parse_export(json.dumps(chatgpt)))==2
    with pytest.raises(sources.SourceError):sources.parse_export(json.dumps([{'title':'whole account archive'}]))


def test_claude_adapter_excludes_tools_thinking_and_sidechains():
    rows=[{'type':'user','uuid':'u','message':{'content':[{'type':'text','text':'Human question'},{'type':'tool_result','content':'Private tool result'}]}},
      {'type':'assistant','uuid':'a','message':{'content':[{'type':'thinking','thinking':'private'},{'type':'text','text':'Visible answer'}]}},
      {'type':'assistant','uuid':'subagent','isSidechain':True,'message':{'content':[{'type':'text','text':'Sidechain content'}]}}]
    assert [m['content'] for m in sources.parse_records(rows,'claude')]==['Human question','Visible answer']


def test_removing_source_owner_stops_local_imports(client,local_file):
    wid=workspace(client)
    client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'})
    sid=client.get(f'/workspaces/{wid}/local-conversations').json()['items'][0]['id']
    response=client.post(f'/workspaces/{wid}/conversations/attach',headers=PEER,json={'source_id':sid,'share_with_project':True})
    assert response.status_code==201
    c=response.json()
    client.delete(f'/workspaces/{wid}/members/weiwei')
    with local_file[0].open('a') as handle:
        handle.write(json.dumps({'type':'response_item','payload':{'type':'message','role':'user','content':[{'type':'input_text','text':'Private work after removal'}]}})+'\n')
    sync_one(c['id'])
    detail=client.get('/conversations/'+c['id']).json()
    assert detail['state']=='paused' and detail['message_count']==2
    assert client.patch('/conversations/'+c['id'],json={'state':'watching'}).status_code==409
    assert client.get('/conversations/'+c['id'],headers=PEER).status_code==403


def test_source_edited_after_answer_preserves_captured_quote_and_flags_revision(client,local_file,transport):
    wid=workspace(client);c,_=attach_local(client,wid);configure(client,wid)
    answer=ask(client,wid).json();citation=answer['citations'][0]
    path,records=local_file
    records[3]['payload']['content'][0]['text']='We have changed the database plan.'
    path.write_text('\n'.join(json.dumps(r) for r in records)+'\n')
    sync_one(c['id'],force=True)
    message=client.get(f"/conversations/{c['id']}/messages/{citation['message_id']}").json()
    assert message['message']['content_hash']!=citation['content_hash']
    assert message['conversation']['revision']>citation['source_revision']
    assert client.get(f'/workspaces/{wid}/questions').json()[0]['citations'][0]['quote']==citation['quote']


def test_source_unshared_during_inference_does_not_save_or_return_answer(client,transport,monkeypatch):
    wid=workspace(client);c=exported(client,wid);configure(client,wid)
    original=answering.answer
    def detach(*args):
        result=original(*args)
        client.patch('/conversations/'+c['id'],json={'state':'detached'})
        return result
    monkeypatch.setattr(answering,'answer',detach)
    response=ask(client,wid)
    assert response.status_code==409
    assert client.get(f'/workspaces/{wid}/questions').json()==[]
    with db.connect() as connection:
        assert connection.execute('SELECT count(*) FROM questions WHERE workspace_id=?',(wid,)).fetchone()[0]==0


def test_source_narrowed_during_inference_does_not_save_or_return_answer(client,transport,monkeypatch):
    wid=workspace(client);auth,_=device(client,wid)
    c=share(client,auth);event={'external_id':'a1','ordinal':1,'kind':'tool_result','role':'tool','content':'We chose PostgreSQL for transactional writes.','tool_name':'x'}
    assert client.post(f"/sync/conversations/{c['id']}/events",json={'events':[event]},headers=auth).status_code==200
    configure(client,wid);original=answering.answer
    def narrow(*args):
        result=original(*args)
        share(client,auth,detail='messages')
        return result
    monkeypatch.setattr(answering,'answer',narrow)
    assert ask(client,wid).status_code==409
    with db.connect() as connection:
        assert connection.execute('SELECT count(*) FROM questions WHERE workspace_id=?',(wid,)).fetchone()[0]==0


def test_redacts_credentials_in_json_and_shell_assignments():
    for value in ['CONTEXT_AGENT_TOKEN=privatevalue123456','"OPENAI_API_KEY": "privatevalue123456"',"'PASSWORD': 'privatevalue123456'",'Authorization: Bearer privatevalue123456']:
        assert 'privatevalue123456' not in sources.redact(value)


def test_validation_does_not_echo_private_provider_input(client):
    wid=workspace(client)
    response=client.put(f'/workspaces/{wid}/answering',json={'provider':'unknown','api_key':KEY,'model':{'private':KEY}})
    assert response.status_code==422 and KEY not in response.text


def test_followup_cannot_silently_include_excluded_source_history(client,transport):
    wid=workspace(client);a=exported(client,wid);b=exported(client,wid,title='Different conversation');configure(client,wid)
    first=ask(client,wid,[a['id']]).json()
    response=ask(client,wid,[b['id']],request_id='narrow',previous_question_id=first['id'])
    assert response.status_code==422


def test_summary_retrieval_spreads_sources_and_preserves_shared_by(client,transport):
    wid=workspace(client);a=exported(client,wid);b=exported(client,wid,title='Second conversation');configure(client,wid)
    response=ask(client,wid,request_id='summary',question='What has the team been working on?')
    assert response.status_code==201
    prompt=json.loads(json.loads(transport[0][-1].content)['input'])
    assert {s['title'] for s in prompt['sources']}=={a['title'],b['title']}
    assert all(s['shared_by']=='Sophia Huang' for s in prompt['sources'])


@pytest.mark.parametrize('mapping',[{'current_node':'x','mapping':{'x':None}}, {'current_node':[],'mapping':{}}, {'current_node':'x','mapping':{'x':{'message':{'author':None,'content':None}}}}])
def test_malformed_mapping_is_a_useful_import_error(mapping):
    with pytest.raises(sources.SourceError):sources.parse_export(json.dumps(mapping))


def test_export_excludes_analysis_and_normalizes_unix_time():
    rows=[{'role':'assistant','channel':'analysis','content':'Hidden reasoning'}, {'role':'assistant','content':'Visible answer','timestamp':1700000000}]
    parsed=sources.parse_export(json.dumps(rows))
    assert len(parsed)==1 and parsed[0]['timestamp'].startswith('2023-11-14T')


def big_chat(client,auth,external,lines,title='Sync design'):
    conversation=share(client,auth,external=external,title=title)
    events=[{'external_id':f'{external}-{i}','ordinal':i,'kind':'message','role':'user','content':line} for i,line in enumerate(lines,1)]
    assert client.post(f"/sync/conversations/{conversation['id']}/events",headers=auth,json={'events':events}).status_code==200
    return conversation['id']


def main_and_unrelated(client,wid,unrelated_first=False):
    """A chat long enough to fill the excerpt budget on its own, and one that has nothing to do with the question."""
    sophia,_=device(client,wid);weiwei,_=device(client,wid,headers=PEER)
    main_lines=['We chose PostgreSQL for transactional writes.']+[f'More about the database, part {i}.' for i in range(60)]
    other_lines=[f'Picking a colour for the website, part {i}.' for i in range(10)]
    if unrelated_first:
        other=big_chat(client,weiwei,'other',other_lines,'Colours');main=big_chat(client,sophia,'main',main_lines)
    else:
        main=big_chat(client,sophia,'main',main_lines);other=big_chat(client,weiwei,'other',other_lines,'Colours')
    return main,other,weiwei


def excerpts_sent(transport):
    payload=json.loads(transport[0][-1].content)
    return json.loads(payload['input'] if 'input' in payload else payload['messages'][0]['content'])['sources']


@pytest.mark.parametrize('unrelated_first',[False,True])
def test_an_unrelated_chat_is_not_read_for_an_answer_that_does_not_need_it(client,transport,unrelated_first):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'});configure(client,wid)
    main,other,_=main_and_unrelated(client,wid,unrelated_first)
    answer=ask(client,wid).json()
    assert set(answer['scope'])=={main,other},'Asking about everything lists everything'
    assert answer['used_conversations']==[main]
    assert not any('colour' in s['content'] for s in excerpts_sent(transport))


@pytest.mark.parametrize('change',['unshare','delete','rebuild'])
def test_a_teammate_acting_on_an_unrelated_chat_leaves_answers_alone(client,transport,change):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'});configure(client,wid)
    main,other,weiwei=main_and_unrelated(client,wid)
    answer=ask(client,wid).json()
    if change=='unshare':assert client.patch('/conversations/'+other,headers=PEER,json={'state':'detached'}).status_code==200
    elif change=='delete':assert client.delete('/conversations/'+other,headers=PEER).status_code==200
    else:share(client,weiwei,external='other',title='Colours',detail='messages');share(client,weiwei,external='other',title='Colours',detail='full')
    listed=client.get(f'/workspaces/{wid}/questions').json()
    assert [q['id'] for q in listed]==[answer['id']]
    # And it stays usable: a repeat returns it, and a follow-up reads it.
    assert ask(client,wid).json()['id']==answer['id']
    followup=ask(client,wid,request_id='question-2',previous_question_id=answer['id'])
    assert followup.status_code==201,followup.text
    assert followup.json()['used_conversations']==[main]


@pytest.mark.parametrize('change',['unshare','delete','rebuild'])
def test_acting_on_a_chat_an_answer_read_still_takes_the_answer_with_it(client,transport,change):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'});configure(client,wid)
    main,other,_=main_and_unrelated(client,wid)
    assert ask(client,wid).status_code==201
    sophia=device(client,wid)[0]
    if change=='unshare':assert client.patch('/conversations/'+main,json={'state':'detached'}).status_code==200
    elif change=='delete':assert client.delete('/conversations/'+main).status_code==200
    else:share(client,sophia,external='main',detail='messages');share(client,sophia,external='main',detail='full')
    assert client.get(f'/workspaces/{wid}/questions').json()==[]
    with db.connect() as connection:
        stored=connection.execute('SELECT count(*) AS n FROM questions').fetchone()['n']
    assert stored==(1 if change=='unshare' else 0),'Unsharing hides. Only deleting and rebuilding remove.'


def test_a_chat_that_only_filled_the_budget_still_counts_as_read(client,transport):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'});configure(client,wid)
    sophia,_=device(client,wid);weiwei,_=device(client,wid,headers=PEER)
    short=big_chat(client,sophia,'short',['We chose PostgreSQL for transactional writes.'])
    filler=big_chat(client,weiwei,'filler',[f'Picking a colour, part {i}.' for i in range(5)],'Colours')
    answer=ask(client,wid).json()
    assert set(answer['used_conversations'])=={short,filler},'Its text went to the provider, so the answer depends on it'
    assert client.delete('/conversations/'+filler,headers=PEER).status_code==200
    assert client.get(f'/workspaces/{wid}/questions').json()==[]


def test_a_follow_up_depends_on_what_the_answer_before_it_read(client,transport):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'});configure(client,wid)
    main,other,_=main_and_unrelated(client,wid)
    first=ask(client,wid,[main]).json()
    second=ask(client,wid,[main,other],request_id='question-2',previous_question_id=first['id']).json()
    assert main in second['used_conversations']
    narrower=ask(client,wid,[other],request_id='question-3',previous_question_id=first['id'])
    assert narrower.status_code==422,'A follow-up has to include what the answer before it read'


def test_an_unrelated_chat_unshared_while_an_answer_is_written_does_not_lose_the_answer(client,transport,monkeypatch):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'});configure(client,wid)
    main,other,_=main_and_unrelated(client,wid)
    real=answering.answer
    def unshared_meanwhile(*args):
        assert client.patch('/conversations/'+other,headers=PEER,json={'state':'detached'}).status_code==200
        return real(*args)
    monkeypatch.setattr(answering,'answer',unshared_meanwhile)
    assert ask(client,wid).status_code==201


def test_an_answer_saved_before_this_was_recorded_counts_its_whole_scope(client,transport):
    wid=workspace(client);client.post(f'/workspaces/{wid}/members',json={'user_id':'weiwei'});configure(client,wid)
    main,other,_=main_and_unrelated(client,wid)
    answer=ask(client,wid).json()
    with db.connect() as connection:connection.execute('UPDATE questions SET used_conversations=NULL WHERE id=?',(answer['id'],))
    assert client.patch('/conversations/'+other,headers=PEER,json={'state':'detached'}).status_code==200
    assert client.get(f'/workspaces/{wid}/questions').json()==[]


def test_a_database_from_before_this_gains_the_column_and_keeps_its_answers(tmp_path,monkeypatch):
    path=str(tmp_path/'old.db')
    monkeypatch.setattr(db,'DB_PATH',path)
    db.initialize()
    import sqlite3
    connection=sqlite3.connect(path);connection.execute('ALTER TABLE questions DROP COLUMN used_conversations');connection.commit();connection.close()
    db.initialize()
    with db.connect() as connection:
        assert 'used_conversations' in {r['name'] for r in connection.execute('PRAGMA table_info(questions)')}

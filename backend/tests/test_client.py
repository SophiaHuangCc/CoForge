import importlib.util
import io
import json
from pathlib import Path
import pytest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'clients'))

spec=importlib.util.spec_from_file_location('context_agent',Path(__file__).resolve().parents[2]/'clients/context_agent.py')
client_module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(client_module)


def test_client_requires_credentials_and_safe_transport(monkeypatch):
    monkeypatch.delenv('CONTEXT_AGENT_TOKEN',raising=False)
    with pytest.raises(client_module.ClientError):client_module.Client()
    for url in ['http://remote.example','https://user:secret@example.com','file:///tmp/test','https://example.com/?token=x']:
        with pytest.raises(client_module.ClientError):client_module.Client(url,'secret')
    assert client_module.Client('http://127.0.0.1:8010','secret').base_url=='http://127.0.0.1:8010'


def test_hook_deduplicates_completed_assistant_text_and_ignores_other_content(tmp_path,monkeypatch):
    project=tmp_path/'project';project.mkdir();transcripts=tmp_path/'transcripts';transcripts.mkdir()
    path=transcripts/'session.jsonl'
    path.write_text('\n'.join([json.dumps({'type':'user','message':{'content':'Private user prompt'}}),json.dumps({'type':'assistant','uuid':'turn-7','message':{'content':[{'type':'text','text':'Decision: Keep sources.'},{'type':'tool_use','input':{'secret':'not shared'}}]}})]))
    monkeypatch.setenv('CONTEXT_PROJECT_ROOT',str(project));monkeypatch.setenv('CONTEXT_TRANSCRIPT_ROOT',str(transcripts))
    event={'hook_event_name':'Stop','session_id':'session-1','cwd':str(project),'transcript_path':str(path)}
    class Fake:
        def publish(self,*args):return args
    def send(e):
        monkeypatch.setattr('sys.stdin',io.StringIO(json.dumps(e)))
        return client_module.claude_hook(Fake())
    result=send(event)
    assert result[0]=='session-1' and result[1]=='session-1:turn-7'
    assert result[3]=='Decision: Keep sources.' and result==send(event)
    assert send({**event,'cwd':str(tmp_path/'unrelated')})['skipped']
    assert send({**event,'stop_hook_active':True})['skipped']
    assert send({**event,'hook_event_name':'UserPromptSubmit'})['skipped']


def test_hook_rejects_unapproved_transcript_path(tmp_path,monkeypatch):
    monkeypatch.setenv('CONTEXT_PROJECT_ROOT',str(tmp_path));monkeypatch.setenv('CONTEXT_TRANSCRIPT_ROOT',str(tmp_path/'allowed'))
    secret=tmp_path/'private.txt';secret.write_text('Do not upload')
    monkeypatch.setattr('sys.stdin',io.StringIO(json.dumps({'hook_event_name':'Stop','session_id':'s','cwd':str(tmp_path),'transcript_path':str(secret)})))
    with pytest.raises(client_module.ClientError):client_module.claude_hook(object())

def test_private_outbox_survives_outage_and_retries_same_payload(tmp_path,monkeypatch):
    monkeypatch.setenv('CONTEXT_OUTBOX_DIR',str(tmp_path/'outbox'))
    client=client_module.Client('http://127.0.0.1:8010','one-secret')
    def unavailable(*args):raise client_module.ClientError('Server unavailable')
    monkeypatch.setattr(client,'request',unavailable)
    with pytest.raises(client_module.ClientError):client.publish('t','turn-1','Task','Decision: Keep evidence.')
    entries=list((tmp_path/'outbox').rglob('*.json'));assert len(entries)==1
    assert 'one-secret' not in entries[0].read_text()
    assert entries[0].stat().st_mode & 0o777 == 0o600
    with pytest.raises(client_module.ClientError):client.publish('t','turn-1','Task','Changed content')
    sent=[]
    monkeypatch.setattr(client,'request',lambda method,path,payload:sent.append(payload) or {'id':'ack','duplicate':False})
    assert client.flush()['delivered']==1
    assert len(sent)==1 and sent[0]['update_id']=='turn-1'
    assert list((tmp_path/'outbox').rglob('*.json'))==[]


def test_outbox_never_crosses_credential_or_endpoint_scopes(tmp_path,monkeypatch):
    monkeypatch.setenv('CONTEXT_OUTBOX_DIR',str(tmp_path/'outbox'))
    first=client_module.Client('http://127.0.0.1:8010','first-token')
    monkeypatch.setattr(first,'request',lambda *args:(_ for _ in ()).throw(client_module.ClientError('Offline')))
    with pytest.raises(client_module.ClientError):first.publish('t','u','Task','Private project content')
    for url,token in [('http://127.0.0.1:8010','different-token'),('http://localhost:8010','first-token')]:
        other=client_module.Client(url,token)
        monkeypatch.setattr(other,'request',lambda *args:pytest.fail('Must not send another scope’s queued updates'))
        assert other.flush()['delivered']==0
    assert len(list((tmp_path/'outbox').rglob('*.json')))==1

def test_outbox_allows_repeated_turn_numbers_in_different_threads(tmp_path,monkeypatch):
    monkeypatch.setenv('CONTEXT_OUTBOX_DIR',str(tmp_path/'outbox'))
    client=client_module.Client('http://127.0.0.1:8010','secret')
    monkeypatch.setattr(client,'request',lambda *args:(_ for _ in ()).throw(client_module.ClientError('Offline')))
    for thread in ['task-one','task-two']:
        with pytest.raises(client_module.ClientError):client.publish(thread,'turn-1','Task','Decision: Keep evidence.')
    assert len(list((tmp_path/'outbox').rglob('*.json')))==2

def test_invalid_reports_do_not_poison_private_outbox(tmp_path,monkeypatch):
    monkeypatch.setenv('CONTEXT_OUTBOX_DIR',str(tmp_path/'outbox'))
    client=client_module.Client('http://127.0.0.1:8010','secret')
    for thread,content in [('', 'Valid'),('task',' '),('task','x'*100001)]:
        with pytest.raises(client_module.ClientError):client.publish(thread,'u','Task',content)
    assert list(tmp_path.rglob('*.json'))==[]

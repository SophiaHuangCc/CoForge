import http.server
import importlib.util
import io
import json
from pathlib import Path
import pytest
import sys
import threading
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


class Stub(http.server.BaseHTTPRequestHandler):
    # Simulated HTTP: what a tunnel or a dying proxy can answer.
    def log_message(self,*args):pass
    def do_GET(self):
        if self.path != '/agent/history/export':
            self.send_error(404)
            return
        status, headers, body = self.server.export_response
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def answer(self,status,body,length=None):
        self.send_response(status);self.send_header('Content-Length',str(len(body) if length is None else length));self.end_headers();self.wfile.write(body);self.wfile.flush()
    def do_POST(self):
        mode=self.server.mode
        if mode=='cut':self.answer(200,b'{"state"',100);self.connection.close()
        elif mode=='html':self.answer(200,b'<html>tunnel page</html>')
        elif mode=='binary':self.answer(200,b'\xff\xfe\x00')
        elif mode=='nested':self.answer(200,b'['*200000)
        elif mode=='reset':self.connection.close()
        elif mode=='ok':self.answer(200,b'{"state":"watching"}')
        elif mode=='own404':self.answer(404,b'{"detail":"This conversation is not shared from your account in this project."}')
        elif mode=='proxy404':self.answer(404,b'<html>Not Found</html>')
        elif mode=='cut404':self.answer(404,b'{"detail"',100);self.connection.close()
        elif mode=='list422':self.answer(422,b'{"detail":[{"msg":"bad"}]}')
        elif mode=='list404':self.answer(404,b'[1,2]')


@pytest.fixture
def stub():
    server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Stub)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    yield server
    server.shutdown();server.server_close()


def test_download_handles_chunked_export_with_origin_byte_count(stub, tmp_path, monkeypatch):
    monkeypatch.setenv('COFORGE_HOME', str(tmp_path))
    stub.export_response = (200, {
        'Content-Type': 'text/plain', 'Transfer-Encoding': 'chunked', 'X-CoForge-Export-Bytes': '13',
    }, b'7\r\nshared \r\n6\r\nchats.\r\n0\r\n\r\n')
    client = client_module.Client(f'http://127.0.0.1:{stub.server_address[1]}', 'synthetic-token')
    result = client.download_project_context()
    assert result['bytes'] == 13
    assert Path(result['path']).read_bytes() == b'shared chats.'


@pytest.mark.parametrize('status,headers,body', [
    (200, {'Content-Type': 'text/plain', 'Content-Length': '90000'}, b'This snapshot was interrupted.'),
    (200, {'Content-Type': 'text/html', 'Content-Length': '7'}, b'<html/>'),
    (200, {'Content-Length': '7'}, b'unknown'),
    (200, {'Content-Type': 'text/plain'}, b'unknown length'),
    (200, {'Content-Type': 'text/plain', 'Content-Length': '4', 'X-CoForge-Export-Bytes': '5'}, b'only'),
    (200, {'Content-Type': 'text/plain', 'X-CoForge-Export-Bytes': 'oops'}, b'invalid length'),
    (200, {'Content-Type': 'text/plain', 'Transfer-Encoding': 'chunked', 'X-CoForge-Export-Bytes': '8'},
     b'4\r\nonly\r\n0\r\n\r\n'),
    (200, {'Content-Type': 'text/plain', 'Transfer-Encoding': 'chunked', 'X-CoForge-Export-Bytes': '4'},
     b'4\r\nonly\r\n'),
    (200, {'Content-Type': 'text/plain', 'Content-Length': 'oops'}, b'unknown length'),
    (200, {'Content-Type': 'text/plain', 'Content-Length': '0'}, b''),
    (206, {'Content-Type': 'text/plain', 'Content-Length': '4', 'Content-Range': 'bytes 0-3/20'}, b'only'),
    (200, {'Content-Type': 'text/plain', 'Content-Length': '4', 'Content-Range': 'bytes 0-3/20'}, b'only'),
])
def test_interrupted_or_invalid_download_leaves_prior_snapshot_intact(stub, tmp_path, monkeypatch, status, headers, body):
    monkeypatch.setenv('COFORGE_HOME', str(tmp_path))
    directory = tmp_path / 'downloads'
    directory.mkdir(mode=0o700)
    previous = directory / 'earlier.txt'
    previous.write_bytes(b'Previous complete snapshot.')
    stub.export_response = (status, headers, body)
    client = client_module.Client(f'http://127.0.0.1:{stub.server_address[1]}', 'synthetic-token')
    with pytest.raises(client_module.ClientError):
        client.download_project_context()
    assert list(directory.iterdir()) == [previous]
    assert previous.read_bytes() == b'Previous complete snapshot.'


@pytest.mark.parametrize('mode',['cut','html','binary','nested','reset'])
def test_an_unusable_answer_becomes_the_retry_safe_client_error(stub,mode):
    stub.mode=mode
    client=client_module.Client(f'http://127.0.0.1:{stub.server_address[1]}','secret')
    with pytest.raises(client_module.ClientError) as caught:client.request('POST','/sync/conversations/c/heartbeat',{})
    assert caught.value.status is None and 'SAME update ID' in str(caught.value)


def test_a_good_answer_is_still_returned(stub):
    stub.mode='ok'
    assert client_module.Client(f'http://127.0.0.1:{stub.server_address[1]}','secret').request('POST','/x',{})=={'state':'watching'}


@pytest.mark.parametrize('mode,detail',[('own404','This conversation is not shared from your account in this project.'),('proxy404','Request rejected'),('cut404','Request rejected'),('list404','Request rejected'),('list422',[{'msg':'bad'}])])
def test_a_rejection_keeps_both_its_status_and_its_detail(stub,mode,detail):
    stub.mode=mode
    client=client_module.Client(f'http://127.0.0.1:{stub.server_address[1]}','secret')
    with pytest.raises(client_module.ClientError) as caught:client.request('POST','/x',{})
    assert caught.value.status==int(mode[-3:]) and caught.value.detail==detail


def test_printable_removes_terminal_controls_and_keeps_ordinary_text():
    assert client_module.printable('a\x1b[31mb\x07c\rd\x9be\u202ef\u2028g')=='a[31mbcde'+'fg'
    assert client_module.printable('line one\nline two · 日本語 🙂')=='line one\nline two · 日本語 🙂'
    assert client_module.printable(ValueError('half \ud83d'))=='half ?'

import importlib.util
import json
from pathlib import Path
import sys
import pytest
from test_workflow import client, workspace

CLIENTS=Path(__file__).resolve().parents[2]/'clients'
sys.path.insert(0,str(CLIENTS))
spec=importlib.util.spec_from_file_location('context_mcp',CLIENTS/'context_mcp.py')
mcp=importlib.util.module_from_spec(spec);spec.loader.exec_module(mcp)

class FakeClient:
    def request(self,method,path,payload=None,timeout=None):return {'method':method,'path':path}
    def publish(self,*args):return {'published':args}

def call(server,method,params=None,id=1):return server.dispatch({'jsonrpc':'2.0','id':id,'method':method,'params':params or {}})
def ready():
    server=mcp.Server(FakeClient())
    assert call(server,'initialize',{'protocolVersion':'2025-11-25'})['result']['protocolVersion']=='2025-11-25'
    assert server.dispatch({'jsonrpc':'2.0','method':'notifications/initialized'}) is None
    return server

def test_mcp_lifecycle_and_tool_discovery():
    server=mcp.Server(FakeClient())
    assert call(server,'tools/list')['error']['code']==-32002
    server=ready();names=[t['name'] for t in call(server,'tools/list')['result']['tools']]
    assert names==ALL_TOOLS
    assert call(server,'server/discover')['error']['code']==-32601
    assert call(server,'ping')['result']=={}

def test_mcp_publish_context_and_validation():
    server=ready()
    result=call(server,'tools/call',{'name':'publish_update','arguments':{'thread_id':'t','update_id':'u','title':'x','content':'Decision: Keep evidence.'}})['result']
    assert result['isError'] is False and 'Keep evidence' in result['content'][0]['text']
    result=call(server,'tools/call',{'name':'get_coforge_context','arguments':{'query':'source evidence'}})['result']
    assert 'source+evidence' in result['content'][0]['text']
    assert call(server,'tools/call',{'name':'publish_update','arguments':{'content':'x'}})['error']['code']==-32602
    assert call(server,'tools/call',{'name':'get_coforge_context','arguments':{'query':'x','workspace_id':'other'}})['error']['code']==-32602
    assert call(server,'tools/call',{'name':'unknown'})['error']['code']==-32602
    assert server.dispatch([])['error']['code']==-32600

def test_mcp_surfaces_credential_failure_as_tool_error():
    class Rejected(FakeClient):
        def request(self,*args):raise mcp.ClientError('Credential revoked')
    server=ready();server.client=Rejected()
    result=call(server,'tools/call',{'name':'check_connection'})['result']
    assert result['isError'] is True and 'revoked' in result['content'][0]['text']

def test_stdio_process_emits_only_protocol_messages():
    import os,socket,subprocess
    with socket.socket() as probe:  # Nothing answers here, so listing the tools can't reach a server on the default port.
        probe.bind(('127.0.0.1',0));nobody=f'http://127.0.0.1:{probe.getsockname()[1]}'
    messages=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-11-25','capabilities':{},'clientInfo':{'name':'test','version':'1'}}},{'jsonrpc':'2.0','method':'notifications/initialized'},{'jsonrpc':'2.0','id':2,'method':'tools/list'},{'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'publish_update','arguments':{}}}]
    result=subprocess.run([sys.executable,str(CLIENTS/'context_mcp.py')],input='\n'.join(json.dumps(m) for m in messages)+'\n',text=True,capture_output=True,env={**os.environ,'CONTEXT_API_URL':nobody,'CONTEXT_AGENT_TOKEN':'private-test-credential'},timeout=5)
    responses=[json.loads(line) for line in result.stdout.splitlines()]
    assert result.returncode==0 and len(responses)==3
    assert responses[0]['result']['protocolVersion']=='2025-11-25'
    assert [tool['name'] for tool in responses[1]['result']['tools']]==ALL_TOOLS
    assert responses[2]['error']['code']==-32602
    assert 'private-test-credential' not in result.stdout+result.stderr


def test_history_tools_map_to_scoped_read_routes():
    server=ready()
    def run(name,**arguments):
        result=call(server,'tools/call',{'name':name,'arguments':arguments})['result']
        assert result['isError'] is False
        return json.loads(result['content'][0]['text'])
    assert run('list_shared_conversations',query='auth')['path']=='/agent/conversations?q=auth'
    assert run('get_conversation_summary',conversation_id='c 1')['path']=='/agent/conversations/c%201/summary'
    read=run('read_conversation',conversation_id='c1',around_ordinal=12,limit=5,tail=False)['path']
    assert read.startswith('/agent/conversations/c1/events?') and 'around=12' in read and 'limit=5' in read and 'tail=false' in read
    assert run('get_conversation_event',conversation_id='c1',ordinal=3)['path']=='/agent/conversations/c1/events/3'
    assert 'q=why+sqlite' in run('search_shared_history',query='why sqlite')['path']

def test_history_tools_reject_bad_arguments_and_offer_no_way_to_share_local_chats():
    server=ready()
    for arguments in [{'workspace_id':'another'}, {'path':'/tmp/another-file'}]:
        assert call(server,'tools/call',{'name':'download_project_context','arguments':arguments})['error']['code']==-32602
    for arguments in [{'conversation_id':'c','limit':'many'},{'conversation_id':'c','limit':True},{'conversation_id':'c','limit':1000},{'conversation_id':'c','kinds':'secrets'},{}]:
        assert call(server,'tools/call',{'name':'read_conversation','arguments':arguments})['error']['code']==-32602
    assert call(server,'tools/call',{'name':'publish_conversation_summary','arguments':{'conversation_id':'c','summary':'text'}})['error']['code']==-32602
    names=' '.join(t['name'] for t in call(server,'tools/list')['result']['tools'])
    assert 'share_' not in names and 'local' not in names and 'file' not in names


def test_publish_summary_passes_through_the_last_event_the_assistant_read():
    sent=[]
    class Recording(FakeClient):
        def request(self,method,path,payload=None,timeout=None):
            if path == '/agent/check':return {'history_read_only': False}
            sent.append((method,path,payload));return {'ok':True}
    server=ready();server.client=Recording()
    summary={'overview':'o','status':'s'}
    publish=lambda **extra:call(server,'tools/call',{'name':'publish_conversation_summary','arguments':{'conversation_id':'c 1','summary':summary,**extra}})
    assert publish(through_ordinal=42)['result']['isError'] is False
    assert sent[-1]==('POST','/agent/conversations/c%201/summary',{'summary':summary,'model':None,'through_ordinal':42})
    assert publish(model='m')['result']['isError'] is False
    assert sent[-1][2]=={'summary':summary,'model':'m'}  # Left out, not null, so "read to the end" stays the server's call.
    for bad in ['12',True,1.5,0,-1]:
        assert publish(through_ordinal=bad)['error']['code']==-32602
    assert len(sent)==2


def test_publish_summary_tool_describes_through_ordinal():
    tool=next(t for t in call(ready(),'tools/list')['result']['tools'] if t['name']=='publish_conversation_summary')
    assert tool['inputSchema']['properties']['through_ordinal']['type']=='integer'
    assert 'through_ordinal' in tool['description'] and 'through_ordinal' not in tool['inputSchema']['required']


def test_the_search_tool_says_how_many_words_it_checks():
    import context_mcp
    tool = next(t for t in context_mcp.TOOLS if t['name'] == 'search_shared_history')
    assert 'first six words' in tool['description'] and 'Every word' not in tool['description']


def tool_names(server):return [t['name'] for t in call(server,'tools/list')['result']['tools']]
ALL_TOOLS=['download_project_context','list_shared_conversations','get_conversation_summary','read_conversation','get_conversation_event','search_shared_history','publish_conversation_summary','check_connection','get_coforge_context','publish_update']
WITHOUT_LEGACY=[name for name in ALL_TOOLS if name not in ('get_coforge_context','publish_update')]


class CheckingClient(FakeClient):
    def __init__(self,answer):self.answer=answer;self.checks=[]
    def request(self,method,path,payload=None,timeout=None):
        self.checks.append((method,path,timeout))
        if isinstance(self.answer,Exception):raise self.answer
        return self.answer


@pytest.mark.parametrize('answer,expected',[
    ({'can_read_context':False},WITHOUT_LEGACY),
    ({'can_read_context':True},ALL_TOOLS),
    ({'status':'connected'},ALL_TOOLS),  # A server that doesn't say.
    ([1,2],ALL_TOOLS),  # A tunnel's idea of an answer.
    (mcp.ClientError('HTTP 401: Credential is invalid or revoked',401),ALL_TOOLS),
    (mcp.ClientError('Cannot reach CoForge.'),ALL_TOOLS)])
def test_the_legacy_tools_are_listed_only_for_a_credential_with_their_scope(answer,expected):
    server=ready();server.client=CheckingClient(answer)
    assert tool_names(server)==expected
    assert tool_names(server)==expected
    assert server.client.checks==[('POST','/agent/check',mcp.CHECK_SECONDS)],'Asked once per process, failed or not'


def test_the_legacy_tool_descriptions_do_not_promise_a_team_workflow():
    described={t['name']:t['description'] for t in mcp.TOOLS}
    for name in ('publish_update','get_coforge_context'):
        assert described[name].startswith('Legacy.')
    assert 'does not show' in described['publish_update'] and 'humans must confirm' not in described['publish_update'] and 'extractor' not in described['publish_update']


def test_the_list_tool_promises_only_what_its_query_matches():
    description=next(t for t in mcp.TOOLS if t['name']=='list_shared_conversations')['description']
    assert 'its tool (Codex or Claude Code)' in description and 'Filter by name' not in description


class Wire:
    # The adapter's client, over the real routes.
    def __init__(self,test_client,token):self.test_client,self.auth=test_client,{'Authorization':'Bearer '+token}
    def request(self,method,path,payload=None,timeout=None):
        response=self.test_client.request(method,path,json=payload,headers=self.auth)
        if response.status_code>=400:raise mcp.ClientError(f"HTTP {response.status_code}: {response.json()['detail']}",response.status_code)
        return response.json()
    def publish(self,thread_id,update_id,title,content):
        return self.request('POST','/agent/updates',{'thread_id':thread_id,'update_id':update_id,'title':title,'content':content})


def connected(client,**scopes):
    wid=workspace(client)
    token=client.post(f'/workspaces/{wid}/connections',json={'name':'Laptop','provider':'Test',**scopes}).json()['token']
    server=ready();server.client=Wire(client,token)
    return server


def test_a_website_credential_is_not_offered_the_legacy_tools_and_cannot_use_them(client):
    server=connected(client,read_context=False,can_capture=True,can_read_history=True)
    assert tool_names(server)==WITHOUT_LEGACY
    result=call(server,'tools/call',{'name':'publish_update','arguments':{'thread_id':'t','update_id':'u','title':'x','content':'Decision: Keep evidence.'}})['result']
    assert result['isError'] is True and 'HTTP 403' in result['content'][0]['text'] and 'read_context' in result['content'][0]['text']
    assert call(server,'tools/call',{'name':'get_coforge_context','arguments':{}})['result']['isError'] is True


def test_a_legacy_credential_keeps_the_legacy_tools(client):
    server=connected(client,read_context=True)
    assert tool_names(server)==ALL_TOOLS
    result=call(server,'tools/call',{'name':'publish_update','arguments':{'thread_id':'t','update_id':'u','title':'x','content':'Decision: Keep evidence.'}})['result']
    assert result['isError'] is False and json.loads(result['content'][0]['text'])['duplicate'] is False
    assert call(server,'tools/call',{'name':'get_coforge_context','arguments':{}})['result']['isError'] is False


def test_the_adapter_finds_its_sibling_when_python_ignores_the_script_folder():
    import os,subprocess
    message={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-11-25'}}
    result=subprocess.run([sys.executable,'-I',str(CLIENTS/'context_mcp.py')],input=json.dumps(message)+'\n',text=True,capture_output=True,env={**os.environ,'CONTEXT_AGENT_TOKEN':'private-test-credential'},timeout=10)
    assert result.returncode==0,result.stderr
    assert json.loads(result.stdout)['result']['protocolVersion']=='2025-11-25'

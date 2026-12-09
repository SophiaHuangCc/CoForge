import importlib.util
import json
from pathlib import Path
import sys

CLIENTS=Path(__file__).resolve().parents[2]/'clients'
sys.path.insert(0,str(CLIENTS))
spec=importlib.util.spec_from_file_location('context_mcp',CLIENTS/'context_mcp.py')
mcp=importlib.util.module_from_spec(spec);spec.loader.exec_module(mcp)

class FakeClient:
    def request(self,method,path):return {'method':method,'path':path}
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
    assert names==['check_connection','get_cotaste_context','publish_update']
    assert call(server,'server/discover')['error']['code']==-32601
    assert call(server,'ping')['result']=={}

def test_mcp_publish_context_and_validation():
    server=ready()
    result=call(server,'tools/call',{'name':'publish_update','arguments':{'thread_id':'t','update_id':'u','title':'x','content':'Decision: Keep evidence.'}})['result']
    assert result['isError'] is False and 'Keep evidence' in result['content'][0]['text']
    result=call(server,'tools/call',{'name':'get_cotaste_context','arguments':{'query':'source evidence'}})['result']
    assert 'source+evidence' in result['content'][0]['text']
    assert call(server,'tools/call',{'name':'publish_update','arguments':{'content':'x'}})['error']['code']==-32602
    assert call(server,'tools/call',{'name':'get_cotaste_context','arguments':{'query':'x','workspace_id':'other'}})['error']['code']==-32602
    assert call(server,'tools/call',{'name':'unknown'})['error']['code']==-32602
    assert server.dispatch([])['error']['code']==-32600

def test_mcp_surfaces_credential_failure_as_tool_error():
    class Rejected(FakeClient):
        def request(self,*args):raise mcp.ClientError('Credential revoked')
    server=ready();server.client=Rejected()
    result=call(server,'tools/call',{'name':'check_connection'})['result']
    assert result['isError'] is True and 'revoked' in result['content'][0]['text']

def test_stdio_process_emits_only_protocol_messages():
    import os,subprocess
    messages=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-11-25','capabilities':{},'clientInfo':{'name':'test','version':'1'}}},{'jsonrpc':'2.0','method':'notifications/initialized'},{'jsonrpc':'2.0','id':2,'method':'tools/list'},{'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'publish_update','arguments':{}}}]
    result=subprocess.run([sys.executable,str(CLIENTS/'context_mcp.py')],input='\n'.join(json.dumps(m) for m in messages)+'\n',text=True,capture_output=True,env={**os.environ,'CONTEXT_AGENT_TOKEN':'private-test-credential'},timeout=5)
    responses=[json.loads(line) for line in result.stdout.splitlines()]
    assert result.returncode==0 and len(responses)==3
    assert responses[0]['result']['protocolVersion']=='2025-11-25'
    assert len(responses[1]['result']['tools'])==3
    assert responses[2]['error']['code']==-32602
    assert 'private-test-credential' not in result.stdout+result.stderr

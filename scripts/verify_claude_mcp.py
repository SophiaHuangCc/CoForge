#!/usr/bin/env python3
"""Verify installed Claude Code can discover this MCP adapter without a model call.

Uses an isolated temporary Claude config and a scoped synthetic-project credential.
Does not change the user's actual Claude configuration or run a coding agent.
"""
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from smoke_collaboration import request

ROOT=Path(__file__).resolve().parents[1]


def main():
    binary=shutil.which('claude') or str(Path.home()/'.local/bin/claude')
    if not Path(binary).is_file():raise SystemExit('Claude Code is not installed; compatibility remains unverified.')
    live=json.loads((ROOT/'docs/evidence/live-collaboration.json').read_text())
    workspace=live['workspace_id']
    agent=request(f'/workspaces/{workspace}/connections','POST',{'name':'Claude Code protocol check · synthetic','provider':'Claude Code MCP compatibility check','read_context':False})
    try:
        with tempfile.TemporaryDirectory(prefix='shared-context-claude-check-') as temporary:
            config=Path(temporary)/'config';config.mkdir()
            environment={**os.environ,'CLAUDE_CONFIG_DIR':str(config),'CONTEXT_AGENT_TOKEN':agent['token'],'CONTEXT_API_URL':'http://127.0.0.1:8010'}
            version=subprocess.run([binary,'--version'],env=environment,cwd=temporary,capture_output=True,text=True,timeout=15)
            server={'type':'stdio','command':sys.executable,'args':[str(ROOT/'clients/context_mcp.py')],'env':{'CONTEXT_API_URL':'http://127.0.0.1:8010','CONTEXT_AGENT_TOKEN':'${CONTEXT_AGENT_TOKEN}'}}
            added=subprocess.run([binary,'mcp','add-json','--scope','user','shared-context-check',json.dumps(server)],env=environment,cwd=temporary,capture_output=True,text=True,timeout=20)
            if added.returncode:raise RuntimeError(added.stderr.replace(agent['token'],'[REDACTED]'))
            checked=subprocess.run([binary,'mcp','get','shared-context-check'],env=environment,cwd=temporary,capture_output=True,text=True,timeout=30)
            output=(checked.stdout+'\n'+checked.stderr).replace(agent['token'],'[REDACTED]')
            connected=checked.returncode==0 and bool(re.search(r'^\s*Status:\s*(?:[✓✔]\s*)?Connected\s*$',output,re.M))
            result={'generated_at_utc':datetime.now(timezone.utc).isoformat(),'provider':version.stdout.strip(),'connected':connected,'configuration':'isolated temporary user scope; deleted after check','real_user_configuration_changed':False,'model_invoked':False,'credential_recorded':False,'note':'Protocol handshake/tool discovery only. Automatic turn publishing and a real model tool call are not established.'}
            (ROOT/'docs/evidence/claude-mcp-compatibility.json').write_text(json.dumps(result,indent=2)+'\n')
            print(json.dumps(result,indent=2))
            if not connected:
                print(output[:3000]);return 1
    finally:
        request('/connections/'+agent['id'],'PATCH',{'state':'paused'})
    return 0

if __name__=='__main__':sys.exit(main())

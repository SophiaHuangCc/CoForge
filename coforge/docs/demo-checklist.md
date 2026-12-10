# Demo script

About six minutes. All content in this demo is synthetic and labeled that way. Do not present it as real teammate activity.

## Before you start

After any rehearsal, start clean, because kept data brings back whatever the rehearsal deleted, unshared or paused:

```bash
python3 scripts/demo.py down --reset
```

If it prints `Left alone: PID ...`, an older version of the script started those processes. This version won't stop them, though `--reset` still deletes the data. Check each with `ps -p <PID>` and stop it with `kill <PID>`, or `up` will say the port is in use.

Then, from the repository's top folder (the first time, run `bash scripts/setup.sh` before this):

```bash
python3 scripts/demo.py up
```

It starts a team server with real accounts, two "computers" (separate home directories under `.demo/`), and a connector for each. If a demo chat is missing, unshared or paused, `up` says so and repeats the reset. Open two browser windows, because each keeps its own sign-in:

| Window | Email | Password |
|---|---|---|
| Sophia | `sophia@demo.coforge` | `demo-password-only` |
| Weiwei | `weiwei@demo.coforge` | `demo-password-only` |

Check that the [address](http://127.0.0.1:8010) loads and both conversations say *Syncing live*.

If the demo was already running when the code changed, restart it. The server and the connectors must restart together, and the website needs a new build. Each `&&` stops at a failure, so a failed build never starts the demo on the old website:

```bash
python3 scripts/demo.py down && npm run build --prefix frontend && python3 scripts/demo.py up
```

If that stops with `command not found: npm`, you need Node on your PATH. On the Mac this was built on, the Node that comes with the Codex app is at `~/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin`. That path is only for machines that have it. It holds `node` but no `npm`, so this runs the two build steps directly:

```bash
export PATH="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin:$PATH"
python3 scripts/demo.py down && (cd frontend && node node_modules/typescript/bin/tsc --noEmit && node node_modules/vite/bin/vite.js build) && python3 scripts/demo.py up
```

Anywhere else, install Node 22.

## The walkthrough

**1. The problem (20 seconds).** Useful decisions sit inside each person's AI chats. Teammates see the code, not the reasoning.

**2. Choosing what to share (45 seconds).** In a terminal, show Weiwei's computer:

```bash
HOME="$PWD/.demo/computers/weiwei-macbook" python3 clients/coforge.py list
```

Point out that it lists chats on that computer and uploads nothing, and that `share` shows a preview and asks first. Sophia's computer has its own list and cannot see these files.

**3. Summary first (1 minute).** As Sophia, open **Sync design · synthetic demo**. Show the activity digest: what was asked, files, commands. Point out that `API_TOKEN=[REDACTED]` was redacted before leaving the laptop.

**4. Full history (45 seconds).** Open **Full history**. Expand a tool step to show its input and output. Filter to *Tools*, then *Messages*.

**5. It stays in sync (45 seconds).** Keep Sophia's history open, and run:

```bash
python3 scripts/demo.py continue
```

The new turn appears for Sophia within a few seconds, highlighted, with nothing refreshed. Run `python3 scripts/demo.py sophia` to show the other direction in Weiwei's window.

**6. Their own assistant (1 minute).** Give an assistant the shared history without changing anyone's real settings, from the repository's top folder:

```bash
codex exec --ephemeral --skip-git-repo-check -s read-only -c 'mcp_servers.coforge.command="python3"' -c "mcp_servers.coforge.args=[\"$PWD/clients/context_mcp.py\"]" -c "mcp_servers.coforge.env={HOME=\"$PWD/.demo/computers/weiwei-macbook\"}" -c 'mcp_servers.coforge.tools.publish_conversation_summary.approval_mode="approve"' 'Use the CoForge tools to find out what my teammate Sophia decided about how teammates sign in, and who actually decided it. Cite event numbers.'
```

If `codex` is not on your PATH, it may be inside the ChatGPT app: `/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex`. Claude Code works through `--mcp-config`, once `claude` is logged in. Its lines allow every CoForge tool listed for this credential, where the Codex lines approve only the one tool that writes. `python3 scripts/demo.py status` prints all four commands in full with the right paths, two for Codex and two for Claude Code, using the ChatGPT app's `codex` if that is the only one. Don't use `coforge.py mcp-setup` for the demo: what it prints changes your own assistant's settings, and those would read your own `~/.coforge`.

The last setting is there because `codex exec` has nobody to ask, so it refuses any tool that writes unless that tool is approved. It approves this one tool for this one command.

Each of those is one run with no memory of the last, so a second run publishes the summary. The single quotes around the prompt matter, because the prompt holds double quotes:

```bash
codex exec --ephemeral --skip-git-repo-check -s read-only -c 'mcp_servers.coforge.command="python3"' -c "mcp_servers.coforge.args=[\"$PWD/clients/context_mcp.py\"]" -c "mcp_servers.coforge.env={HOME=\"$PWD/.demo/computers/weiwei-macbook\"}" -c 'mcp_servers.coforge.tools.publish_conversation_summary.approval_mode="approve"' 'Summarize "Sync design" from CoForge and publish the summary.'
```

Within a few seconds it appears in Sophia's window. The assistant is told to count a decision only if a person agreed, and to label who said each item. The labels are the assistant's own. The server checks that each quote exists, not who decided, so click a citation to jump to the exact message and show who said it. After another `python3 scripts/demo.py continue`, the summary reports how many events are newer.

**7. Control stays with the sharer (1 minute).** As Weiwei, open **Sync design · synthetic demo** and use **Manage sharing → Pause updates**. Run `python3 scripts/demo.py continue`: nothing new arrives. Resume: it catches up.

Open Sophia's **Sign-in and invitations · synthetic demo** from Weiwei's account. Weiwei can see its sync status. Switch to Sophia's account to pause or resume her chat.

To show the connector stopping, run this in another terminal before you unshare, and stop it with Ctrl+C afterward:

```bash
tail -f .demo/weiwei-connector.log
```

Unshare **Sync design · synthetic demo**: it disappears for Sophia, and within about ten seconds the log says `Sync design · synthetic demo: unshared in the project. No longer syncing it from this computer.` It now appears under **Unshared conversations** for Weiwei, because unsharing hides a chat and its stored copy stays on the server. From there, either bring it back:

```bash
HOME="$PWD/.demo/computers/weiwei-macbook" python3 clients/coforge.py share "Sync design" --yes
```

or use **Delete permanently**, which removes the stored copy, its summaries and any questions that used it. This does the same from the terminal, after asking:

```bash
HOME="$PWD/.demo/computers/weiwei-macbook" python3 clients/coforge.py delete "Sync design"
```

## What not to claim

- This demo is two home directories on one Mac unless you actually ran two laptops. Say which.
- Do not say all of a chat is shared: hidden reasoning, injected context, images and subagent internals are not.
- Do not call redaction complete. It is best effort.
- Do not say unsharing erases anything. It hides a chat. Only delete removes the stored copy, and nobody can un-read something.
- Do not say removing something from a log removes it from the project. It stays until someone deletes the shared copy.
- Do not say the server checks who decided something. It checks that each quote exists in the event it cites.
- Summaries generated by a provider API have only been tested against simulated responses.
- Nothing is deployed. Do not imply a hosted service exists.

## Afterward

```bash
python3 scripts/demo.py down
```

Add `--reset` to delete the demo data and start clean next time.

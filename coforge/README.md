# CoForge

A shared project space for teammates who each work with their own AI coding assistant. Pick a Codex or Claude Code chat on your computer and share it with your project. Teammates read a summary first and the full history when they need it, on the website or from their own assistant, and new messages keep arriving as you work. Nobody reaches into anyone else's computer.

## Create an account

Choose **Sign up** on the sign-in page. A project invitation opens registration and joins you to that project. If the server administrator gave you a sign-up code, you can use it to create an account and start your own project.

## Share from your computer

1. Open your project on CoForge and choose **Connect this computer**. Paste the setup prompt into Codex or Claude Code in the folder you want to share from. Approve the install if your assistant asks.
2. Open **Connect a chat**, pick a title and click **Connect this chat**. Turn on **Auto-sync** to include future messages. Only you see the picker. Teammates see the chats you share.
3. Under **Shared chats**, click the unlink icon below its download button, then confirm **Remove**. Your other chats keep their sync settings.

Setup starts a helper under your own account on macOS or on Linux with user systemd. It resumes at sign-in and contacts the server from your computer. The website needs no access to your filesystem. Use the read-only option in device settings if you only want to retrieve shared project history.

## Local workspace with two accounts

Double-click [Start CoForge.command](Start%20CoForge.command), or run `python3 scripts/workspace.py`. Open [Weiwei](http://127.0.0.1:8020/?account=weiwei) and [Sophia](http://127.0.0.1:8020/?account=sophia) in separate tabs and sign in with the generated passwords in `.workspace/accounts.txt`.

Open a project to share selected chats, see a short update on the goal and current progress, or generate **Decisions by topic** from all collaborators’ shared chats in that project. Each decision links to its source.

The project calendar shows which days collaborators shared or updated chats. Select a square to see the daily count. Each chat counts once per UTC day.

To carry the full context into another agent, say **“Download project context”** in Codex or Claude Code with the CoForge skill and MCP connection installed. It saves the same plain-text history as **Download project context** on the website. [Agent setup](docs/shared-history.md#download-project-context-in-your-agent)

Real chat access starts off. To connect the separate demo project, open the same folder in Codex and Claude Code and launch with `python3 scripts/workspace.py --project /path/to/demo-project`. [Local workspace guide](docs/local-workspace.md)

## Additional synthetic integration demo

```bash
bash scripts/setup.sh                 # first time: Python 3.12+ and Node 22
python3 scripts/demo.py up
```

Open **http://127.0.0.1:8010** in two browser windows and sign in with the two demo accounts it prints. All demo content is synthetic. Follow [the demo script](docs/demo-checklist.md).

## Run it for your team

```bash
bash scripts/setup.sh                 # first time: Python 3.12+ and Node 22
COFORGE_SIGNUP_CODE="pick-something-private" bash scripts/serve.sh
```

Put your own private code in place of `pick-something-private`: the server refuses that example as written. It listens on `127.0.0.1:8010`. Set `COFORGE_PORT` if that port is taken, for example by the demo, and `DATABASE_PATH` to keep its database somewhere other than `backend/team.db`.

Behind an HTTPS tunnel or proxy, also set `COFORGE_ALLOWED_HOSTS=your.host.example`, and open that address rather than 127.0.0.1, because invitation links are built from the address you open. A teammate who sees `Invalid host header` is using an address missing from `COFORGE_ALLOWED_HOSTS`: add it and restart the server. Every setting is in [Environment variables](docs/shared-history.md#environment-variables), and backing up and restarting are in [the handoff](docs/handoff.md#running-a-team-server).

Each teammate then connects their own computer with a small Python connector (Python 3.9+ on macOS or Linux, no install needed, except `zstd` for Codex chats idle for about a week) and chooses what to share. [Shared history](docs/shared-history.md) covers hosting, what is and is not shared, summaries, assistant tools and every design decision.

You stay in control of what you shared. Pausing stops updates. Unsharing hides a chat, and its stored copy stays on the server. Deleting removes that copy for good, from the website's Unshared section or with `coforge.py delete`. Something that disappears from your local log stays shared until you delete it. Nobody can un-read what teammates already saw.

## How it fits together

- **Connector** (`clients/coforge.py`): runs on each person's computer. The only part that reads local chat logs. Lists chats, previews, asks, redacts, uploads and keeps them in sync. It can also pause, unshare and delete what it shared.
- **Server** (`backend/app/`): one API and database. Stores typed events with accounts, projects and per-computer credentials.
- **Website** (`frontend/src/`): summaries, full history with tool activity, search, sharing controls, people, computers.
- **Assistant tools** (`clients/context_mcp.py`): read shared history from Codex or Claude Code over MCP, and publish a summary if asked. No tool reads a local log or uploads a chat, though an assistant can post text it has seen as a summary's overview.
- **Ask CoForge**: optional questions across shared chats with cited sources, using a separately configured OpenAI or Anthropic key.

## Single-computer mode

`bash scripts/dev.sh` runs Sophia's original local mode: two selectable identities, loopback only, attaching chats from the server's own disk. It needs Node on your PATH and serves at http://127.0.0.1:5173. On a team server those local-disk routes are turned off.

## Limits

Two accounts can run locally for rehearsal. The hosted expo runs on Render with a persistent SQLite database. Passwords have no reset flow, the database runs on one machine, and local chat formats can change. Redaction is best effort. [Hosted release evidence](docs/final-project-evidence.md#verification-record) · [Known limits](docs/shared-history.md#known-limits)

## Development

Every PR to `main` and every merge into it runs **Project checks**. It exercises the four demo features, builds the website and restarts the team server with a temporary SQLite database. CI uses synthetic chats and makes zero model API calls. [Presentation bullets, test evidence and deployment](docs/final-project-evidence.md)

After `bash scripts/setup.sh`, install the QA tools with `.venv/bin/python -m pip install -r qa/requirements.txt`. With Node 22 and Chrome installed, run `bash scripts/check-core.sh` for the PR check or `bash scripts/check.sh` for the complete backend and UI suites.

- `backend/app/conversation_sources.py`: Codex and Claude adapters and redaction. Standard library only, because it also ships inside the connector.
- `backend/app/history.py`: connector sync, assistant read routes, summary endpoints.
- `backend/app/summaries.py`: activity digest and citation checking.
- `backend/app/accounts.py`: sign-in, invitations.
- `backend/app/conversations.py`: event storage, local attachment, reading, Ask CoForge.
- `backend/app/collaboration.py`, `worker.py`: legacy publishing, kept for compatibility.

Runtime databases, credentials, dependencies, real transcripts, outboxes and `.demo/` stay out of Git. See [partner handoff](docs/handoff.md).

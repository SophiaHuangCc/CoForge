# CoForge

The CS146S final project shares selected coding chats across a team. [Open the app and setup guide](coforge/README.md) or [read the demo and testing notes](coforge/docs/final-project-evidence.md).

# CoTaste

A shared project space for teammates working in different AI coding conversations. Choose a specific existing conversation, preview and share its visible messages, then let teammates ask questions in CoTaste with links to supporting messages. Their questions do not enter or modify the original coding thread.

## Two ways to use it

- **The website** (this repo's server): accounts, live sync of Codex and Claude Code chats, AI summaries and a Team brief. It runs on your own computer; see `DEPLOY.md` for a temporary public link.
- **The skill** (`cotaste-skill/`): no server and no account. Say "cotaste log" to your agent to record a session's design decisions and reasons as a note in `cotaste/notes/`, "cotaste" to read what teammates decided since your last look, and "cotaste history <topic>" to trace one design choice. Notes travel with `git push` and `git pull`. Install it one of three ways:
  - **Claude Code plugin:** in a session, run `/plugin marketplace add SophiaHuangCc/CoForge`, then `/plugin install cotaste@cotaste`.
  - **Claude Code and Codex, for you:** `curl -fsSL https://raw.githubusercontent.com/SophiaHuangCc/CoForge/main/cotaste-skill/install.sh | bash` (or `bash cotaste-skill/install.sh` from a copy of this repo).
  - **For a whole team:** in your project folder, run the same command with `| bash -s -- --project`, then commit `.claude/skills/cotaste` and `.agents/skills/cotaste`. Teammates get the skill when they pull.

  In Codex, `$cotaste` calls the skill by name. Add `remove` to the install command to take it out.

## Run

Open `cotaste.code-workspace`, then **Terminal → Run Task → Start local demo**, or run:

```bash
bash scripts/dev.sh
```

Open **http://127.0.0.1:5173**. API docs: http://127.0.0.1:8010/docs. Keep the terminal running; Ctrl+C stops the services. Restarting preserves project data. If a port has an active listener, stop the previous demo terminal first. The launcher never kills an unknown process.

On a fresh machine, install Python 3.12+ and Node 22, run `bash scripts/setup.sh`, then start the demo.

## Try the current workflow

1. Continue as **Sophia Huang**. Select **CoTaste** to see two clearly synthetic example conversations, or create your own project. In **People**, add the other demo identity.
2. Select **Attach conversation → From this computer**. Find the existing Codex or Claude conversation by title, project folder or thread ID. Preview its messages, check the sharing consent, and attach it. Nothing is attached merely by verifying an agent credential.
3. A local attachment watches that exact log while the server is running. Continue in your original agent; new visible messages appear in CoTaste. Use **Manage sharing** to pause imports or unshare it.
4. For a conversation without a supported local log, use **Import an export**. This accepts one JSON conversation, not an account archive or shared URL. Exports remain snapshots.
5. Open **Answering model**. Choose **OpenAI API** or **Anthropic API**, enter your API key privately, load available model IDs, choose a compatible structured-output text model and save. The key stays in backend memory; re-enter it after restarting the server. A ChatGPT or Claude subscription does not itself supply this API credential. Checking a key lists models; questions invoke the model and may incur provider charges.
6. Switch to **Weiwei Wu** using **LOCAL DEMO IDENTITY**. Open **Ask CoTaste**, select all or one attached conversation, and ask a natural-language question. Answers and follow-ups are shared within the project. Open a supporting message to inspect its quote and original speaker.

## Coverage and limits

This is a **local alpha** with two selectable identities, SQLite and loopback-only services. It does not provide production sign-in, remote partner access, hosted invitations, or a universal provider connector. Both local identities operate on the same machine; local discovery is not an account-scoped remote connector.

Local adapters read visible user/assistant text in recent Codex and Claude JSONL logs. They exclude system/developer messages, tools, hidden reasoning, images and attachments. They depend on local log formats, which may change. Review previews before sharing; common credential redaction is best effort. Local discovery lists up to 500 recent logs. Closed, moved or inaccessible logs retain their last imported messages with an explicit freshness warning. Removing a source owner from the project pauses further imports from their local sources.

Question answering uses bounded lexical retrieval and a separate model API, rather than resuming the attached coding agents. Only selected excerpts are sent when someone asks. Answers include exact-quote citations validated against those excerpts; this checks provenance, not whether every model claim is true. Coverage can be incomplete. Changed sources are flagged; unsharing hides source-dependent answer history and prevents future source access. Unsharing is not permanent deletion and cannot retract information someone already read.

Provider/model metadata is persisted, API keys are not. Model IDs come from your account; some listed models may not support the structured-output request. Errors remain explicit, with no canned-answer fallback. Both provider request formats have automated simulated tests; live model quality and billing have not been tested with a real API key.

The former labeled report-publishing, knowledge-review and MCP/CLI APIs remain for compatibility with existing data and clients. They are no longer the main interface and do not attach an existing conversation. See [the legacy client guide](docs/connect-agents.md) only if maintaining that earlier integration.

## Development

```bash
bash scripts/check.sh
```

Runs backend tests, UI interaction tests, TypeScript and the production build. See [validation](docs/validation.md) and [the current workflow](docs/conversation-workflow.md).

- `frontend/src/App.tsx`: Conversations, Ask CoTaste, provider setup and People.
- `backend/app/conversation_sources.py`: local adapters, supported JSON imports and redaction.
- `backend/app/conversations.py`: selected attachments, refresh, access and shared questions.
- `backend/app/answering.py`: OpenAI/Anthropic APIs, bounded retrieval and citation validation.
- `backend/app/db.py`: additive migration preserving previous project data.
- `backend/app/collaboration.py`, `clients/`, `backend/app/worker.py`: legacy publishing compatibility.

Runtime databases, credentials, dependencies, real transcripts and outboxes stay out of Git. See [partner handoff](docs/handoff.md) for remaining work. No deployment or course submission was performed.

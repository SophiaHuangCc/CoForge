# Shared history

Teammates share selected Codex and Claude Code chats through one server. Each person's connector reads only that person's own logs. Everyone else reads the stored copy, through the website or through their own assistant. Nobody reaches into anyone else's computer.

```
Weiwei's computer                      Shared server                     Sophia's computer
~/.codex, ~/.claude                                                      browser
  connector (coforge.py)  --events-->  API + database  <--read--------   website
    only chats they pick               summaries       <--read/publish-- Codex or Claude Code
    redacts before sending                                               (MCP tools)
```

The summary is a layer on top of the history and never replaces it. Every summary item links to the event it came from.

## Run it for real

**On the computer that hosts the server.** The first time, from the repository's top folder (this needs Python 3.12+ and Node 22):

```bash
bash scripts/setup.sh
```

Then start it, with your own private code in place of `pick-something-private`. The server refuses that example as written:

```bash
COFORGE_SIGNUP_CODE="pick-something-private" bash scripts/serve.sh
```

That serves the website and API on one address and needs no Node.js once `frontend/dist` is built. It listens on `127.0.0.1:8010` by default: set `COFORGE_PORT` if that port is taken, for example by the demo. It keeps everything in `backend/team.db` unless you set `DATABASE_PATH` to another absolute path, and its first line says which file it is using. Backing up, stopping and restarting are in [the handoff](handoff.md#running-a-team-server), and every setting is in [Environment variables](#environment-variables). For teammates on other computers, also set:

| Situation | Settings | Connector flag |
|---|---|---|
| HTTPS tunnel or proxy | `COFORGE_ALLOWED_HOSTS=your.host.example` (wildcards such as `*.example.com` work) | none |
| Private network you trust | `COFORGE_HOST=0.0.0.0 COFORGE_ALLOWED_HOSTS=192.168.1.20` | `--allow-insecure-http` |

`COFORGE_ALLOWED_HOSTS` takes names or IP addresses only, with no scheme, path or port. A wildcard must be exactly `*.name`. A bad entry stops the server before it listens, and so does `COFORGE_HOST=0.0.0.0` or `::` with nothing allowed.

**Open the address teammates will use, not 127.0.0.1.** Invitation links and the website's connect line are built from the address open in your browser, so a link made at 127.0.0.1 sends a teammate to their own computer. The People page warns you if you are on a local address. `serve.sh` prints the address to open: `https://<first allowed host>` when it listens only on this computer, because teammates then arrive through your tunnel or proxy, and `http://<first allowed host>:<port>` on a private network. With only wildcards allowed, it says to open the address that matches. The tunnel or proxy is yours to set up; none is included.

**If a teammate's browser shows `Invalid host header`,** or `connect` says `HTTP 400: Request rejected. The server's COFORGE_ALLOWED_HOSTS must include this address (...)`, the address they used is not in `COFORGE_ALLOWED_HOSTS`. Add it and restart the server.

Plain HTTP sends passwords, credentials and chats unencrypted, so use it only on a network you trust. Campus Wi-Fi often blocks laptops from reaching each other; a phone hotspot or a tunnel avoids that. Over plain HTTP, browsers offer no clipboard API, so copy buttons use the older copy command and say so if that fails too.

A team server doesn't serve the API docs or the backlog page: the docs page runs a script from a CDN on the origin that holds your sign-in. They stay available in demo mode on your own computer.

Anyone who can reach the address can send requests before signing in, so the server limits what that costs: 64 KB per request without a valid credential, 16 MB with one, 64 MB across all requests in flight, 20 seconds to finish sending a body (120 once it passes 64 KB with a valid credential, because that is when the credential is checked), and 256 connections in `serve.sh`. Past those limits it answers 401, 413, 503 or 408, and a connector treats a 503 like being offline and retries.

To start a team, choose **Sign up** on the sign-in page and use the sign-up code from the server administrator. Create a project and use **Project settings** to invite teammates. A new teammate can register directly from their invitation link.

**Each person, on their own computer:** the connector needs Python 3.9+ on macOS or Linux and no extra packages. (`coforge.py` below is the path the website's steps show, `~/.coforge/coforge-client/coforge.py`. The connector prints its own full path in what it tells you to run next.)

1. **Computers → Connect a computer**, then follow the steps it shows. It gives a credential once.
2. `python3 coforge.py list` shows the chats on that computer. Nothing is uploaded.
3. `python3 coforge.py share "Name of your chat"` shows a preview, asks, then uploads.
4. `python3 coforge.py watch` keeps shared chats updated. Stop it any time. It runs only while its terminal is open, and nothing starts it again after a reboot, so run it again: it sends what it missed. If its credential is revoked, it ends with `CoForge: HTTP 401: Credential is invalid or revoked`.
5. Optionally, `python3 coforge.py mcp-setup` prints how to give Codex or Claude Code the tools. The Claude Code line registers them for all your projects, not only the folder you run it in.
6. `python3 coforge.py status` shows everything you share in this project, and which computer each chat comes from. A row reads `syncing`, `paused` or `unshared`. `pause`, `resume`, `unshare` and `delete` each take a chat's name, or the short ID `status` shows, including for a chat shared from another computer.

The connector keeps its list of shared chats per server and project, in `~/.coforge/shares-<id>.json`, and each entry records its project and the addresses you agreed to for it. If you `connect` to another project, chats shared to the first one stay shared there and stop syncing until you connect back. If someone else's credential is connected on this computer, your shares wait for you: they aren't synced or forgotten. A `watch` that is already running switches to the new credential on its next pass and says so.

**The same project at a new address** (a restarted tunnel, say) moves your shares there, so `connect` lists the chats and the address and asks first. Nothing proves a new address is the same server: it only has to answer with the project and person IDs, which any teammate can see, and the whole history of every listed chat would go to it, including chats you paused. Answer no and nothing changes. Without a terminal `connect` refuses unless you pass `--move-shares`. After a move the old address no longer holds those chats, though another person's chats stay where they are. Coming back asks only about chats never agreed for that address. A delete, an unshare, a 410 or the exact "not shared from your account" 404 removes a chat at every address of the project, and those addresses aren't reported as another project.

**Older Codex chats need `zstd`.** Codex compresses a rollout to `.jsonl.zst` once it has been idle for about a week (read from its binary and from file ages on one Mac; it was not watched happening). Python's standard library can't read that before 3.14, so the connector runs a `zstd` program, from `PATH` or Homebrew's usual folders. With one, these chats work like any other. Without one, `list` marks a partly compressed chat and counts the logs it can't read, and `preview` and `share` refuse it instead of uploading a copy with its older history missing. `brew install zstd` fixes that. A chat already shared stays healthy without `zstd`: what is stored stays and new turns keep syncing. The same goes if a compressed log turns out to be damaged: `watch` says which one and keeps syncing the rest, though `preview` and `share` refuse the chat. What a compressed rollout holds is remembered in `~/.coforge/compressed-logs.json`, a private file holding each chat's ID, project folder name and first message (redacted), so only the first scan is slow: about 12 seconds for about 3,200 files.

`list` marks what it knows has a copy on a server, going by what the server says now: `*` shared and syncing, `=` shared with updates paused, `~` unshared with its stored copy still there, `+` shared to this project from another computer, `^` shared to another project from this computer. If it can't reach the server, it says it couldn't check, and `*` then only means this computer shared it.

Upgrade the server and the connectors together. The server refuses an upload from an older connector that still sends the removed `retired` field (HTTP 422), and that older connector reports it as *Cannot reach the server*. A current connector reports any refusal as a refusal, with the server's reason.

## What the connector sends

| Sent | Not sent |
|---|---|
| What people typed, including messages queued while the assistant was busy | Hidden reasoning (Codex's is encrypted; Claude thinking blocks are skipped) |
| Assistant replies | System and developer instructions |
| Tool calls and their results. A result with no output says `[no output]`. A Codex web search is a tool call holding what was searched or opened, because Codex doesn't log what came back | Context the client injects (environment details, reminders, heartbeats, browser context, from the Claude Code VS Code extension the open file, selected lines and a mentioned terminal or browser tab, and from Codex's editor, desktop and browser clients the active file, selected text, open tabs, open LaTeX document and Chrome tabs) |
| Session markers: compaction, interruption, slash commands, background notices. **A Claude Code compaction marker carries the assistant's whole written recap of the chat so far**, which can restate anything said earlier. A Codex one is a fixed sentence. **What a subagent or background task reports back is a marker too, in full**, in Codex and Claude Code, and can quote anything it read. **So is a shell command you ran yourself in Claude Code with `!`, with its output.** `preview` says how many of each and how long they are | Image bytes in image blocks and in tool outputs, whether the output holds a `data:image` base64 run or an image-typed object (`[image not synced]` marks them), and attached file contents. Other places an image can hide are under [Known limits](#known-limits) |
| Title, project folder name (both redacted), thread ID | The internal steps of subagents: what they ran and read along the way. What they were asked and what they reported back is sent, as a tool call, a tool result or a marker |

`--messages-only` sends only messages: no tool calls, results or session markers. The server enforces that choice as well as the connector.

Credentials are redacted on the computer before upload, and again on the server: common API keys, tokens, private keys, passwords in URLs, `TOKEN=`-style assignments, `curl` and HTTPie logins (also across a backslash-newline, and in the command shown in the digest), `--password`-style flags, `mysql`, `redis-cli` and `sshpass` passwords, SQL password statements, quoted secrets in code such as `define('DB_PASSWORD', 'x')` or `.header("X-Api-Key", "x")`, credential files such as `.netrc`, `.pgpass`, a Docker `"auth"` or a kubeconfig's key data, and CoForge's own credentials, invitation links and sign-up code. Any base64 PEM becomes `[REDACTED PEM]`, including public certificates. **Redaction is best effort,** and to keep ordinary code readable it leaves some real secrets visible when they look like code. Tool output makes it matter more, because a `cat .env` can show anything. Preview before sharing: `preview` shows counts and a few excerpts, and `preview --all` prints every event a share would send, including tool output, with an `Also sent with it:` line for each event's other fields, such as its command and files. What it misses and wrongly removes are listed under [Known limits](#redaction).

If the project owner has set up an AI model, any member's request for a summary or an answer can send excerpts of a shared chat and its title to that provider, including while the chat is paused. There is no per-chat opt-out; `share` says so before you confirm.

Events longer than 200,000 characters keep their start and end. The record shows the original length, and the rest is not uploaded. A tool name still over 200 characters after redaction is cut to 180. Across 64 real local chats, none reached that limit.

## Stopping, unsharing and deleting

| Action | Where | What happens | Who |
|---|---|---|---|
| Auto-sync | The switch in **Shared chats**, **Manage sharing** in the advanced view, or `coforge.py pause` and `resume` | Turning it off keeps the current shared copy readable. Turning it on lets the connector catch up from the local log. | Only the person who shared that chat can change the setting. On the local website, **Sync latest** can update a chat once while auto-sync is off. The portable CLI’s explicit `share` command also resumes updates and says so before confirmation. |
| Remove from project | The unlink icon below Download in the shared chat list or beside Download in the transcript, **Manage sharing** in the advanced view, or `coforge.py unshare` | Hidden from the project and from assistants, along with answers that used it, meaning those that read excerpts from it. The connector stops syncing it. **The stored copy stays on the server** | The sharer, project owner or project admin |
| Connect again | **Connect a chat → Connect this chat** or `coforge.py share` | Reconnecting at the same detail level restores the stored history, including events the local log no longer contains | The sharer |
| Delete | **Manage sharing → Delete the shared copy**, the website's **Unshared conversations** section, or `coforge.py delete` | Permanently removes the stored events, its summaries and every project question that read excerpts from it, for the whole team. Works on a chat that is already unshared | On the website, the sharer or the project owner. `coforge.py delete` works for the sharer |
| Pause or revoke a computer | **Computers** | Pausing stops that credential until it is resumed. Revoking is final | Its owner or the project owner can pause or revoke. Only its owner can resume |

The **Unshared conversations** section lists what you shared and unshared. A project owner sees everyone's.

- **What "used it" means for an answer.** The server records which chats supplied the excerpts an answer's model read, and a follow-up adds those of the answer before it. Only those chats can hide or remove it, however many chats were shared when it was asked. A chat can supply excerpts without being cited, because when too little matches, the rest of the budget is filled with other text, first from chats that matched something. So on a small project an answer can depend on a chat that had little to do with it. Answers saved before this was recorded depend on every chat shared when they were asked.
- **Nothing is removed because a log changed.** An event missing from the local log, for example because a rollout file was deleted or rotated, stays in the shared copy. New events normally go after everything already stored. A stored event always keeps its position, even on a retry or an edit from a computer whose list is out of date, and the server's reply says where it really is. Only delete, or the rebuild below, removes stored events.
- **Sharing again at a different detail level rebuilds the copy.** The server deletes all of the chat's stored events, its summaries and the project questions that read excerpts from it, in one step, and the connector uploads again from what it can still read. Events that only the server still had are gone after that. `share` warns before doing this.
- **Removing a person from a project** revokes their credentials and pauses their chats. The chats stay readable. Updates can't restart until that person is a member again and resumes them.
- **Delete reaches this server's database only.** Every write uses SQLite's secure delete, so a rewritten or removed event is overwritten, and a delete then rewrites the whole file and flushes the write-ahead log, which blocks uploads for as long as that takes. If the database is busy for more than a second, or under sustained reads, that cleanup waits for the next delete or checkpoint, and some text can stay in the file until then. Filesystem snapshots, backups and copies made earlier are not touched, and nobody can un-read something.

## Summaries

- **Activity digest.** Computed from stored events on every read: what was asked, files edited with edit tools, commands, failures, tools. It involves no model and costs nothing. It says what happened, not why. A file whose edit failed is marked as failed and not counted as edited. A change made by a shell command appears only under commands. A Codex failure is one of: the output's header says a script failed, a command exited nonzero or a patch was rejected; the output is the tool's own result object with a nonzero exit; or Codex recorded a command or MCP call as failed. A step that failed inside a script marks that script's result and names the command, which `Latest failures` shows. It is tied to its script only by its place in the log, and one with no script running isn't counted. A nonzero exit counts even when it is harmless, such as a search that found nothing, as it does for Claude Code's own marking.
- **AI summary.** Goals, decisions, discoveries, open questions, assumptions and next steps, each with a quote from a specific event and who said it. The writer is told that a decision needs a person's agreement, and to list an assistant's proposal elsewhere and label who said each item. That is an instruction to the model, not a check: the server accepts a decision labeled as a person's that cites only an assistant's message. Written either by:
  - the project's configured OpenAI, Anthropic or OpenRouter model, only when someone clicks, because it can bill. Repeating the request on unchanged history does not call the model again. If the sharer changes the detail level during the request, nothing is saved; or
  - a teammate's own assistant, using `publish_conversation_summary`. This needs no API key on the server.

Every quote is checked against the event it cites. Items that fail are removed and the count is reported. If every item fails, nothing is saved. A summary with no items at all is saved, and it says it cites no events, so nothing in it was checked. This proves the quote exists, not that the conclusion or its label is right. The overview and status carry no citations, so they are not checked.

When the conversation moves on, the summary says how many events are newer, or that the history changed if an event was edited in place. A provider summary covers the history as it stood when the model's excerpts were read. An assistant says what it read with `through_ordinal`. If it doesn't, the last event it cited counts as the last one read.

## Assistant tools

`download_project_context`, `list_shared_conversations`, `get_conversation_summary`, `read_conversation`, `get_conversation_event`, `search_shared_history`, `publish_conversation_summary` and `check_connection` operate on the connected project. `list_shared_conversations` filters by a chat's title, headline or project, by who or which computer shared it, or by its tool ("Claude Code", "Claude" and "Codex" all work).

Two of Sophia's original tools, `publish_update` and `get_coforge_context`, are listed only for a credential with the legacy `read_context` scope, which the website never grants. See [the legacy client](connect-agents.md).

Choosing which local chats to share stays with the person who owns them. A connection made with the project setup prompt can read shared history. An older device credential with permission to publish summaries can also call `publish_conversation_summary`. Its overview is free text that the server redacts and uses as the chat's headline. The legacy `publish_update` tool requires `read_context`.

### Download project context in your agent

The website button and the agent download produce the same kind of UTF-8 text file from one project. Each includes the full stored history that collaborators shared, with the same detail limits. The download itself makes no model call.

1. Open your CoForge project, select **Connect this computer**, then **Copy setup prompt**.
2. Paste the prompt into the agent chat in your local project folder. The agent starts a per-user background helper, installs the CoForge skill and registers MCP for the folder. If that running chat has not loaded its new tools yet, the installer also provides a command it can use immediately.
3. Ask **“Download project context.”** The agent can save the same shared history as the website. Each download creates a new text snapshot.

The prompt contains a single-use code that expires in ten minutes. The installer exchanges it for separate project credentials for reading and sharing. Both stay in private profiles outside the project folder. On the website, open **Connect a chat**, choose a title, and click **Connect this chat**. Switch **Auto-sync** on to send later messages while the computer is awake, signed in and online, even with the coding assistant closed. Turning it off keeps the existing shared copy. For the one-Mac demo, copy the prompt from Weiwei’s tab into Claude Code and from Sophia’s tab into Codex.

The localhost address works for an agent on the same computer. For teammates on other computers, open the project's HTTPS address before copying the prompt. [Codex project MCP configuration](https://developers.openai.com/codex/mcp) · [Claude Code MCP scopes](https://code.claude.com/docs/en/mcp#installation-scopes)

## Environment variables

These are shell variables, set in the shell that starts the process. Nothing loads a `.env` file.

| Variable | Read by | Default | What it does |
|---|---|---|---|
| `COFORGE_SIGNUP_CODE` | server, `serve.sh` | none | The code for creating an account without an invitation. Stripped when read. A blank value or `pick-something-private` stops `serve.sh` and a direct start. `serve.sh` requires it. Left unset on a direct start, people join by invitation only |
| `COFORGE_ALLOWED_HOSTS` | server, `serve.sh` | empty | Comma-separated names or IP addresses teammates will use, or `*.name` wildcards. Only with `COFORGE_AUTH=accounts`: `demo` mode ignores it |
| `COFORGE_HOST` | `serve.sh` | `127.0.0.1` | Where it listens. `0.0.0.0` or `::` needs `COFORGE_ALLOWED_HOSTS` |
| `COFORGE_PORT` | `serve.sh` | `8010` | The port it listens on |
| `DATABASE_PATH` | server, worker, `serve.sh`, `dev.sh` | `backend/team.db` under `serve.sh`, `backend/shared-context.db` under `dev.sh`, `shared-context.db` in the current folder on a direct start | The SQLite file. Use an absolute path. `demo.py` always uses `.demo/demo.db` |
| `COFORGE_AUTH` | server | `demo` | `demo` or `accounts`. Anything else stops the server. `serve.sh` and `demo.py` set `accounts` |
| `COFORGE_BRIEF_WORKSPACE_ID`, `COFORGE_BRIEF_MODEL`, `COFORGE_BRIEF_OPENROUTER_KEY` | server | none | Set all three to an existing project ID, an OpenRouter model that supports structured outputs, and a private API key. Members of that project can generate its summary and decisions. Explicit project model settings take precedence. |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY` | server | none | Used for a project with a saved model setting for that provider when no key is held in memory, so it survives a restart. Not sent to teammates. See [setting up a model](handoff.md#setting-up-an-ai-model) |
| `DEMO_API_TOKEN`, `DEMO_WEIWEI_TOKEN` | server in demo mode, `smoke_collaboration.py` | `local-demo-token`, `local-weiwei-token` | The two demo identities' tokens |
| `COFORGE_DEMO_PORT` | `demo.py` | `8010` | The port for new demo data. Kept data stays on its saved port until `down --reset` |
| `COFORGE_HOME` | connector, assistant tools, legacy client | `~/.coforge` | Where the credential and share lists live. Only tests set it, and printed commands don't carry it |
| `COFORGE_ALLOW_INSECURE_HTTP` | connector, assistant tools, legacy client | off | `1` allows plain HTTP to a non-local address, as `--allow-insecure-http` does |
| `CONTEXT_API_URL` | connector, assistant tools, legacy client | the address saved by `connect`, otherwise `http://127.0.0.1:8010` | Overrides the saved address |
| `CONTEXT_AGENT_TOKEN` | connector, assistant tools, legacy client | the credential saved by `connect` | Overrides the saved credential. `connect` uses it instead of asking |
| `CODEX_HOME`, `CLAUDE_CONFIG_DIR` | connector, and the server in demo mode | `~/.codex`, `~/.claude` | Where chat logs are read from |
| `HOME` | connector, assistant tools | your account's home | Where `~` is. `demo.py` sets a different one for each "computer". A printed connector command starts with `HOME=...` when it isn't your account's home |
| `CONTEXT_OUTBOX_DIR` | legacy client | none | A private on-disk queue for unsent reports |
| `CONTEXT_PROJECT_ROOT`, `CONTEXT_TRANSCRIPT_ROOT`, `CONTEXT_THREAD_TITLE` | legacy client's `claude-hook` | none, none, the project folder's name | The selected project, its transcript folder and the thread title |
| `SMOKE_API_URL`, `SMOKE_DIRECT_API_URL` | `smoke_collaboration.py` | `http://127.0.0.1:5173/api`, `http://127.0.0.1:8010` | Where that script finds the app |

## Decision record

`PRODUCT_INTENT.txt`, the project brief, left these open. That file is not in this repository. Each was chosen for the alpha and can be overruled.

| Decision | Chosen for the alpha | Why | Limits it sets |
|---|---|---|---|
| Capture | A connector per computer reading local logs, polling every 2 seconds | The only mechanism that works the same for Codex and Claude Code without changing either tool | Log formats are not official APIs and may change |
| Fidelity | Typed events, including tool activity | "To a very detail" was the stated goal | More sensitive than text alone |
| Stored form | Redacted events on the server; originals stay on the owner's computer | A shared server should not hold raw secrets | A redaction miss is stored. A later rule change rewrites an event on its next sync, because the connector compares hashes. An event a new rule no longer captures at all stays until the chat is deleted and shared again |
| Database | SQLite on the server | Already in Sophia's code; enough for a small team | One server, no horizontal scaling. The spec's Supabase/PostgreSQL proposal is not adopted yet |
| Identity | Email and password accounts, invitation links, per-computer credentials | Works with no outside service | No password reset or email verification. The sign-in lockout can briefly affect a real user (see known limits) |
| Summary engine | Digest always; AI on request or from a teammate's assistant | No surprise bills; no fake summaries when no model is set up | No automatic AI refresh |
| Retention | Kept until deleted. Unshare hides; delete removes the stored copy for good, from the website's Unshared section or with `coforge.py delete`. Events missing from a local log stay in the shared copy. Sharing again at a different detail level rebuilds the copy and removes its summaries and answers | A deleted or rotated log must never remove what was already shared, and a member must always have a way to remove a leak from a shared chat. Posts through the legacy update API are the exception: see [Known limits](#known-limits) | No time-based expiry. Removing something from a log does not remove it from the project. Nobody can un-read something. After a person is removed from a project, only the project owner can delete what they shared |
| Auto-sync ownership | The sharer decides whether their chat syncs automatically. A fresh explicit share can bring back an unshared chat. | Project managers can moderate the shared copy through unshare and delete. | Project managers may pause or revoke a computer credential. Only the credential owner can resume it. |
| Hosting | **Not chosen.** Nothing is deployed | Needs your decision | Until then, the team shares one person's server |

## What was verified, and how

- Two connector processes with separate home directories, a live server over HTTP, and the MCP server over stdio: share, read, live sync, pause, resume, unshare, recovery after the log disappears, a deleted older rollout, detail changes during a running watch, delete after an unshare, connecting to another project, and a proxy 404 (`backend/tests/test_two_computers.py`). They also passed with the connector and MCP processes on stock macOS Python 3.9. This is two isolated homes on one Mac, **not two physical computers on a network**.
- `scripts/demo.py`'s own functions were run once, on November 4, in temporary directories on a free port: both demo chats, live sync in both directions, publishing a summary through MCP, pause, resume, unshare, sharing again, delete, narrowing and widening, and removing a person. The `share` and `delete` prompts were answered on a pseudo-terminal. All content was synthetic. The one-off test script that called those functions is not in this repository; `scripts/demo.py` itself is.
- The website was driven once, also on November 4, in a browser against a real server with the two demo identities, through a Vite development server rather than the production build: the Unshared section and its delete, **Manage sharing** as a project owner and as the sharer, pause, resume with catch-up, and the AI summary label. Sign-in with real accounts was not part of that run. The website's automated tests use stubbed HTTP.
- Parsers were run read-only against 64 real local chats (22 Codex, 42 Claude Code, about 42,000 events), reporting counts only. Every event fit the server's upload format, no chat had duplicate event IDs, and no event's hash changed under the server's redaction. Nothing real was uploaded.
- On an earlier build, not repeated since these fixes: real Codex CLI, asked in plain language, used the tools to answer correctly from a Claude Code chat in the demo (synthetic data).
- On an earlier build, not repeated since these fixes: real Claude Code connected to the MCP server and listed its tools. A full model-driven run was not possible because its CLI login had expired.
- Provider-written summaries are tested against simulated OpenAI and Anthropic responses, not live models.
- The downloaded connector was run on stock macOS Python 3.9 in a clean home directory: connect, list, share, watch, status, delete.
- The request limits were attacked on `serve.sh` with a temporary database, also on November 4. 60 anonymous connections declaring 16 MB, 60 more with a wrong address, 4 connections sending 3 requests of 16 MB of JSON each, and a chunked body: memory stayed within 5 MB of the 73 MB baseline, against 2.7 GB before the limits existed. A real credential's 3 MB batch was accepted. Past 256 connections `/health` answered 503, and 200 again once they closed. A real out-of-memory kill was never attempted, and no real tunnel was tested.
- The website's jumps, following, long events, answers, imports and layout at 375, 900 and 1280 pixels were driven in a browser against a real server in demo mode, through a Vite development server, with synthetic data and a simulated model. So were Ask and the copy buttons on a plain-HTTP origin, using `http://0.0.0.0` in place of a private-network address. Copying used a listener that kept the real clipboard untouched, so a paste was not tested. Account sign-in and joining by invitation were tested against stubbed HTTP and over the API, not in a browser.
- The commands `mcp-setup` and `demo.py` print were run with a temporary home and no model: Claude Code started a session with the tools connected, and Codex parsed the settings and listed the server. Neither wrote to a real config.
- A read-only scan of the same 64 chats, printing counts only, found none lost or rewritten when the oldest rollout of each multi-file chat was left out, and no event that changed on a second pass of redaction. That scan covered plain log files only, and its count of Codex failures, 30 of 6,781 results, was low: the logs recorded 525 failed commands and MCP calls that the detector of that day could not see.
- A chat growing past the size limits was run on November 4 with a real server on a free port, real connector processes on Python 3.9, temporary homes and synthetic logs. A 500 MB log grown to 515 MB, 199,996 events grown to 200,002, and a compressed part unpacking to 480 MB with a plain part grown to 40 MB, including a watcher restart: every new turn arrived and the state stayed *Syncing live*. `delete` then `share` was refused at 515 MB and at 200,002 events, and `share --large` worked at 515 MB. Stopping that watcher took over 30 seconds once in three runs on the 200,000-event chat and under a second in the other two, and the slow one was not explained.
- On November 4, a read-only scan of the 137 readable Codex chats with the connector's parser, printing counts and fixed labels only, found none of 6,915 human messages still starting with an IDE, selected text, LaTeX or Chrome tabs block, and no catalog title starting with one. Before the change, 196 did. All 196 had exactly one request heading, and it came after the block. The client's own bundle reads a request the same way, as what follows the last heading.
- On November 4, the exact Codex flags `demo.py` prints were run with the real Codex binary against a simulated model and a stub API: `publish_conversation_summary` completed, the read tools still worked, and `check_connection` stayed refused, because only that one tool is approved. Neither real Claude Code nor a real model was run.
- Long tool names, long titles in citations and the Evidence dialog, wide tables, local-path links and the phone layout were checked on November 4 in a browser against a real server in demo mode, through a Vite development server, with synthetic data.
- Compressed logs were read for real, also on November 4, read-only with the connector's code on stock Python 3.9 and the Homebrew `zstd`, printing counts only. Of 3,659 Codex log files, 3,163 were compressed. The catalog found 145 top-level Codex chats: 12 plain, 10 partly compressed and 123 compressed only, where it used to find 22. 137 were read in full, and the slowest took 25 seconds. 5 were over the 512 MB limit once unpacked and were refused as too large, and 3 held no visible messages. Across those 137, 3,168 of 75,142 tool results are marked as failures, 1,404 of them for a step inside a script. A fake `zstd` stands in for the real one in most of the automated tests, and two use the real one when it is installed.
- The connector's `connect` prompt, the running-watcher credential switch, compressed rollouts under a running watcher and a proxy's 401 were run end to end against a real server on a free port, with real connector processes on Python 3.9, temporary homes and synthetic logs. The prompt's terminal path is tested with a stand-in terminal, not a person at a real one.
- After the last fixes on November 4, the rebuilt site got one more browser check from `scripts/demo.py`, as both demo people: the AI summary and its note, a new turn arriving with nothing refreshed, the stale-summary count, the Computers page and the invitation warning. The fuller pass below was on the build just before it.
- The final production build was driven in a browser on November 4 from `scripts/demo.py`, signed in as both demo people in separate tabs: the digest and AI summary, citation jumps, full history and tool steps, a new turn arriving with nothing refreshed, the stale-summary notice, pause and catch-up on resume, the owner being unable to resume a teammate's pause, unshare, restoring with `share`, delete from the connector and from the website, project search, and the phone layout. The summary was written by Claude (`claude-opus-5-5`) and published over the real MCP stdio tools. No console errors, apart from an expected 401 from a session the demo reset had ended.
- On November 4, a read-only scan of all 187 local chats with the connector's parser, printing counts only, found about 300 values that the redaction rules of that day caught and the earlier ones had not: 85 `curl -u`, 23 flag values, 11 SQL passwords and 181 environment names. It also found no human message still starting with a Codex delegation block. 8 chats could not be read (3 unreadable, 5 over the size limit). What the rules wrongly removed was not measured.
- The commands in the README, this document, the handoff and the demo script were run on November 4 on a copy of this repository, in a folder with a space in its name, on free ports, with temporary databases and homes, synthetic logs and the connector on stock Python 3.9: the walkthrough over the API, the connector's output on unshare, `down --reset`, the restart block stopping at a failed step, `serve.sh`'s refusals and banners, the `Invalid host header` symptom, backup, restore, stop and restart, the legacy client, and a watcher ending on a revoked credential. The demo script's two Codex lines gave the same arguments as `demo.py status` in zsh and bash, and were run with the real Codex binary against a closed port, so each prompt reached Codex and no model. Not run: `scripts/setup.sh`, the `vite build` step, a real tunnel, listening on `0.0.0.0`, two physical computers, and any of this in a browser.
- The final code was scanned read-only over the same 187 chats on November 4, printing counts only: about 211,000 events, none malformed, no duplicate IDs, and no event changed by a second pass of redaction. 8 chats could not be read (3 unreadable, 5 over the size limit), and the slowest chat took about 50 seconds to read, with other work running on the same Mac. What the rules miss or wrongly remove in those logs was not measured.
- The redaction rules changed after the earlier scan, in both directions, and that scan's counts were not repeated. The current rules were tested on synthetic text only, on stock Python 3.9, with no second-pass changes found by fuzzing and a worst `redact()` of 0.61 seconds on 200,000 characters. So what they catch or wrongly remove in real logs is not known.

## Known limits

- Chat branches (rewinds) are flattened into log order.
- A log record with no ID of its own gets one derived from its text and timestamp. If such a record is edited at the source, it arrives as a new event and the old one stays. Chats shared before this was added keep their old `aborted-N` markers next to the new ones until the chat is deleted and shared again, and their stored Codex results stay unmarked as failures.
- The catalog reads only the 5,000 newest log files. Beyond that, a chat's older rollouts are left out of its first share with no warning. The Mac this was built on has about 3,700, and most of those are sub-threads.
- `preview` and `share` refuse a chat over 512 MB, counting a compressed log's unpacked size, or over 200,000 events, unless you add `--large`, which is slow and can use several times the log's size in memory. 5 of 145 Codex chats on the Mac this was built on are over the size limit. The limits guard a first read only. A chat the project already holds keeps syncing as it grows, and `share` still works on it, but every change re-reads it in full, and one watcher does its chats one at a time, so a very large live chat slows the rest. If a read runs out of memory, the connector says so and the chat shows as unavailable until a later read works. Single-computer mode still stops at the limits.
- A chat with a compressed rollout that was first shared before this version kept only its plain part. Reading the rest now adds the older events after everything stored, because stored events never move, so they read out of order. Delete the chat and share it again to get them in order.
- Without `zstd`, a compressed rollout can only be tied to its chat if it is named after the chat's thread. That is the oldest rollout, which is compressed first, so a partly compressed chat is still noticed. If that rollout was deleted, the chat's other compressed rollouts go unnoticed. A shared chat whose last events were never uploaded before its log was compressed shows as healthy until `zstd` is installed; the connector says so in its output once.
- While a `watch` runs it reads a compressed rollout once. A tool result in a newer rollout whose call is in a rollout already read, or deleted, is stored without its tool's name. No plain log here has that split; compressed ones were not checked for it. For the same reason, a result that lost its call is not sent again, so an edit to it at the source would not arrive.
- Single-computer mode reads compressed logs too, but it remembers exact file paths, so a chat attached there shows as unavailable once Codex compresses its rollout. Attach it again.
- If a batch from before a detail change reaches the server after the rebuild's delete but before the new upload, for example on a very slow link, those events are stored with their old positions and keep them, so the new upload's other events go after them. That order never heals until the chat is deleted and shared again. An older version took a forced 6-second delay to reproduce this. Fixing it needs a generation check in the upload format.
- A computer that lost its copy of a chat can't flip it to *unavailable* while another computer is syncing it. If the syncing computer then goes quiet, the chat shows *Connector offline*, not that the other copy is gone.
- A chat whose uploads the server refuses still shows *Syncing live* on the website, because its heartbeats succeed. The connector says so in its own output.
- A person's browser clock is what decides *Connector offline*, so one more than 45 seconds off misreports it.
- `serve.sh` limits connections but nothing limits them per address, and a connection that never finishes its headers is not timed out. Someone holding 256 open locks everyone out until they stop. A proxy in front is the real answer, and none is set up.
- Five wrong sign-up codes in a row refuse sign-up codes for 60 seconds, including the real one. Invitations are not affected. The code also stays valid after the first account.
- A website invitation link joins without asking and without naming the project first, and the website can't list or revoke links. Someone already in the project who opens an unused link stays where they are and the link stays unused. The API can (`GET /workspaces/{wid}/invites`, `DELETE /invites/{id}`).
- Reloading returns to the same project, but not to the same view or conversation, and Back leaves the app.
- A message edited at the source overwrites the stored one; there is no per-message version history.
- Search is plain word matching, on the first six words of a query. Any after that are ignored.
- The connector re-reads a changed log in full. On the slowest of the 64 local chats that took under two seconds. A log of 200,000 small events took about six seconds to read and send, and a watcher holding one used about 220 MB. A 515 MB log that was mostly filler took under a second and about 600 MB.
- Removing a person from a project does not delete their past contributions. Their chats pause and remain readable until someone deletes them.
- Five failed sign-ins for one email lock that email for 60 seconds, including for its real owner. Someone who knows a teammate's email can keep them out for as long as they keep trying. There is no per-address limit, and the count resets when the server restarts.
- That count is per email, so sign-ins with many different emails aren't slowed. Each runs a 16 MiB password hash: 40 connections raised the server's memory by about 500 MB and slowed other requests while it lasted. At most 50,000 emails are remembered at about 330 bytes each, and the oldest go first, so a flood that long can clear a lockout.
- Sharing again at a different detail level after a log file was deleted permanently loses events only the server still had. The connector warns first but does not prevent it.
- A chat shared before a capture rule changed keeps any event that rule now drops entirely, such as a heartbeat message that used to be counted as a human message. Delete the chat and share it again to clear them.
- If two computers upload the same chat with different logs, both copies are kept and each event keeps one position. Only a new event can move: if its number is taken it goes to the end, and the new events after it in that batch follow, so one computer's turns stay in log order. Turns from two computers still read in arrival order, not in the order they happened.
- Positions can have gaps. A moved batch can leave unused numbers: a stale first share of 1,500 events ended with a highest position of 1,700. A new event numbered at or below the stored end came from an out-of-date list, so it goes to the end as well, even if that number is free.
- An upload whose next position would pass 2^40 gets a 422 and stores nothing, on every retry, so the highest position a new event can take is 2^40 - 1. Only hand-made numbers reach this. A chat already holding an event at the limit from an older server can resend what it has but can't add to it, and the connector doesn't treat that 422 specially, so it keeps failing that upload.
- Events an older server moved stay where it put them. A citation stores the position it was written with, so a citation saved before this fix can open another event or nothing, and the page still says quotes were checked. The website doesn't say when a jump's target is missing.
- A computer follows a server-side narrowing to messages only, but not a widening. It keeps sending messages only until `share` is run on that computer. If a widening `share` reaches the server but its reply is lost while a `watch` is running, the watcher sends the messages first and the next `share` adds the tool events after all of them, so they read out of order until the chat is deleted and shared again.
- A renamed chat keeps its old title for teammates and in `status` until `share` runs again. `pause`, `resume` and `unshare` take either name.
- An assistant's summary can't detect an edit, or a narrowing, between its read and its publish. Its quotes are still checked at publish time, but its overview is not, and the website says so under the summary.
- A person's own message that mentions a `<system-reminder>` tag and later a closing tag, within 120,000 characters, loses that span as if it were injected context.
- Single-computer mode (`scripts/dev.sh`) still mirrors its local log, so an event removed from that log leaves its copy. Everything above about logs applies to connector chats.
- A server-wide `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` or `OPENROUTER_API_KEY` serves any project with a saved model setting after a restart, including a project someone else created, on the operator's account. Only matters if the operator sets one.
- The website asks Google Fonts for its fonts, which tells Google each visitor's address, even on a private network.
- A `<terminal>`, `<browser>` or IDE block is dropped only at the start of a message. The extension puts them there; one pasted later stays.
- A Codex context block is dropped only at the start of a message and with a request heading after it, and everything before the last heading goes with it. In the one such message found in real logs, that included a `# Files mentioned by the user` list. If a person types `## My request:` on a line of their own in such a message, what they typed before it goes too. Their own client shows them the same text. `# Selected text` is something a person attaches on purpose, and it is dropped anyway, because it holds file contents they didn't write. Teammates see the request without what it refers to.
- A message that starts with a tag or heading the capture rules recognize can lose words a person typed. `<environment_context> is in my log and </environment_context> closes it. Why?` keeps only `closes it. Why?`. `<heartbeat>ok</heartbeat> is what my server returns, how do I parse it?` loses `<heartbeat>ok</heartbeat>`, and a message that is only an `<external_...>` element, or that starts `# AGENTS.md instructions` with an unclosed `<INSTRUCTIONS>`, disappears. Any tag starting `external_` counts.
- Injected context can get through. A block ends at its first closing tag, so a selection or file that quotes that tag sends the rest of the block as if the person typed it. On the Codex path an image ahead of a context block shields the block, so all of it is sent. Whether real logs do either was not checked.
- A chat shared before those blocks were dropped keeps its title until `share` runs again. Its messages are rewritten on the next sync if the log gave them an ID. Older logs didn't, and those stay next to the clean copy until the chat is deleted and shared again.
- Unsharing a chat hides the answers that read from it with no notice on the Ask page.
- A dead invitation link still shows a new person the form to create an account, and says the link is dead only after they submit it.
- A copied or restored multi-file Claude Code chat is ordered by file time, which copying can change, so its first share can store the parts out of order. Codex rollouts are named by when they began, so they don't have this problem.
- Adopting a `shares.json` from an older connector assumes it belongs to the project currently connected. If it doesn't, those chats stop being tracked on this computer but stay shared on the server. Running `share` again restores tracking.
- `COFORGE_HOST` set to one specific address, such as `192.168.1.20`, with `COFORGE_ALLOWED_HOSTS` empty isn't refused. The banner shows that address and every request gets a 400. Only `0.0.0.0` and `::` are refused, and `[::]` isn't recognized as either.
- That refusal is only in `serve.sh`, because only it knows the address it listens on. A direct `uvicorn --host 0.0.0.0` in accounts mode isn't refused.
- An allowed-hosts entry with a space inside it, such as a space-separated list, isn't refused and gives 400s. IPv6 addresses can't be used there: they are refused as having a port, and the host check could never match one.
- The banner takes a loopback address plus an allowed host to mean an HTTPS tunnel, so `COFORGE_ALLOWED_HOSTS=127.1` prints `https://127.1`. Uvicorn's own line right after it still prints `http://127.0.0.1:<port>`.
- Only a blank sign-up code and the README's example are refused. `SET_PRIVATELY` from `.env.example`, or any other weak code, is accepted.
- On a direct `uvicorn` start with no sign-up code, a fresh database has no way to create the first account. `serve.sh` requires a code, so only a direct start is affected.
- A credential with `read_context` keeps the legacy `publish_update`, including older credentials that got that scope by default. What it posts can't be seen on the website and no route deletes it, so a member has no way to remove a leak there. Posts stored before the server began redacting them stay as they are. Its `thread_id` and `update_id` aren't redacted, and two posts that differ only in a redacted secret count as the same update.
- A credential that can read shared history can post free text as a summary's overview. Hiding `publish_update` doesn't change that.
- The assistant tools ask once per process whether to list the legacy tools, with a 5-second limit. If that check fails, for example because the server was down when the assistant started, that process also lists the legacy tools until it restarts. Hidden tools stay callable by name, and the server is what refuses them, with a 403.
- A shares file from an older connector, for an address not visited since, has no project stamp. It can show a chat as `^` shared to another project until that chat is ended through the connector or `connect` moves it.
- A chat agreed for only one address, and deleted on the website or another computer while no watcher ran, is still listed when `connect` goes to another address. A new address can't be asked to vouch for what exists. The next `watch` forgets the chat.
- `share` suggests `watch` even when one is already running, because nothing records running watchers. Printed commands carry `HOME` but not `COFORGE_HOME`.
- `preview --all` prints every field of each event except `ordinal`, which is assigned at upload from the server's list.
- `delete`'s prompt and its list of matches still say `detached` and `watching`, where `status` and the website say unshared and syncing. Ctrl+C at a prompt prints `Nothing changed.`, but Ctrl+C during a scan or an upload still gives a traceback.
- `demo.py` tells its own processes by start time, to the second, and there is a very small gap between checking and signaling. Both are far smaller than any realistic reuse of a PID, but neither is zero. A process that ignores `down` for 5 seconds is reported and kept, and nothing is deleted.

### Redaction

Redaction can miss a real secret and can remove ordinary text. It is tuned so that everyday code stays readable, and the price is plain: **weak names, identifier-shaped values and all-caps flag values can leave a real secret visible.** Everything quoted below was run through `redact()`.

Left readable on purpose, because these are nearly always not secrets:

- Placeholders: `$1`, `$@`, `$*`, `$(...)`, backtick substitutions after `=`, SQL `:name` and `@name` binds, `?`, `${NAME:-default}`, `${NAME:?message}`, `{...}` when it reads as a name or expression, and curl and HTTPie placeholders such as `$USER:$PASS`.
- `$PWD`, `OLDPWD`, and any name containing `pwd` whose value starts with `/`, `~` or `.` (`Pwd=x;` is still redacted).
- Unquoted values after `==`, `!=`, `===` and `!==`, and unquoted identifiers: a name that holds a secret word or is in lowerCamelCase, with no digit, or a secret word itself with up to three digits after it. A quoted literal is redacted unless it looks like a placeholder.
- `--no-*` flags, flag values starting with `<`, a path, `id=` or `src=`, all-caps metavars, and `-p` after a login command has ended (`&&`, `|`, `;`, `ssh`, `scp`).
- Weak names: a name ending in `_KEY`, or `TOKEN_x`, `PASSWORD_x` or `SECRET_x`, counts only when its value has a letter and a digit or is at least 20 characters, and isn't a path, URL or plain number. A setting word anywhere in the suffix rules the name out, including `INTERVAL`, `LIFETIME`, `ALGORITHM`, `TIMEOUT`, `ISSUER`, `ENCODING`, `BACKEND`, `REGION`, `POLICY`, `ROTATION` and `BUCKET`.

Real secrets those rules leave visible:

- A weak name with a word-only value under 20 characters: `DB_PASSWORD_PROD=hunter`, `FOO_SECRET_VALUE=hunter`, `TOKEN_PROD=hunter`.
- An unquoted value that reads as an identifier: `POSTGRES_PASSWORD=mysecretpassword`, `password=mypassword`, `password=helloWorld`. Unquoted after a comparison: `password == hunter2`.
- A value that is only a secret word, which reads as a variable: `password=password`, `TOKEN=secret`.
- An all-caps value with no digit after a flag: `--password HUNTER`, `mysql -pHUNTER`.
- A name with a setting word, whatever its value: `TOKEN_HASH=abc123`.
- A secret shaped like a placeholder, even in quotes: `DB_PASSWORD=$ecret123`, `"password": "$ecret123"`. Also `password: {hunter2}`, which reads as an identifier, and `token: token: X`.

Other shapes it misses:

- Key prefixes not in its list, for example `hvs.`, `GOCSPX-`, `ATATT3x`, `glsa_`, `ntn_`, Notion's `secret_`, `dapi`, `nvapi-`, `pcsk_`, `xapp-`, `EAAC`, `sq0atp-`, `glrt-`, `lsv2_pt_` or `tskey-`.
- Short names and names that aren't known: `PASS=v`, `pass=v`, `pw=v`, `DB_PW=v`, `password_hash`, `credentials`, `license_key=ABCD-EFGH-IJKL`, `ssh_key=x`, `ansible_ssh_pass=x`. The provider names it knows are openai, anthropic, stripe, github, gitlab, slack, twilio, sendgrid, mailgun, aws, gcp, azure, google and cloudflare.
- Prose and tables: `my password is hunter2`, `the token is X`, `password hunter2`, `| DB password | hunter2 |`, `| Token | X |`, `login failed for password [hunter2]`, `Password for me: hunter2`.
- Markup and name-value data: `<add key="ApiKey" value="v"/>`, `<input name="password" value="v">`, `<string name="api_key">v</string>`, `{"key":"API_TOKEN","value":"v"}`, nested objects such as `"token": {"value": "abc"}`.
- Other headers and cookies: `Authorization: ApiKey v`, `Ocp-Apim-Subscription-Key: v`, and `JSESSIONID=v` or `sessionid=v` outside a `Cookie` header.
- Other languages and encodings: a full-width colon (`password：v`), labels in other languages (`密码：v`, `API密钥=v`, `Passwort: v`), URL-encoded forms such as `password%3Dabc`.
- Code: `requests.get(url, auth=('me', 'x'))`, `smtp.login('me', 'x')`, `HTTPBasicAuth('me', 'x')`, a call with a third argument such as `define('DB_PASSWORD', 'x', true)`, a value containing a quote, `api_key: SecretStr = SecretStr("x")`, Go's `var password string = "x"`, and chained `token = api_key = "x"` or `self.token = self.api_key = "x"`.
- Command lines: a short `-p value` outside the login commands it knows, `ConvertTo-SecureString "x"`, `aws configure set aws_secret_access_key x`, `AWS Secret Access Key [None]: x`, `gh secret set NAME --body x`, `security add-generic-password -w x`, `set -x API_KEY x`, `setenv`, `ENV`, `sqlcmd -P x`, `openssl -pass pass:x`, `keytool -storepass x`, `unzip -P x`, `htpasswd -b`, uppercase `CURL -u`, and `curl` lines continued with CRLF or a PowerShell backtick.
- Files: `requirepass x`, PuTTY key bodies, a truncated PEM's short last line, `.netrc` lines with no login (`machine x password y`) or with `default`, and a `.pgpass` line with a purely numeric last field.
- A value on the line after its name, and an unquoted value that holds an opening parenthesis or looks like a dotted name, because that is usually code: `PASSWORD=Sup3r(Secret)!`, `API_KEY=Abc.Def.Ghijkl`. A bearer value of only letters and under 32 characters counts as prose, even in an `Authorization` header.
- Part of a value. Redaction stops at a space, comma, semicolon, closing parenthesis or brace, quote or backtick, so `password: correct horse battery staple` leaves `horse battery staple`, `password=ab,cd` leaves `,cd` and `TOKEN=abc)def` leaves `)def`.
- Output that looks redacted but shows part of the value: `password: Abc=def` keeps `Abc`, because an uppercase start reads as a type.
- A hardcoded fallback or keyword default after code: `process.env.JWT_SECRET || 'x'`, `os.environ.get("SECRET_KEY") or "x"`, `config("SECRET_KEY", default="x")`, `Field(default="x")`.
- Argv arrays: `["--token", "x"]`, `"args": ["--api-key", "x"]`, `["mysql", "-px"]`, `["curl", "-u", "me:x"]`.
- A secret passed by position or to a setter: `jwt.sign(payload, 'x')`, `jwt.encode(payload, "x")`, `user.setPassword("x")`, `.withApiKey("x")`, `String::from("x")`.
- SQL seeds: `INSERT INTO users (email, password) VALUES ('a', 'x')`, `crypt('x', ...)`, `md5('x')`.
- A password piped into a command: `echo x | sudo -S`, `echo x | docker login --password-stdin`, `gh auth login --with-token <<< x`.
- A quoted value that starts with a space or a separator, since that quote reads as the end of a string: `password=" x"`.
- Image bytes outside image blocks and tool outputs. A `data:image` URI in a message or a tool-call input stays as text, and base64 inside JSON that is embedded in a longer text isn't recognized. Tool output holding an image as JSON is printed again with indentation; output with no image keeps its exact text.
- What older rules already stored. A sync compares hashes that ignore an event's other fields, so a password in the `command` of a multi-line `curl -u`, `mysql -p`, `docker login -p` or `sshpass -p` shared before this fix stays there, and the digest shows it, until the chat is deleted and shared again.

Ordinary text it wrongly removes:

- Right-hand sides of code: `user.password = hashed`, `token = raw`, `password = pw`, `const token = jwt;`, `token = tokens[-1]`, `User.new(password: params[:password])`, `Password: hashed,`, `headers: { Authorization: process.env.AUTH_HEADER }`, `authorization: this.getAuthHeader()`.
- Types with no `=`: `password: Option<String>,`, `token: Promise<string>`, `token: JwtPayload`, `secret: Uint8Array`, `token: UUID`, `token: Buffer`, and `token: &'a str`, which comes out as `token: [REDACTED]'a str`.
- Prose and options after a flag: `psql -U me --password mydb`, `Use --token now.`, `--token  Your API token.`, `Remove --password before committing.`, `--max-token 100`, `--private-key=~/.ssh/id_rsa`, `--color-token: #fff;`, `htpasswd: command not found`.
- Names that only sound secret: `MAX_TOKEN=4096`, `FIRST_PASS=1`, `RENDER_PASS = "shadow"`, `UNK_TOKEN = "[UNK]"`, `eos_token: 2`, `tokenizer.pad_token = "[PAD]"`, `{"name": "monkey", "value": "banana"}`.
- Lookalikes: `Bearer token-based auth`, `Bearer OAuth2 token`, `sk-spinner-2x-large`, and `http://localhost:3000?email=a@b.com`, which comes out as `http://localhost:[REDACTED]@b.com`.
- Wide rules: after `mysql`, a `-pX` from another command on the same line is removed at any distance (`service mysql restart && tar -pxf a.tar`), which on one long JSON line can be far away. `machine learning login page password reset` loses `reset`. Any whole line of `host:number:a:b:c` reads as `.pgpass`. A base64 PEM that is a public certificate, such as `client-certificate-data`, becomes `[REDACTED PEM]` too.
- Modern code and config: `useState<string | null>(null)` after `token =`, `id-token: write`, dependency versions under a name ending in `token`, and placeholders in other languages (`$1::text`, `$_POST[...]`, `#{x}`, `$env:X`, `!Ref`).
- URLs: a placeholder as a URL's password (`postgres://${U}:${P}@db`), and everything after `?token=x`, including ordinary parameters. Masked values of three or four stars can come out as `**[REDACTED]`.
- Prose such as "The token: this is what we pass" can lose its next word, and "Cookie: ..." loses the rest of its line.

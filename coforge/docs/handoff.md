# Partner handoff

The app now shares selected Codex and Claude Code chats across computers through one server, with summaries and full history. It is built on the conversation attachment, permissions, retry patterns and source-backed answers from the earlier consultation version. All of that remains, and Ask CoForge is now optional.

**This work is uncommitted.** It sits in the working folder on local branch `weiwei/shared-history`, on one Mac. That branch is still at `fe74b97`, the same commit as `origin/main`, and it has not been pushed. So a clone of the repository does not contain it: no `clients/coforge.py`, `scripts/demo.py`, `scripts/serve.sh` or `docs/shared-history.md`, and the commands here won't run from a clone until someone commits and pushes.

Try it with `bash scripts/setup.sh` the first time (Python 3.12+ and Node 22), then `python3 scripts/demo.py up`, then follow [the demo script](demo-checklist.md). [Shared history](shared-history.md) explains the design, every decision taken and what was verified, and lists every [environment variable](shared-history.md#environment-variables).

## Running a team server

[Shared history](shared-history.md#run-it-for-real) covers first-time setup, addresses and connecting teammates. Run these from the repository's top folder.

**Where the data lives.** Everything is in one SQLite file: `backend/team.db`, or `DATABASE_PATH` if you set it. The first line `serve.sh` prints gives the path. While it is in use, `team.db-wal` and `team.db-shm` can sit next to it. It holds every shared chat, summary and answer, and the password and credential hashes, and it is created readable only by its owner. Provider keys are not in it. Git ignores it.

**Backing up.** This works while the server runs and keeps the copy readable only by you:

```bash
mkdir -p "$HOME/coforge-backups"
(umask 077 && sqlite3 backend/team.db ".backup '$HOME/coforge-backups/team-backup.db'")
```

Change `backend/team.db` if you set `DATABASE_PATH`. A backup holds everything the database does, and deleting a chat later does not reach it. Without the `sqlite3` command, stop the server first and copy `team.db` along with any `team.db-wal` and `team.db-shm` beside it.

**Restoring.** Stop the server first. The old `-wal` and `-shm` files don't belong to the backup, so they have to go:

```bash
rm -f backend/team.db-wal backend/team.db-shm
cp "$HOME/coforge-backups/team-backup.db" backend/team.db
```

**Stopping a foreground run.** Press Ctrl+C in its terminal. Use the service manager's stop command for a supervised deployment.

**Restarting.** Run the same `serve.sh` command with the same settings. People stay signed in, credentials keep working, and running connectors catch up on their own. If the address changed, update `COFORGE_ALLOWED_HOSTS`, and each person runs `coforge.py connect --server <new address>`, which asks before moving their shares.

A restart drops provider keys typed into the website, because they are kept only in server memory. Until someone deals with that, the project's saved model shows as not configured. Either the owner enters the key again, or you set the matching `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` or `OPENROUTER_API_KEY` in the server's environment before starting it.

### Hosting the website

1. Build the release with `bash scripts/setup.sh`. Run one always-on instance of `bash scripts/serve.sh` under the host's service manager, with automatic restart on exit and startup on boot. For example, a systemd service can use `ExecStart=/bin/bash /opt/coforge/scripts/serve.sh`, `Restart=always` and `RestartSec=2s`. Run it as an unprivileged service user and enable the unit at boot. [systemd service settings](https://man7.org/linux/man-pages/man5/systemd.service.5.html)
2. Set `DATABASE_PATH` to an absolute path on a persistent volume, for example `/var/lib/coforge/team.db`. Mount the directory so SQLite's sidecar files persist too. Give the service user write access. Set `COFORGE_ALLOWED_HOSTS` to the public hostname.
3. Serve `/`, `/assets/*` and `/api/*` through the same HTTPS hostname. Forward their original paths and `Host` header to the app. Keep the default loopback bind for a proxy on the same host. If the provider's router requires a network bind, set `COFORGE_HOST=0.0.0.0` and `COFORGE_PORT` to its assigned port.
4. Route traffic when `GET /api/ready` returns 200. It checks that the app can read the built home page and query the workspace database. `GET /api/health` reports whether the process is responding. After deploying, open the public URL, sign in, restart the service, and confirm the same project opens again. On a fresh database, open `/?signup=1`, register with a name, email and password, and choose **New Project**. Only project members can access that project.

## Setting up an AI model

Provider-written summaries and Ask CoForge need one. Summaries from a teammate's own assistant don't.

Only the project owner can do this. Open **Ask CoForge → Model settings** (the sidebar's **Answering model** opens the same form), choose *OpenAI API*, *Anthropic API* or *OpenRouter*, enter an API key, use **Check key and load models**, pick a model and use **Save answering model**. A ChatGPT or Claude app subscription is not an API key. The key stays in server memory, never in the database, and is never shown to teammates. **Disconnect the current answering model** removes it.

After that, any member's request for a summary or an answer can send excerpts of a shared chat and its title to that provider, and it may be billed. A key in the server's environment works only for a project that already has a saved model with that provider, and it then works for every such project on that server. Only simulated provider responses have been tested.

## What changed from the consultation version

- A connector on each computer replaces reading logs from the server's disk. On a team server those routes are off.
- Tool calls, results and session markers are captured as typed events, not only text.
- Real accounts and invitations exist alongside the local demo identities.
- MCP tools can now read the shared conversations. Before, they could only reach the older confirmed-knowledge store.
- Activity digest and quote-checked AI summaries sit on top of the history.
- Messages render as safe Markdown, with no raw HTML and no remote images.
- Fixed from the November 4 review: messages appended during attachment could be skipped; a restored source could stay marked unavailable; a remote unshare froze refreshes; a late citation response could show the wrong message.
- Real-log fixes: Codex sub-threads no longer flood the picker, injected context no longer counts as a human message, multi-file chats merge, and renamed Claude chats show their current title.

## Fixed in the second November 4 review

**Capture**
- Quoted and escaped secrets are redacted through their closing quote, and more names and token shapes are recognized. Words such as `token_count`, type names and placeholders are left alone.
- Every regex is bounded. In tests, adversarial 200,000-character inputs finish in well under a second, and a slow upload no longer blocks other requests.
- Injected context is removed on every path that produces a human message, including heartbeats and browser context. A person's text around it is kept.
- Redaction is idempotent, so connector and server hashes agree.

**Server**
- Nothing is retired automatically. The `retired` field is gone, and an event missing from a local log stays in the shared copy.
- Only the sharer can turn a chat’s auto-sync on or off. Project owners and admins can unshare or delete a teammate’s shared copy. A new share is required to bring an unshared chat back.
- Sharing again at a different detail level rebuilds the copy and removes its summaries and the questions that read excerpts from it, in one transaction.
- Removing a person now pauses their connector chats too.
- New: `DELETE /sync/conversations/{cid}` and `GET /workspaces/{wid}/conversations/unshared`.
- Size limits now count chunked bodies, and sign-in routes have a lower limit. Redaction runs outside the write lock.
- Sign-in attempts are counted before hashing, so concurrent guesses can't all pass the check.
- A summary's staleness now uses what was actually read, and assistants can say so with `through_ordinal`. Malformed summaries, oversized integers and half an emoji no longer cause a 500.

**Connector**
- Stored events keep their positions, even on a retry or an edit from an out-of-date computer, and new ones go after them, so deleting an older rollout changes nothing.
- Shares are tracked per server and project. A share is forgotten only on a 410, or a 404 from this server saying the chat isn't yours. Any other 404, such as from a proxy, counts as being offline.
- One bad pass no longer ends a watch. A failed read reports *unavailable* at once and retries when the file changes, and within about 10 seconds if the system refused it, which can pass with no change to the file.
- New `delete` command. `share` warns before a detail change rebuilds the copy.
- A running watcher follows `share` and `connect` from another terminal, follows a narrowing it learns about from the server, and says once if its saved connection is removed.
- Text printed to the terminal is stripped of control characters and bidirectional overrides.

**Website**
- **Resume updates** is shown only to the sharer. Anyone else sees who can resume.
- New **Unshared conversations** section with permanent delete.
- Summary headlines on cards carry an *AI summary* label.
- Wording no longer says unsharing removes anything, or promises a restore for a copy that can't be restored.

## Fixed in the third November 4 review

**Server**
- An anonymous caller can no longer make the server hold or parse a large body. See the limits under *Run it for real* in [Shared history](shared-history.md). A wrong address is refused before any body is read.
- A project owner can pause or revoke a teammate's computer but no longer resume it.
- Writes use secure delete, and a delete rewrites the database file, so old versions of rewritten events go too. The database is created readable only by its owner.
- A new credential has no legacy context access unless it asks. Project names and descriptions, computer names and edited titles are redacted.
- Demo mode refuses peers beyond this computer and ignores `COFORGE_ALLOWED_HOSTS`, a mistyped `COFORGE_AUTH` stops the server, and a team server never reads local logs, even for a chat attached in demo mode.
- The November release throttled attempts against its registration code. It also reported when an invitation had already been used.
- A timestamp more than a day ahead no longer moves a chat up the list.

**Capture**
- An event's ID no longer depends on its position in the log, so changing, deleting or reordering rollout files can't overwrite or duplicate stored events. A rollout that replays history adds only what is new, and rollouts are read in the order they began.
- Codex failures are detected from the headers on shell and patch output, from a tool's own result object, and from the failed status Codex records on a command or MCP call, so the digest and AI excerpts see them. A file whose edit failed isn't counted as edited. Results stored before this keep their old marks until the chat is shared again.
- A person's message that starts by mentioning `# AGENTS.md instructions` is no longer dropped. More credential shapes are redacted, redaction reaches a true fixed point, and half an emoji in a title, project name or export no longer breaks anything.

**Connector**
- `share` says what an existing stored copy holds that the preview doesn't show. `list` no longer claims nothing was uploaded for a chat whose copy is on a server. `preview --all` prints every event.
- On stock Python 3.9, `watch --once` now finds a new rollout.
- A refused upload is reported as refused rather than as a network problem. An exact name wins in `pause`, `resume` and `unshare`. Another person's credential no longer makes this computer forget your shares.
- The Claude Code line from `mcp-setup` works in every project. `demo.py` now prints commands that really leave your own config alone.

**Website**
- Importing or attaching opens the new chat. A dead invitation link says so, and a join can't land in the wrong project. Ask and the copy buttons work on plain HTTP, or say what happened.
- A jump reaches tool results and long markers and loads text past the 20,000-character cut. New events no longer pull a reader away from what they are reading. The notice about newer events stays until used. After Ask, the page goes to the new answer.
- A failed load keeps the session, offers a retry and clears itself on success. Someone removed from a project is moved out of it, and an expired session goes back to sign-in with a reason. Hidden tabs stop polling, and answers are fetched only for the Ask page.
- Long unbroken text wraps instead of widening the page.

**Final pass**
- Redaction now also catches `--password value`, `curl -u user:pass`, `docker login -p`, `sshpass -p`, SQL passwords, tripled and doubled quotes, and more names, such as `STRIPE_KEY` and `DB_PASSWORD_PROD`.
- If two computers send the same chat, each event still gets one position, so a citation leads to exactly one event. The later arrival goes to the end.
- One-shot connector commands explain a proxy's wrong-shaped reply instead of printing a traceback, and the record of failed sign-ins can no longer grow forever.
- The note under an AI summary says its overview and conclusions are not checked.

## Fixed in the November 4 rehearsals

Each item came from following the docs literally on a copy, with synthetic data.

**Capture**
- Redaction now reaches curl and HTTPie logins in any form and at any length, backslash-newline commands (in the command field too), more SQL password statements, credential files such as `.netrc`, `.pgpass`, Docker `"auth"` and kubeconfig key data, base64 PEMs, single-dash flags, two-string calls and typed declarations.
- It also leaves more everyday code alone: placeholders, `$PWD`, comparisons, identifiers, `--no-*` flags and settings such as `TOKEN_REFRESH_INTERVAL=3600`. The price is that some real secrets stay visible, as [Known limits](shared-history.md#redaction) says plainly. `DB_PASSWORD_PROD=hunter`, for one, is no longer caught, though `DB_PASSWORD_PROD=hunter2` is.
- Image bytes in a tool output become `[image not synced]`, whether the output is a string or an object.

**Server**
- A stored event always keeps its position, and the reply's `moved` says where it is. Only new events can move, and later new events in the batch follow them, so one computer's turns stay in log order. A batch that would pass position 2^40 gets a 422.
- `POST /agent/updates` now needs `read_context` and redacts on the server, and the MCP adapter doesn't list the two legacy tools without that scope. It also now runs under `python3 -I`.
- `list_shared_conversations` finds "Claude Code", "Claude" and "Codex", and `GET /workspaces/{wid}/conversations` takes an optional `q`.
- The launcher added checks for invalid `COFORGE_ALLOWED_HOSTS` values and a `0.0.0.0` bind without allowed hosts. Its banner prints the address to open.

**Connector**
- `preview --all` also prints each event's other fields. `status` lists everything you share in the project and says which computer each chat comes from.
- Coming back to an address asks only about chats never agreed for it, and ending a chat removes it at every address of the project.
- An HTTP 400 for an unknown address now says to add it to `COFORGE_ALLOWED_HOSTS`. Ctrl+C or Ctrl+D at a prompt prints `Nothing changed.`

**Demo script**
- `up` says when a kept demo chat is missing, unshared or paused, and kept data stays on its saved port. `down` waits for its processes to exit. A PID is signaled only if its start time matches what was recorded, so a reused one can't be hit.
- `status` prints all four assistant commands in full.

**Website**
- The People page warns that an invitation link made from a local address won't open for a teammate. The Codex line points anyone with Codex only inside the ChatGPT app to `mcp-setup`.

**Upgrading a running copy.** Restart the server and the connectors together, and rebuild the website with `npm run build --prefix frontend`. An older connector's uploads are refused with HTTP 422, and it reports that as *Cannot reach the server*. Events already uploaded under older capture rules stay until the chat is deleted and shared again, which also goes for old position-based markers, for Codex results stored before failures were detected, and for a password already stored in an event's command field. Connector chats retired by the older server stay hidden unless their events return in a log. Posts already stored through the legacy update API stay unredacted, and events an older server moved stay where they are.

## Next work

1. **Choose hosting** and try it on two real laptops. Everything so far ran on one Mac.
2. **Evaluate real provider summaries.** Only simulated responses have been tested. Check quality, cost and how often quotes fail verification.
3. **Decide retention** and whether a project owner should be able to delete a teammate's shared copy, as they can now.
   Also decide what counts as a person's words in Codex logs. `# Response annotations`, `send_user_message_question_reply`, `realtime_delegation`, `# Browser comments`, `# Files mentioned by the user`, `# Files pasted by the user` and `## Referenced chats with Codex` are kept as human messages for now, because often there is no other typed text. `# Context from my IDE setup`, `# Selected text`, `# Open LaTeX document` and `# Chrome tabs` are dropped, along with anything before the request heading after them. `# Selected text` is the arguable one, because a person attaches it on purpose.
4. **Add** password reset, and capture of subagent internals if teammates want them.
5. **Consider PostgreSQL** if the team outgrows one server.

Runtime databases, API keys, dependencies and `.demo/` are excluded from Git, so even after this work is committed a clone will not contain anyone's shared conversations. Settings are shell environment variables: nothing reads a `.env` file, and `.env.example` is only a reference. Provider keys are configured privately in the running app. No deployment or course submission was performed.

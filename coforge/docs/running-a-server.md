# Running a team server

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

## Hosting the website

1. Build the release with `bash scripts/setup.sh`. Run one always-on instance of `bash scripts/serve.sh` under the host's service manager, with automatic restart on exit and startup on boot. For example, a systemd service can use `ExecStart=/bin/bash /opt/coforge/scripts/serve.sh`, `Restart=always` and `RestartSec=2s`. Run it as an unprivileged service user and enable the unit at boot. [systemd service settings](https://man7.org/linux/man-pages/man5/systemd.service.5.html)
2. Set `DATABASE_PATH` to an absolute path on a persistent volume, for example `/var/lib/coforge/team.db`. Mount the directory so SQLite's sidecar files persist too. Give the service user write access. Set `COFORGE_ALLOWED_HOSTS` to the public hostname.
3. Serve `/`, `/assets/*` and `/api/*` through the same HTTPS hostname. Forward their original paths and `Host` header to the app. Keep the default loopback bind for a proxy on the same host. If the provider's router requires a network bind, set `COFORGE_HOST=0.0.0.0` and `COFORGE_PORT` to its assigned port.
4. Route traffic when `GET /api/ready` returns 200. It checks that the app can read the built home page and query the workspace database. `GET /api/health` reports whether the process is responding. After deploying, open the public URL, sign in, restart the service, and confirm the same project opens again. On a fresh database, open `/?signup=1`, register with a name, email and password, and choose **New Project**. Only project members can access that project.

## Setting up an AI model

Provider-written summaries and Ask CoForge need one. Summaries from a teammate's own assistant don't.

Only the project owner can do this. Open **Ask CoForge → Model settings** (the sidebar's **Answering model** opens the same form), choose *OpenAI API*, *Anthropic API* or *OpenRouter*, enter an API key, use **Check key and load models**, pick a model and use **Save answering model**. A ChatGPT or Claude app subscription is not an API key. The key stays in server memory, never in the database, and is never shown to teammates. **Disconnect the current answering model** removes it.

After that, any member's request for a summary or an answer can send excerpts of a shared chat and its title to that provider, and it may be billed. A key in the server's environment works only for a project that already has a saved model with that provider, and it then works for every such project on that server. Only simulated provider responses have been tested.

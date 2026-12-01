# Hosting CoForge for testers

CoForge runs as one process: the website and the API (`/api`) are served together
(`app.server:site`). Data is one SQLite file. Hosted mode means real accounts only:
no demo identities, and the server never reads chat logs from its own disk.

## Option 1: a temporary public link from your laptop (free, two minutes)

```bash
brew install cloudflared        # once
bash scripts/share.sh           # prints https://<random>.trycloudflare.com
```

- Testers open the link, create an account, and either click **Try a sample project**
  or connect their own computer from **Connect this computer**.
- Your laptop must stay on and awake. Restarting the server keeps the same link; the link
  changes only after `bash scripts/share.sh stop` (or a reboot), and connectors paired with an
  old link then need to reconnect.
- Send new people `<link>/?tutorial` to open the getting-started guide right after they sign in.
- Data: `backend/coforge-team.db` (ignored by Git). `Ctrl+C` stops the link and server.
- AI summaries: start with `ANTHROPIC_API_KEY=... bash scripts/share.sh`. Every
  project on the server then uses that key, at up to `COFORGE_SUMMARY_LIMIT_PER_HOUR`
  (default 60) summaries per hour.

## Option 2: a permanent link (Docker host with a persistent disk)

The `Dockerfile` builds the website and the server into one image that keeps its data in
`/data`. Any host that runs a Dockerfile and supports a persistent volume works (Render
with a disk, Fly.io with a volume, Railway, a small VM). Set these environment variables:

| Variable | Value |
|---|---|
| `COFORGE_PUBLIC_URL` | the public https address, e.g. `https://coforge.example.com` (required: connect commands use it) |
| `ANTHROPIC_API_KEY` | optional, turns on AI summaries |
| `COFORGE_SIGNUP` | `closed` after your testers have signed up (invites still work for existing accounts) |

Mount a persistent volume at `/data`. Without one, accounts and shared chats disappear
on every redeploy. Local check: `docker build -t coforge . && docker run -p 8000:8000 -v coforge-data:/data -e COFORGE_PUBLIC_URL=http://127.0.0.1:8000 coforge`.

# Hosting CoTaste for testers

CoTaste runs as one process: the website and the API (`/api`) are served together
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
- Data: `backend/cotaste-team.db` (ignored by Git). `Ctrl+C` stops the link and server.
- AI summaries: start with `ANTHROPIC_API_KEY=... bash scripts/share.sh`. Every
  project on the server then uses that key, at up to `COTASTE_SUMMARY_LIMIT_PER_HOUR`
  (default 60) summaries per hour.

## Option 2: a permanent link (Docker host with a persistent disk)

The `Dockerfile` builds the website and the server into one image that keeps its data in
`/data`. Any host that runs a Dockerfile and supports a persistent volume works (Render
with a disk, Fly.io with a volume, Railway, a small VM). Set these environment variables:

| Variable | Value |
|---|---|
| `COTASTE_PUBLIC_URL` | the public https address, e.g. `https://cotaste.example.com` (required: connect commands use it) |
| `ANTHROPIC_API_KEY` | optional, turns on AI summaries |
| `COTASTE_SIGNUP` | `closed` after your testers have signed up (invites still work for existing accounts) |

Mount a persistent volume at `/data`. Without one, accounts and shared chats disappear
on every redeploy. Local check: `docker build -t cotaste . && docker run -p 8000:8000 -v cotaste-data:/data -e COTASTE_PUBLIC_URL=http://127.0.0.1:8000 cotaste`.

## Continue with Google (free, optional)

Google sign-in costs nothing. It needs a client ID from Google, and Google only allows sign-in from web addresses you list for that client ID.

1. Open https://console.cloud.google.com/projectcreate, name the project `CoTaste`, and create it.
2. Open https://console.cloud.google.com/auth/overview, choose **Get started**, and fill in: app name `CoTaste`, your email as support email, audience **External**, your email as contact. Finish.
3. Open https://console.cloud.google.com/auth/audience and choose **Publish app**, so any Google account can sign in. Asking only for name and email needs no review by Google.
4. Open https://console.cloud.google.com/auth/clients, choose **Create client**, type **Web application**, name `CoTaste web`.
5. Under **Authorized JavaScript origins** add every address people will open the site at, with no path and no slash at the end:
   - `http://localhost:8765` for the computer that runs the server
   - the public link, for example `https://something.trycloudflare.com`
   Leave **Authorized redirect URIs** empty. Create.
6. Copy the **Client ID** (it ends in `.apps.googleusercontent.com`). The client secret is not needed.
7. Put it in `backend/server.env`, which is not committed:
   ```
   COTASTE_GOOGLE_CLIENT_ID=1234-abc.apps.googleusercontent.com
   ```
8. Restart the server. The sign-in page now shows **Continue with Google**.

A temporary link from `scripts/share.sh` changes on every start, so step 5 has to be repeated for each new link, and Google can take a few minutes to accept it. On the computer that runs the server, `http://localhost:8765` always works (use `localhost`, not `127.0.0.1`).

A person who signs in with Google gets the account that already uses that email address, or a new account if there is none.

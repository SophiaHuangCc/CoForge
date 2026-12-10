# Solo expo

The current two-account website is described in [local-workspace.md](local-workspace.md). **Start CoForge.command** now starts that account-based workspace. The older launcher below is retained for its parser fixtures and historical rehearsal; its `?expo=1` URL now opens the normal sign-in page.

On this Mac, double-click **Start CoForge.command** in the CoForge folder. Or run from that folder:

```sh
python3 scripts/expo.py
```

Open **http://127.0.0.1:8020/?expo=1**. Keep the terminal running. The launcher builds the interface using the installed dependencies and starts one local server. It needs no installer, invitation, password, provider key, or second computer.

1. Start as Weiwei and open **My conversations**.
2. Find a local Codex or Claude Code chat. Preview it if needed.
3. Click **Share to team**. Only that selected chat is stored in the expo database.
4. Click **View as Sophia** in the sharing receipt. It opens that exact conversation as the simulated teammate.
5. Read its overview, then click a source reference or **Full history**. A summary is only labeled AI-generated when an actual model has generated it. Otherwise the page shows a clearly labeled activity digest; **Activity details** expands the requests, files and tool activity.
6. Click **Return to Weiwei** to show **Pause updates** at the top. Pausing leaves the stored copy readable. Resume it to continue the demonstration.

For another audience, open the already shared chat and use **View as Sophia** again. Changing identities preserves the selected shared conversation. There is no need to share again or erase any stored history.

## Three-minute walkthrough

- **Problem:** “My teammate missed the decisions in my coding chat. Sending a screenshot loses the context.”
- **Select and share:** Find one short chat, optionally preview it, and share it. Explain that the other local chats stay private.
- **Catch up:** Use **View as Sophia**. Explain that this is a simulated teammate reading the database copy, with no access to your private folders. Show the AI summary if one exists, or explicitly call the non-AI page an activity overview.
- **Check the evidence:** Click one source reference, show the original message and the tool activity, then return to the overview.
- **Stay current:** Add a short message to the selected chat in Codex or Claude Code. Wait for the app to receive it. Return to Weiwei and pause updates to show the owner’s control.

The website is the main walkthrough. Reading the shared history from a separately connected Codex or Claude Code assistant is optional; connection instructions are in [shared-history.md](shared-history.md). Do not imply that switching the demo identity launches another assistant or generates a summary.

Keep the source chat open in your assistant to demonstrate new messages arriving. While this server runs, the existing local watcher checks selected chats approximately every three seconds. Pause and resume sharing from Weiwei's view. The displayed history includes supported messages and tool activity, with the existing parser exclusions and credential redaction; it does not modify the original chat.

This is a real database-backed sharing demonstration with two simulated identities on **one computer**. It does not demonstrate a network connection between two physical laptops. The real-account server and portable connectors remain a separate path described in [shared-history.md](shared-history.md).

## Rehearse without private chats

```sh
python3 scripts/expo.py --sample-chats
```

This creates two explicitly synthetic Codex and Claude Code conversations. It reads only those sample roots, including their name index, and stores shared samples in a separate `.expo/sample/expo.db`. No real chat logs or agent settings are read or changed by sample discovery. Nothing is automatically shared; start with the same picker and Share button.

## Startup and stored data

- The normal expo database is `.expo/expo.db`. The existing app database and `.demo/` are not used.
- The initial `expo-workspace` is empty. Weiwei is its owner and Sophia its simulated member. Restarting preserves later shares and workspace changes.
- The shared workspace opens before the local picker finishes. Cold discovery can take tens of seconds on a Mac with thousands of logs. Open **Team conversations** while it loads; a discovery error does not block stored shared history. Subsequent scans reuse unchanged metadata in memory, and switching demo views does not start duplicate discovery requests.
- `Ctrl-C` stops this foreground server and its watcher; stored history stays available the next time it starts. There is no background login item or daemon.
- The launcher forces the existing `COFORGE_AUTH=demo` mode and its own `DATABASE_PATH` only for this process. The server binds to `127.0.0.1`; demo identities remain unavailable on the real-account server. No new environment variables are introduced.
- If port 8020 is already occupied, use `--port 8021`. The launcher never stops an existing process.
- `--no-build` reuses an existing, already checked frontend build. The default builds before starting.
- If dependencies are missing, run `bash scripts/setup.sh` once. No new packages are installed by the expo launcher.
- Both `.expo/` databases and all generated logs are excluded from Git. Keep `.expo/` private if it contains a shared real conversation. Starting again never deletes or resets it.

Do not expose this mode through a tunnel or public hosting. Production authentication, installation on other computers, and automatic paid summaries are outside this solo-demo shortcut.

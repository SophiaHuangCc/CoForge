# Local workspace

Double-click **Start CoForge.command** to open the installed service. Without a service, the launcher builds the website and runs it in the foreground at http://127.0.0.1:8020. You can also run it in the foreground with `python3 scripts/workspace.py`. The launcher creates two local accounts and an empty CS146S workspace once, then preserves them on later starts.

Open these in separate tabs:

- Weiwei: http://127.0.0.1:8020/?account=weiwei
- Sophia: http://127.0.0.1:8020/?account=sophia

The email is prefilled. Each account’s generated password is in `.workspace/accounts.txt` (owner-readable only, excluded from Git). Sign in once in each tab. Sessions use tab-local storage; signing out of one account does not sign out the other. The launcher never rotates existing passwords or restores removed memberships.

## Keep the website running on macOS

From the CoForge folder, run the following after `bash scripts/setup.sh` and a successful `bash scripts/check.sh` build. If you already have the foreground launcher running on the same port, stop it in its own terminal with Ctrl-C first.

```sh
python3 scripts/local_service.py install
python3 scripts/local_service.py status
```

The service uses the existing build. It starts when you sign in to macOS and restarts after the server exits. Closing Terminal leaves the site running. The Mac needs to be awake and signed in. Installation waits up to 45 seconds for the database and website readiness check. Run `status` to recheck later. The startup error log is `~/Library/Logs/CoForge/org.coforge.workspace.log`.

The normal service starts on port 8020 with local chat discovery off. To enable discovery for a dedicated demo folder on every start, use `python3 scripts/local_service.py install --project /path/to/demo-project`. To change that grant, run `python3 scripts/local_service.py remove` and reinstall with the desired folder. Removal stops the managed server and keeps the database and account passwords.

For a separate rehearsal with synthetic chats, run `python3 scripts/local_service.py install --sample-chats` and open http://127.0.0.1:8032. Add `--sample-chats` to `status` or `remove` to manage that service. Its files live under `.workspace/sample/` and its startup log is `~/Library/Logs/CoForge/org.coforge.workspace.sample.log`.

## Use

1. Sign in, then open a project or choose **New Project**. Owners and admins can invite a collaborator from **Project settings**. New users can open the invitation, enter their name, email and password, and select **Create account** to enter that project. Existing users can sign in and accept the invitation.
2. Choose **Connect a chat**, select your Claude Code or Codex chat, and click **Connect this chat**. Use **Auto-sync** to choose whether later messages are included. After sharing, use the **Auto-sync** switch on your chat’s row under **Shared chats**. Teammates can see the setting, and only you can change it. With auto-sync off, **Sync latest** brings in new messages once and leaves the switch off.
   Use the unlink icon below a chat’s download button or inside its transcript to stop sharing that conversation. The computer stays connected for the others.
3. Click a collaborator’s name to see their shared chats. **Everyone** shows all shared chats. Click a chat title to read its history or the download icon to save that chat as plain text. **Download project context** exports all currently shared chats, even when one collaborator is selected. Each export includes the stored messages, timestamps, tool metadata and capture limits.
4. Click **Summarize project** for the project goal and current progress in up to 200 characters. Expand **Sources and coverage** to open cited messages.
5. Use **Decisions by topic** to generate a table of key choices from all collaborators’ shared chats in the open project. Each row names a topic and the current choice. Open its source to see where the team made that decision. The collaborator filter only changes the chat list.
6. Click **Connect this computer**, copy the setup prompt and paste it into your agent chat in the demo folder. Then ask **“Download project context.”** The agent can save the same shared history as the website download. [Agent setup](shared-history.md#download-project-context-in-your-agent)

**Last updated** shows the latest dated event in the shared chat, falling back to the sync or creation time for undated history. **Waiting for sharing device** means the computer sharing that chat has stopped checking in. Its stored history remains readable. The connector sends updates from the sharing computer. MCP gives Codex and Claude Code access to context that teammates have already shared.

The creator owns the project. The owner can promote a member to admin or remove that role. Removing a collaborator stops future syncs and preserves previously shared chats. The owner and admins can delete the project after confirmation. Original chat files stay on their devices.

The progress brief and decision table each use the open project’s shared history and run on demand. Either request can incur API charges. A request over the 120,000-character input budget is declined before contacting the provider. The full text export remains available. Generated results stay in the viewing tab.

The starter project can use OpenRouter for both summaries through `.workspace/summary-model.json` (or `.workspace/sample/summary-model.json` for sample chats). The file contains `env_file`, the path to the local environment file with the API key, and `model`, the OpenRouter model ID. To choose a project model, an owner or admin opens **Project settings → Model settings**, selects the provider, enters its model ID and API key, and clicks **Connect model**. Keys entered on the website stay in server memory.

## Source access

For the one-Mac demo, use **Claude Code as Weiwei** and **Codex as Sophia**. Open the same dedicated demo folder in each tool. Start CoForge with `python3 scripts/workspace.py --project /path/to/demo-project`. Each account’s picker shows only that tool’s chats from the approved folder and its subdirectories. The CS146S course folder, its subdirectories, and ancestors are excluded. Approval lasts for this launch. The bridge checks canonical directory paths and refuses to upload a chat with a recorded switch outside the approved folder.

Start with no folder to use already-shared context with local chat discovery turned off for both accounts. For a rehearsal using synthetic chats, start with `--sample-chats` instead. Neither setup shares anything until you select a chat. Sharing the same source again updates its existing project copy. Original logs stay on the device. Previously shared chats retain their original owner and provider, including examples from an earlier demo setup.

This launcher is local only: it binds to 127.0.0.1 and its connector bridge checks the host, request origin, authenticated account and workspace membership. It does not enable host-log discovery in the ordinary account server. Installing on another computer or hosting for actual remote teammates still uses the separate connector workflow in [shared-history.md](shared-history.md).

## Runtime

- `.workspace/workspace.db`: this local account workspace. Existing `.expo/` and `.demo/` databases are untouched.
- `.workspace/local-connector/`: private per-account capture credentials and selected chats. No arbitrary paths or local-chat sharing operations are exposed to MCP.
- `--sample-chats`: separate `.workspace/sample/` database, credentials and synthetic source roots for both accounts. It does not discover real private chats.
- `--no-build`: reuse an already built frontend. `--port 8021`: choose another free local port.
- Ctrl-C stops this foreground server and watcher. Stored accounts and history remain.

The new workspace is the default page. `?advanced=1` opens the existing administration interface. The old `?expo=1` link now opens the normal login page.

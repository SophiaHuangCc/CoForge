# CoForge · final project evidence

## Two bullets for the presentation

- One GitHub check exercises chat sharing, cited summaries, decisions by topic and agent access. The first verified PR run took **75 seconds** with two synthetic accounts and **zero model API calls**. [GitHub run](https://github.com/SophiaHuangCc/CoForge/actions/runs/48555479460)
- We restart the release server in CI and verify that its saved project survives. The deployment configuration releases green changes to a connected host. [Restart test](../qa/test_release.py) · [Deployment PR](https://github.com/SophiaHuangCc/CoForge/pull/3)

## What the demo proves

| Feature | What a teammate does | What we verify |
| --- | --- | --- |
| Share context | Weiwei selects a Claude Code chat. Sophia opens it and reads the transcript. | Only approved sources appear. Sharing again updates one chat. Removing one chat stops its updates and excludes it from project context. The other chats and computer stay connected. Only its sharer can change auto-sync. [Sharing tests](../backend/tests/test_local_workspace.py) · [UI tests](../frontend/tests/simpleWorkspace.test.tsx) |
| Project summary | Click **Summarize project** to see the goal and current progress in up to 200 characters. | The request includes both contributors' shared chats in this project, even with one person selected. Citations resolve to original messages. Invalid or overlong output is rejected. [Summary tests](../backend/tests/test_project_context.py) |
| Decisions by topic | Click **Find decisions** to see the choices the team made and open their evidence. | Rows need distinct topics and verifiable quotations. A discussion containing only options can return an empty table. [Decision tests](../backend/tests/test_project_context.py) · [Provider adapter tests](../backend/tests/test_openrouter.py) |
| Computer sharing | Paste the project prompt once, then select a chat on the website. Auto-sync keeps working after the setup chat closes. | Verified on macOS with synthetic Codex and Claude Code logs in isolated accounts and folders. [Upload permissions](../backend/tests/test_sharing_devices.py) · [Sync and pause](../backend/tests/test_sharing_worker.py) |
| Agent access | Copy one setup prompt into Codex or Claude Code, then ask it to download project context. | One paste starts a private background helper and grants the assistant read-only access. Only the chat owner can select a title for upload or enable auto-sync. A real MCP process saves the same shared history as the website. Expired or reused codes fail. [Pairing](../backend/tests/test_agent_pairings.py) · [Installation](../backend/tests/test_agent_setup.py) · [MCP export](../backend/tests/test_two_computers.py) |

The project activity calendar shows one year of shared chat contributions. Each square counts distinct chats first shared or updated with new content that UTC day. Polls, retries and repeated submissions of the same chat on the same day add nothing. A removed share disappears from the totals. Older databases retain the known first-share date for each chat. Recording daily changes begins with the calendar release. The chart supports touch and keyboard navigation. [Synthetic demo screenshot](evidence/synthetic-project-calendar.png) · [Activity tests](../backend/tests/test_project_context.py)

## Software design and AI tools

React and TypeScript render the website. Vite builds static assets that the FastAPI server serves alongside the REST API. SQLite stores projects, memberships, selected conversations and ordered message events in relational tables. Keeping one database file makes a small team deployment easy to restart and back up. [Frontend](../frontend/src/Workspace.tsx) · [API](../backend/app/main.py) · [Schema](../backend/app/db.py)

The connector reads selected local logs and syncs redacted events. A tool call or result can be preserved when the sharer chooses that detail level. Raw personal logs stay on the device. The summary and decision table are generated on demand from shared events and shown in the viewing tab. The expo uses OpenRouter. The MCP adapter and project skill let each coding assistant read the same project through the API. [Connector](../clients/coforge.py) · [Summarizer](../backend/app/project_context.py) · [MCP adapter](../clients/context_mcp.py) · [Skill](../clients/skills/coforge-project-context/SKILL.md)

Weiwei set the product requirements and reviewed the interface. Codex helped implement the UI, backend, tests and release workflow. Sophia is the second account in the one-computer demo. Two examples show how feedback changed the software.

| Feedback | Implementation and evidence |
| --- | --- |
| “It is within one project.” | The report query checks membership and selects shared events by project. Tests include a second project and a removed chat to confirm neither enters the prompt. [Project tests](../backend/tests/test_project_context.py) |
| “Should be a knob.” | Both accounts see the switch. The browser test checks its visible thumb and confirms the second account cannot toggle someone else's chat. [Browser test](../qa/test_demo.py) |

## Review, test and release

1. **Review the change.** Use the PR checklist to record what changed, who reviewed it, what they found and the test that checks it. A green job supplies test evidence. Independent reviewer sign-off appears separately in GitHub. [Review checklist](https://github.com/SophiaHuangCc/CoForge/blob/main/.github/pull_request_template.md)
2. **Open Project checks.** Unfiltered PRs to `main` and pushes to `main` run the same check, including CSS-only edits. It runs selected pytest and Vitest tests, type-checks and builds the site, exercises the built site in Chrome, and restarts the release server. Test reports, backend statement and branch coverage, and one synthetic screenshot are downloadable from the run. The coverage report measures the selected backend tests in their Python process. Model responses are fixtures, so a green check verifies integration and citation handling. Live model quality requires a separate evaluation. [Check script](../scripts/check-core.sh)
3. **Release after green.** After a push to `main` passes Project checks, GitHub Actions sends the tested commit SHA to Render. Save the service's deploy hook as the Actions repository secret `RENDER_DEPLOY_HOOK_URL` to enable this step. Removing it after grading skips deployment and keeps CI running. The Blueprint disables Render's separate commit trigger and configures a 1 GB persistent disk for SQLite at `/var/data`. Verify a release by matching the live Render commit to the GitHub run and checking `/api/ready`. [Workflow](../../.github/workflows/coforge.yml) · [Blueprint](../../render.yaml) · [Render deploy hooks](https://render.com/docs/deploy-hooks)

For the full suite, run `bash scripts/check.sh` locally. After the workflow reaches the default branch, **Actions → CoForge → Run workflow → Also run the complete regression suite** runs it on GitHub. The native Claude registration check also runs when that CLI is installed. The shared-history parsing, protocol and access checks run independently of either assistant's installation.

GitHub reports the result automatically. At the time of this draft, `main` has no branch protection. A repository administrator can require **Project checks** and a reviewer approval before merge.

## Verification record

| Evidence | Result |
| --- | --- |
| GitHub, feature PR | The job ran for 75 seconds from runner start to finish. The first green run had uploaded no evidence because the output directory was hidden. We fixed the upload, made a missing bundle fail the check, and verified the rerun published it. [PR](https://github.com/SophiaHuangCc/CoForge/pull/2) · [Verified run and artifact](https://github.com/SophiaHuangCc/CoForge/actions/runs/48555479460) |
| Local fast check with calendar | 143 backend tests, 41 UI tests and two end-to-end checks passed. The selected Python tests measured 66% combined statement and branch coverage across the backend. Chrome checked the owner switch, keyboard navigation and touch selection at phone width. [Backend scope](../scripts/check-core.sh) · [Browser test](../qa/test_demo.py) |
| Database review | The complete suite caught two test assumptions in the calendar migration. The deletion test now compares every stored row including composite-key tables, and the upgrade test checks schema version 9. Both suites now run on every PR. [Deletion tests](../backend/tests/test_project_delete.py) · [Migration tests](../backend/tests/test_project_roles.py) |
| Hosted configuration | On December 10, 2026 we verified the public sign-in page, a ready response from `/api/ready` and the 1 GB persistent disk mounted at `/var/data`. A grader signed in, read two synthetic shared chats and downloaded both individual and combined text exports. [Week-long expo deployment](https://coforge-8gyh.onrender.com) |

- On December 10, the hosted expo project called GPT-4.1 through OpenRouter and displayed a project summary and a topic decision with a citation to its source message. CI uses synthetic provider responses for repeatable checks. [Project-scoped AI](https://github.com/SophiaHuangCc/CoForge/pull/4)
- Codex and the Claude Code CLI each used CoForge’s MCP client from Render to read six shared messages and download the combined transcript. The Claude CLI check used scripted tool calls to verify the connection and file transfer. [Hosted export fix](https://github.com/SophiaHuangCc/CoForge/pull/5)

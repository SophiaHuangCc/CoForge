# CoForge · final project evidence

## For the presentation

- Every pull request and merge to `main` runs one GitHub check covering chat sharing, project summaries, decisions by topic, and agent access. Two accounts exercise the built website with synthetic chats and zero model API calls.

## What the demo proves

| Feature | What a teammate does | What we verify |
| --- | --- | --- |
| Share context | Weiwei selects a Claude Code chat. Sophia opens it and reads the transcript. | Only approved sources appear. Sharing again updates one chat. Both see its switch and last update. Only its sharer can change auto-sync. [Sharing tests](../backend/tests/test_local_workspace.py) · [UI tests](../frontend/tests/simpleWorkspace.test.tsx) |
| Project summary | Click **Summarize project** to see the goal and current progress in up to 200 characters. | The request includes both contributors' shared chats in this project, even with one person selected. Citations resolve to original messages. Invalid or overlong output is rejected. [Summary tests](../backend/tests/test_project_context.py) |
| Decisions by topic | Click **Find decisions** to see the choices the team made and open their evidence. | Rows need distinct topics and verifiable quotations. A discussion containing only options can return an empty table. [Decision tests](../backend/tests/test_project_context.py) · [Provider adapter tests](../backend/tests/test_openrouter.py) |
| Agent access | Copy one setup prompt into Codex or Claude Code, then ask it to download project context. | A single-use code grants read-only access for one user and project. A real MCP process saves the same shared history as the website. Expired or reused codes fail. [Pairing](../backend/tests/test_agent_pairings.py) · [Installation](../backend/tests/test_agent_setup.py) · [MCP export](../backend/tests/test_two_computers.py) |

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
2. **Open Project checks.** Unfiltered PRs to `main` and pushes to `main` run the same check, including CSS-only edits. It runs selected pytest and Vitest tests, type-checks and builds the site, exercises the built site in Chrome, and saves the test results. Test reports, backend statement and branch coverage, and one synthetic screenshot are downloadable from the run. The coverage report measures the selected backend tests in their Python process. Model responses are fixtures, so a green check verifies integration and citation handling. Live model quality requires a separate evaluation. [Check script](../scripts/check-core.sh)

For the full suite, run `bash scripts/check.sh` locally. After the workflow reaches the default branch, **Actions → CoForge → Run workflow → Also run the complete regression suite** runs it on GitHub. The native Claude registration check also runs when that CLI is installed. The shared-history parsing, protocol and access checks run independently of either assistant's installation.

GitHub reports the result automatically. At the time of this draft, `main` has no branch protection. A repository administrator can require **Project checks** and a reviewer approval before merge.

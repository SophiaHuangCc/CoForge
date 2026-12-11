# CoForge

A shared project space for teammates who each work with their own AI coding assistant. A teammate connects one of their Codex or Claude Code chats to a project. The team reads it on the website, gets a short project summary and a table of decisions, and lets their own assistants read the same history.

- **Live app:** https://coforge-8gyh.onrender.com
- **The app, setup and usage:** [coforge/README.md](coforge/README.md)
- **Design and decisions:** [coforge/docs/shared-history.md](coforge/docs/shared-history.md)
- **Rules for coding agents:** [coforge/AGENTS.md](coforge/AGENTS.md)
- **Checks:** from `coforge/`, run `bash scripts/check-core.sh`
- **Deployment:** GitHub Actions runs the checks, then Render deploys `coforge/` ([render.yaml](render.yaml))

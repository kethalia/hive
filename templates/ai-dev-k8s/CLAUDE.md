# Development and Orchestration Workspace

Use repository-local source, Git history, issues, and `AGENTS.md` files as the source of truth. Keep
changes scoped, preserve user work, and run the narrowest relevant checks before broader validation.

This is the persistent primary workspace. Keep repository implementation and coordination visible in
the TUI, ask questions when a decision changes behavior, and preserve the clones and worktrees here
as the source of truth for active objectives.

For a requested GitHub clone in Codex, call `clone_github_repository` on
`hive_github_clone` with `repository` set to `OWNER/REPO`. It asks for approval,
returns the path under `~/projects` and leaves existing checkouts untouched.
Open the returned directory as the project. Choosing the whole home can
prevent the sandbox from trusting the Bubblewrap helper in `~/.local/bin`.
Use approved network commands for Git operations in an existing checkout.

Before launching a specialist workspace, run `coder templates list` and `coder list`, then reuse an
existing healthy workspace when its project and isolation boundary match. Create a new workspace only
when desktop tooling, credentials, dependencies, or resources need isolation. Starting, stopping, and
inspecting workspaces are normal orchestration operations. After completing a bounded specialist
task, preserve its changes and evidence and follow the shared workspace cleanup contract below.

The headless workspace includes Codex, Claude Code, Node.js, Foundry, GitHub tooling, code-server,
File Browser, Coder CLI, and tmux. Route Chrome, Playwright, and visual browser validation to Browser
Testing; route game, electronics, and privileged infrastructure work to their matching specialist
profiles. Do not assume a host Docker socket, GPU, physical device, or production credential exists.

Use only vendor-published or OpenAI-curated skills and plugins, or sources explicitly approved
in the Shared skills section or by the workspace owner. Do not install locally authored
domain-expertise prompts without explicit expert review. Do not require or sync an Obsidian vault.

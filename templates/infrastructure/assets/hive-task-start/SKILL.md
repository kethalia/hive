---
name: hive-task-start
description: Select relevant installed skills before starting a Hive workspace task and when the task enters a new phase.
---

From the task repository, check this client’s automatic skill descriptions. Include manual
options by running `~/.local/bin/hive-shared-skills --list-options codex` for Codex or
`~/.local/bin/hive-shared-skills --list-options claude` for Claude when the helper is available.
If the lookup is unavailable, use the client’s visible catalog.

Use matching automatic skills directly. Treat options outside the automatic list as manual.
If a manual skill would materially help, name the best match,
explain what it would do for this task, and ask once. A yes in ordinary language or a request for that workflow already
counts as approval. Give the exact slash command if the client requires it. Continue independent
work while waiting. If nothing fits, proceed with the task.

---
"hive-web": patch
---

Let Hive remove completed worktrees when Linux hides the open files of standard detached SSH and GPG agents. Other unreadable processes owned by the workspace user still block cleanup, and Hive reports their process IDs.

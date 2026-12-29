# Workspace Template Profiles

Hive ships five deployable Coder templates for interactive work in the Kubernetes cluster. Templates
define the environment and capability boundary; tmux/TUI sessions remain the conversation boundary
inside each workspace.

## Catalog

| Template | Profile | Image variant | Surface | Default resources |
| --- | --- | --- | --- | --- |
| `ai-dev-k8s` | Development & orchestration | `cli` or `desktop` | TUI, VS Code, files, optional desktop | 2 CPU, 16 GiB RAM, 100 GiB home |
| `browser-testing` | Browser testing | `browser` | Chrome, Playwright, desktop | 4 CPU, 8 GiB RAM, 50 GiB home |
| `game-dev` | Game development | `game` | Unity, Blender, desktop | 6 CPU, 16 GiB RAM, 150 GiB home |
| `electronics` | Electronics | `electronics` | KiCad, desktop | 4 CPU, 8 GiB RAM, 100 GiB home |
| `infrastructure` | Infrastructure | `infrastructure` | Terraform, kubectl, Helm, Argo CD | 4 CPU, 8 GiB RAM, 75 GiB home |

There is no Docker-backed workspace template in the catalog. Every template provisions a non-root
Kubernetes Deployment and a persistent Longhorn home volume in the `coder` namespace.

## Capability boundaries

Each `profile.json` declares its image variant and explicit capabilities. Terraform uses those flags
to decide which Coder scripts, applications, and modules exist; the image build uses the variant to
decide which binaries are present.

| Capability | Development | Browser | Game | Electronics | Infrastructure |
| --- | ---: | ---: | ---: | ---: | ---: |
| Claude Code, Codex, tmux, CLI baseline | Yes | Yes | Yes | Yes | Yes |
| Coder workspace orchestration | Yes | No | No | No | No |
| GitHub external authentication | Yes | Yes | Yes | Yes | Yes |
| code-server and File Browser | Yes | Yes | Yes | Yes | Yes |
| XFCE and KasmVNC | Optional | Yes | Yes | Yes | No |
| Chrome | No | Yes | Unity authentication | No | No |
| Playwright MCP | No | Yes | No | No | No |
| Unity Hub and Blender | No | No | Yes | No | No |
| KiCad | No | No | No | Yes | No |
| Terraform, kubectl, Helm, and Argo CD | No | No | No | No | Yes |

The software profile uses the `cli` image by default. Set **Graphical desktop** in Coder
to select the `desktop` image on the next build. The setting is mutable. Coordinate the
restart with active users. Both choices use the same persistent home and resource requests.
The desktop image adds XFCE and KasmVNC. Smoke tests exclude Chrome, Unity, Blender, KiCad
and infrastructure tools from both images.

The desktop uses the existing owner-only Coder app on loopback. Hive shows **Open Desktop**
when the software workspace agent advertises that app. Set `enable_desktop=false` on a
subsequent build to return to the headless image.

The `browser` capability controls browser automation, MCP configuration, and screenshot/HTML helpers.
Game Development keeps that flag disabled while including Chrome for interactive Unity Hub sign-in.
Its image supplies system browser defaults and the `unityhub://` callback handler; user preferences
in the persistent home take precedence.

## Source layout

`templates/ai-dev-k8s` is the canonical Kubernetes scaffold. Browser Testing, Game Development,
Electronics, and Infrastructure contain synchronized Terraform and startup scripts plus their own:

- `profile.json` for image variant, capabilities, resources, and editor extensions
- `CLAUDE.md` for agent behavior and safety boundaries
- `WORKSPACE_ROUTING.md`, synchronized from `ai-dev-k8s`, for the shared catalog and TUI handoff
  contract
- `WORKSPACE.md` for the generated `~/README.md` quick start
- `repositories.txt` for the narrow first-start repository set
- `README.md` for operator-facing deployment notes

After changing canonical Terraform, routing guidance, or scripts, synchronize and verify every
profile:

```bash
pnpm templates:sync
pnpm templates:check
pnpm test:templates
```

Generated scaffold files are committed so every directory remains directly deployable with the Coder
CLI; the push worker does not need a build step or symlink support.

On every workspace start, Hive refreshes the template-managed global agent context at
`~/.codex/AGENTS.md` and `~/.claude/CLAUDE.md`. Repository-local instruction files remain owned by
their repositories and layer on top of that workspace context. If an agent configuration directory
is itself a symlink, Hive warns and preserves it instead of writing through to the linked target.

## Specialist workspace cleanup

The primary software workspace records each specialist's identity before handing off work:
Coder deployment URL, workspace UUID, owner UUID, template UUID, creation timestamp, task identity,
and whether it created the workspace as disposable or reused it. The record comes from the
primary's own creation or inspection and remains with its task evidence. Automatic deletion uses
the software-only `hive-workspace` executable installed by the template, not an agent's reading of
those records. Its `create` command obtains the actual workspace creation response and writes a
signed private receipt. It cannot import a handoff receipt or adopt an existing workspace.

After verifying completion, preserve an evidence file under the primary's `~/projects` and run
`hive-workspace complete <uuid> --task <task> --evidence <file>`. Then run
`hive-workspace cleanup <uuid> --task <task>` to stop it; after the stop succeeds, rerun cleanup to
delete it. Task, deployment, primary, signature, preserved evidence, fresh identity, and stopped-build
checks execute in Python independently of repository-local `AGENTS.md` or handoff text. Refusal
means retention and investigation, without falling back to raw deletion. The HMAC key and receipts
stay in the primary's private `~/.local/state/hive/workspaces`; exported evidence cannot replace them.
Completion and cleanup hash evidence incrementally with reads capped at 1 MiB, so large traces and
archives do not need to fit in memory. Evidence size is not capped by the helper.

On 2026-10-14, the owner explicitly chose to retain automatic cleanup and trust the primary agent's
completion decision. `complete` intentionally has no out-of-band approval requirement. Signing a
receipt authenticates the primary's recorded transition; it does not independently prove that the
task is finished or that the workspace has no other active work. Repository/handoff instructions
could influence the primary into signing premature completion, and cleanup could then stop and
delete that task's disposable workspace. This residual completion-authorization risk is accepted
for verified task-created disposables. HMAC and identity checks provide record/target integrity,
not an independent completion authorization boundary.

Before each stop or delete, the primary checks fresh Coder metadata against its record and targets
the verified workspace UUID. A reused name cannot identify a replacement workspace. Missing or
mismatched evidence causes retention and investigation in the primary TUI. Completion, preserved
results, and absence of unrelated active work must also be checked against primary task context.
Automatic deletion remains authorized for verified disposable workspaces created for the completed
task; reused and persistent workspaces require explicit user authorization of the exact deletion
target. The trusted primary still has owner credentials and can bypass the helper; protecting against
a compromised primary would require a separate credential broker or Coder permission boundary.

Publish and activate the updated template versions first. Existing workspaces must use
`coder update <workspace-name>` (which stops a running workspace, updates it, and starts it), or have
automatic template updates explicitly enabled before a subsequent start. A restart alone with the
default/manual update policy keeps the old version. Coordinate updates with active tasks, then
verify the workspace's latest build uses the intended template version, startup succeeded, the
software profile has `~/.local/bin/hive-workspace`, and the managed agent files contain this contract.
See [Coder workspace updates](https://coder.com/docs/user-guides/workspace-management#update-workspaces).

## AI tool updates

Hive follows the latest release channel for Codex and Claude Code in all five profiles.
Every workspace startup runs `npm install -g @openai/codex@latest` and the installed native
`claude install latest` updater, even when a CLI already exists in the persistent home.
The explicit Claude target also selects the latest channel for subsequent native auto-updates.
See [OpenAI's update command](https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex#quickstart-using-goals)
and [Claude's native installer and channels](https://code.claude.com/docs/en/setup#install-a-specific-version).

Each startup refresh has a 120-second limit plus a 10-second termination grace period.
Codex registry retries are bounded. A failed/offline refresh reports a warning and uses an
available working CLI; startup does not delete an installation before attempting an update.
The checksum-verified Claude binary baked into the image bootstraps its native updater.
If that CLI is missing, startup warns that the image installation needs repair.
Network failures can leave a previous release in use until the next successful refresh.

The owner explicitly chose latest AI tools on 2026-10-14, accepting automatic execution of
new vendor releases without per-release repository review. This policy covers the two AI
CLIs; curated skill/plugin revisions and image download checks remain managed separately.
After publishing these template changes, update each workspace to the new template version
before its next startup to enable the Claude refresh in existing workspaces.

Hive does not set shared Codex daemon feature flags. Codex's background server can update
independently while a workspace remains running.
If its version differs from the CLI, run `codex update` and start a fresh session.
A feature-settings prompt can still occur between clients with different configurations;
use the prompt's run-without-daemon option while other sessions are active. Hive does not
restart the shared server automatically because doing so can interrupt other work.

## Codex Cloudflare authentication

On every workspace start, all five templates register `cloudflare-api` in
`~/.codex/config.toml` when that server is missing, using Cloudflare's official
`https://mcp.cloudflare.com/mcp` endpoint. Existing server settings, including a custom URL or
`enabled = false`, are preserved. This explicit registration makes the server available to
`codex mcp login` independently of the Cloudflare plugin.

After starting a workspace with the updated template, authenticate interactively:

```bash
codex mcp login cloudflare-api
```

Open the printed authorization URL in your browser and complete Cloudflare's OAuth flow. Startup
does not initiate login or wait for browser authorization. Invalid TOML or a table layout that
cannot accept the defaults is preserved with a warning for manual correction.

## Publish

For a registered KubeVirt primary, follow the
[private VM resize procedure](../scripts/release/primary-vm/README.md) or the
[registered desktop release](../scripts/release/primary-vm/desktop.md).
Skip the public `ai-dev-k8s` push below for that deployment.

Authenticate the Coder CLI, then push the applicable pod templates from the repository root:

```bash
coder templates push ai-dev-k8s --directory templates/ai-dev-k8s --yes
coder templates push browser-testing --directory templates/browser-testing --yes
coder templates push game-dev --directory templates/game-dev --yes
coder templates push electronics --directory templates/electronics --yes
coder templates push infrastructure --directory templates/infrastructure --yes
```

The Hive Templates page exposes this same catalog and streams each push. A newly added template is
reported as stale until its first successful push.

## Retired orchestrator profile

`ai-dev-k8s` is the persistent command center because it owns the durable repository clones and
worktrees needed to understand and execute an objective. It can inspect, launch, resume, and stop
specialist workspaces while continuing to handle ordinary software implementation itself.

The former `orchestrator` source template is no longer published or offered in Hive's launch flow.
Hive still recognizes existing workspaces created from it as terminal-only, so this repository change
does not delete or mutate their Coder resources. An administrator can archive the remote template
after any required workspace migration is complete.

## Image rollout

`docker/hive-base/Dockerfile` builds `cli`, `desktop`, `infrastructure`, `browser`, `game`, and `electronics`
variants. Pull-request CI builds every variant and verifies both required and forbidden commands.
After a change lands on `main`, the workflow pushes all six tested image variants and opens a
follow-up PR that pins the synchronized profiles to the digest for their variant.

The software profile keeps the CLI pin in `image` and the optional pin in `desktop_image`.
The first release sets `desktop_image` to a digest after the desktop image passes its checks.
Until that pin is present and distinct from the CLI pin, Coder hides the switch.

When introducing a new variant, the profile keeps the variant matching its existing digest and
declares `pending_image_variant`. The digest workflow replaces the digest, promotes that pending
variant, and removes the marker in the same follow-up commit; no repository revision contains a
mismatched expected variant and image.

## Validation

Restricted Codex filesystem profiles require working nested namespaces and mount
operations. Use the on-demand **Codex restricted sandbox readiness** terminal app and
the [sandbox runbook](codex-restricted-sandbox.md) before enabling a node-local
AppArmor policy. A sandbox startup failure is not evidence of read isolation.
The policy opt-in remains disabled pending node-policy and canary validation.

Before publishing:

1. Run `pnpm templates:check` and `pnpm test:templates`.
2. Confirm each `profile.json` has the intended capabilities, image variant, resources, and profile
   ID.
3. Push the template and create a fresh workspace rather than relying only on an existing PVC.
4. Verify Coder SSH, the Hive TUI, agent login, declared apps, repository bootstrap, workspace
   discovery from `ai-dev-k8s`, and stop/start persistence.
5. Confirm excluded apps are absent: especially Desktop in CLI profiles, Chrome outside Browser
   Testing and Game Development, and Playwright outside Browser Testing.
6. Perform domain checks in the matching profile. GPU, physical electronics, and live infrastructure
   access remain explicit external capabilities rather than template assumptions.

## Repository bootstrap and task checkouts

Startup seeds `~/repositories.txt` only when absent. Existing files, including empty manifests and
symlinks, remain user-owned, so workspace updates no longer restore retired repositories. New
template defaults are not appended to existing manifests; desired additions are explicit local edits.
The clone helper recognizes both `.git` directories and worktree `.git` files as existing checkouts.

The shared agent context requires a primary clone at `projects/<owner>/<repo>`, reuse of existing
checkouts when isolation permits, and grouped task worktrees at
`projects/<owner>/.worktrees/<repo>/<task>`. Dependencies and generated outputs are created only when
needed, using each repo's package manager and lockfile; no shared mutable `node_modules` directory is
introduced. Package data can continue to share the pnpm store on the home filesystem.

`hive-worktree` is installed at startup. Only the software profile performs repository lifecycle
operations. `create <primary> <task> --branch <branch>` reuses a task checkout or creates a grouped
worktree. `adopt <primary> <existing-task-path>` registers the validated checkout as active without
changing its files. Re-adoption clears earlier completion markers, including when a checkout was
recreated manually at the same path. `complete <task-path>` marks a clean task completed and removes
its checkout when idle. `prune` retries cleanup. Completion and adoption are explicit, never inferred from a directory date.

The software template schedules **Completed task worktree cleanup** daily at 06:55 UTC, separately
from cache maintenance. It examines at most 200 lifecycle records within an 80-second cooperative
budget and a 110-second outer limit. A persisted cursor rotates this bounded scan so later completed
records are retried even when earlier records remain active, malformed, or unremovable. A nonblocking
owner lock serializes lifecycle writers. Active
process working directories and open files defer removal, including idle terminals rooted in a task
checkout. Source changes, untracked files, ignored files outside recognized generated directories,
changed branches or completed HEADs, locked worktrees, nested repositories (including bare repositories),
sockets and other special filesystem nodes, and filesystem mounts
also prevent removal. Git performs a final clean/locked check without force. Branches remain in the
primary repo; a unique detached commit receives a recovery branch before its worktree is removed.
Recovery names include the commit and avoid existing refs when a task path is reused. Successfully
recreating a missing checkout replaces its stale lifecycle record with an active record.
The cleanup never discovers candidates by age or deletes primary/unmanaged checkouts. Existing
accumulated checkouts therefore need explicit task ownership review and adoption before completion.

The same explicit adoption and completion rules cover registered Codex checkouts at
`~/.codex/worktrees/<task>/<repo>` when the repository name and primary Git directory match.
A completed checkout may include an ignored Cargo target beside a tracked manifest with
compiler metadata and recognized build profiles. Unexpected files at the target root, such as
packaged releases, still require review.

## Software home storage reserve

The **Home storage pressure** field refreshes every minute. It warns at 80% utilization
and shows low space below 15 GiB available on the persistent home filesystem.
`hive-worktree storage --status` shows the same reading. Run `hive-worktree storage`
to preview candidates. Byte counts include hard links and can exceed actual savings.

The software agent runs **Home storage reserve** on startup without blocking login and
then every 15 minutes. It runs the equivalent of `hive-worktree storage --apply`, which
stops once 15 GiB is available. The reserve is a target. If nothing qualifies, the warning
remains. Each run has an 80-second scan budget and a 110-second outer timeout. The
maintenance log reports paths, cache sizes and the actual change in available bytes.

- Check primary clones and registered project and Codex worktrees. Skip locked or busy
  checkouts. Only ignored, untracked Cargo `deps` and `incremental` caches in debug or release
  profiles and Next.js Webpack packs idle for at least 48 hours qualify. Keep packaged outputs,
  installed dependencies, source trees, conversation data and existing evidence.
- Only a task directory under `~/projects/.disposable-evidence/` with a `.hive-disposable`
  marker qualifies for evidence expiration. Preserve final evidence outside that directory.
  The marker and all contents must be at least seven days old.
- The scanner checks open files and working directories, mount points, entry types and
  modification times. It rechecks the detached directory before deletion. Inspect any
  reported `.hive-hold-*` directory for concurrent changes before recovering its contents.
- At startup, the installer restores dangling links into `/tmp` for Corepack, pnpm, node-gyp,
  TypeScript, uv, GitHub CLI and pip under `~/.cache`. It keeps each original destination
  as a sibling link ending in `.hive-old-link`. Working links are preserved.

## Scheduled workspace cache maintenance

Every profile includes a Coder agent script named **Daily development cache maintenance**.
It runs daily at 06:45 UTC while the workspace is running, using Coder's
[six-field script scheduler](https://registry.terraform.io/providers/coder/coder/2.18.0/docs/resources/script).
It does not require systemd or a separate cron daemon, run at startup, or block
login. A stopped workspace skips that occurrence and waits for the next schedule
after it starts.

The script calls `npm cache verify` as the workspace owner with low CPU priority
and a nine-minute execution limit (ten minutes for the whole Coder script). It
accepts only the standard `$HOME/.npm` directory and refuses symlinked caches or
redirected cache objects or logs. Npm verifies cached objects and removes its own garbage;
valid package data may remain, so reclaimed space can be zero. Git probe timeouts skip that
repository while maintenance continues. Discovery skips common generated trees (including
Unity `Library`, Python virtual environments, and Rust `target`) and stops after 5,000
directories or a 120-second cooperative time budget, leaving room in the 900-second
script window for the full 540-second npm verification allowance and completion reporting. Git probes use at most the remaining budget;
budget checks occur between directories and cache entries. Source and cache directories are streamed
without sorting or collecting all entries, with a shared limit of 50,000 inspected entries
(including metadata and unrelated files) in each phase per pass. Discovery retains only
the ancestor frontier rather than collecting complete child/file lists. A checkpoint in
`~/.cache/hive/turbo-prune-state.json` retains the depth-first directory frontier and
Linux directory cookies, so following runs seek directly past inspected entries without
replaying the prefix. Cookies are bound to the directory device/inode and reset when that
identity changes, on read errors, or at end of directory. Old entry-count checkpoints are
discarded. Completing discovery starts a fresh cycle to revisit entries affected by churn.
This uses the Linux/glibc workspace images; unsupported directory seeking skips that cache. Top-level project directories and detected Git roots at any depth are preserved even
when named `build`, `target`, `dist`, or `Library`, including the usual
`projects/<owner>/<repo>` layout and worktrees with a `.git` file. Both `<hash>.tar` and `<hash>.tar.zst` archives are eligible. Candidates move into a private
quarantine directory and are checked against the validated inode, modification time, and size
before deletion. Changed candidates are restored without overwriting a newly published
archive; if restoration conflicts or fails, the quarantine copy is retained and reported.
Only archives are removed;
metadata and manifest sidecars remain untouched, including orphan sidecars, to protect active
readers and concurrent writers. Small metadata files therefore accumulate, while large archive
payloads are reclaimed. Filesystem errors skip
the affected entry or cache and allow other repositories and npm verification to continue. It removes at most 2,000 recognized Turborepo cache archives older than seven
days per run under `$HOME/projects`. It skips tracked cache directories, follows
no symlinked paths, and preserves recent or unrecognized files. Source files,
dependencies, worktrees, agent conversations, and PVCs are outside its scope.

Inspect the script's Coder logs for timestamps, before/after KiB, and failures.
The template change takes effect when a workspace is updated to the new template
version; merging alone does not update existing workspace builds. Review one
workspace's first run before updating the remaining profiles. Removing the script
resource stops future scheduled runs after the next workspace update.

Node image/log retention and Longhorn snapshot cleanup remain separate policies
in `k8s-cluster`. This script does not activate those policies or post Telegram
messages directly.

The software profile reserves two CPU cores and can burst to its unchanged
12-core limit. This replaces the previous six-core reservation after reviewing
seven days of cluster metrics (observed per-pod 95th percentiles up to 1.15 cores).
The lower reservation improves scheduler headroom; it does not guarantee
failover when memory, GPU placement or single-instance applications constrain it.
Existing workspaces receive the new request and cache schedule on their next
template update. Do not restart an active primary workspace without coordinating
its running sessions.

## Large single-copy workspaces

The [cluster placement runbook](https://github.com/kethalia/k8s-cluster/blob/main/docs/runbooks/coder-placement.md)
covers the required storage class, node tag, policy and sandbox checks.
Complete that rollout before publishing these templates. New home and
Docker claims use `coder-local`. Each has one replica on k3s-03. Losing
that disk can permanently lose the workspace. Commit work outside the
workspace. The Coder database has separate storage and backups.

Choose `home_gib` once at creation. Use the smallest offered size that
fits the project. Sizes through 320 GiB are choices, subject to current
capacity. A Docker engine requires another 20 GiB and verified Sysbox
on k3s-03. Leave that option off while the runtime is unavailable there.
The templates require a hostname match and the installed sandbox version.
They cannot fail over to another node.

The primary's installed `hive-workspace` command checks the live capacity
before a disposable request. Browser and Infrastructure default to 8 and
6 GiB respectively for that command. Set `--home-gib 160` for a larger
one. Wait for one build to start before submitting another. If the check
refuses, inspect the node and recovery reserve. Do not retry with raw
workspace creation.

When updating an existing workspace, Terraform keeps the bound claim's
class and size. Compare both PVC UIDs and the PV handles before and after
a test stop and start. Keep the primary on its current build. Do not
roll a workspace with a new disk back to a template that replaces its
storage class. Publish a corrected version with both lifecycle protections
instead. A lost single-copy disk has no backup restore path.

# Workspace agents and disposable helpers

## Deployment and agent audit (2026-10-25)

The inspected Coder deployment reports 2.34.7. The GitOps upgrade targets mainline
2.38.2; GitHub's stable `latest` channel was 2.37.6. The Agents API is available,
but its model response contains no providers. Deployment configuration enables
AI Gateway routing and user keys. No license is installed; advanced template
scheduling/dormancy is not entitled. Empty experiments alone do not mean Agents
are unavailable.

After the GitOps upgrade, configure providers in **Admin settings → AI**, then add
models to the intended organization under **AI → Models**. Supply either centrally
managed credentials or permitted user keys. Test a small chat before broad rollout.
Codex and Claude CLI subscriptions/authentication are independent of credentials
used by the server-side Coder Agents harness. Coder Agents can use OpenAI,
Anthropic, and an OpenAI Compatible endpoint for a hosted or self-hosted open model.
An internal endpoint needs a scoped control-plane egress rule in k8s-cluster.

See the [Coder Agents setup](https://coder.com/docs/ai-coder/agents/getting-started)
and [provider/model configuration](https://coder.com/docs/ai-coder/agents/models).
The cluster upgrade, migration checks, backup precheck, and rollback procedure live
in `kethalia/k8s-cluster/docs/runbooks/coder-agents-upgrade.md`.

## Native CLIs and registry modules

Hive keeps the repository and terminal workspace stable while users choose a CLI
and provider. CLI conversation histories remain specific to that CLI. A model
change should carry a short handoff with the branch, current state, and next action.

- Claude Code uses the official registry module 5.5.2 with installation disabled;
  the existing bounded startup updater owns CLI installation. The v5 module removes
  the old Tasks/agentapi server; a native terminal launcher replaces its app.
- Codex uses the official `coder-labs/codex` registry module
  [5.5.0](https://github.com/coder/registry/releases/tag/release/coder-labs/codex/v5.5.0)
  across all five templates, with `install_codex = false` and `manage_config = false`.
  Hive keeps its bounded startup updater and native terminal launcher. The module
  leaves `config.toml` untouched, including when no config exists. No API-key or
  configuration inputs are passed, so existing user authentication is retained.
  This release requires Terraform 1.9 or newer. Existing workspaces adopt it only
  at a deliberate template update/rebuild.
- OpenCode is opt-in through the **OpenCode CLI** workspace parameter. Its official
  npm package is pinned to 1.19.4 for first installation; an existing installation
  is retained. The current coder-labs OpenCode module 0.1.3 still brings agentapi/
  Tasks dependencies, so this template uses a bounded CLI installer and terminal
  launcher. No additional web server, local model runtime, or model weights run in
  the helper workspace.
- code-server moves to the canonical `coder/code-server` module at 1.6.0, which
  merges user settings instead of overwriting them. coder-login moves to 1.1.1
  and remains restricted to the software profile. git-commit-signing 1.0.32 is
  current. Keep git-config 1.0.33: 1.0.35 adds a competing startup writer to the
  global Git config, while Hive already coordinates those writes with retries.

For OpenCode, use `/connect` for a provider and `/models` to select a model. For an
internal OpenAI-compatible service, configure its URL and model ID in your
user-owned `~/.config/opencode/opencode.json` following the
[official provider guide](https://opencode.ai/docs/providers/). Keep credentials in
its auth store or environment references, outside template source and Terraform
state. Verify tool calling and context limits against the selected model.

## Thin helpers

Browser Testing reserves 1 CPU / 4 GiB and Infrastructure reserves 500m CPU / 2 GiB.
Both retain 8 CPU / 16 GiB limits. Editor/File Browser services are disabled on these
two profiles. Browser retains Chrome, Playwright, and Desktop; Infrastructure retains
Terraform, Helm, kubectl, and Argo CD. New Infrastructure homes seed only the
cluster repository; existing user manifests are untouched. Persistent storage sizes are unchanged to
avoid unsupported volume shrink operations. Existing workspaces adopt template
changes at a deliberate update/rebuild; do not interrupt an active primary task.

The software, game, and electronics authoring workspaces retain their resources
and editing tools. Work that needs more guaranteed helper memory can adjust that
profile's reservation based on observed OOM or scheduling evidence.

## Completion-based cleanup

From the primary, inspect `coder templates list`, `coder list --all` and
`hive-workspace review` before provisioning. Repeat the inventory and review at handoff.
Compare UUIDs and report any workspace left behind, its owner and the next action.
Review lists signed active and completed tasks awaiting cleanup. A retained entry
requires investigation. A delete request can still fail after submission, so confirm
the workspace is gone in Coder. Stopped workspaces still reserve disk space.

Agents must use the installed helper for temporary workspaces, including experiments,
scripts and delegated tasks. Get explicit user approval before each exception and
record its purpose, owner, template, storage, expiry, cleanup owner and creation
identity. This agent rule does not revoke the primary's direct Coder permissions.
An approved exception requires manual tracking and separate retirement authority.

Reuse an appropriate healthy workspace when available. Create a disposable only
when isolation or required capabilities demand it:

```sh
hive-workspace create --task browser-check --name browser-check --template TEMPLATE_UUID
```

Browser Testing and Infrastructure template metadata also default to two-hour
autostop for future workspaces created through the Coder UI or API. These defaults
were applied to the inspected deployment. Reproduce them when setting up a new
deployment (template archive uploads do not carry scheduling metadata):

```sh
coder templates edit browser-testing --default-ttl 2h
coder templates edit infrastructure --default-ttl 2h
```

Existing workspace schedules remain owner-controlled. Close unused connections
when returning a reused helper, and stop it once no task is using it.

New disposables receive a two-hour autostop deadline, adjustable with
`--ttl-minutes` (15–1440). Active Coder connections extend the deadline, so close
idle connections when work ends. This is normal Coder autostop, not licensed
age-based dormancy. A detached process alone is not reliable activity evidence;
keep the Coder connection open while an unattended CLI is still working. Consult
[Coder activity detection](https://coder.com/docs/user-guides/workspace-scheduling).

Preserve code and validation evidence in the primary, verify the helper no longer
serves another task, then mark completion:

```sh
hive-workspace complete WORKSPACE_UUID --task browser-check --evidence /home/coder/projects/OWNER/REPO/EVIDENCE
hive-workspace cleanup WORKSPACE_UUID --task browser-check
```

The primary's scheduled reaper retries every five minutes while the primary is
running. It reports unfinished signed task UUIDs in the scheduled script logs.
Only a signed receipt explicitly marked complete authorizes cleanup. The helper stops the
workspace, waits for that exact stop build to succeed, then deletes it. Changed
identity, evidence, deployment, primary, or build retains the workspace. Old receipts
without a completion build checkpoint are retained. Reused, manually created,
persistent, primary, and active task workspaces are outside automatic deletion.
Do not bypass a refused cleanup with raw Coder deletion. Reused helpers may be
stopped when no longer in use, but remain available for later reuse.

# Codex restricted sandbox rollout

## Shared v2 policy

All five templates require the node selector
`hive.kethalia.com/codex-sandbox=hive-codex-v2` and apply
`localhost/hive-codex-v2` to the `dev` container. The `seed-home` init
container keeps its defaults. The workspace remains non-root, drops all
capabilities and disallows privilege escalation.

The [node policy](https://github.com/kethalia/k8s-cluster/tree/main/infrastructure/codex-sandbox)
lets the Codex filesystem helper remount the temporary root read-only during
thread startup. Writable remounts remain limited to descendants. The policy
revision is independent of the CLI version. The reviewed v2 SHA-256 is
`48c708e71461bbae761141b638b1e8e9edd8f7c730ef36da301bf275d5eb2ea8`.

Before publishing these templates, follow the node rollout guide and verify
both consumers of the shared policy. An old v1 label cannot schedule a v2
workspace. Keep capacity for old template versions during migration.
Never restart the primary workspace without explicit user authorization.

## Historical v1 evidence

On 2026-10-06, `daniel/codex-sandbox-infra` ran under `hive-codex-v1 (enforce)`.
An authenticated App Server turn executed a command, read its allowed fixture
and was denied access to an outside fixture. After a full Coder stop/start,
the same thread resumed and repeated that result. These results belong to
v1 and cannot establish v2 readiness.

The Infrastructure canary used the non-active template version
`sandbox-canary-20261006` and node `k3s-03`. After restart, pod UID was
`c013ff09-187f-4e52-bf99-82a997fe7421`, with actual image ID
`ghcr.io/kethalia/hive-base@sha256:cd6eee99fcd8e2afbcbdc116ad2630dba5c2a7e7d4bfe52e62c909bf14c4ef2f`.
The active global template remained unchanged.

Sanitized evidence in [checks/codex-sandbox/rollout](checks/codex-sandbox/rollout):

- `before-read.json` and `before-write.json`: both Linux permission modes pass.
- `after-read.json` and `after-write.json`: both pass after pod recreation.
- `start-report.json` and `resume-report.json`: same authenticated thread,
  completed commands, confirmed `hive-canary` profile, `OUTSIDE_DENIED` output.

The stricter verifier requires affirmative AppArmor, all five zero capability
masks and `NoNewPrivs: 1` before running probes. It verifies allowed reads,
scoped writes, denied outside reads/writes/creation, symlink escapes, a sibling
of the Codex executable, and network access against a live positive control.
Startup failures, unavailable tools and timeouts never count as denial evidence.

The App Server test uses synthetic data and a private temporary configuration.
Its reports contain no authentication. It validates the App Server API, not the
Studio UI or Studio's current client implementation. Studio still needs to use
these client requirements before its own acceptance check can pass:

- Readable roots include the exact native Codex ELF executable, because the
  sandbox re-enters it. Do not allow its entire installation or home directory.
- Permission profiles must have a valid `default_permissions` selection when
  configuration is reloaded for authenticated account/workspace routing.
- Use the validated bundled bubblewrap. A different helper requires revalidation.

## Run the diagnostic

Open **Codex restricted sandbox readiness** in the workspace, or run:

```sh
python3 templates/ai-dev-k8s/scripts/codex-sandbox-readiness.py
python3 templates/ai-dev-k8s/scripts/codex-sandbox-readiness.py --writable-fixture
```

The default is the native executable in Hive's persistent Linux x64 npm install.
Use `--codex /absolute/path/to/native/codex` for an isolated alternative with its
sibling `codex-resources/bwrap`. Hive uses the latest Codex release; the diagnostic
has no CLI version or helper-hash allowlist. It records the installed CLI version
and bundled helper SHA-256 for troubleshooting, requires a readable executable
helper, and runs the isolation probes against that installation. A newer version
or changed helper digest does not itself fail readiness.

The diagnostic never installs, downgrades, or replaces tools. If a future release
changes the sandbox interface or behavior, failed or inconclusive probes still
return nonzero. A successful run proves only the checks exercised on that runtime;
it does not guarantee compatibility with releases that have not run the probes.

The [installed-runtime receipt](checks/codex-sandbox/installed-runtime.json)
retains the full read-only and scoped-write outputs, including positive controls,
per-boundary results, external-fixture checks, and final fixture state. A passing
receipt records that execution; it does not verify package provenance or approve
a node-policy or template rollout.

The diagnostic uses private synthetic fixtures and no credentials or model
calls. It needs a writable runtime directory for a temporary sibling sentinel,
removes its fixtures, and returns nonzero unless all checks pass. The terminal
app has a 240-second limit and runs on demand.

## Promotion and rollback

After node validation, publish a non-active Infrastructure template and
test a disposable canary through restart and restricted thread resume.
Verify both diagnostics before promoting the remaining templates. Update
one workspace at a time and preserve homes and PVCs. Keep desktop and
application checks separate from the Linux isolation probes.

For rollback, pause new starts, confirm v1 capacity and restore the
previous template. Restart only affected canaries. Coordinate label changes
with all users of the shared policy. Keep each profile loaded until all
dependent containers and rollback versions have retired.

## Missing bubblewrap startup warning

`tools-ai.sh` exposes the installed Codex npm package's bundled helper as
`~/.local/bin/bwrap` when no `bwrap` command exists. It preserves existing
commands and occupied destinations, needs no root access, and skips unsupported
platforms or missing helpers. The symlink follows the stable npm package path
across updates; it does not copy or independently upgrade bubblewrap.

On the primary software workspace, Codex 0.160.1's App Server reproduced the
missing-helper warning with `/usr/bin:/bin` and started without that warning
with the link present. Both read-only and scoped-write boundary checks passed
using PATH selection of the same bundled helper (SHA-256
`77360cb751ccedc5971391444ac86a8a33c15b04d6b4a6fe45f5d25496e62c4c`).
The on-demand diagnostic accepts installed and future versions without a version
allowlist. Its isolated empty PATH continues to exercise bundled selection.

An already-open Codex session can retain its startup warning. Start a new Codex
session after the link is installed; a workspace restart is not needed for
that session to discover it.

## Registered KubeVirt guest

The guest can run Codex with scoped mounts, but Bubblewrap fails when it
tries to bind the full root or remount the guest's shared `/tmp`. The two
readiness probes above use their own profiles. Passing them alone does not
test the default used by a new session.

At each start, AI Tools checks the software profile and matches
`/etc/hive-owner` against the Coder workspace ID. Under the existing
maintenance lock it sets up `hive-workspace` in the default Codex home. The
profile inherits workspace writes and protected subpaths, allows reads of
the user's home and minimal system paths, disables network access and uses
a private `~/.cache/hive-codex-tmp` for `TMPDIR`. Tools that hardcode
`/tmp` need to use `TMPDIR` instead. Startup recreates missing scratch
storage even when the configuration is already present.

The installer preserves explicit sandbox or permission choices, existing
shell environment overrides, custom Codex homes and malformed configuration.
Check the AI Tools log for skipped setup. To opt out, choose a different
default and remove the Hive TMPDIR setting. An existing session can retain
its old profile. Verify the default in a new session with a workspace write,
`mktemp` and a denied write outside the workspace.

For a private VM release, start from the active registered archive. Update
only `scripts/tools-ai.sh` from the reviewed template after comparing its
previous version. Keep all private variables, guest files and storage
identities. Verify the inactive archive and variables before promotion.

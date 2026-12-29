# Registered primary desktop

This release records the transition of the existing ai-dev-02 guest from two
Linux accounts to one. The public pod images and their browser policies stay
the same. Never publish the pod directory over a registered VM or run the
guest hooks on the operator host.

## Reproduce an archive

Use the repository revision that shipped this release. The assembler needs
the original private Coder tar, including its unchanged VM resources, and
the reviewed shared `tools-ai.sh` from that revision. It checks both archive
hashes, never extracts the source, and writes a new private file. The
registration, variables, keys, disks, backups and private USB operator stay
outside Git.

```sh
set -eu
umask 077
stage=$(mktemp -d)
coder templates pull ai-dev-k8s --version vm-sandbox-04e4437a --tar > "$stage/base.tar"
for version in vm-coder-stage-03e9fc0a vm-coder-de561612 vm-desktop-057b20e2 vm-desktop-return-10910cfd
do
  python3 -B scripts/release/primary-vm/assemble.py "$version" "$stage/base.tar" "$stage/$version.tar"
done
```

Compare the output with a separate `coder templates pull ai-dev-k8s --version
vm-desktop-057b20e2 --tar` download using `cmp`. Publishing a Hive package
does not apply these archives. The registered guest already runs the desktop
release. Skip the transition on an enrolled guest.

## Migration and recovery gates

The files under `transition/`, `guest/` and `return/` are release inputs for
this inspected guest only. They assume the original account records, IDs,
disk layout, USB topology and a reviewed set of seven downloads. They cannot
discover or merge arbitrary homes.

1. Match the live owner, workspace, template, VM, firmware, TPM and all
   volumes to the original registration. Keep the original archive and
   variables. Have the owner save work and disconnect reconnecting clients
   before stopping. Retain independent cold backups of both homes, system
   disk and firmware/TPM state. Verify an offline restore. Record active and
   archived thread IDs, rollout hashes, any pre-existing metadata-only rows,
   repository changes, services and the original permissions.
2. Require an idle guest, no pending writes, and no controller sessions or
   credentials in the selected import. Inspect the files individually.
   Stop for any unexpected data, collision, active work or changed identity.
   The owner must accept that desktop apps, project code and SSH now share
   a UID, a session bus and the unlocked Secret Service.
3. For each step keep the private registration unchanged, validate an inactive
   version and compare the downloaded bytes. Check the Infrastructure plan
   for the intended VM only. Reject storage replacement, changed identities
   and changes to other workspaces. Warn the owner before each restart.
4. `vm-coder-stage-03e9fc0a` gates the user manager on the verified mounted
   home, creates a new sealed login keyring and imports reviewed Downloads,
   XFCE and Thunar files without overwriting differences. Keep the controller
   home, its credentials and its seal. Independently compare every import,
   project, thread, archive and transcript to the inventory. Check the new
   login collection and desktop before retirement.
5. `vm-coder-de561612` moves the entire controller home into the root-only
   recovery area on the same filesystem before removing the idle account.
   Verify the retained files and the account state. Preserve the recovery
   area, original seals and backups.
6. `vm-desktop-057b20e2` adds the local tool path and grants the desktop
   service and its children the supplementary `tss` group for pairing via
   `/dev/tpmrm0`. It masks `/dev/tpm0`. SSH and the primary agent do not
   inherit this group. A shared UID is not a security boundary between apps.
   Verify SSH, XFCE, ChatGPT, the keyring, startup status, thread inventory,
   archived history and any restored preview services after a cold start.
   The registered guest limits GitHub plugin inventory to its own marketplace
   and keeps the installed plugin on timeout.

For rollback, preserve any newer work first. Verify both homes, account
records, seals and the original rule. Apply `vm-desktop-return-10910cfd`
with the same registration to restore the controller and its desktop.
Verify login and data before considering the original release. Reverting the
template alone cannot restore a retired user. Keep the coder home intact.
If any check fails, stop and inspect the retained backups.

## Existing home and interactive tools

These helpers are separate from cloud-init. Run them as coder on the
verified ai-dev-02 guest. No startup hook installs Chrome or rewrites an
existing shell profile.

- `python3 -I scripts/release/primary-vm/home/repair_zsh.py` backs up the
  known old profile and places the installer PATH export before Direnv and
  Starship. It skips the repaired profile and refuses custom ones.
- The [scoped Codex profile](../../../docs/codex-restricted-sandbox.md)
  limits writes to the open workspace and disables sandbox networking.
  Open the intended project and approve network operations as needed.
  SSH can use Coder external authentication. XFCE has no agent credentials.
  For native GitHub access use `gh auth login --hostname github.com --web`
  in the desktop terminal and verify with `gh auth status`. A native
  workspace login takes precedence over Coder's GitHub fallback in both
  environments. Keep agent credentials out of desktop startup files.
- For the approved interactive ChatGPT extension, run
  `python3 -I scripts/release/primary-vm/home/hive-update-chrome --install "$workspace_id"`
  with the independently verified workspace UUID. The helper checks the
  signed Google Stable index, package digest and desktop launcher, installs
  in `~/.local/opt/google-chrome`, and keeps earlier versions. Use `--check`
  for a metadata check or no arguments to update. Reopen Chrome, approve
  the extension from ChatGPT and confirm that the native host connects.
  Browser profiles are readable by the shared user. Keep automated testing
  in Browser Testing.

## Forward one USB device from a Mac

The private primary opener must verify the owner, registered VM and version,
Infrastructure operator, running instance, USB capability, client hash and
loopback listener. It returns `ai-dev-02 USB operator port PORT` and holds
the session for at most 12 minutes. Keep that implementation and its
registration in the trusted operator environment. Do not copy owner auth to
Infrastructure. Confirm both workspaces are running and verify the operator
name against the opener before connecting.

Set `CODER_URL`, `HIVE_USB_PRIMARY` (`OWNER/ai-dev-01`), `HIVE_USB_OPERATOR`
(the same owner's Infrastructure workspace name) and `HIVE_USB_OPENER`
(the approved absolute path to `usb-port.py` on the primary) on the Mac.
Install the Coder and usbredir clients in `/opt/homebrew/bin`. For example,
to select a security key, run the following in a local terminal.

```sh
zsh scripts/release/primary-vm/home/connect-ai-dev-02-usb.zsh 1050:0402
```

Use a unique vendor/product pair or a bus-device address. Confirm the
selector and enter the Mac password only at the local sudo prompt. Every
process running as coder can access redirected device nodes. The guest
assumes a dedicated controller with client redirection only. Never reuse
this rule on a host with other USB devices. Unmount Mac storage first,
eject it in the guest before expiry, and disconnect with Ctrl+C as soon
as the operation completes.

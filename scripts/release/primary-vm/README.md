# Registered KubeVirt primary releases

See the [single-user desktop release](desktop.md) for the registered guest,
its migration and rollback, Chrome setup and USB forwarding.

## Resize to 8 vCPUs and 16 GiB

Use this patch with the private `ai-dev-k8s` release `kvm-fresh-3`. The public
pod template lacks the registered guest and its imports. Publishing that
directory over the private version would lose the VM configuration.

The patch raises both the guest core count and its CPU limit to eight. The
scheduler still reserves two CPUs. The existing `primary_vm.memory_gib`
registration field sets the guest memory request. Check that the selected
node can accommodate 16 GiB plus virtualization overhead before rollout.

### Prepare an inactive version

Run from the Hive repository root in an authorized release session. Use a
fresh private directory outside the checkout. Stop on any checksum mismatch.

```sh
set -eu
umask 077
patch_file="$PWD/scripts/release/primary-vm/8-vcpu.patch"
stage=$(mktemp -d)
coder templates pull ai-dev-k8s "$stage/source" --version kvm-fresh-3
(
  cd "$stage/source"
  sha256sum -c <<'HASHES'
f5cde11268144f06f23fd6af834af87b9257eeec841d34d757e546c0c0bbfd5c  vm.tf
55f4e7fe07bb2a493a0ce489ab34fbb0ae230907208573802e8dfefb1677d8c5  kubevirt.tf
HASHES
  git apply --check "$patch_file"
  git apply "$patch_file"
  echo '098e51cb75cef061f15584a0e65608e7228b18f113852f2cb062395b9a6a6eb3  vm.tf' | sha256sum -c -
)
```

1. Read the active template variables through the authenticated Coder API.
   Confirm the registered workspace, owner, template, VM and volume identities.
   Preserve every field except `primary_vm.memory_gib`, which must be the
   number `16`. Keep the registration outside Git and command arguments.
2. Push the staged directory with `coder templates push ai-dev-k8s`,
   `--activate=false` and a private variables file. Verify the uploaded files
   against the original archive. Only `vm.tf` should differ. Read back the
   variables and check the single memory change before promotion.
3. Confirm the previous version is still active and the workspace still uses
   the same registration. Promote the reviewed version. Let the owner save
   work and update the workspace during a planned restart.

After restart check the guest CPU count and memory, the original disk and TPM
identities, the agent and the desktop. To roll back, restore the previous
template version with its original registration and update the workspace
back to that version. Keep the existing VM and all volumes.

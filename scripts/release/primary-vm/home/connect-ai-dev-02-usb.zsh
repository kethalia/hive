#!/bin/zsh
# Owner's Mac only. Each invocation requests a fresh loopback port after
# confirming the device. Only the USB client runs with local administrator access.
set -euo pipefail
export LC_ALL=C
readonly device=${1:-}
readonly local_port=${2:-15918}
readonly deployment=${CODER_URL:?Set the verified Coder deployment URL}
readonly primary=${HIVE_USB_PRIMARY:?Set the primary as OWNER/ai-dev-01}
readonly workspace=${HIVE_USB_OPERATOR:?Set the verified Infrastructure operator name}
readonly opener=${HIVE_USB_OPENER:?Set the absolute path to the reviewed primary opener}
[[ "$deployment" =~ '^https://[a-zA-Z0-9.-]+(:[0-9]+)?/?$' ]] || exit 2
[[ "$primary" =~ '^[a-zA-Z0-9][a-zA-Z0-9._-]*/ai-dev-01$' ]] || exit 2
[[ "$workspace" =~ '^[a-zA-Z0-9][a-zA-Z0-9-]*$' ]] || exit 2
[[ "$opener" =~ '^/home/coder/[a-zA-Z0-9._/-]+/usb-port[.]py$' && "$opener" != *'/../'* ]] || exit 2
readonly coder_cli=/opt/homebrew/bin/coder
readonly usb_client=/opt/homebrew/bin/usbredirect
readonly model_pattern='^[[:xdigit:]]{4}:[[:xdigit:]]{4}$'
readonly address_pattern='^[0-9]{1,3}-[0-9]{1,3}$'
usage() {
  print -ru2 -- 'Usage: zsh connect-ai-dev-02-usb.zsh VENDOR:PRODUCT|BUS-DEVICE [LOCAL_PORT]'
  exit 2
}
(( $# == 1 || $# == 2 )) || usage
[[ "$local_port" == <1024-65535> ]] || usage
if [[ "$device" =~ "$model_pattern" ]]; then
  readonly vendor=$((16#${device%%:*}))
  readonly product=$((16#${device##*:}))
elif [[ "$device" =~ "$address_pattern" ]]; then
  (( 10#${device%%-*} >= 0 && 10#${device%%-*} <= 255 && 10#${device##*-} >= 1 && 10#${device##*-} <= 255 )) || usage
else
  usage
fi
[[ "$OSTYPE" == darwin* ]] || { print -ru2 -- "Run this helper on the Mac."; exit 1; }
test -x "$coder_cli" && test -x "$usb_client" || { print -ru2 -- "Install the Coder and usbredir clients first."; exit 1; }
check_selected_device() {
  if [[ "$device" =~ "$model_pattern" ]]; then
    local count
    count=$(/usr/sbin/ioreg -p IOUSB -l -w 0 | /usr/bin/awk -v v0="$vendor" -v p0="$product" '
      /\+-o / {v=p=-1}
      /"idVendor" = / {v=$NF}
      /"idProduct" = / {p=$NF}
      v==v0 && p==p0 {n++; v=p=-1}
      END {print n+0}')
    [[ "$count" == 1 ]] || { print -ru2 -- "Expected one device matching $device. Check the connection or use its bus and device address."; exit 1; }
  fi
}
check_selected_device
if /usr/sbin/lsof -nP -iTCP:"$local_port" -sTCP:LISTEN -t >/dev/null; then
  print -ru2 -- "Choose an unused local port."; exit 1
fi
print -r -- "This gives programs running as coder on ai-dev-02 read and write access to USB $device."
print -r -- "Using $deployment via $primary and $workspace."
print -r -- "Check the selected device. Unmount USB storage on the Mac before forwarding."
print -r -- "The operator port expires 12 minutes after opening. Eject guest storage before expiry."
read -r 'confirm?Type the device selector again to continue: '
[[ "$confirm" == "$device" ]] || exit 1
# The helper on the primary checks the VM and operator identities before opening.
session_dir=$(/usr/bin/mktemp -d)
stream="$session_dir/port"
tunnel=
operator=
close_tunnel() {
  local pid
  for pid in "$tunnel" "$operator"; do
    if [[ -n "$pid" ]]; then
      kill "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
    fi
  done
  [[ ! -p "$stream" ]] || /bin/rm -f -- "$stream"
  /bin/rmdir "$session_dir" 2>/dev/null || true
}
trap close_tunnel EXIT
trap 'exit 130' INT TERM HUP
/usr/bin/mkfifo -m 600 "$stream"
"$coder_cli" --url "$deployment" ssh --disable-autostart --wait=no "$primary" -- "exec python3 -B $opener --open" </dev/null >"$stream" &
operator=$!
remote_port=
exec 3<"$stream"
while IFS= read -r -t 70 line <&3; do
  if [[ "$line" == "ai-dev-02 USB operator port "<1024-65535> ]]; then
    remote_port="${line##* }"
    break
  fi
done
[[ "$remote_port" == <1024-65535> ]] || { print -ru2 -- "No verified USB port. Check that the VM and operator are running and no prior session is open."; exit 1; }
kill -0 "$operator" 2>/dev/null || exit 1
print -r -- "Verified a fresh USB port for ai-dev-02. Eject any storage and disconnect within 12 minutes."
"$coder_cli" --url "$deployment" port-forward "${primary%/*}/$workspace" --disable-autostart --tcp "127.0.0.1:$local_port:$remote_port" &
tunnel=$!
ready() {
  kill -0 "$operator" 2>/dev/null || return 1
  /usr/sbin/lsof -nP -a -p "$tunnel" -iTCP@127.0.0.1:"$local_port" -sTCP:LISTEN -t >/dev/null
}
for i in {1..60}; do
  kill -0 "$tunnel" 2>/dev/null || exit 1
  if ready; then break; fi
  sleep 1
done
ready || exit 1
print -r -- "Enter your Mac password only in Terminal. Eject any storage in the guest before stopping with Ctrl+C."
/usr/bin/sudo -v
ready || exit 1
check_selected_device
/usr/bin/sudo "$usb_client" --device "$device" --to "127.0.0.1:$local_port"

#!/bin/sh
# Runs in the init container before any agent startup scripts.
set -eu
source_home=$1
volume=$2
toolkit=$3
[ ! -e "$volume/.hive-image-seeded" ] || exit 0
cp -R --no-preserve=ownership,timestamps "$source_home/." "$volume/"
if [ "$toolkit" = true ] && [ ! -e "$volume/.workspace_initialized" ]; then
  pending="$volume/.local/state/hive/agent-defaults"
  mkdir -p -m 700 "$pending"
  touch "$pending/skills.pending" "$pending/plugins.pending" "$pending/rea.pending"
fi
touch "$volume/.hive-image-seeded"

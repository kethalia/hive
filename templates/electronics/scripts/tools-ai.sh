#!/bin/bash
set -e
# Serialize startup installs with daily maintenance of the same managed tools and skills.
mkdir -p "$HOME/.local/state/hive/agent-updates"
exec 9>"$HOME/.local/state/hive/agent-updates/update.lock"
flock -w 900 9 || { printf '%s\n' '[error] AI Tools could not acquire the maintenance lock.' >&2; exit 1; }
trap 'flock -u 9' EXIT

BOLD='\033[0;1m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RESET='\033[0m'

command_exists() {
  command -v "$1" &> /dev/null
}

run_step() {
  local name=$1
  local install_cmd=$2

  printf '%b[install] %s...%b\n' "$BOLD" "$name" "$RESET"
  if eval "$install_cmd"; then
    printf '%b[ok] %s completed successfully%b\n\n' "$GREEN" "$name" "$RESET"
  else
    printf '%b[warn] %s failed, continuing...%b\n\n' "$YELLOW" "$name" "$RESET"
  fi
}

ensure_codex_bwrap() {
  # Expose the helper shipped with this CLI; do not install a different sandbox
  # runtime or replace an existing user/system command. The persistent symlink
  # follows upgrades within the same npm package layout.
  if command -v bwrap >/dev/null 2>&1; then
    return 0
  fi
  [ "$(uname -s)" = "Linux" ] || return 0
  local package_arch triple
  case "$(uname -m)" in
    x86_64) package_arch=x64; triple=x86_64-unknown-linux-musl ;;
    aarch64|arm64) package_arch=arm64; triple=aarch64-unknown-linux-musl ;;
    *) return 0 ;;
  esac
  local helper="$HOME/.local/lib/node_modules/@openai/codex/node_modules/@openai/codex-linux-$package_arch/vendor/$triple/codex-resources/bwrap"
  local link="$HOME/.local/bin/bwrap"
  if [ ! -x "$helper" ] || [ -e "$link" ] || [ -L "$link" ]; then
    printf '%s\n' '[warn] Bundled bubblewrap link not changed; helper missing or destination occupied.'
    return 0
  fi
  mkdir -p "$HOME/.local/bin"
  if ln -s "$helper" "$link"; then
    hash -r 2>/dev/null || true
    printf '%s\n' '[ok] Codex bundled bubblewrap available on PATH'
  else
    printf '%s\n' '[warn] Could not expose Codex bundled bubblewrap; keeping fallback behavior.'
  fi
}

repair_node_shims() {
  mkdir -p "$HOME/.local/bin"

  # Existing persistent homes can contain self-referential node/npm shims from an
  # older symlink pass. If those stay first on PATH, every npm install fails with
  # "env: ‘node’: Too many levels of symbolic links".
  for bin in node npm npx corepack; do
    local shim="$HOME/.local/bin/$bin"
    if [ -L "$shim" ]; then
      local target
      target="$(readlink "$shim" 2>/dev/null || true)"
      if [ "$target" = "$shim" ] || [ "$target" = "$HOME/.local/bin/$bin" ]; then
        rm -f "$shim"
      fi
    fi
  done

  local node_dir=""
  for candidate in /usr/bin/node /usr/local/bin/node /opt/node*/bin/node; do
    if [ -x "$candidate" ] && "$candidate" --version >/dev/null 2>&1; then
      node_dir="$(dirname "$candidate")"
      break
    fi
  done

  if [ -z "$node_dir" ]; then
    printf '%b[warn] Node.js runtime not found; npm-based AI installs may fail%b\n' "$YELLOW" "$RESET"
    return 1
  fi

  for bin in node npm npx corepack; do
    if [ -x "$node_dir/$bin" ]; then
      ln -sf "$node_dir/$bin" "$HOME/.local/bin/$bin"
    fi
  done

  hash -r 2>/dev/null || true

  if ! node --version >/dev/null 2>&1 || ! npm --version >/dev/null 2>&1; then
    printf '%b[warn] Node.js shims are still not usable; npm-based AI installs may fail%b\n' "$YELLOW" "$RESET"
    return 1
  fi
}

npm_global_has() {
  npm list -g --depth=0 "$1" >/dev/null 2>&1
}

checkout_pinned_repo() {
  local source_root=$1
  local repository_url=$2
  local repository_ref=$3
  shift 3
  local checkout_parent checkout_tmp

  if [ -d "$source_root/.git" ] \
    && [ "$(git -C "$source_root" rev-parse HEAD 2>/dev/null || true)" = "$repository_ref" ]; then
    return 0
  fi

  # Revision-specific destinations are immutable. Preserve an unexpected path
  # for inspection instead of replacing it during workspace startup.
  if [ -e "$source_root" ] || [ -L "$source_root" ]; then
    return 1
  fi

  checkout_parent="${source_root%/*}"
  mkdir -p "$checkout_parent"
  checkout_tmp="$(mktemp -d "$checkout_parent/.checkout.XXXXXX")"

  if git -C "$checkout_tmp" init --quiet \
    && git -C "$checkout_tmp" remote add origin "$repository_url" \
    && git -C "$checkout_tmp" sparse-checkout init --cone \
    && git -C "$checkout_tmp" sparse-checkout set "$@" \
    && git -C "$checkout_tmp" fetch --quiet --depth=1 origin "$repository_ref" \
    && git -C "$checkout_tmp" checkout --quiet --detach FETCH_HEAD; then
    mv "$checkout_tmp" "$source_root"
    return 0
  fi

  rm -rf -- "$checkout_tmp"
  return 1
}

install_official_skills() {
  local skills_cli_version="1.5.20"
  local openai_skills_ref="49f948faa9258a0c61caceaf225e179651397431"
  local vercel_skills_ref="7c180d9044c9ae2b442b567aad4e42a28dd5ed62"
  local openai_root="$HOME/.local/share/hive/official-skills/openai-$openai_skills_ref"
  local vercel_root="$HOME/.local/share/hive/official-skills/vercel-$vercel_skills_ref"
  local managed_manifest="$HOME/.agents/skills/.hive-official"
  local expected_manifest source_path skill_name
  local -a skill_sources=()

  mkdir -p "$HOME/.agents/skills" "$HOME/.claude/skills" "$HOME/.codex/skills"

  expected_manifest="skills-cli=$skills_cli_version
openai-skills=$openai_skills_ref
vercel-skills=$vercel_skills_ref"
  if [ -f "$managed_manifest" ] \
    && [ "$(cat "$managed_manifest")" = "$expected_manifest" ] \
    && [ -f "$HOME/.agents/skills/cloudflare-deploy/SKILL.md" ] \
    && [ -f "$HOME/.agents/skills/security-best-practices/SKILL.md" ] \
    && [ -f "$HOME/.agents/skills/security-threat-model/SKILL.md" ] \
    && [ -f "$HOME/.agents/skills/vercel-react-best-practices/SKILL.md" ] \
    && [ -f "$HOME/.agents/skills/vercel-composition-patterns/SKILL.md" ] \
    && [ -f "$HOME/.agents/skills/web-design-guidelines/SKILL.md" ]; then
    printf '%b[ok] Official Claude and Codex skills already installed%b\n' "$GREEN" "$RESET"
    return 0
  fi

  if ! checkout_pinned_repo "$openai_root" https://github.com/openai/skills.git "$openai_skills_ref" \
    skills/.curated/cloudflare-deploy \
    skills/.curated/security-best-practices \
    skills/.curated/security-threat-model; then
    printf '%b[warn] OpenAI skill checkout failed; continuing without those skills%b\n' "$YELLOW" "$RESET"
  else
    skill_sources+=(
      "$openai_root/skills/.curated/cloudflare-deploy"
      "$openai_root/skills/.curated/security-best-practices"
      "$openai_root/skills/.curated/security-threat-model"
    )
  fi

  if ! checkout_pinned_repo "$vercel_root" https://github.com/vercel-labs/agent-skills.git "$vercel_skills_ref" \
    skills/react-best-practices \
    skills/composition-patterns \
    skills/web-design-guidelines; then
    printf '%b[warn] Vercel skill checkout failed; continuing without those skills%b\n' "$YELLOW" "$RESET"
  else
    skill_sources+=(
      "$vercel_root/skills/react-best-practices"
      "$vercel_root/skills/composition-patterns"
      "$vercel_root/skills/web-design-guidelines"
    )
  fi

  for source_path in "${skill_sources[@]}"; do
    [ -f "$source_path/SKILL.md" ] || continue
    skill_name="${source_path##*/}"
    printf '%b[install] Official agent skill: %s...%b\n' "$BOLD" "$skill_name" "$RESET"
    if npx --yes "skills@$skills_cli_version" add "$source_path" \
      --global \
      --agent claude-code \
      --agent codex \
      --yes; then
      printf '%b[ok] %s is available to Claude and Codex%b\n\n' "$GREEN" "$skill_name" "$RESET"
    else
      printf '%b[warn] %s installation failed; continuing%b\n\n' "$YELLOW" "$skill_name" "$RESET"
    fi
  done

  if [ -f "$HOME/.agents/skills/cloudflare-deploy/SKILL.md" ] \
    && [ -f "$HOME/.agents/skills/security-best-practices/SKILL.md" ] \
    && [ -f "$HOME/.agents/skills/security-threat-model/SKILL.md" ] \
    && [ -f "$HOME/.agents/skills/vercel-react-best-practices/SKILL.md" ] \
    && [ -f "$HOME/.agents/skills/vercel-composition-patterns/SKILL.md" ] \
    && [ -f "$HOME/.agents/skills/web-design-guidelines/SKILL.md" ]; then
    printf '%s\n' "$expected_manifest" > "$managed_manifest"
  fi
}

install_official_github_plugin() {
  local plugins_ref="11c74d6ba24d3a6d48f54a194cd00ef3beea18f9"
  local source_root="$HOME/.local/share/hive/official-plugins/openai-$plugins_ref"
  local marketplace_root="$HOME/.local/share/hive/codex-marketplaces/openai-official"
  local marketplace_name="hive-openai-official"
  local installed_ref_file="$marketplace_root/.hive-github-plugin-ref"
  local marketplace_list plugin_list plugin_installed=false

  if ! command_exists codex || ! command_exists git; then
    printf '%b[warn] Codex or Git is unavailable; GitHub plugin installation deferred%b\n' "$YELLOW" "$RESET"
    return 0
  fi

  if ! checkout_pinned_repo "$source_root" https://github.com/openai/plugins.git "$plugins_ref" plugins/github; then
    printf '%b[warn] Official GitHub plugin checkout failed; continuing%b\n' "$YELLOW" "$RESET"
    return 0
  fi

  mkdir -p "$marketplace_root/.agents/plugins" "$marketplace_root/plugins"
  ln -sfn "$source_root/plugins/github" "$marketplace_root/plugins/github"
  cat > "$marketplace_root/.agents/plugins/marketplace.json" <<'JSON'
{
  "name": "hive-openai-official",
  "interface": {
    "displayName": "Hive pinned OpenAI plugins"
  },
  "plugins": [
    {
      "name": "github",
      "source": {
        "source": "local",
        "path": "./plugins/github"
      },
      "policy": {
        "installation": "AVAILABLE",
        "authentication": "ON_INSTALL"
      },
      "category": "Developer Tools"
    }
  ]
}
JSON

  marketplace_list="$(codex plugin marketplace list --json 2>/dev/null || true)"
  if printf '%s' "$marketplace_list" | jq -e --arg name "$marketplace_name" \
    '.marketplaces[]? | select(.name == $name)' >/dev/null 2>&1; then
    codex plugin marketplace upgrade "$marketplace_name" --json >/dev/null 2>&1 || true
  elif ! codex plugin marketplace add "$marketplace_root" --json >/dev/null 2>&1; then
    printf '%b[warn] Official GitHub plugin marketplace registration failed; continuing%b\n' "$YELLOW" "$RESET"
    return 0
  fi

  if [ -f /etc/hive-owner ] && [ -f /etc/hive-home-uuid ]; then
    # Only this marketplace owns the pinned GitHub plugin. A remote catalog
    # outage must not hold the VM's shared maintenance lock or delay login.
    if ! plugin_list="$(timeout -k 5s 30s codex plugin list --marketplace "$marketplace_name" --json 2>/dev/null)"; then
      printf '%s\n' '[warn] GitHub plugin inventory unavailable. Keeping the current install.'
      return 0
    fi
  else
    plugin_list="$(codex plugin list --json 2>/dev/null || true)"
  fi
  if printf '%s' "$plugin_list" | jq -e --arg id "github@$marketplace_name" \
    '.installed[]? | select(.pluginId == $id and .installed == true)' >/dev/null 2>&1; then
    plugin_installed=true
  fi

  if [ "$plugin_installed" = true ] \
    && [ -f "$installed_ref_file" ] \
    && [ "$(cat "$installed_ref_file")" = "$plugins_ref" ]; then
    printf '%b[ok] Official GitHub Codex plugin already installed%b\n' "$GREEN" "$RESET"
    return 0
  fi

  if [ "$plugin_installed" = true ]; then
    if ! codex plugin remove "github@$marketplace_name" --json >/dev/null 2>&1; then
      printf '%b[warn] Existing GitHub plugin could not be removed; upgrade deferred%b\n' "$YELLOW" "$RESET"
      return 0
    fi
  fi

  if timeout 60s codex plugin add "github@$marketplace_name" --json >/dev/null 2>&1; then
    printf '%s\n' "$plugins_ref" > "$installed_ref_file"
    printf '%b[ok] Official GitHub Codex plugin installed%b\n' "$GREEN" "$RESET"
  else
    printf '%b[warn] GitHub plugin authentication deferred; open /plugins in Codex to finish setup%b\n' "$YELLOW" "$RESET"
  fi
}

# Ensure PATH includes tool directories
export PATH="$HOME/.local/bin:$HOME/.bun/bin:$HOME/.foundry/bin:$PATH"
mkdir -p "$HOME/.local/bin"

# Force npm global installs into ~/.local (user-writable, already on PATH)
export npm_config_prefix="$HOME/.local"

repair_node_shims || true

# A persistent install is not evidence that it is current. Codex's managed
# background server can update independently, so refresh the CLI each startup.
refresh_codex() {
  printf '%b[install] Refreshing Codex CLI from latest...%b\n' "$BOLD" "$RESET"
  if timeout --signal=TERM --kill-after=10s 120s \
    npm install -g @openai/codex@latest \
      --fetch-retries=2 --fetch-retry-mintimeout=1000 \
      --fetch-retry-maxtimeout=10000 --fetch-timeout=20000; then
    printf '%b[ok] Codex CLI refreshed%b\n' "$GREEN" "$RESET"
  elif command_exists codex && codex --version >/dev/null 2>&1; then
    printf '%b[warn] Codex refresh failed; keeping the available CLI. Retry codex update when online.%b\n' "$YELLOW" "$RESET"
  else
    printf '%b[warn] Codex refresh failed and no working CLI is available.%b\n' "$YELLOW" "$RESET"
  fi
}

refresh_codex

refresh_claude() {
  if ! command_exists claude; then
    printf '%b[warn] Claude Code is missing; restore the workspace image installation before retrying.%b\n' "$YELLOW" "$RESET"
    return 0
  fi

  # Select latest explicitly even when the persistent home used the stable channel.
  # Use the installed native updater; the image binary is only the bootstrap.
  printf '%b[install] Refreshing Claude Code from latest...%b\n' "$BOLD" "$RESET"
  if timeout --signal=TERM --kill-after=10s 120s claude install latest; then
    printf '%b[ok] Claude Code refreshed%b\n' "$GREEN" "$RESET"
  elif claude --version >/dev/null 2>&1; then
    printf '%b[warn] Claude refresh failed; keeping the available CLI. Retry claude install latest when online.%b\n' "$YELLOW" "$RESET"
  else
    printf '%b[warn] Claude refresh failed and no working CLI is available.%b\n' "$YELLOW" "$RESET"
  fi
}

refresh_claude

hash -r 2>/dev/null || true

codex_path="$(command -v codex 2>/dev/null || true)"

if [ "$codex_path" = "$HOME/.local/bin/codex" ] && npm_global_has "@openai/codex"; then
  printf "${GREEN}[ok] Codex CLI available: %s${RESET}\n" "$codex_path"
elif [ -n "$codex_path" ]; then
  printf "${YELLOW}[warn] codex is present but @openai/codex is not verified: %s${RESET}\n" "$codex_path"
else
  printf '%b[warn] codex was not found on PATH after installation%b\n' "$YELLOW" "$RESET"
fi

ensure_codex_bwrap

# Only the registered guest needs scoped mounts. Run under the AI Tools
# maintenance lock, even on an already provisioned home or after a CLI refresh.
ensure_codex_vm_defaults() {
  local marker=$1
  [ "${HIVE_WORKSPACE_PROFILE:-}" = software ] && [ -n "${CODER_WORKSPACE_ID:-}" ] || return 0
  [ -f "$marker" ] && [ "$(cat "$marker")" = "$CODER_WORKSPACE_ID" ] || return 0
  python3 -I - <<'HIVE_VM_DEFAULTS'
import json
import os
from pathlib import Path
import stat
import tempfile
import tomllib


def install():
    home = Path.home()
    config = home / ".codex/config.toml"
    scratch = home / ".cache/hive-codex-tmp"
    if Path(os.environ.get("CODEX_HOME") or config.parent) != config.parent:
        return "custom CODEX_HOME preserved"
    if config.resolve() != config or scratch.resolve() != scratch:
        return "symlinked paths preserved"
    if config.exists() and (not config.is_file() or config.stat().st_uid != os.getuid()):
        return "nonstandard config preserved"
    original = config.read_bytes() if config.exists() else b""
    settings = tomllib.loads(original.decode())
    policy = settings.get("shell_environment_policy", {})
    if not isinstance(policy, dict) or not isinstance(policy.get("set", {}), dict):
        return "custom shell policy preserved"
    env = policy.get("set", {})
    selected = settings.get("default_permissions")
    if selected == "hive-workspace" and env.get("TMPDIR") == str(scratch):
        # The cache can disappear independently of the persistent config.
        installed = True
    elif any(key in settings for key in ("default_permissions", "permissions", "sandbox_mode",
                                         "sandbox_workspace_write")) or "set" in policy:
        return "existing permissions or shell overrides preserved"
    else:
        installed = False

    scratch.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = scratch.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        return "expected a private temporary directory"
    if installed:
        return "private temporary directory ready"

    # Inherit protected workspace subpaths and the writable TMPDIR rule.
    # The guest rejects both a full root bind and a bind of the shared /tmp.
    profile = f"""
[permissions.hive-workspace]
description = "Hive workspace with scoped reads and restricted network access"
extends = ":workspace"

[permissions.hive-workspace.filesystem]
":root" = "deny"
":slash_tmp" = "deny"
":minimal" = "read"
{json.dumps(str(home))} = "read"

[permissions.hive-workspace.network]
enabled = false

[shell_environment_policy.set]
TMPDIR = {json.dumps(str(scratch))}
"""
    updated = b'default_permissions = "hive-workspace"\n' + original + b"\n" + profile.encode()
    tomllib.loads(updated.decode())
    config.parent.mkdir(mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=config.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(updated)
        if config.is_symlink() or (config.read_bytes() if config.exists() else b"") != original:
            return "concurrent edit preserved"
        os.replace(temporary, config)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return "installed hive-workspace"


try:
    print("[Codex VM]", install())
except (OSError, ValueError, RuntimeError) as error:
    print("[warn] Codex VM defaults skipped:", type(error).__name__)
HIVE_VM_DEFAULTS
}

ensure_codex_vm_defaults /etc/hive-owner

install_official_skills
install_official_github_plugin

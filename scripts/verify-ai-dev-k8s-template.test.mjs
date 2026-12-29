/* eslint-disable security/detect-non-literal-fs-filename -- Test paths are created under an isolated mkdtemp fixture. */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import {
  chmodSync,
  existsSync,
  lstatSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  statSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";

const TEMPLATE_ROOT = join(process.cwd(), "templates/ai-dev-k8s");
const GAME_TEMPLATE_ROOT = join(process.cwd(), "templates/game-dev");
const ELECTRONICS_TEMPLATE_ROOT = join(process.cwd(), "templates/electronics");
const INFRASTRUCTURE_TEMPLATE_ROOT = join(process.cwd(), "templates/infrastructure");

test("workspace lifecycle checks provenance independently of agent instructions", () => {
  const result = spawnSync("python3", ["-B", "scripts/workspace-lifecycle.test.py"], {
    encoding: "utf8",
    timeout: 10000,
  });
  assert.equal(result.status, 0, result.stderr || result.error?.message);
  const terraform = readFileSync(join(TEMPLATE_ROOT, "main.tf"), "utf8");
  const script = readFileSync(join(TEMPLATE_ROOT, "scripts/tools-ci.sh"), "utf8");
  assert.match(terraform, /workspace_lifecycle_script_b64\s*=\s*base64encode/);
  assert.match(
    script,
    /if \[ "\$HIVE_WORKSPACE_PROFILE" = "software" \]; then[\s\S]*hive-workspace/,
  );
  const block = script.match(
    /if \[ "\$HIVE_WORKSPACE_PROFILE" = "software" \]; then[\s\S]*?\nfi/,
  )?.[0];
  assert.ok(block);
  const payload = readFileSync(join(TEMPLATE_ROOT, "scripts/workspace-lifecycle.py"));
  for (const profile of ["software", "browser"]) {
    const fixtureRoot = mkdtempSync(join(tmpdir(), "hive-workspace-install-"));
    mkdirSync(join(fixtureRoot, ".local/bin"), { recursive: true });
    const install = spawnSync(
      "bash",
      [
        "-eu",
        "-c",
        block
          .replace(`\${workspace_lifecycle_script_b64}`, payload.toString("base64"))
          .replaceAll("$HOME", "$HIVE_WORKSPACE_INSTALL_ROOT"),
      ],
      {
        encoding: "utf8",
        env: {
          ...process.env,
          HIVE_WORKSPACE_INSTALL_ROOT: fixtureRoot,
          HIVE_WORKSPACE_PROFILE: profile,
        },
      },
    );
    assert.equal(install.status, 0, install.stderr);
    const helper = join(fixtureRoot, ".local/bin/hive-workspace");
    assert.equal(existsSync(helper), profile === "software");
    if (profile === "software") {
      assert.deepEqual(readFileSync(helper), payload);
      const help = spawnSync(helper, ["--help"], { encoding: "utf8" });
      assert.equal(help.status, 0, help.stderr);
    }
  }
});

test("task worktree lifecycle preserves active work and user-owned bootstrap choices", () => {
  const result = spawnSync("python3", ["-B", "scripts/worktree-lifecycle.test.py"], {
    encoding: "utf8",
    timeout: 60000,
  });
  assert.equal(result.status, 0, result.stderr || result.error?.message);
  const terraform = readFileSync(join(TEMPLATE_ROOT, "main.tf"), "utf8");
  const block = terraform
    .split('resource "coder_script" "completed_worktree_maintenance" {')[1]
    ?.split("\n}")[0];
  assert.ok(block);
  assert.match(block, /local\.profile\.id == "software" \? 1 : 0/);
  assert.match(block, /run_on_start\s*=\s*false/);
  assert.match(block, /cron\s*=\s*"CRON_TZ=UTC 0 55 6 \* \* \*"/);
  assert.match(block, /worktree-lifecycle\.py/);
  assert.match(terraform, /worktree_lifecycle_script_b64\s*=\s*base64encode/);
});

test("software storage maintenance runs independently at startup and every 15 minutes", () => {
  const terraform = readFileSync(join(TEMPLATE_ROOT, "main.tf"), "utf8");
  const block = terraform
    .split('resource "coder_script" "home_storage_maintenance" {')[1]
    ?.split("\n}")[0];
  assert.ok(block);
  assert.match(block, /local\.profile\.id == "software" \? 1 : 0/);
  assert.match(block, /cron\s*=\s*"CRON_TZ=UTC 0 \*\/15 \* \* \* \*"/);
  assert.match(block, /run_on_start\s*=\s*true/);
  assert.match(block, /start_blocks_login\s*=\s*false/);
  assert.match(block, /storage --apply/);
  assert.match(terraform, /storage --status/);
  assert.match(
    readFileSync(join(TEMPLATE_ROOT, "scripts/tools-ci.sh"), "utf8"),
    /storage --repair-links/,
  );
});

test("startup Git writers tolerate transient locks but fail on persistent errors", () => {
  const fixture = mkdtempSync(join(tmpdir(), "hive-git-lock-"));
  const config = join(fixture, "gitconfig");
  const helper =
    "set -euo pipefail\n" +
    readFileSync(join(TEMPLATE_ROOT, "scripts/git-config-retry.sh"), "utf8");
  const run = (script, extraEnv = {}) =>
    spawnSync("bash", ["-c", helper + script], {
      encoding: "utf8",
      timeout: 10000,
      env: { ...process.env, GIT_CONFIG_GLOBAL: config, ...extraEnv },
    });
  writeFileSync(config, "[user]\n\tname = Preserve Me\n");
  writeFileSync(`${config}.lock`, "another writer");
  const transient = run(`
    (sleep 0.1; rm "$GIT_CONFIG_GLOBAL.lock") &
    configure_git_global alias.st status
    wait
    git config --global --get user.name
    git config --global --get alias.st
  `);
  assert.equal(transient.status, 0, transient.stderr);
  assert.match(transient.stdout, /Preserve Me\nstatus/);

  const ciScript = readFileSync(join(TEMPLATE_ROOT, "scripts/tools-ci.sh"), "utf8");
  const credentialWrite = ciScript.match(/^configure_git_global --replace-all .+$/m)?.[0];
  assert.ok(credentialWrite, "credential installation must use the retry helper");
  writeFileSync(`${config}.lock`, "competing alias writer");
  const credential = run(`
    (sleep 0.1; rm "$GIT_CONFIG_GLOBAL.lock") &
    ${credentialWrite}
    wait
    git config --global --get credential.https://github.com.helper
    git config --global --get alias.st
    echo continue-to-cloning
  `);
  assert.equal(credential.status, 0, credential.stderr);
  assert.match(credential.stdout, /coder-github-credential\nstatus\ncontinue-to-cloning/);

  writeFileSync(`${config}.lock`, "do not delete");
  const persistent = run(
    `
    sleep() { printf '%s\\n' "$1" >> "$RETRY_LOG"; }
    configure_git_global alias.co checkout
  `,
    { RETRY_LOG: join(fixture, "retries") },
  );
  assert.notEqual(persistent.status, 0);
  assert.equal(readFileSync(`${config}.lock`, "utf8"), "do not delete");
  assert.equal(readFileSync(join(fixture, "retries"), "utf8"), "1\n2\n4\n8\n16\n");

  const invalid = run(`
    sleep() { echo unexpected-retry >&2; return 99; }
    configure_git_global invalid-key value
  `);
  assert.notEqual(invalid.status, 0);
  assert.doesNotMatch(invalid.stderr, /unexpected-retry/);
});

test("both startup templates receive the shared Git retry helper", () => {
  const terraform = readFileSync(join(TEMPLATE_ROOT, "main.tf"), "utf8");
  for (const script of ["init.sh", "tools-ci.sh"]) {
    const content = readFileSync(join(TEMPLATE_ROOT, "scripts", script), "utf8");
    assert.ok(content.includes(`\${git_config_retry_script}`));
    assert.doesNotMatch(content, /git config --global/);
    const block = terraform.split(`templatefile("\${path.module}/scripts/${script}", {`)[1];
    assert.ok(
      block?.split("})")[0].includes(`file("\${path.module}/scripts/git-config-retry.sh")`),
    );
  }
});

test("sandbox evidence rejects startup failures and inconclusive denial results", () => {
  const result = spawnSync("python3", ["-B", "scripts/codex-sandbox-readiness.test.py"], {
    encoding: "utf8",
    timeout: 30000,
  });
  assert.equal(result.status, 0, result.stderr || result.error?.message);
});

test("sandbox readiness is on demand and AppArmor selection is per dev container", () => {
  const terraform = readTemplateFile("main.tf");
  assert.match(
    terraform,
    /resource "coder_app" "codex_sandbox_readiness"[\s\S]*?command\s*=\s*"timeout 240s python3 - /,
  );
  assert.doesNotMatch(terraform, /resource "coder_script" "codex_sandbox_readiness"/);
  assert.match(terraform, /container\.apparmor\.security\.beta\.kubernetes\.io\/dev/);
  assert.match(terraform, /localhost\/\$\{local\.profile\.codex_sandbox_apparmor_profile\}/);
  assert.match(
    terraform,
    /"hive\.kethalia\.com\/codex-sandbox-v2" : "hive\.kethalia\.com\/codex-sandbox"\) = local\.profile\.codex_sandbox_apparmor_profile/,
  );
  assert.match(terraform, /\^hive-codex-v\[0-9\]\+\$/);
  assert.doesNotMatch(terraform, /apparmor[^\n]*Unconfined|apparmor[^\n]*unconfined/);
  assert.doesNotMatch(terraform, /privileged\s*=\s*true|add\s*=\s*\["SYS_ADMIN"\]/);
  assert.match(terraform, /drop\s*=\s*\["ALL"\]/);
});

function readTemplateFile(relativePath) {
  return readFileSync(join(TEMPLATE_ROOT, relativePath), "utf8");
}

function createBootstrapFixture() {
  const fixtureRoot = mkdtempSync(join(tmpdir(), "ai-dev-k8s-bootstrap-"));
  const home = join(fixtureRoot, "home");
  const bin = join(fixtureRoot, "bin");
  const manifest = join(fixtureRoot, "repositories.txt");
  const calls = join(fixtureRoot, "gh-calls.log");
  mkdirSync(home, { recursive: true });
  mkdirSync(bin, { recursive: true });
  writeFileSync(manifest, "example/one|example/one\nexample/two|nested/two\n");

  writeFileSync(
    join(bin, "gh"),
    `#!/bin/sh
set -eu
[ "$1 $2" = "repo clone" ]
[ "\${FAIL_REPOSITORY:-}" != "$3" ] || exit 1
mkdir -p "$4/.git"
printf '%s\\n' "$3|$4" >> "$GH_CALLS"
`,
  );
  chmodSync(join(bin, "gh"), 0o755);
  return { bin, calls, home, manifest };
}

function installFakeCoder(bin) {
  writeFileSync(
    join(bin, "coder"),
    `#!/bin/sh
set -eu
[ "$1 $2 $3" = "external-auth access-token github" ]
if [ "\${CODER_AUTH_FAIL:-}" = "1" ]; then
  printf 'https://coder.example.test/external-auth/github\n'
  exit 1
fi
printf 'fresh-test-token\\n'
`,
  );
  chmodSync(join(bin, "coder"), 0o755);
}

test("new disks are local and updates retain the bound home and Docker claims", () => {
  const home = readTemplateFile("main.tf");
  const docker = readTemplateFile("docker.tf");
  for (const file of [home, docker]) {
    assert.match(file, /storage_class_name\s*=\s*"coder-local"/);
    assert.match(file, /ignore_changes\s*=\s*\[spec\[0\]\.storage_class_name/);
    assert.match(file, /node_selector\s*=\s*merge\(local\.workspace_node,/);
    assert.doesNotMatch(file, /preferred_during_scheduling/);
  }
  assert.match(home, /"kubernetes\.io\/hostname"\s*=\s*"k3s-03"/);
  assert.match(home, /data "coder_parameter" "home_gib" \{[^}]*mutable\s*=\s*false/);
  assert.match(home, /ignore_changes[^\n]*requests\["storage"\]/);
  for (const [id, size] of Object.entries({
    infrastructure: 75,
    browser: 50,
    software: 100,
    game: 150,
    electronics: 100,
  })) {
    const options = home
      .split("\n")
      .find((line) => line.trim().startsWith(id + " ") && line.includes("["));
    const sizes = JSON.parse(options.split("=")[1]);
    assert.ok(sizes.includes(size) && sizes.includes(320));
    assert.deepEqual(
      sizes,
      [...new Set(sizes)].sort((a, b) => a - b),
    );
  }
});

function verifyPodSecurity() {
  const terraform = readTemplateFile("main.tf");
  const profile = JSON.parse(readTemplateFile("profile.json"));

  assert.match(terraform, /startup_script_behavior\s*=\s*"blocking"/);
  assert.match(terraform, /resource "coder_agent" "main"[\s\S]*?arch\s*=\s*"amd64"/);
  assert.match(terraform, /init_container \{/);
  assert.match(terraform, /name\s*=\s*"seed-home"/);
  assert.match(
    terraform,
    /file\("\$\{path\.module\}\/scripts\/seed-home\.sh"\),\s*"seed-home", "\/home\/coder", "\/target", data\.coder_parameter\.agent_toolkit\.value/,
  );
  const seed = readTemplateFile("scripts/seed-home.sh");
  assert.match(seed, /cp -R --no-preserve=ownership,timestamps "\$source_home\/\." "\$volume\/"/);
  assert.doesNotMatch(seed, /cp -a /);
  assert.match(terraform, /allow_privilege_escalation\s*=\s*false/);
  assert.doesNotMatch(terraform, /allow_privilege_escalation\s*=\s*true/);
  assert.match(terraform, /automount_service_account_token\s*=\s*false/);
  assert.match(
    terraform,
    /workspace_hostname_candidate\s*=\s*trim\(substr\(replace\(lower\(data\.coder_workspace\.me\.name\), "\/\[\^a-z0-9-\]\/", "-"\), 0, 63\), "-"\)/,
  );
  assert.match(
    terraform,
    /workspace_hostname\s*=\s*local\.workspace_hostname_candidate != "" \? local\.workspace_hostname_candidate : "workspace"/,
  );
  assert.match(terraform, /hostname\s*=\s*local\.workspace_hostname/);
  assert.match(
    terraform,
    /resource "kubernetes_deployment_v1" "workspace" \{[\s\S]*?name\s*=\s*"coder-\$\{data\.coder_workspace\.me\.id\}"/,
  );
  assert.match(
    terraform,
    /selector \{[\s\S]*?"app\.kubernetes\.io\/instance"\s*=\s*"coder-\$\{data\.coder_workspace\.me\.id\}"/,
  );
  assert.match(terraform, /fs_group_change_policy\s*=\s*"OnRootMismatch"/);
  assert.match(terraform, /"app\.kubernetes\.io\/name"\s*=\s*"coder-workspace"/);
  assert.doesNotMatch(terraform, /ignore_changes\s*=\s*all/);
  assert.deepEqual(
    [...terraform.matchAll(/data "coder_parameter" "([^"]+)"/g)].map((match) => match[1]),
    ["agent_toolkit", "enable_opencode", "home_gib", "enable_desktop"],
    "Keep the workspace options explicit",
  );
  const toolkit = terraform.match(/data "coder_parameter" "agent_toolkit" \{([\s\S]*?)\n\}/)?.[1];
  assert.ok(toolkit);
  assert.match(toolkit, /type\s*=\s*"bool"/);
  assert.match(toolkit, /default\s*=\s*"true"/);
  assert.match(toolkit, /mutable\s*=\s*false/);
  assert.doesNotMatch(terraform, /variable "/);
  assert.doesNotMatch(terraform, /module "dotfiles"/);
  assert.match(terraform, /storage\s*=\s*local\.home_storage/);
  assert.match(terraform, /name\s*=\s*"USER"[\s\S]*?value\s*=\s*"coder"/);
  assert.match(terraform, /name\s*=\s*"HOME"[\s\S]*?value\s*=\s*"\/home\/coder"/);
  assert.match(terraform, /image\s*=\s*local\.profile\.image/);
  assert.match(terraform, /cpu\s*=\s*local\.profile\.resources\.cpu_request/);
  assert.match(terraform, /memory\s*=\s*local\.profile\.resources\.memory_request/);
  assert.match(terraform, /cpu\s*=\s*local\.profile\.resources\.cpu_limit/);
  assert.match(terraform, /memory\s*=\s*local\.profile\.resources\.memory_limit/);
  assert.match(terraform, /local\.profile\.vscode_extensions/);
  assert.match(terraform, /local\.profile\.capabilities\.web3/);
  assert.match(terraform, /local\.profile\.capabilities\.desktop/);
  assert.match(terraform, /local\.profile\.capabilities\.browser/);
  assert.match(terraform, /local\.profile\.capabilities\.editor/);
  assert.match(terraform, /local\.profile\.capabilities\.file_browser/);
  assert.equal(profile.id, "software");
  assert.equal(profile.image_variant, "cli");
  assert.deepEqual(profile.capabilities, {
    browser: false,
    desktop: false,
    editor: true,
    file_browser: true,
    web3: true,
  });
  assert.equal(profile.resources.storage, "100Gi");
  assert.equal(profile.resources.cpu_request, "2");
  assert.equal(profile.resources.memory_request, "16Gi");
  assert.match(profile.image, /^ghcr\.io\/kethalia\/hive-base@sha256:[0-9a-f]{64}$/);
}

function verifyFileLoadedScripts() {
  for (const relativePath of [
    "scripts/init.sh",
    "scripts/github-cli.sh",
    "scripts/github-credential.sh",
    "scripts/symlinks.sh",
    "scripts/tools-ai.sh",
    "scripts/tools-browser.sh",
    "scripts/tools-filebrowser.sh",
    "scripts/tools-node.sh",
    "scripts/tools-shell.sh",
    "scripts/tools-web3.sh",
  ]) {
    const script = readTemplateFile(relativePath);
    let unsupportedEscapes = script;
    for (const allowedExpansion of [
      "$" + "$" + "{agent_file##*/}",
      "$" + "$" + "{HIVE_IMAGE_VARIANT:-}",
      "$" + "$" + "{HIVE_EXPECTED_IMAGE_VARIANT:-}",
      "$" + "$" + "{HIVE_EXPECTED_IMAGE_VARIANT:-unset}",
    ]) {
      unsupportedEscapes = unsupportedEscapes.replaceAll(allowedExpansion, "");
    }
    assert.doesNotMatch(
      unsupportedEscapes,
      /\$\$\{/,
      `${relativePath} must use normal shell expansion`,
    );
    assert.doesNotMatch(
      script,
      /\bsudo\b/,
      `${relativePath} must run without privilege escalation`,
    );
  }
}

function verifyCiTooling() {
  const script = readTemplateFile("scripts/tools-ci.sh");

  assert.doesNotMatch(script, /\bsudo\b/);
  assert.match(script, /GH_VERSION=2\.96\.0/);
  assert.match(script, /83d5c2ccad5498f58bf6368acb1ab32588cf43ab3a4b1c301bf36328b1c8bd60/);
  assert.match(script, /sha256sum --check --status/);
  assert.match(script, /credential\.https:\/\/github\.com\.helper/);
  assert.match(script, /\.local\/libexec\/gh/);
}

function verifySafeBootstrap() {
  const cloneScript = readTemplateFile("scripts/clone-repositories.sh");
  const initScript = readTemplateFile("scripts/init.sh");
  const terraform = readTemplateFile("main.tf");

  assert.doesNotMatch(cloneScript, /rsync\s+.*--delete/);
  assert.doesNotMatch(cloneScript, /gh auth setup-git/);
  assert.doesNotMatch(cloneScript, /vault|obsidian/i);
  assert.doesNotMatch(terraform, /vault_repo|git-clone-vault|mcpvault/);
  assert.doesNotMatch(terraform, /git-clone-vault|github-upload-public-key/);
  assert.doesNotMatch(initScript, /docker (info|version)/);
  assert.match(initScript, /servers\.pop\("obsidian", None\)/);
  assert.match(initScript, /managed_tables/);
  assert.doesNotMatch(initScript, /existing\.split\(start/);
  assert.match(initScript, /\.config\/autostart\/obsidian\.desktop/);
  assert.match(initScript, /remove_vault_managed_context/);
  assert.match(initScript, /\.vault-managed/);
  assert.doesNotMatch(initScript, /rm[^\n]*\$HOME\/vault/);

  for (const templateRoot of [TEMPLATE_ROOT]) {
    const templateInit = readFileSync(join(templateRoot, "scripts/init.sh"), "utf8");
    assert.match(templateInit, /remove_vault_managed_context/);
    assert.match(templateInit, /\.vault-managed/);
    assert.match(templateInit, /\$\$\{agent_file##\*\/\}/);
    assert.doesNotMatch(templateInit, /personal knowledge vault at `~\/vault`/);
    assert.doesNotMatch(templateInit, /rm[^\n]*\$HOME\/vault/);
  }
}

function seedVaultManagedContextFixture(home) {
  const managedSkill = join(home, ".agents", "skills", "managed-skill");
  const retainedSkill = join(home, ".agents", "skills", "retained-skill");
  const piManagedSkill = join(home, ".pi", "agent", "skills", "pi-managed-skill");
  const piRetainedSkill = join(home, ".pi", "agent", "skills", "pi-retained-skill");
  const vault = join(home, "vault");
  const vaultAgents = join(vault, "Agents");

  mkdirSync(managedSkill, { recursive: true });
  mkdirSync(retainedSkill, { recursive: true });
  mkdirSync(piManagedSkill, { recursive: true });
  mkdirSync(piRetainedSkill, { recursive: true });
  mkdirSync(vaultAgents, { recursive: true });
  mkdirSync(join(home, ".codex"), { recursive: true });
  writeFileSync(join(home, "sync-vault.sh"), "# legacy vault integration\n");
  writeFileSync(join(managedSkill, "SKILL.md"), "managed\n");
  writeFileSync(join(retainedSkill, "SKILL.md"), "retained\n");
  writeFileSync(join(piManagedSkill, "SKILL.md"), "managed\n");
  writeFileSync(join(piRetainedSkill, "SKILL.md"), "retained\n");
  writeFileSync(join(home, ".agents", "skills", ".vault-managed"), "managed-skill\n../vault\n");
  writeFileSync(join(home, ".pi", "agent", "skills", ".vault-managed"), "pi-managed-skill\n");
  writeFileSync(join(vaultAgents, "AGENTS.md"), "# Custom vault agent context\n");
  writeFileSync(join(home, ".codex", "AGENTS.md"), "# Custom vault agent context\n");
  writeFileSync(join(home, ".pi", "agent", "AGENTS.md"), "# Custom vault agent context\n");
  writeFileSync(join(home, ".agents", "CLAUDE.md"), "# User-owned Claude context\n");
  writeFileSync(join(vault, "keep.txt"), "keep\n");
  return { managedSkill, piManagedSkill, piRetainedSkill, retainedSkill, vault };
}

function runVaultManagedContextCleanupFixture() {
  const fixtureRoot = mkdtempSync(join(tmpdir(), "ai-dev-vault-cleanup-"));
  const home = join(fixtureRoot, "home");
  const paths = seedVaultManagedContextFixture(home);
  const initScript = readFileSync(join(TEMPLATE_ROOT, "scripts/init.sh"), "utf8");
  const functionMatch = initScript.match(/remove_vault_managed_context\(\) \{[\s\S]*?\n\}/);

  assert.ok(functionMatch);
  const claudeTemplateToken = "$" + "{claude_md_content}";
  const writerMatch = initScript.match(
    /write_managed_agent_file\(\) \{[\s\S]*?write_managed_agent_context\(\) \{[\s\S]*?\n\}/,
  );

  assert.ok(writerMatch);
  const renderedFunctions = `${writerMatch[0]}\n${functionMatch[0]}`
    .replace(claudeTemplateToken, "# Coder Workspace")
    .replaceAll("$" + "$" + "{", "$" + "{");
  const cleanup = [renderedFunctions, "remove_vault_managed_context", ""].join("\n");
  const script = join(fixtureRoot, "cleanup.sh");
  writeFileSync(script, cleanup);
  const result = spawnSync("bash", [script], {
    encoding: "utf8",
    env: { ...process.env, HOME: home },
  });

  return {
    home,
    ...paths,
    result,
  };
}

function verifyVaultManagedContextCleanup() {
  const { home, managedSkill, piManagedSkill, piRetainedSkill, retainedSkill, result, vault } =
    runVaultManagedContextCleanupFixture();

  assert.equal(result.status, 0, result.stderr);
  assert.equal(existsSync(managedSkill), false);
  assert.equal(existsSync(retainedSkill), true);
  assert.equal(existsSync(piManagedSkill), true);
  assert.equal(existsSync(piRetainedSkill), true);
  assert.equal(existsSync(join(home, ".agents", "skills", ".vault-managed")), false);
  assert.equal(existsSync(join(home, ".pi", "agent", "skills", ".vault-managed")), true);
  assert.equal(readFileSync(join(home, ".codex", "AGENTS.md"), "utf8"), "# Coder Workspace\n");
  assert.equal(
    readFileSync(join(home, ".pi", "agent", "AGENTS.md"), "utf8"),
    "# Custom vault agent context\n",
  );
  assert.equal(
    readFileSync(join(home, ".agents", "CLAUDE.md"), "utf8"),
    "# User-owned Claude context\n",
  );
  assert.equal(readFileSync(join(vault, "keep.txt"), "utf8"), "keep\n");
}

function runAgentContextInitializationFixture(
  existingContext = {},
  contextSymlinks = {},
  directorySymlinks = {},
) {
  const fixtureRoot = mkdtempSync(join(tmpdir(), "ai-dev-agent-context-"));
  const home = join(fixtureRoot, "home");
  const initScript = readTemplateFile("scripts/init.sh");
  const functionMatch = initScript.match(/initialize_agent_context\(\) \{[\s\S]*?\n\}/);
  const renderedContext = "# Profile Context\n";

  assert.ok(functionMatch);
  mkdirSync(home, { recursive: true });
  for (const [relativePath, contents] of Object.entries(existingContext)) {
    const target = join(home, relativePath);
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, contents);
  }
  for (const [relativePath, targetPath] of Object.entries(directorySymlinks)) {
    const target = join(home, relativePath);
    mkdirSync(dirname(target), { recursive: true });
    symlinkSync(targetPath, target);
  }
  for (const [relativePath, targetPath] of Object.entries(contextSymlinks)) {
    const target = join(home, relativePath);
    mkdirSync(dirname(target), { recursive: true });
    symlinkSync(targetPath, target);
  }

  const claudeTemplateToken = "$" + "{claude_md_content}";
  const writerMatch = initScript.match(
    /write_managed_agent_file\(\) \{[\s\S]*?write_managed_agent_context\(\) \{[\s\S]*?\n\}/,
  );

  assert.ok(writerMatch);
  const renderedFunctions = `${writerMatch[0]}\n${functionMatch[0]}`
    .replace(claudeTemplateToken, renderedContext.trimEnd())
    .replace(
      "$" + "{task_start_skill}",
      readTemplateFile("assets/hive-task-start/SKILL.md").trimEnd(),
    );
  const script = join(fixtureRoot, "initialize-agent-context.sh");
  writeFileSync(script, `${renderedFunctions}\ninitialize_agent_context\n`);
  const result = spawnSync("bash", [script], {
    encoding: "utf8",
    env: { ...process.env, HOME: home },
  });

  return { home, renderedContext, result };
}

function verifyAgentContextInitialization() {
  const fresh = runAgentContextInitializationFixture();
  assert.equal(fresh.result.status, 0, fresh.result.stderr);
  for (const client of [".codex", ".claude"]) {
    assert.equal(
      readFileSync(join(fresh.home, client, "skills/hive-task-start/SKILL.md"), "utf8"),
      readTemplateFile("assets/hive-task-start/SKILL.md"),
    );
  }
  assert.equal(
    readFileSync(join(fresh.home, ".codex", "AGENTS.md"), "utf8"),
    fresh.renderedContext,
  );
  assert.equal(
    readFileSync(join(fresh.home, ".claude", "CLAUDE.md"), "utf8"),
    fresh.renderedContext,
  );

  const oldGlobalCodex = "# Old workspace Codex context\n";
  const oldGlobalClaude = "# Old workspace Claude context\n";
  const repositoryContext = "# Repository-owned context\n";
  const refreshed = runAgentContextInitializationFixture({
    "projects/example/AGENTS.md": repositoryContext,
    ".codex/AGENTS.md": oldGlobalCodex,
    ".claude/CLAUDE.md": oldGlobalClaude,
  });
  assert.equal(refreshed.result.status, 0, refreshed.result.stderr);
  assert.equal(
    readFileSync(join(refreshed.home, ".codex", "AGENTS.md"), "utf8"),
    refreshed.renderedContext,
  );
  assert.equal(
    readFileSync(join(refreshed.home, ".claude", "CLAUDE.md"), "utf8"),
    refreshed.renderedContext,
  );
  assert.equal(
    readFileSync(join(refreshed.home, "projects", "example", "AGENTS.md"), "utf8"),
    repositoryContext,
  );

  const linkedTarget = "# Repository context behind a symlink\n";
  const symlinked = runAgentContextInitializationFixture(
    { "projects/example/AGENTS.md": linkedTarget },
    {
      ".codex/AGENTS.md": "../projects/example/AGENTS.md",
      ".claude/CLAUDE.md": "../projects/example/AGENTS.md",
    },
  );
  assert.equal(symlinked.result.status, 0, symlinked.result.stderr);
  assert.equal(
    readFileSync(join(symlinked.home, "projects", "example", "AGENTS.md"), "utf8"),
    linkedTarget,
  );
  for (const relativePath of [".codex/AGENTS.md", ".claude/CLAUDE.md"]) {
    const globalContext = join(symlinked.home, relativePath);
    assert.equal(lstatSync(globalContext).isSymbolicLink(), false);
    assert.equal(readFileSync(globalContext, "utf8"), symlinked.renderedContext);
  }

  const linkedSkills = runAgentContextInitializationFixture(
    { "dotfiles/skills/hive-task-start/SKILL.md": "owner skill" },
    {},
    { ".claude/skills": "../dotfiles/skills" },
  );
  assert.equal(linkedSkills.result.status, 0, linkedSkills.result.stderr);
  assert.equal(
    readFileSync(join(linkedSkills.home, "dotfiles/skills/hive-task-start/SKILL.md"), "utf8"),
    "owner skill",
  );

  const linkedCodex = "# Codex dotfiles context\n";
  const linkedClaude = "# Claude dotfiles context\n";
  const linkedDirectories = runAgentContextInitializationFixture(
    {
      "dotfiles/codex/AGENTS.md": linkedCodex,
      "dotfiles/claude/CLAUDE.md": linkedClaude,
    },
    {},
    {
      ".codex": "dotfiles/codex",
      ".claude": "dotfiles/claude",
    },
  );
  assert.equal(linkedDirectories.result.status, 0, linkedDirectories.result.stderr);
  assert.match(linkedDirectories.result.stderr, /preserving symlinked agent directory/);
  assert.equal(lstatSync(join(linkedDirectories.home, ".codex")).isSymbolicLink(), true);
  assert.equal(lstatSync(join(linkedDirectories.home, ".claude")).isSymbolicLink(), true);
  assert.equal(
    readFileSync(join(linkedDirectories.home, "dotfiles", "codex", "AGENTS.md"), "utf8"),
    linkedCodex,
  );
  assert.equal(
    readFileSync(join(linkedDirectories.home, "dotfiles", "claude", "CLAUDE.md"), "utf8"),
    linkedClaude,
  );
}

test("the software desktop defaults off and requires a separately pinned image", () => {
  const tf = readTemplateFile("main.tf");
  const profile = JSON.parse(readTemplateFile("profile.json"));
  if (profile.desktop_image !== null) {
    assert.match(profile.desktop_image, /^ghcr\.io\/kethalia\/hive-base@sha256:[0-9a-f]{64}$/);
    assert.notEqual(profile.desktop_image, profile.image);
  }
  const option = tf.match(/data "coder_parameter" "enable_desktop" \{([\s\S]*?)\n\}/)?.[1];
  assert.ok(option);
  assert.match(option, /count\s*=\s*local\.desktop_available \? 1 : 0/);
  assert.match(option, /default\s*=\s*"false"/);
  assert.match(option, /mutable\s*=\s*true/);
  const availability = tf.match(/desktop_available\s*=\s*\(([\s\S]*?)\n\s*\)/)?.[1];
  assert.ok(availability);
  assert.match(availability, /local\.base_profile\.id == "software" &&/);
  assert.match(availability, /local\.desktop_image != null &&/);
  assert.match(availability, /local\.desktop_image != local\.base_profile\.image/);
  // Coder 2.40 drops the parameter when its count depends on can(regex(...)).
  assert.doesNotMatch(availability, /\b(?:can|regex)\s*\(/);
  const guard = tf.match(/precondition\s*\{\s*condition\s*=\s*(!local\.use_desktop .*)/);
  assert.equal(
    guard?.[1],
    '!local.use_desktop || can(regex("^ghcr[.]io/kethalia/hive-base@sha256:[0-9a-f]{64}$", local.desktop_image))',
  );
  assert.match(tf, /try\(data\.coder_parameter\.enable_desktop\[0\]\.value == "true", false\)/);
  assert.match(
    tf,
    /image\s*=\s*local\.use_desktop \? local\.desktop_image : local\.base_profile\.image/,
  );
  assert.match(
    tf,
    /image_variant\s*=\s*local\.use_desktop \? "desktop" : local\.base_profile\.image_variant/,
  );
  assert.match(
    tf,
    /desktop\s*=\s*local\.use_desktop \|\| local\.base_profile\.capabilities\.desktop/,
  );
  assert.equal(tf.match(/image\s*=\s*local\.profile\.image\b/g)?.length, 2);
});

function verifyBaseImageRollout() {
  const workflow = readFileSync(
    join(process.cwd(), ".github/workflows/build-base-image.yml"),
    "utf8",
  );
  const smokeTest = readFileSync(join(process.cwd(), "docker/hive-base/smoke-test.sh"), "utf8");

  assert.equal(
    workflow.match(/variant: \[cli, infrastructure, game, electronics, browser, desktop\]/g)
      ?.length,
    2,
  );
  assert.match(workflow, /desktop_digest="\$\(cat image-digests\/desktop\.txt\)"/);
  assert.match(workflow, /\.desktop_image = \$image/);
  assert.match(workflow, /"\$desktop_digest" != "\$cli_digest"/);
  assert.match(workflow, /build-args: WORKSPACE_VARIANT=\$\{\{ matrix\.variant \}\}/);
  assert.match(workflow, /smoke-test\.sh/);
  assert.match(workflow, /docker buildx imagetools inspect/);
  assert.match(
    workflow,
    /git diff --exit-code -- "\$\{profile_files\[@\]\}" && exit 0\s+node scripts\/build-template-artifacts\.mjs --manifest\s+node scripts\/build-template-hashes\.mjs/,
  );
  assert.match(
    workflow,
    /git add "\$\{profile_files\[@\]\}" "\$changeset_file" \\\s+src\/lib\/templates\/artifact-manifest\.json src\/lib\/templates\/cloudflare-template-hashes\.json/,
  );
  assert.match(workflow, /chore\(template\): update workspace image digests/);
  assert.match(workflow, /gh pr create/);
  assert.match(workflow, /gh pr list --head "\$branch" --state all/);
  assert.match(workflow, /gh pr reopen/);
  assert.match(workflow, /gh workflow run ci\.yml --ref "\$branch"/);
  assert.match(workflow, /changeset_file="\.changeset\/workspace-image-\$\{GITHUB_SHA:0:12\}\.md"/);
  assert.match(
    workflow,
    /cat > "\$changeset_file" <<'CHANGESET'[\s\S]*?"hive-web": patch[\s\S]*?Release the updated Kubernetes workspace image digests with the bundled Coder templates\.[\s\S]*?CHANGESET/,
  );
  assert.doesNotMatch(workflow, /printf '%s\\n' '---' '---'/);
  for (const templateName of [
    "ai-dev-k8s",
    "browser-testing",
    "game-dev",
    "electronics",
    "infrastructure",
  ]) {
    assert.ok(workflow.includes(`templates/${templateName}/profile.json`));
  }
  assert.doesNotMatch(workflow, /templates\/ai-dev-k8s\/main\.tf/);
  assert.match(workflow, /^permissions:\n {2}contents: read$/m);
  assert.match(
    workflow,
    /build-test:\n[\s\S]*?if: \(github\.ref != 'refs\/heads\/main' \|\| \(github\.event_name != 'push' && github\.event_name != 'workflow_dispatch'\)\) && inputs\.publish_preview != true[\s\S]*?permissions:\n {6}contents: read/,
  );
  assert.match(
    workflow,
    /build-test-push:\n[\s\S]*?if: github\.ref == 'refs\/heads\/main' && \(github\.event_name == 'push' \|\| github\.event_name == 'workflow_dispatch'\) && inputs\.publish_preview != true[\s\S]*?permissions:\n {6}contents: read\n {6}packages: write/,
  );
  assert.match(
    workflow,
    /update-profile-digests:[\s\S]*?permissions:\n {6}actions: write\n {6}contents: write\n {6}pull-requests: write/,
  );
  for (const command of [
    "vncserver",
    "xfce4-session",
    "google-chrome-stable",
    "unityhub",
    "blender",
    "kicad-cli",
    "terraform",
    "kubectl",
    "helm",
    "argocd",
    "obsidian",
  ]) {
    assert.ok(smokeTest.includes(`expect_absent ${command}`));
  }
  assert.match(
    readFileSync(join(process.cwd(), ".github/workflows/ci.yml"), "utf8"),
    /workflow_dispatch:/,
  );
  assert.match(workflow, /publish-preview:[\s\S]*?inputs\.publish_preview == true/);
  assert.match(workflow, /preview_variant:[\s\S]*?type: choice[\s\S]*?default: cli/);
  for (const variant of ["cli", "browser", "game", "electronics", "infrastructure"])
    assert.match(workflow, new RegExp(` {10}- ${variant}\\n`));
  assert.ok(workflow.includes("inputs.publish_preview && inputs.preview_variant || 'all'"));
  assert.match(workflow, /build-args: WORKSPACE_VARIANT=\$\{\{ env\.PREVIEW_VARIANT \}\}/);
  assert.match(
    workflow,
    /tags: ghcr\.io\/kethalia\/hive-base:preview-\$\{\{ env\.PREVIEW_VARIANT \}\}-\$\{\{ github\.sha \}\}/,
  );
  assert.ok(workflow.includes('smoke-test.sh "$image" "$PREVIEW_VARIANT"'));

  assert.match(workflow, /refs\/heads\/codex\/github-projects-p04/);
  assert.match(workflow, /EXPECTED_SOURCE_SHA.*GITHUB_SHA/);
  assert.match(workflow, /workspace-identity=\.\/tools\/workspace-identity/);
  assert.match(workflow, /template-runtime=\.\/templates\/ai-dev-k8s/);
  assert.doesNotMatch(workflow, /git push origin main/);
}

function verifyNonRootSupplementalTools() {
  const terraform = readTemplateFile("main.tf");
  const filebrowser = readTemplateFile("scripts/tools-filebrowser.sh");
  const initScript = readTemplateFile("scripts/init.sh");
  const workspaceReadme = readTemplateFile("WORKSPACE.md");

  assert.ok(!terraform.includes('module "filebrowser"'));
  assert.ok(!terraform.includes('module "nodejs"'));
  assert.match(terraform, /resource "coder_script" "filebrowser"/);
  assert.match(terraform, /resource "coder_app" "filebrowser"/);
  assert.match(terraform, /start_blocks_login\s*=\s*false/);
  assert.match(terraform, /HIVE_PROJECTS_ROOT\s*=\s*"\/home\/coder"/);
  assert.ok(filebrowser.includes('filebrowser_version="2.63.18"'));
  assert.ok(
    filebrowser.includes("cd599c34afad0e8e61c577d1061c820bccb7feaa3c5a4477a12db586a1cd93ff"),
  );
  assert.ok(
    filebrowser.includes("29b3935c222d91522874e98dfa33195ee7d2acdac5dfbf37c1361a73704a28de"),
  );
  assert.ok(filebrowser.includes("$HOME/.local/bin/filebrowser"));
  assert.match(filebrowser, /--auth\.method="noauth"/);
  assert.match(filebrowser, /filebrowser_root="\$\{HIVE_PROJECTS_ROOT:-\$HOME\}"/);
  assert.match(filebrowser, /--root="\$filebrowser_root"/);
  assert.match(filebrowser, /users find 1/);
  assert.match(filebrowser, /users add coder .* --perm\.admin/);
  assert.match(filebrowser, /api\/login/);
  assert.match(filebrowser, /login_status/);
  assert.match(filebrowser, /pkill -x filebrowser/);
  assert.doesNotMatch(filebrowser, /\bsudo\b/);
  assert.ok(workspaceReadme.includes("Node.js 24"));
  assert.ok(!initScript.includes("also available: 18, 20, 22"));
}

function verifyCustomFileBrowserRootCreation() {
  const fixtureRoot = mkdtempSync(join(tmpdir(), "ai-dev-k8s-filebrowser-"));
  const home = join(fixtureRoot, "home");
  const bin = join(fixtureRoot, "bin");
  const customRoot = join(fixtureRoot, "custom", "projects");
  const filebrowserBin = join(home, ".local", "bin", "filebrowser");
  mkdirSync(join(home, ".local", "bin"), { recursive: true });
  mkdirSync(join(home, ".local", "share"), { recursive: true });
  mkdirSync(bin, { recursive: true });
  writeFileSync(filebrowserBin, "#!/bin/sh\nexit 0\n");
  chmodSync(filebrowserBin, 0o755);
  writeFileSync(join(home, ".local", "share", "filebrowser-version"), "2.63.18\n");
  writeFileSync(
    join(bin, "curl"),
    `#!/bin/sh
case "$*" in
  */health*) exit 1 ;;
  *) printf '200' ;;
esac
`,
  );
  chmodSync(join(bin, "curl"), 0o755);

  const result = spawnSync("bash", [join(TEMPLATE_ROOT, "scripts/tools-filebrowser.sh")], {
    encoding: "utf8",
    env: {
      ...process.env,
      HIVE_PROJECTS_ROOT: customRoot,
      HOME: home,
      PATH: `${bin}:${process.env.PATH}`,
    },
  });

  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /File Browser 2\.63\.18 started/);
  assert.equal(statSync(customRoot).isDirectory(), true);
}

function verifyAiAgentSelection() {
  const script = readTemplateFile("scripts/tools-ai.sh");
  const terraform = readTemplateFile("main.tf");
  const initScript = readTemplateFile("scripts/init.sh");
  const agentInstructions = readTemplateFile("CLAUDE.md");

  assert.match(script, /npm install -g @openai\/codex@latest/);
  assert.match(script, /\nrefresh_codex\n/);
  assert.match(script, /\nrefresh_claude\n/);
  assert.doesNotMatch(script, /if npm_global_has "@openai\/codex" && command_exists codex/);
  assert.ok(terraform.includes('module "claude-code"'));
  assert.ok(!terraform.includes('resource "coder_app" "gsd"'));

  for (const content of [script, terraform, initScript]) {
    assert.ok(!content.toLowerCase().includes("opengsd"));
    assert.ok(!content.toLowerCase().includes("gsd-pi"));
    assert.ok(!content.toLowerCase().includes("get-shit-done"));
    assert.ok(!content.includes("game-development"));
    assert.ok(!content.includes("electronics-design"));
    assert.ok(!content.includes("kicad-development"));
  }
  assert.doesNotMatch(terraform, /sync-vault|vault_repo|mcpvault/);
  assert.equal(existsSync(join(TEMPLATE_ROOT, "codex")), false);
  assert.match(agentInstructions, /only vendor-published or OpenAI-curated skills and plugins/);
}

function verifyCuratedAgentCapabilities() {
  const script = readTemplateFile("scripts/tools-ai.sh");
  const readme = readTemplateFile("README.md");

  assert.match(script, /skills_cli_version="1\.5\.20"/);
  assert.match(script, /openai_skills_ref="[0-9a-f]{40}"/);
  assert.match(script, /vercel_skills_ref="[0-9a-f]{40}"/);
  assert.match(script, /plugins_ref="[0-9a-f]{40}"/);
  assert.doesNotMatch(script, /openai_skills_ref="(?:main|latest)"/);
  assert.doesNotMatch(script, /vercel_skills_ref="(?:main|latest)"/);
  assert.doesNotMatch(script, /plugins_ref="(?:main|latest)"/);

  for (const skill of [
    "cloudflare-deploy",
    "security-best-practices",
    "security-threat-model",
    "react-best-practices",
    "composition-patterns",
    "web-design-guidelines",
  ]) {
    assert.ok(script.includes(skill), `${skill} must be provisioned`);
    assert.ok(readme.includes(skill), `${skill} must be documented`);
  }

  assert.match(script, /https:\/\/github\.com\/openai\/skills\.git/);
  assert.match(script, /https:\/\/github\.com\/vercel-labs\/agent-skills\.git/);
  assert.match(script, /local -a skill_sources=\(\)/);
  assert.match(
    script,
    /if ! checkout_pinned_repo "\$openai_root"[\s\S]*?else\s+skill_sources\+=\([\s\S]*?cloudflare-deploy[\s\S]*?security-best-practices[\s\S]*?security-threat-model[\s\S]*?\)\s+fi/,
  );
  assert.match(
    script,
    /if ! checkout_pinned_repo "\$vercel_root"[\s\S]*?else\s+skill_sources\+=\([\s\S]*?react-best-practices[\s\S]*?composition-patterns[\s\S]*?web-design-guidelines[\s\S]*?\)\s+fi/,
  );
  assert.match(script, /--agent claude-code/);
  assert.match(script, /--agent codex/);
  assert.match(script, /\.agents\/skills\/\.hive-official/);
  assert.match(script, /https:\/\/github\.com\/openai\/plugins\.git/);
  assert.match(
    script,
    /if ! checkout_pinned_repo "\$source_root" https:\/\/github\.com\/openai\/plugins\.git "\$plugins_ref" plugins\/github; then[\s\S]*?return 0\s+fi/,
  );
  assert.doesNotMatch(
    script,
    /if \[ ! -f "\$source_root\/plugins\/github\/\.codex-plugin\/plugin\.json" \]/,
  );
  assert.match(script, /github@\$marketplace_name/);
  assert.match(script, /"name": "hive-openai-official"/);
  assert.match(script, /\.hive-github-plugin-ref/);
  assert.match(script, /"\$\(cat "\$installed_ref_file"\)" = "\$plugins_ref"/);
  assert.match(script, /codex plugin remove "github@\$marketplace_name" --json/);
  assert.match(
    script,
    /codex plugin add "github@\$marketplace_name" --json[\s\S]*?printf '%s\\n' "\$plugins_ref" > "\$installed_ref_file"/,
  );
  assert.match(readme, /Browser validation belongs in `browser-testing`/);
}

function verifyGameDevelopmentTooling() {
  const terraform = readTemplateFile("main.tf");
  const gameProfile = JSON.parse(readFileSync(join(GAME_TEMPLATE_ROOT, "profile.json"), "utf8"));
  const dockerfile = readFileSync(join(process.cwd(), "docker/hive-base/Dockerfile"), "utf8");
  assert.match(dockerfile, /UnityHubSetup-3\.19\.5-amd64\.deb/);
  assert.match(dockerfile, /5a5b57adc9ce20931c4154c57ffded08f3ffa2743286fdf14c9e7add6b212540/);
  assert.match(dockerfile, /BLENDER_VERSION=4\.5\.12/);
  assert.match(dockerfile, /95e3a2dfedba3bd32ca54fc355eac6b15a11986954ccb02815a07535d0120a25/);
  assert.match(dockerfile, /\[ "\$WORKSPACE_VARIANT" = "game" \]/);
  assert.match(terraform, /local\.profile\.vscode_extensions/);
  assert.equal(gameProfile.image_variant, "game");
  assert.equal(gameProfile.capabilities.desktop, true);
  assert.equal(gameProfile.capabilities.browser, false);
  assert.ok(gameProfile.vscode_extensions.includes("visualstudiotoolsforunity.vstuc"));
  assert.ok(gameProfile.vscode_extensions.includes("ms-dotnettools.csharp"));
  assert.equal(existsSync(join(process.cwd(), "docker/hive-base/claude-mcp.json")), false);
  assert.equal(existsSync(join(process.cwd(), "docker/hive-base/obsidian.desktop")), false);
}

function verifyElectronicsDesignTooling() {
  const terraform = readTemplateFile("main.tf");
  const electronicsProfile = JSON.parse(
    readFileSync(join(ELECTRONICS_TEMPLATE_ROOT, "profile.json"), "utf8"),
  );
  const initScript = readTemplateFile("scripts/init.sh");
  const toolsAi = readTemplateFile("scripts/tools-ai.sh");
  const dockerfile = readFileSync(join(process.cwd(), "docker/hive-base/Dockerfile"), "utf8");
  const workflow = readFileSync(
    join(process.cwd(), ".github/workflows/build-base-image.yml"),
    "utf8",
  );
  const smokeTest = readFileSync(join(process.cwd(), "docker/hive-base/smoke-test.sh"), "utf8");
  assert.match(dockerfile, /^\s*kicad \\/m);
  assert.match(dockerfile, /^\s*kicad-libraries \\/m);
  assert.match(dockerfile, /^\s*kicad-packages3d \\/m);
  assert.match(smokeTest, /run kicad-cli version/);
  assert.equal(electronicsProfile.id, "electronics");
  assert.equal(electronicsProfile.image_variant, "electronics");
  assert.equal(electronicsProfile.capabilities.desktop, true);
  assert.equal(electronicsProfile.capabilities.browser, false);
  assert.ok(electronicsProfile.vscode_extensions.includes("ms-vscode.cpptools"));
  for (const content of [terraform, initScript, toolsAi, dockerfile, workflow]) {
    assert.doesNotMatch(
      content,
      /kicad-mcp-pro|electronics-design|kicad-development|astral-sh\/uv|COPY --from=uv/,
    );
  }
}

function verifyInfrastructureTooling() {
  const infrastructureProfile = JSON.parse(
    readFileSync(join(INFRASTRUCTURE_TEMPLATE_ROOT, "profile.json"), "utf8"),
  );
  const dockerfile = readFileSync(join(process.cwd(), "docker/hive-base/Dockerfile"), "utf8");
  const workflow = readFileSync(
    join(process.cwd(), ".github/workflows/build-base-image.yml"),
    "utf8",
  );
  const smokeTest = readFileSync(join(process.cwd(), "docker/hive-base/smoke-test.sh"), "utf8");

  assert.equal(infrastructureProfile.id, "infrastructure");
  const cliProfile = JSON.parse(readTemplateFile("profile.json"));
  if (infrastructureProfile.pending_image_variant !== undefined) {
    assert.equal(infrastructureProfile.image_variant, "cli");
    assert.equal(infrastructureProfile.pending_image_variant, "infrastructure");
    assert.equal(infrastructureProfile.image, cliProfile.image);
  } else {
    assert.equal(infrastructureProfile.image_variant, "infrastructure");
    assert.notEqual(infrastructureProfile.image, cliProfile.image);
  }
  assert.equal(infrastructureProfile.capabilities.desktop, false);
  assert.equal(infrastructureProfile.capabilities.browser, false);
  for (const pin of [
    /TERRAFORM_VERSION=1\.15\.8/,
    /TERRAFORM_SHA256=d25ce7b6902013ad905db3d2eab0be4cd905887fe88b81a6171b8d5503c31f3d/,
    /KUBECTL_VERSION=1\.34\.5/,
    /KUBECTL_SHA256=6a17dd8387783b3144a65535e38d02c351027e9718ea34a6c360476cb26d28bb/,
    /HELM_VERSION=3\.16\.4/,
    /HELM_SHA256=fc307327959aa38ed8f9f7e66d45492bb022a66c3e5da6063958254b9767d179/,
    /ARGOCD_VERSION=3\.3\.4/,
    /ARGOCD_SHA256=404bb83c90cdb7f8054187966f26b17d99961d48fa01f4d6000fe0608dcf9c2b/,
  ]) {
    assert.match(dockerfile, pin);
  }
  assert.match(dockerfile, /\[ "\$WORKSPACE_VARIANT" = "infrastructure" \]/);
  assert.doesNotMatch(dockerfile, /\[ "\$WORKSPACE_VARIANT" != "cli" \]/);
  assert.match(smokeTest, /run terraform version/);
  assert.match(smokeTest, /run kubectl version --client=true/);
  assert.match(smokeTest, /run helm version --short/);
  assert.match(smokeTest, /run argocd version --client/);
  assert.match(workflow, /infrastructure_digest="\$\(cat image-digests\/infrastructure\.txt\)"/);
  assert.match(workflow, /infrastructure_profiles=\(templates\/infrastructure\/profile\.json\)/);
  assert.match(
    workflow,
    /replace_digest "\$infrastructure_digest" "\$\{infrastructure_profiles\[@\]\}"/,
  );
  assert.match(workflow, /promote_pending_image_variant "\$\{infrastructure_profiles\[0\]\}"/);
  assert.match(workflow, /has\("pending_image_variant"\)/);
  assert.match(workflow, /\.image_variant = \$pending_variant/);
  assert.match(workflow, /del\(\.pending_image_variant\)/);
  assert.match(workflow, /\.image == \$expected_image/);
}

function verifyCoderTemplateUploadPaths() {
  const terraform = readTemplateFile("main.tf");
  const references = [
    ...terraform.matchAll(/(?:file|templatefile)\("\$\{path\.module\}\/([^"]+)"/g),
  ].map(([, relativePath]) => relativePath);

  assert.ok(references.length > 0);
  for (const relativePath of references) {
    assert.ok(
      relativePath.split("/").every((part) => !part.startsWith(".")),
      `${relativePath} contains a hidden path that coder templates push will omit`,
    );
    assert.ok(existsSync(join(TEMPLATE_ROOT, relativePath)), `${relativePath} must exist`);
  }
}

function verifyShellRetry() {
  const script = readTemplateFile("scripts/tools-shell.sh");

  assert.match(script, /"\$HOME\/\.oh-my-zsh\/\.hive-install-complete"/);
  assert.match(script, /touch "\$HOME\/\.oh-my-zsh\/\.hive-install-complete"/);
  assert.doesNotMatch(script, /install_if_missing "Oh My Zsh" "" "\$HOME\/\.oh-my-zsh"/);
}

function verifyGithubHelpers() {
  const { bin, home } = createBootstrapFixture();
  installFakeCoder(bin);
  const env = { ...process.env, HOME: home, PATH: `${bin}:${process.env.PATH}` };
  delete env.GH_TOKEN;
  const credential = join(TEMPLATE_ROOT, "scripts/github-credential.sh");
  const credentialResult = spawnSync("/bin/sh", [credential, "get"], {
    encoding: "utf8",
    env,
    input: "protocol=https\nhost=github.com\n\n",
  });
  assert.equal(credentialResult.status, 0, credentialResult.stderr);
  assert.match(credentialResult.stdout, /password=fresh-test-token/);

  const providedTokenResult = spawnSync("/bin/sh", [credential, "get"], {
    encoding: "utf8",
    env: { ...env, GH_TOKEN: "provided-test-token", PATH: "/nonexistent" },
    input: "protocol=https\nhost=github.com\n\n",
  });
  assert.equal(providedTokenResult.status, 0, providedTokenResult.stderr);
  assert.match(providedTokenResult.stdout, /password=provided-test-token/);

  const realGh = join(bin, "gh-real");
  writeFileSync(realGh, '#!/bin/sh\nprintf "%s|%s\\n" "$GH_TOKEN" "$*"\n');
  chmodSync(realGh, 0o755);
  const cli = join(TEMPLATE_ROOT, "scripts/github-cli.sh");
  const cliResult = spawnSync("sh", [cli, "repo", "view"], {
    encoding: "utf8",
    env: { ...env, GH_REAL_BIN: realGh },
  });
  assert.equal(cliResult.status, 0, cliResult.stderr);
  assert.equal(cliResult.stdout.trim(), "fresh-test-token|repo view");
}

function verifyRepositoryManifest() {
  const entries = readTemplateFile("repositories.txt").trim().split("\n");
  const allowedOwners = new Set(["chillwhales", "kethalia"]);

  assert.ok(entries.length > 0);
  for (const entry of entries) {
    const [repository, destination] = entry.split("|");
    const [sourceOwner] = repository.split("/");
    const [destinationOwner] = destination.split("/");
    assert.ok(
      allowedOwners.has(sourceOwner),
      `${repository} must belong to an approved organization`,
    );
    assert.ok(
      allowedOwners.has(destinationOwner),
      `${destination} must use an approved destination organization`,
    );
  }
  assert.ok(entries.includes("kethalia/k8s-cluster|kethalia/k8s-cluster"));
  assert.ok(entries.includes("kethalia/workflows|kethalia/workflows"));
  assert.ok(!entries.includes("chillwhales/realm-of-chill|chillwhales/realm-of-chill"));
}

function verifyRepositoryBootstrap() {
  const { bin, calls, home, manifest } = createBootstrapFixture();

  const env = {
    ...process.env,
    GH_CALLS: calls,
    GH_TOKEN: "test-token",
    HOME: home,
    PATH: `${bin}:${process.env.PATH}`,
    REPOSITORIES_FILE: manifest,
  };
  const script = join(TEMPLATE_ROOT, "scripts/clone-repositories.sh");

  const first = spawnSync("bash", [script], {
    encoding: "utf8",
    env: { ...env, FAIL_REPOSITORY: "example/two" },
  });
  assert.equal(first.status, 0, first.stderr);
  assert.match(first.stderr, /completed with 1 failure/);
  const second = spawnSync("bash", [script], { encoding: "utf8", env });
  assert.equal(second.status, 0, second.stderr);
  assert.equal(readFileSync(calls, "utf8").trim().split("\n").length, 2);
  assert.match(second.stdout, /repository bootstrap complete/);
}

function verifyFailedExternalAuth() {
  const { bin, home, manifest } = createBootstrapFixture();
  installFakeCoder(bin);
  const env = {
    ...process.env,
    CODER_AUTH_FAIL: "1",
    HOME: home,
    PATH: `${bin}:${process.env.PATH}`,
    REPOSITORIES_FILE: manifest,
  };
  delete env.GH_TOKEN;

  const script = join(TEMPLATE_ROOT, "scripts/clone-repositories.sh");
  const result = spawnSync("bash", [script], { encoding: "utf8", env });

  assert.equal(result.status, 1);
  assert.match(result.stderr, /external-auth token is unavailable/);
  assert.doesNotMatch(result.stdout, /coder\.example\.test/);
}

test("Kubernetes workspace remains non-root and seeds image home into the PVC", verifyPodSecurity);
test(
  "file-loaded startup scripts do not contain Terraform dollar escaping or sudo",
  verifyFileLoadedScripts,
);
test("CI tooling installs without root and uses verified GitHub CLI artifacts", verifyCiTooling);
test(
  "workspace bootstrap removes vault integration without deleting vault data",
  verifySafeBootstrap,
);
test(
  "workspace migration removes only manifest-owned vault context",
  verifyVaultManagedContextCleanup,
);
test(
  "workspace startup refreshes global agent context without touching repository instructions",
  verifyAgentContextInitialization,
);
test(
  "fresh workspace profiles register Cloudflare in a writable Codex config",
  verifyFreshCodexMcpConfig,
);
test(
  "Codex MCP migration preserves user configuration across repeated starts",
  verifyCodexMcpMigration,
);
test(
  "Codex MCP migration preserves invalid or incompatible TOML with a warning",
  verifyInvalidCodexMcpConfig,
);
test("workspace migration replaces read-only persisted MCP configs", verifyReadOnlyMcpMigration);
test(
  "workspace migration removes only Hive-owned browser helpers",
  verifyBrowserHelperOwnershipCleanup,
);
test("base image rollout updates the pinned template digest through a PR", verifyBaseImageRollout);
test("supplemental tools support the non-root workspace", verifyNonRootSupplementalTools);
test(
  "File Browser creates a configured projects root before startup",
  verifyCustomFileBrowserRootCreation,
);
test("workspace only provisions Claude and Codex AI agents", verifyAiAgentSelection);
test(
  "workspace provisions pinned official skills and the OpenAI GitHub plugin",
  verifyCuratedAgentCapabilities,
);
test(
  "workspace provisions official Unity and Blender applications without custom skills",
  verifyGameDevelopmentTooling,
);
test(
  "workspace provisions official KiCad tooling without custom skills or MCP servers",
  verifyElectronicsDesignTooling,
);
test(
  "workspace provisions checksum-pinned infrastructure clients without a desktop",
  verifyInfrastructureTooling,
);
test(
  "Coder template uploads include every Terraform file dependency",
  verifyCoderTemplateUploadPaths,
);
test("shell setup retries incomplete Oh My Zsh installations", verifyShellRetry);
test("GitHub helpers retrieve fresh Coder credentials on demand", verifyGithubHelpers);
test("repository manifest only includes approved organizations", verifyRepositoryManifest);
test("repository bootstrap is idempotent", verifyRepositoryBootstrap);
test("repository bootstrap rejects failed external authentication", verifyFailedExternalAuth);

function runReadOnlyMcpMigrationFixture(templateRoot) {
  const initScript = readFileSync(join(templateRoot, "scripts/init.sh"), "utf8");
  const configMatch = initScript.match(/python3 - <<'PYMCP'\n([\s\S]*?)\nPYMCP/);
  const fixtureRoot = mkdtempSync(join(tmpdir(), "read-only-mcp-"));
  const home = join(fixtureRoot, "home");
  const claudeRoot = join(home, ".claude");
  const claudeMcp = join(claudeRoot, "mcp.json");
  const sharedMcp = join(home, ".mcp.json");
  const legacyPlaywright = {
    command: "npx",
    args: ["-y", "@playwright/mcp", "--no-sandbox"],
    env: { DISPLAY: ":1" },
  };
  const userPlaywright = {
    command: "custom-playwright",
    args: ["--user-owned"],
  };

  assert.ok(configMatch);
  mkdirSync(claudeRoot, { recursive: true });
  writeFileSync(
    claudeMcp,
    JSON.stringify({
      mcpServers: {
        obsidian: { command: "remove" },
        playwright: legacyPlaywright,
        custom: { command: "keep" },
      },
    }),
  );
  writeFileSync(
    sharedMcp,
    JSON.stringify({
      mcpServers: {
        playwright: userPlaywright,
        custom: { command: "keep-shared" },
      },
    }),
  );
  chmodSync(claudeMcp, 0o444);
  chmodSync(sharedMcp, 0o444);
  const configScript = join(fixtureRoot, "configure.py");
  writeFileSync(configScript, configMatch[1]);
  const result = spawnSync("python3", [configScript], {
    encoding: "utf8",
    env: { ...process.env, HIVE_BROWSER_TOOLS_ENABLED: "true", HOME: home },
  });

  assert.equal(result.status, 0, result.stderr);
  const migrated = JSON.parse(readFileSync(claudeMcp, "utf8"));
  assert.equal(migrated.mcpServers.obsidian, undefined);
  assert.equal(migrated.mcpServers.custom.command, "keep");
  assert.equal(migrated.mcpServers.playwright, undefined);
  assert.equal(migrated.mcpServers.hive_playwright.command, "npx");
  const migratedShared = JSON.parse(readFileSync(sharedMcp, "utf8"));
  assert.deepEqual(migratedShared.mcpServers.playwright, userPlaywright);
  assert.equal(migratedShared.mcpServers.hive_playwright.command, "npx");
  assert.equal(statSync(claudeMcp).mode & 0o777, 0o600);
  assert.equal(statSync(sharedMcp).mode & 0o777, 0o600);

  migrated.mcpServers.playwright = userPlaywright;
  writeFileSync(claudeMcp, JSON.stringify(migrated));
  chmodSync(claudeMcp, 0o444);

  const disabledResult = spawnSync("python3", [configScript], {
    encoding: "utf8",
    env: { ...process.env, HIVE_BROWSER_TOOLS_ENABLED: "false", HOME: home },
  });
  assert.equal(disabledResult.status, 0, disabledResult.stderr);
  const disabled = JSON.parse(readFileSync(claudeMcp, "utf8"));
  assert.deepEqual(disabled.mcpServers.playwright, userPlaywright);
  assert.equal(disabled.mcpServers.hive_playwright, undefined);
  assert.equal(disabled.mcpServers.custom.command, "keep");
  const disabledShared = JSON.parse(readFileSync(sharedMcp, "utf8"));
  assert.deepEqual(disabledShared.mcpServers.playwright, userPlaywright);
  assert.equal(disabledShared.mcpServers.hive_playwright, undefined);
  assert.equal(disabledShared.mcpServers.custom.command, "keep-shared");
}

function verifyReadOnlyMcpMigration() {
  runReadOnlyMcpMigrationFixture(TEMPLATE_ROOT);
}

function createCodexMcpFixture(templateRoot = TEMPLATE_ROOT, existing) {
  const initScript = readFileSync(join(templateRoot, "scripts/init.sh"), "utf8");
  const functionMatch = initScript.match(
    /configure_codex_mcp\(\) \{[\s\S]*?\n\}(?=\n\nconfigure_json_mcp\(\))/,
  );
  const fixtureRoot = mkdtempSync(join(tmpdir(), "codex-mcp-"));
  const home = join(fixtureRoot, "home");
  const config = join(home, ".codex", "config.toml");
  const script = join(fixtureRoot, "configure-codex.sh");

  assert.ok(functionMatch);
  mkdirSync(home, { recursive: true });
  if (existing !== undefined) {
    mkdirSync(dirname(config), { recursive: true });
    writeFileSync(config, existing);
    chmodSync(config, 0o444);
  }
  const asset = join(templateRoot, "assets/github-clone.py");
  const source = existsSync(asset) ? readFileSync(asset).toString("base64") : "";
  const configure = functionMatch[0].replace("$" + "{github_clone_script_b64}", source);
  writeFileSync(script, `set -euo pipefail\n${configure}\nconfigure_codex_mcp\n`);

  return {
    config,
    binary: join(home, ".local/bin/hive-github-clone"),
    run(browserEnabled = false) {
      const result = spawnSync("bash", [script], {
        encoding: "utf8",
        env: {
          ...process.env,
          HIVE_WORKSPACE_PROFILE: source ? "software" : "specialist",
          HIVE_BROWSER_TOOLS_ENABLED: String(browserEnabled),
          HOME: home,
        },
        timeout: 5_000,
      });
      assert.equal(result.status, 0, result.error?.message ?? result.stderr);
      return result;
    },
    read() {
      const result = spawnSync(
        "python3",
        ["-c", "import json, sys, tomllib; print(json.dumps(tomllib.loads(sys.stdin.read())))"],
        { encoding: "utf8", input: readFileSync(config, "utf8") },
      );
      assert.equal(result.status, 0, result.stderr);
      return JSON.parse(result.stdout);
    },
  };
}

function verifyFreshCodexMcpConfig() {
  for (const template of [
    "ai-dev-k8s",
    "browser-testing",
    "game-dev",
    "electronics",
    "infrastructure",
  ]) {
    const fixture = createCodexMcpFixture(join(process.cwd(), "templates", template));
    const browserEnabled = template === "browser-testing";
    fixture.run(browserEnabled);

    const settings = fixture.read();
    assert.deepEqual(settings.mcp_servers["cloudflare-api"], {
      url: "https://mcp.cloudflare.com/mcp",
    });
    assert.equal(Boolean(settings.mcp_servers.hive_playwright), browserEnabled);
    assert.equal(Boolean(settings.mcp_servers.hive_github_clone), template === "ai-dev-k8s");
    assert.equal(existsSync(fixture.binary), template === "ai-dev-k8s");
    if (template === "ai-dev-k8s") {
      const clone = settings.mcp_servers.hive_github_clone;
      assert.deepEqual(clone.args, ["-I", "-B", fixture.binary]);
      assert.deepEqual(clone.enabled_tools, ["clone_github_repository"]);
      assert.equal(clone.default_tools_approval_mode, "prompt");
      assert.equal(statSync(fixture.binary).mode & 0o777, 0o700);
      assert.equal(
        readFileSync(fixture.binary, "utf8"),
        readTemplateFile("assets/github-clone.py"),
      );
    }
    assert.equal(statSync(fixture.config).mode & 0o777, 0o600);

    const firstStart = readFileSync(fixture.config, "utf8");
    fixture.run(browserEnabled);
    assert.equal(readFileSync(fixture.config, "utf8"), firstStart);
  }
}

test("the primary clone tool keeps custom registrations, disabled tools and occupied paths", () => {
  for (const enabled of [false, true]) {
    const fixture = createCodexMcpFixture(
      TEMPLATE_ROOT,
      `[mcp_servers.hive_github_clone]\ncommand = "custom"\nenabled = ${enabled}\n`,
    );
    fixture.run();
    assert.deepEqual(fixture.read().mcp_servers.hive_github_clone, { command: "custom", enabled });
    assert.equal(existsSync(fixture.binary), false);
  }
  for (const linked of [true, false]) {
    const fixture = createCodexMcpFixture();
    mkdirSync(dirname(fixture.binary), { recursive: true });
    const target = linked ? join(dirname(fixture.binary), "custom") : fixture.binary;
    writeFileSync(target, "keep custom tool");
    if (linked) symlinkSync(target, fixture.binary);
    fixture.run();
    assert.equal(fixture.read().mcp_servers.hive_github_clone, undefined);
    assert.equal(readFileSync(target, "utf8"), "keep custom tool");
  }
});

function verifyCodexMcpMigration() {
  const userConfig = `# Keep the user's preferences and servers.
model = "user-model"

[mcp_servers.custom]
command = "custom-mcp"
args = ["--user-owned"]
`;
  const cloudflareDefinitions = [
    "",
    '[mcp_servers.cloudflare-api]\nurl = "https://custom.example/mcp"\nenabled = false\n',
    '[mcp_servers."cloudflare-api"]\nurl = "https://custom.example/mcp"\nbearer_token_env_var = "CUSTOM_TOKEN"\n',
    '[mcp_servers]\ncloudflare-api = { url = "https://custom.example/mcp", enabled = false }\n',
  ];

  for (const cloudflareDefinition of cloudflareDefinitions) {
    const fixture = createCodexMcpFixture(TEMPLATE_ROOT, userConfig + cloudflareDefinition);
    const before = fixture.read();
    const expectedCloudflare = before.mcp_servers["cloudflare-api"] ?? {
      url: "https://mcp.cloudflare.com/mcp",
    };

    fixture.run();
    const migrated = fixture.read();
    assert.deepEqual(migrated.mcp_servers["cloudflare-api"], expectedCloudflare);
    assert.equal(migrated.mcp_servers.hive_github_clone.default_tools_approval_mode, "prompt");
    delete migrated.mcp_servers.hive_github_clone;
    delete migrated.mcp_servers["cloudflare-api"];
    delete before.mcp_servers["cloudflare-api"];
    assert.deepEqual(migrated, before);
    assert.ok(readFileSync(fixture.config, "utf8").startsWith(userConfig));
    assert.equal(statSync(fixture.config).mode & 0o777, 0o600);

    const firstStart = readFileSync(fixture.config, "utf8");
    fixture.run();
    assert.equal(readFileSync(fixture.config, "utf8"), firstStart);

    fixture.run(true);
    assert.deepEqual(fixture.read().mcp_servers["cloudflare-api"], expectedCloudflare);
    assert.equal(fixture.read().mcp_servers.hive_playwright.command, "npx");
    fixture.run(false);
    assert.deepEqual(fixture.read().mcp_servers["cloudflare-api"], expectedCloudflare);
    assert.equal(fixture.read().mcp_servers.hive_playwright, undefined);
  }
}

function verifyInvalidCodexMcpConfig() {
  for (const existing of [
    '[mcp_servers.custom\ncommand = "keep"\n',
    'mcp_servers = { custom = { command = "keep" } }\n',
    "mcp_servers = 42\n",
    "mcp_servers = false\n",
    "mcp_servers = 0.5\n",
    "mcp_servers = 2026-09-07\n",
    'mcp_servers = "cloudflare-api"\n',
    'mcp_servers = ["cloudflare-api"]\n',
  ]) {
    const fixture = createCodexMcpFixture(TEMPLATE_ROOT, existing);
    for (const browserEnabled of [false, true]) {
      const result = fixture.run(browserEnabled);
      assert.match(result.stdout, /WARNING: preserving.*Codex config/);
      assert.equal(readFileSync(fixture.config, "utf8"), existing);
    }
  }
}

function renderBrowserHelper(delimiter, includeMarker) {
  const setup = readTemplateFile("scripts/tools-browser.sh");
  const boundaries =
    delimiter === "SCREENSHOT"
      ? { start: "<< SCREENSHOT\n", end: "\nSCREENSHOT" }
      : { start: "<< BROWSERHTML\n", end: "\nBROWSERHTML" };
  const start = setup.indexOf(boundaries.start);
  assert.notEqual(start, -1);
  const contentStart = start + boundaries.start.length;
  const end = setup.indexOf(boundaries.end, contentStart);
  assert.notEqual(end, -1);
  let helper = `${setup.slice(contentStart, end)}\n`
    .replaceAll("$CHROME_BIN", "/usr/bin/google-chrome-stable")
    .replaceAll("\\$", "$")
    .replaceAll("\\\\", "\\");
  if (!includeMarker) helper = helper.replace("# hive-managed-browser-helper:v1\n", "");
  return helper;
}

function runBrowserHelperCleanupFixture(contents) {
  const fixtureRoot = mkdtempSync(join(tmpdir(), "browser-helper-cleanup-"));
  const home = join(fixtureRoot, "home");
  const bin = join(home, ".local", "bin");
  const screenshot = join(bin, "browser-screenshot");
  const domHelper = join(bin, "browser-html");
  const initScript = readTemplateFile("scripts/init.sh");
  const functionMatch = initScript.match(/remove_hive_browser_helpers\(\) \{[\s\S]*?\n\}/);

  assert.ok(functionMatch);
  mkdirSync(bin, { recursive: true });
  writeFileSync(screenshot, contents.screenshot);
  writeFileSync(domHelper, contents.domHelper);
  const cleanupScript = join(fixtureRoot, "cleanup.sh");
  writeFileSync(cleanupScript, `${functionMatch[0]}\nremove_hive_browser_helpers\n`);
  const result = spawnSync("bash", [cleanupScript], {
    encoding: "utf8",
    env: { ...process.env, HOME: home },
  });

  return { domHelper, result, screenshot };
}

function verifyBrowserHelperOwnershipCleanup() {
  const customScreenshot = "#!/bin/bash\necho user-screenshot\n";
  const customDomScript = "#!/bin/bash\necho user-html\n";
  const custom = runBrowserHelperCleanupFixture({
    screenshot: customScreenshot,
    domHelper: customDomScript,
  });
  assert.equal(custom.result.status, 0, custom.result.stderr);
  assert.equal(readFileSync(custom.screenshot, "utf8"), customScreenshot);
  assert.equal(readFileSync(custom.domHelper, "utf8"), customDomScript);

  const legacy = runBrowserHelperCleanupFixture({
    screenshot: renderBrowserHelper("SCREENSHOT", false),
    domHelper: renderBrowserHelper("BROWSERHTML", false),
  });
  assert.equal(legacy.result.status, 0, legacy.result.stderr);
  assert.equal(existsSync(legacy.screenshot), false);
  assert.equal(existsSync(legacy.domHelper), false);

  const marked = runBrowserHelperCleanupFixture({
    screenshot: renderBrowserHelper("SCREENSHOT", true),
    domHelper: renderBrowserHelper("BROWSERHTML", true),
  });
  assert.equal(marked.result.status, 0, marked.result.stderr);
  assert.equal(existsSync(marked.screenshot), false);
  assert.equal(existsSync(marked.domHelper), false);
}

test("bundled bubblewrap setup preserves existing commands and handles missing helpers", () => {
  const script = readTemplateFile("scripts/tools-ai.sh");
  const setup = script.slice(
    script.indexOf("ensure_codex_bwrap() {"),
    script.indexOf("repair_node_shims() {"),
  );
  const fixture = mkdtempSync(join(tmpdir(), "hive-bwrap-"));
  const home = join(fixture, "home");
  const bin = join(home, ".local/bin");
  mkdirSync(bin, { recursive: true });
  const helper = join(
    home,
    ".local/lib/node_modules/@openai/codex/node_modules/@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl/codex-resources/bwrap",
  );
  const run = () =>
    spawnSync("/bin/bash", ["-c", `${setup}\nensure_codex_bwrap`], {
      env: { HOME: home, PATH: bin },
      encoding: "utf8",
    });
  for (const tool of ["ln", "mkdir"]) symlinkSync(`/bin/${tool}`, join(bin, tool));
  // Fixture's uname makes this Linux/x64 test independent of the test host.
  writeFileSync(
    join(bin, "uname"),
    '#!/bin/sh\ncase "$1" in -s) echo Linux;; -m) echo x86_64;; esac\n',
    { mode: 0o755 },
  );
  assert.equal(run().status, 0);
  assert.equal(existsSync(join(bin, "bwrap")), false);
  mkdirSync(dirname(helper), { recursive: true });
  writeFileSync(helper, "#!/bin/sh\nexit 0\n", { mode: 0o755 });
  assert.equal(run().status, 0);
  assert.equal(lstatSync(join(bin, "bwrap")).isSymbolicLink(), true);
  assert.equal(run().status, 0); // idempotent
  // A separately installed executable takes precedence and stays intact.
  const customBin = join(fixture, "custom");
  mkdirSync(customBin);
  writeFileSync(join(customBin, "bwrap"), "#!/bin/sh\nexit 0\n", { mode: 0o755 });
  const custom = spawnSync("/bin/bash", ["-c", `${setup}\nensure_codex_bwrap`], {
    env: { HOME: join(fixture, "unused-home"), PATH: `${customBin}:/usr/bin:/bin` },
    encoding: "utf8",
  });
  assert.equal(custom.status, 0);
  assert.equal(existsSync(join(fixture, "unused-home/.local/bin/bwrap")), false);
});

test("Codex refresh runs on every startup and tolerates registry failures", () => {
  const script = readTemplateFile("scripts/tools-ai.sh");
  const refresh = script.match(/refresh_codex\(\) \{[\s\S]*?\n\}/)?.[0];
  assert.ok(refresh);
  for (const [failure, installed] of [
    [false, true],
    [true, true],
    [true, false],
  ]) {
    const result = spawnSync(
      "bash",
      [
        "-c",
        `
set -e
BOLD= GREEN= YELLOW= RESET=
command_exists() { [ "$1" = codex ] && ${installed ? "true" : "false"}; }
codex() { [ "$1" = --version ]; }
timeout() {
  [ "$1" = --signal=TERM ] && [ "$2" = --kill-after=10s ] && [ "$3" = 120s ]
  shift 3
  "$@"
}
npm() {
  [ "$1" = install ] && [ "$2" = -g ] && [ "$3" = @openai/codex@latest ]
  echo REFRESH_ATTEMPT
  ${failure ? "return 1" : "return 0"}
}
${refresh}
refresh_codex
refresh_codex
echo STARTUP_CONTINUED
`,
      ],
      { encoding: "utf8" },
    );
    assert.equal(result.status, 0, result.stderr);
    assert.equal(result.stdout.match(/REFRESH_ATTEMPT/g)?.length, 2);
    assert.match(result.stdout, /STARTUP_CONTINUED/);
    if (failure) {
      assert.match(result.stdout, installed ? /keeping the available CLI/ : /no working CLI/);
    }
  }
});

test("Claude refresh selects latest on every startup and tolerates unavailable updates", () => {
  const script = readTemplateFile("scripts/tools-ai.sh");
  const refresh = script.match(/refresh_claude\(\) \{[\s\S]*?\n\}/)?.[0];
  assert.ok(refresh);
  for (const [installed, failure, working] of [
    [true, false, true],
    [true, true, true],
    [true, true, false],
    [false, true, false],
  ]) {
    const result = spawnSync(
      "bash",
      [
        "-c",
        `
set -e
BOLD= GREEN= YELLOW= RESET=
command_exists() { [ "$1" = claude ] && ${installed ? "true" : "false"}; }
timeout() {
  if [ "$1" != --signal=TERM ] || [ "$2" != --kill-after=10s ] || [ "$3" != 120s ]; then
    echo WRONG_TIMEOUT >&2
    return 1
  fi
  shift 3
  "$@"
}
claude() {
  case "$*" in
    'install latest')
      echo REFRESH_ATTEMPT
      ${failure ? "return 1" : "return 0"}
      ;;
    --version) ${working ? "return 0" : "return 1"} ;;
    *) echo WRONG_CLAUDE_ARGUMENTS >&2; return 1 ;;
  esac
}
${refresh}
refresh_claude
refresh_claude
echo STARTUP_CONTINUED
`,
      ],
      { encoding: "utf8" },
    );
    assert.equal(result.status, 0, result.stderr);
    assert.equal(result.stderr, "");
    assert.equal(result.stdout.match(/REFRESH_ATTEMPT/g)?.length ?? 0, installed ? 2 : 0);
    assert.match(result.stdout, /STARTUP_CONTINUED/);
    if (!installed) assert.match(result.stdout, /Claude Code is missing/);
    else if (failure) {
      assert.match(result.stdout, working ? /keeping the available CLI/ : /no working CLI/);
    }
  }
});

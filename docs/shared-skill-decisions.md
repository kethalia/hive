# Shared skill invocation decisions

Each row names the installed skills it covers. Automatic means the agent can select a matching skill during an authorized task. Ask first means the agent can suggest the skill with a concrete reason and wait for an answer. A user request for that workflow already supplies the answer. Selecting a skill does not grant permission to publish, add dependencies, delegate work, or change workspace settings.

## Cursor pstack

The portable library exposes 40 pstack skills to Codex. Claude has all 59 publisher skills and also gets the qualified automatic entries from the portable library. The TypeScript guide keeps the publisher’s `.ts` and `.tsx` path filter in Claude. For the principle rows, each listed name has the prefix `principle-`.

| Selection | Skills | Reason |
| --- | --- | --- |
| Automatic | `benchmark-checklist`, `blast-radius`, `tdd` | Check a measurement, downstream effects of a change, or a bug with a cheap regression test. |
| Automatic | `technical-writing`, `typescript-best-practices`, `why` | Improve already-requested technical prose, apply TypeScript guidance, or trace a design decision through repository history. |
| On a matching request | `bro`, `ketchup` | Re-explain in plain language or catch up after substantial work when the user asks in their own words. Answer narrow status questions directly. |
| Automatic | `unslop` | Edit the agent’s own prose for filler, repetition and vague claims before sending it. |
| Automatic principles | `attack-the-premise`, `explain-the-number`, `fix-root-causes`, `prove-it-works`, `test-behavior-not-implementation` | Establish what failed and whether the fix or measurement holds up. |
| Automatic principles | `boundary-discipline`, `foundational-thinking`, `model-the-domain`, `type-system-discipline` | Check types, boundaries and data models while implementing the requested change. |
| Automatic principles | `laziness-protocol`, `make-operations-idempotent`, `minimize-reader-load`, `separate-before-serializing-shared-state`, `sequence-verifiable-units` | Simplify the implementation, handle retries and concurrency, and verify incremental work. |
| Ask first, principles | `build-the-lever`, `encode-lessons-in-structure`, `subtract-before-you-add` | Can create enduring tooling, new structural rules or a cleanup outside the requested change. |
| Ask first, principles | `exhaust-the-design-space`, `experience-first`, `redesign-from-first-principles` | Can introduce competing prototypes, change feature scope or reopen an accepted design. |
| Ask first, principles | `guard-the-context-window`, `never-block-on-the-human`, `migrate-callers-then-delete-legacy-apis`, `outcome-oriented-execution` | Can change delegation, approval boundaries, compatibility or the migration's tolerance for intermediate breakage. |
| Ask first | `in-your-own-words`, `reframe`, `sharpen`, `teach` | A distinct coaching, prompt-rewriting or editorial pass. Routine clear writing needs no prompt. |
| Ask first | `ketchup-video`, `recall`, `show-me-your-work` | Introduces a catch-up artifact, history search, video or persistent decision log. |
| Ask first | `architect`, `arena`, `figure-it-out`, `how`, `interrogate`, `no-comments`, `swarm` | Starts a larger workflow or recruits specialist agents. Ordinary design, explanations and self-review can proceed directly. |
| Ask first | `automate-me`, `correct`, `reflect`, `create-formal-verification-skill`, `create-verification-skill`, `maintain-formal-verification-skill`, `maintain-verification-skill` | Can rewrite durable agent guidance, verification infrastructure or repo-wide policy. |
| Ask first | `make-bot-ui`, `statechart`, `poteto-help`, `poteto-mode` | Introduces an integration, a formal-model deliverable, or a publisher-specific setup or operating mode. |
| Explicit setup request | `setup-pstack` | Claude exposes it automatically, but use it only when the owner requests model or reasoning-budget configuration. |

## Emil Kowalski

| Selection | Skills | Reason |
| --- | --- | --- |
| Automatic | `animate`, `animate-expo`, `choreograph`, `gestures`, `animation-performance`, `review-animations` | Implement motion, diagnose frame problems and review the changed motion before finishing. |
| Automatic | `animation-vocabulary`, `apple-design`, `emil-design-eng`, `mobile-native`, `write-swift` | Apply domain guidance to an existing design, platform or terminology question. |
| Automatic | `ask-sonner`, `pick-ui-library` | Look up a component or library during frontend work. Prefer the stack already in the project. Installing or replacing a dependency must be within scope. |
| Automatic | `break-ui`, `find-animation-opportunities`, `improve-animations`, `remove-animations` | Use on the relevant UI testing, audit or simplification task. Follow each skill's own trigger and edit scope. |
| Ask first | `ask-emil`, `learn-taste`, `prototype` | Starts a skill-selection interview, records personal taste as project rules, or builds multiple variants and a picker. |

## Matt Pocock

| Selection | Skills | Reason |
| --- | --- | --- |
| Automatic | `diagnosing-bugs`, `tdd`, `code-review`, `codebase-design`, `domain-modeling`, `pr`, `writing-for-agents` | Engineering and review guidance with a clear task trigger. The PR skill applies while writing a PR. |
| Automatic on a matching request | `prototype`, `research`, `grilling`, `wizard` | Use when the task calls for the experiment, research note, interview or wizard. |
| Ask first | `ask-matt`, `grill-me`, `grill-with-docs`, `teach`, `wait-what`, `to-questionnaire` | Changes the interaction into coaching, an interview, a re-pitch or a questionnaire. |
| Ask first | `improve-codebase-architecture`, `retro`, `handoff` | Produces a broader architecture report, retrospective or standalone handoff. |
| Ask first | `triage`, `setup-matt-pocock-skills`, `to-spec`, `to-tickets`, `wayfinder`, `implement`, `implement-spec` | Can configure a repository, manage a tracker, or take ownership of an entire ticket or spec workflow. |

## Blender and Unreal Engine

Codex and Claude use the original names and triggers of the skills in
[`GAME_COLLECTIONS`](../templates/ai-dev-k8s/scripts/update-shared-skills.py).
The installer keeps the selected directories together with their references, scripts and client metadata.
It retains each publisher's license or, for kevinpbuckley, the upstream README.

| Source | When to use the selected skills |
| --- | --- |
| [Scenario Labs](https://github.com/scenario-labs/skills) | Plan Blender work with `scenario-blender-expert`. Use the matching Blender guides for blockouts, modeling, rigging, rendering or export. |
| [EL4CTEO](https://github.com/EL4CTEO/blender-skills) | Use `blender-core` for Blender Python work and the selected guides for clothing, environment kits, stylized shading, optimization and asset checks. |
| [kevinpbuckley](https://github.com/kevinpbuckley/unreal-engine-skills) | Use the selected Unreal Engine guides for level design, assets, rendering, animation, player controls, UI, audio or performance. |
| [Epic Games](https://github.com/EpicGames/unreal-engine-skills-for-claude-code-plugin) | Use `unreal-mcp` for authorized editor operations through an existing Unreal MCP connection. |
| [Quod Soler](https://github.com/quodsoler/unreal-engine-skills) | Use `ue-procedural-generation` for Unreal Engine PCG graphs, C++ nodes and procedural meshes. |

Game work still belongs in `game-dev`. The skill installer does not install an engine,
run the bundled scripts, configure MCP servers or enable plugin hooks.

## Stageshow and other client skills

**Stageshow** stays automatic when a task asks for a product illustration or animated demo. It creates a new deliverable, so ordinary UI self-review does not trigger it.

In the local Codex catalog, keep the system's `create-statusline` manual because it changes persistent CLI configuration. Keep `review-agent` manual because its contract is a delegated review. Ordinary self-review uses the automatic review skills above. Other enabled local Codex entries keep their native triggers: GitHub, Cloudflare, Neon, Vercel, web design, security guidance, visualization, image generation, OpenAI documentation, and skill creation and installation. Client commands, connected apps and disabled or cached-only plugins are outside the shared bundles.

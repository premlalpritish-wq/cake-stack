# Cake Stack

A lean, MIT-licensed [Antigravity](https://antigravity.google) agent stack built around the **Inverse Trust Pyramid**: push invariants into deterministic hooks and tests instead of bloating prompts and rules.

Real result from adopting this setup: customization context dropped from **21,019 → 608 tokens** (**34.6× reduction**) while adding automated pre-push and stop verification gates.

## What's Inside

```text
cake-stack/
├── bootstrap.ps1                 # 1-command install into ~/.gemini/config (Windows)
├── stack.ps1                     # Toggle plugins, MCP packs, and per-repo skills on demand
├── mcp_packs.example.json        # Portable MCP pack template (no hardcoded paths)
├── plugins/workflow-guardrails/  # PreToolUse (git push, gh pr create, gh repo fork, Docker Rust builds) + Stop hooks, check_repo_policy.py, 7-rule AGENTS.md, 22 fault tests
├── skills/
│   ├── design-principles/        # Durable engineering, UI taste, and publishing invariants
│   ├── project-goals/            # Binary pass/fail done checks & proof formats per stack
│   ├── empirical-research/       # Primary-source verification, falsifying prototypes, blind A/B
│   └── blind-review/             # Skill entrypoint for the blinded build/review workflow
└── workflows/blind-review/       # Reusable run_workflow script (standard + parallel A/B arena)
```

## 30-Second Quick Start (Windows)

```powershell
git clone https://github.com/premlalpritish-wq/cake-stack.git
cd cake-stack
powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1
```

`bootstrap.ps1` copies only the managed Cake Stack paths into `%USERPROFILE%\.gemini\config\`, leaves your existing `skill-packs/`, `mcp_config.json`, `mcp_packs.json`, and other skills untouched, expands `~/.gemini/config/workflows/blind-review/workflow.py` in the installed `blind-review/SKILL.md`, and runs the 12 fault-injection tests to verify the install.

> **macOS / Linux note:** The hook scripts are pure Python stdlib. Replace `py` with `python3` in `plugins/workflow-guardrails/hooks.json` and run `python3 tests/test_hooks_fault_injection.py`.

## Using `stack.ps1` (On-Demand Scope Switching)

Keep your global context near 0% and enable tools only for the active scope:

```powershell
$s = "$env:USERPROFILE\.gemini\config\stack.ps1"
powershell -ExecutionPolicy Bypass -File $s status
powershell -ExecutionPolicy Bypass -File $s web      # chrome-devtools-plugin
powershell -ExecutionPolicy Bypass -File $s bio      # science/genomics plugins
powershell -ExecutionPolicy Bypass -File $s ai       # gemini-api
powershell -ExecutionPolicy Bypass -File $s docs     # gdocs + gdrive
powershell -ExecutionPolicy Bypass -File $s 3d       # merges "3d" from mcp_packs.json / mcp_packs.local.json
powershell -ExecutionPolicy Bypass -File $s minimal  # disables domain plugins + clears mcp_config.json

# Attach repo-scoped skills via .agents/skills.json (refuses .nojekyll repos unless .agents/ is gitignored)
powershell -ExecutionPolicy Bypass -File $s attach-skills <repoPath> web
```

Put machine-local or private MCP endpoints in `%USERPROFILE%\.gemini\config\mcp_packs.local.json` (gitignored) with the same structure as `mcp_packs.example.json`.

## Per-Repo Guardrails (`.guardrails.json`)

The `workflow-guardrails` plugin auto-detects GitHub Pages root repos (`.nojekyll` or `*.github.io` remote) and static web repos. Drop an optional `.guardrails.json` in any repo root to customize:

```json
{
  "disable_checks": [],
  "public_web": true,
  "pages_root": true,
  "allowed_emails": ["contact@example.org"],
  "blocked_paths": ["private/", ".secret"],
  "allowed_public_paths": ["docs/public.pdf"],
  "mirror_pairs": [["demo/index.html", "demo/standalone.html"]]
}
```

Run the fault-injection test suite anytime (optionally pointing at a real local repo):

```powershell
cd plugins/workflow-guardrails
$env:GUARDRAILS_TEST_REPO = "C:\path\to\your-site"   # optional read-only check
py tests/test_hooks_fault_injection.py
```

## Optional Third-Party Skills

Cake Stack intentionally does **not** vendor third-party skills, fonts, or CSV databases (~10 MB with mixed licenses). Install only what your project needs from upstream ecosystems (for example, `chrome-devtools-plugin` or science plugins via the Antigravity Marketplace, or design/copywriting skill packs placed in `~/.gemini/config/skill-packs/` and attached per repo via `stack.ps1 attach-skills`).

## Issues & PRs

Spot a cross-OS edge case, a hook bypass, or a sharper check? Open an issue or PR with a minimal repro.

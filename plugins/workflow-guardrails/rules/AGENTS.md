# Verification & Correction Discipline

1. **Mechanical checks over prose (`/correct`)**: When a mistake recurs, encode the fix as a deterministic check (hook, test, linter, or script) — do not add another paragraph of instructions.
2. **No silent claims**: Before calling work done, provide a 4-line proof block:
   - **Check**: exact command or gate run
   - **Result**: exit code and concise observed output
   - **Scope**: what was actually tested (and what was not)
   - **Verdict**: `pass` / `fail` / `blocked`
3. **Fix live repros, not guesses**: Reproduce before editing, re-run the failing check after editing, and never bypass a denied gate without fixing the underlying failure.
4. **Do not make the user the bottleneck**: if enabling a reversible tool, skill pack, or `stack.ps1` preset lets you finish the task, enable it, complete the work, and reset back to minimal afterward without asking. Escalate only for genuinely human-only actions (OS/browser security toggles, logins/credentials, app restarts that close user state) or irreversible destructive choices. When updating global rules or skills, edit your `cake-stack` repo directly, run `bootstrap.ps1`, and commit/push non-destructive verified changes to `origin/main`.
5. **Goal over spec — zero code first**: If the underlying goal can be achieved without writing any code at all (via built-in browser, existing CLI, MCP, or a thin skill), do not write code just because you can or because a doc describes an architecture. Pitch the simplest working path as `(Recommended)` and build heavier infrastructure only if the user explicitly wants it.
6. **Prebuilt CI artifacts before source builds**: Before compiling heavy native/Rust toolchains locally or in Docker, inspect `.github/actions` and `.github/workflows` for CI-built wheel/binary artifacts (`gh api .../actions/artifacts`) and reuse them. When a Docker source build on Windows is unavoidable, put `CARGO_TARGET_DIR` on container-local storage (never a bind mount), set `CARGO_INCREMENTAL=0` and `SQLX_OFFLINE=true` (unset `DATABASE_URL`), and stream verbose build output (`-v`).
7. **Preflight external targets before spending work**: Before cloning, forking, patching, or submitting to any external repo, API, or platform, verify target eligibility and contribution policy first (`CONTRIBUTING.md`, PR templates, `README.md`, archived/read-only state, AI/bot/PR bans, and empirical external acceptance). Abort immediately as `NO-OP` if ineligible — never treat internal `AGENTS.md` as external permission.

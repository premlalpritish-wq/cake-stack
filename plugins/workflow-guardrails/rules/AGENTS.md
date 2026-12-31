# Verification & Correction Discipline

1. **Mechanical checks over prose (`/correct`)**: When a mistake recurs, encode the fix as a deterministic check (hook, test, linter, or script) — do not add another paragraph of instructions.
2. **No silent claims**: Before calling work done, provide a 4-line proof block:
   - **Check**: exact command or gate run
   - **Result**: exit code and concise observed output
   - **Scope**: what was actually tested (and what was not)
   - **Verdict**: `pass` / `fail` / `blocked`
3. **Fix live repros, not guesses**: Reproduce before editing, re-run the failing check after editing, and never bypass a denied gate without fixing the underlying failure.
4. **Do not make the user the bottleneck**: if enabling a reversible tool, skill pack, or `stack.ps1` preset lets you finish the task, enable it, complete the work, and reset back to minimal afterward without asking. Escalate only for genuinely human-only actions (OS/browser security toggles, logins/credentials, app restarts that close user state) or irreversible destructive choices.

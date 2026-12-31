# Blind Review Workflow

Reusable Antigravity `run_workflow` script enforcing blinded verification between build and review.

## Architecture

- **Standard mode (`arena: false`, default)**
  1. `phase("Build")`: runs a stateful `Builder` agent in `workspace="branch"` (or `"inherit"` when `in_place: true`).
  2. `phase("Blind Review")`: spawns a fresh `Reviewer` agent each round (hard-capped at `max_rounds <= 2`). The reviewer receives **only** `goal`, `done_check`, `constraints`, `changed_files`, and `branch_or_workspace`—never builder prose, summaries, rationales, or verification commands. It may block only on verified live reproductions (`file`, `issue`, `repro_command`, `observed_output`).
  3. On `verdict == "block"` before the final round, only the `live_repros` JSON list is sent back to the stateful `Builder` for a fix turn, followed by a fresh blinded reviewer. After round 2, the workflow stops and logs the verdict and remaining repros for human decision.

- **Arena mode (`arena: true`)**
  1. `phase("Arena Build")`: spawns `Builder A` and `Builder B` concurrently via `parallel(...)`, each in its own `workspace="branch"` from the exact same spec (`in_place` is ignored).
  2. `phase("Blind Judge")`: shuffles both outputs into `Option 1` / `Option 2` and runs an independent judge receiving only the spec, `changed_files`, and `branch_or_workspace` (no identities, prompts, summaries, or rationales). Outputs `{winner, rationale, graft_notes, live_repros}` and logs the unblinded mapping afterward.

## Arguments (`workflow.json`)

| Arg | Type | Required | Default | Notes |
| --- | --- | --- | --- | --- |
| `goal` | string | yes | — | Task objective |
| `done_check` | string | yes | — | Executable pass/fail check |
| `constraints` | string | no | `""` | Optional limits/invariants |
| `arena` | boolean | no | `false` | Run parallel A/B blind judge |
| `max_rounds` | integer | no | `2` | Hard-capped at `2` (min `1`) |
| `in_place` | boolean | no | `false` | Standard mode only: use `workspace="inherit"` |

## Invocation

```python
run_workflow(
    ScriptPath="~/.gemini/config/workflows/blind-review/workflow.py",
    Args={
        "goal": "...",
        "done_check": "...",
        "constraints": "...",
        "arena": False,
        "max_rounds": 2,
        "in_place": False,
    },
    Description="Blinded build and review",
)
```

## Validation Notes

`workflow.py` uses top-level `await`, so check syntax with `ast.PyCF_ALLOW_TOP_LEVEL_AWAIT` rather than `py_compile`.

---
name: blind-review
description: >-
  Run a blinded build-and-review workflow or parallel A/B blind-judge arena via
  run_workflow. Use when a change needs independent verification without leaking
  builder rationale, or when comparing two isolated candidate implementations.
---

# Blind Review

Runs `~/.gemini/config/workflows/blind-review/workflow.py` with strict blinding: reviewers and judges receive only the task spec (`goal`, `done_check`, `constraints`), `changed_files`, and `branch_or_workspace`—never builder prose or rationale—and block only on verified live reproductions.

## Standard Mode (Build -> Blind Review, max 2 rounds)

```python
run_workflow(
    ScriptPath="~/.gemini/config/workflows/blind-review/workflow.py",
    Args={
        "goal": "Describe the exact behavior to implement.",
        "done_check": "Command or binary check that proves the task is done.",
        "constraints": "Optional scope limits or forbidden edits.",
        "arena": False,
        "max_rounds": 2,
        "in_place": False,
    },
    Description="Blinded build and review",
)
```

Set `"in_place": True` only when the builder must edit the current workspace (`"inherit"`) instead of an isolated `"branch"`.

## Arena Mode (2 Parallel Builders -> Blind Judge)

```python
run_workflow(
    ScriptPath="~/.gemini/config/workflows/blind-review/workflow.py",
    Args={
        "goal": "Describe the exact behavior to implement.",
        "done_check": "Command or binary check that proves the task is done.",
        "constraints": "Optional scope limits or forbidden edits.",
        "arena": True,
    },
    Description="Blind A/B arena build and judge",
)
```

Arena mode ignores `in_place` and always isolates both builders in separate `"branch"` workspaces before presenting randomized `Option 1` / `Option 2` to the blind judge.

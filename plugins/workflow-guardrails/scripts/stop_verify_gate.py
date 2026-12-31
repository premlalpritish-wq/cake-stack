"""Antigravity Stop gate running fast deterministic checks on dirty code/web files."""

from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from checks import (  # noqa: E402
    DIRTY_CODE_WEB_EXTS,
    get_dirty_files,
    resolve_git_root,
    run_stop_checks,
)


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except ValueError:
        _emit({"decision": "allow"})
        return 0

    if not isinstance(payload, dict):
        _emit({"decision": "allow"})
        return 0

    # Infinite-loop guard and termination-reason filters.
    if payload.get("continuationActive"):
        _emit({"decision": "allow"})
        return 0
    if payload.get("terminationReason") != "NO_TOOL_CALL":
        _emit({"decision": "allow"})
        return 0
    if payload.get("fullyIdle") is False:
        _emit({"decision": "allow"})
        return 0

    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not cwd.strip():
        _emit({"decision": "allow"})
        return 0

    repo_root = resolve_git_root(cwd)
    if repo_root is None:
        _emit({"decision": "allow"})
        return 0

    dirty = [p for p in get_dirty_files(repo_root) if Path(p).suffix.lower() in DIRTY_CODE_WEB_EXTS]
    if not dirty:
        _emit({"decision": "allow"})
        return 0

    findings = run_stop_checks(repo_root, dirty, budget_seconds=4.5)
    if not findings:
        _emit({"decision": "allow"})
        return 0

    details = "; ".join(f.format() for f in findings)
    _emit(
        {
            "decision": "continue",
            "reason": f"Verification gate failed before stop: {details}. Fix and re-verify.",
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

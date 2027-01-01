"""Antigravity PreToolUse gate blocking unsafe `git push` commands."""

from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from checks import resolve_git_root, run_pre_push_checks  # noqa: E402

GIT_PUSH_RE = re.compile(r"\bgit\b.*\bpush\b", re.IGNORECASE)
DOCKER_CMD_RE = re.compile(r"\bdocker(?:\.exe)?\s+(?:exec|run)\b", re.IGNORECASE)
DOCKER_RUST_BUILD_RE = re.compile(r"\b(?:cargo\s+(?:build|rustc)|maturin\b|uv\s+sync\b)", re.IGNORECASE)
NO_INSTALL_PKG_RE = re.compile(r"--no-install-package\b", re.IGNORECASE)
CARGO_TARGET_LOCAL_RE = re.compile(
    r"CARGO_TARGET_DIR=(?:['\"]?)(/(?:tmp|var/tmp|opt|root)/[^\s'\"`;]+)",
    re.IGNORECASE,
)
CARGO_INCREMENTAL_ZERO_RE = re.compile(r"CARGO_INCREMENTAL=(?:['\"]?)0\b", re.IGNORECASE)
VERBOSE_FLAG_RE = re.compile(r"(?:^|\s)(?:-v+|--verbose)(?=\s|$|['\"`;])")
SQLX_OFFLINE_RE = re.compile(r"SQLX_OFFLINE=(?:['\"]?)true\b", re.IGNORECASE)


def _check_docker_rust_build_hygiene(command_line: str) -> str | None:
    if not DOCKER_CMD_RE.search(command_line):
        return None
    if not DOCKER_RUST_BUILD_RE.search(command_line):
        return None
    if re.search(r"\buv\s+sync\b", command_line, re.IGNORECASE) and NO_INSTALL_PKG_RE.search(command_line):
        if not re.search(r"\b(?:cargo\s+(?:build|rustc)|maturin\b)", command_line, re.IGNORECASE):
            return None

    missing: list[str] = []
    if not CARGO_TARGET_LOCAL_RE.search(command_line):
        missing.append("CARGO_TARGET_DIR=/tmp/cargo-target (container-local storage, not bind mount)")
    if not CARGO_INCREMENTAL_ZERO_RE.search(command_line):
        missing.append("CARGO_INCREMENTAL=0")
    if not VERBOSE_FLAG_RE.search(command_line):
        missing.append("-v or --verbose")
    if re.search(r"\buv\s+sync\b", command_line, re.IGNORECASE) and not SQLX_OFFLINE_RE.search(command_line):
        missing.append("SQLX_OFFLINE=true")

    if not missing:
        return None
    return (
        "Docker Rust/native build blocked: prefer reusing a prebuilt CI artifact with "
        "`uv sync --no-install-package <pkg>` + installing the wheel. "
        f"If a source build is unavoidable, add: {', '.join(missing)}."
    )
GIT_C_ARG_RE = re.compile(
    r'\bgit(?:\.exe)?\b[^\r\n;&|]*?\s-C\s+(?:"([^"]+)"|\'([^\']+)\'|([^\s;&|]+))',
    re.IGNORECASE,
)


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _extract_target_dir(command_line: str, cwd: str | None) -> str | None:
    match = GIT_C_ARG_RE.search(command_line)
    if match:
        raw_path = match.group(1) or match.group(2) or match.group(3)
        if raw_path:
            candidate = Path(raw_path)
            if candidate.is_absolute():
                return str(candidate)
            if cwd:
                return str(Path(cwd) / candidate)
            return None
    # Also support quoted/complex forms via shlex if regex missed something like -C=path.
    if " -C" in command_line:
        try:
            tokens = shlex.split(command_line, posix=False)
        except ValueError:
            tokens = []
        for idx, tok in enumerate(tokens):
            if tok == "-C" and idx + 1 < len(tokens):
                raw_path = tokens[idx + 1].strip("\"'")
                candidate = Path(raw_path)
                if candidate.is_absolute():
                    return str(candidate)
                if cwd:
                    return str(Path(cwd) / candidate)
                return None
    return cwd or None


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

    tool_call = payload.get("toolCall") or {}
    if not isinstance(tool_call, dict):
        _emit({"decision": "allow"})
        return 0

    tool_name = tool_call.get("name", "")
    if tool_name and tool_name != "run_command":
        _emit({"decision": "allow"})
        return 0

    args = tool_call.get("args") or {}
    command_line = args.get("CommandLine", "") if isinstance(args, dict) else ""
    if not isinstance(command_line, str):
        _emit({"decision": "allow"})
        return 0

    build_reason = _check_docker_rust_build_hygiene(command_line)
    if build_reason is not None:
        _emit({"decision": "deny", "reason": build_reason})
        return 0

    if not GIT_PUSH_RE.search(command_line):
        _emit({"decision": "allow"})
        return 0

    cwd = payload.get("cwd")
    target_dir = _extract_target_dir(command_line, cwd if isinstance(cwd, str) else None)
    repo_root = resolve_git_root(target_dir)
    if repo_root is None:
        _emit({"decision": "allow"})
        return 0

    findings = run_pre_push_checks(repo_root)
    if not findings:
        _emit({"decision": "allow"})
        return 0

    details = "; ".join(f.format() for f in findings)
    _emit(
        {
            "decision": "deny",
            "reason": f"Pre-push verification gate failed in {repo_root}: {details}",
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

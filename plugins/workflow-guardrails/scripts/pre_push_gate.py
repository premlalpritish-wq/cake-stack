"""Antigravity PreToolUse gate blocking unsafe `git push`, ineligible PR/fork commands, and silent Docker Rust builds."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from checks import (  # noqa: E402
    check_github_repo_policy,
    check_pr_policy_local,
    has_local_policy_files,
    load_config,
    parse_github_repo_slug,
    resolve_git_root,
    run_pre_push_checks,
)

GIT_PUSH_RE = re.compile(r"\bgit\b.*\bpush\b", re.IGNORECASE)
GH_PR_CREATE_RE = re.compile(r"\bgh(?:\.exe)?\s+pr\s+create\b", re.IGNORECASE)
GH_REPO_FORK_RE = re.compile(r"\bgh(?:\.exe)?\s+repo\s+fork\b", re.IGNORECASE)
ALLOW_NON_PR_FORK_RE = re.compile(r"\bCAKE_ALLOW_NON_PR_FORK\s*=\s*1\b")
GH_FORK_VALUE_FLAGS = {"--org", "--fork-name", "--remote-name"}
GH_REPO_FLAG_RE = re.compile(
    r"(?:^|\s)(?:-R|--repo)(?:=|\s+)(?:\"([^\"]+)\"|'([^']+)'|([^\s;&|]+))",
    re.IGNORECASE,
)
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


def _extract_gh_repo_flag(command_line: str) -> str | None:
    match = GH_REPO_FLAG_RE.search(command_line)
    if not match:
        return None
    raw = match.group(1) or match.group(2) or match.group(3)
    return parse_github_repo_slug(raw) if raw else None


def _extract_gh_fork_slug(command_line: str) -> str | None:
    try:
        tokens = shlex.split(command_line, posix=False)
    except ValueError:
        tokens = command_line.split()
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx].strip("\"'").lower()
        if tok in {"gh", "gh.exe"} and idx + 2 < len(tokens):
            if tokens[idx + 1].lower() == "repo" and tokens[idx + 2].lower() == "fork":
                idx += 3
                break
        idx += 1
    else:
        return None

    skip_next = False
    while idx < len(tokens):
        raw_tok = tokens[idx].strip("\"'")
        idx += 1
        if skip_next:
            skip_next = False
            continue
        if raw_tok in {";", "&&", "||", "|"} or raw_tok.startswith(";"):
            break
        low = raw_tok.lower()
        if low in GH_FORK_VALUE_FLAGS:
            skip_next = True
            continue
        if raw_tok.startswith("-"):
            continue
        slug = parse_github_repo_slug(raw_tok)
        if slug:
            return slug
    return None


def _get_git_remote_slug(repo_root: Path) -> str | None:
    for remote in ("upstream", "origin"):
        try:
            proc = subprocess.run(
                ["git", "-C", str(repo_root), "remote", "get-url", remote],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3.0,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode == 0:
            slug = parse_github_repo_slug(proc.stdout.strip())
            if slug:
                return slug
    return None


def _check_gh_pr_create(command_line: str, cwd: str | None) -> str | None:
    offline = os.environ.get("CAKE_OFFLINE_HOOKS") == "1"
    explicit_slug = _extract_gh_repo_flag(command_line)
    repo_root = resolve_git_root(cwd) if cwd else None

    if repo_root is not None:
        config = load_config(repo_root)
        local_findings = check_pr_policy_local(repo_root, config)
        if local_findings:
            details = "; ".join(f.format() for f in local_findings)
            return (
                f"PR creation blocked by repository policy in {repo_root}: {details}. "
                "Abort as NO-OP (or open an issue/prompt if appropriate)."
            )

    if offline:
        return None

    target_slug = explicit_slug
    if target_slug is None and repo_root is not None and not has_local_policy_files(repo_root):
        target_slug = _get_git_remote_slug(repo_root)

    if target_slug:
        remote = check_github_repo_policy(target_slug, include_recent_prs=False, timeout=3.5)
        if remote.get("verdict") == "ineligible":
            details = "; ".join(remote.get("findings", []))
            return (
                f"PR creation blocked by repository policy for {target_slug}: {details}. "
                "Abort as NO-OP (or open an issue/prompt if appropriate)."
            )
    return None


def _check_gh_repo_fork(command_line: str, cwd: str | None) -> str | None:
    if os.environ.get("CAKE_ALLOW_NON_PR_FORK") == "1" or ALLOW_NON_PR_FORK_RE.search(command_line):
        return None
    offline = os.environ.get("CAKE_OFFLINE_HOOKS") == "1"
    explicit_slug = _extract_gh_fork_slug(command_line)

    if explicit_slug is None and cwd:
        repo_root = resolve_git_root(cwd)
        if repo_root is not None:
            local_findings = check_pr_policy_local(repo_root, load_config(repo_root))
            if local_findings:
                details = "; ".join(f.format() for f in local_findings)
                return (
                    f"Fork blocked by repository policy in {repo_root}: {details}. "
                    "Set CAKE_ALLOW_NON_PR_FORK=1 if you intentionally need a private non-PR fork."
                )

    if offline or not explicit_slug:
        return None

    remote = check_github_repo_policy(explicit_slug, include_recent_prs=False, timeout=3.5)
    if remote.get("verdict") == "ineligible":
        details = "; ".join(remote.get("findings", []))
        return (
            f"Fork blocked by repository policy for {explicit_slug}: {details}. "
            "Set CAKE_ALLOW_NON_PR_FORK=1 if you intentionally need a private non-PR fork."
        )
    return None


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

    cwd_str = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None

    if GH_PR_CREATE_RE.search(command_line):
        pr_reason = _check_gh_pr_create(command_line, cwd_str)
        if pr_reason is not None:
            _emit({"decision": "deny", "reason": pr_reason})
            return 0
        _emit({"decision": "allow"})
        return 0

    if GH_REPO_FORK_RE.search(command_line):
        fork_reason = _check_gh_repo_fork(command_line, cwd_str)
        if fork_reason is not None:
            _emit({"decision": "deny", "reason": fork_reason})
            return 0
        _emit({"decision": "allow"})
        return 0

    if not GIT_PUSH_RE.search(command_line):
        _emit({"decision": "allow"})
        return 0

    target_dir = _extract_target_dir(command_line, cwd_str)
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

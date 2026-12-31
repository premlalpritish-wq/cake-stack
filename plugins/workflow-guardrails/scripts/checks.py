"""Shared deterministic verification checks for workflow-guardrails hooks.

Pure Python stdlib only. Supports optional per-repo `.guardrails.json`:
{
  "disable_checks": ["pii", "public_root", "broken_links", "mirror_drift", "js_syntax", "py_syntax"],
  "public_web": true,
  "pages_root": true,
  "allowed_emails": ["contact@example.org", "example.org"],
  "blocked_paths": ["private/", ".secret"],
  "allowed_public_paths": ["docs/public.pdf"],
  "mirror_pairs": [["src/a.html", "dist/a.html"]]
}
"""

from __future__ import annotations

import hashlib
import json
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable

WEB_HTML_EXTS = {".html", ".htm"}
DIRTY_CODE_WEB_EXTS = {".html", ".htm", ".css", ".js", ".ts", ".py"}
TEXT_SCAN_EXTS = {
    ".html",
    ".htm",
    ".css",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".jsx",
    ".json",
    ".md",
    ".txt",
    ".xml",
    ".svg",
    ".yml",
    ".yaml",
    ".toml",
    ".py",
}
SKIP_TEXT_FILES = {".guardrails.json"}
MAX_TEXT_BYTES = 2 * 1024 * 1024

DEFAULT_MIRROR_PAIRS: list[tuple[str, str]] = []

BLOCKED_PUBLIC_SUFFIXES = (".pdf", ".zip")
BLOCKED_PUBLIC_DIRS = ("design-reference/", ".agents/")
BLOCKED_PUBLIC_BASENAMES = {"agents.md", "gemini.md", "claude.md"}

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
PERSONAL_EMAIL_PREFIXES = (
    "gmail.",
    "yahoo.",
    "outlook.",
    "hotmail.",
    "proton.",
    "protonmail.",
    "icloud.",
    "gmx.",
    "ymail.",
)
PERSONAL_EMAIL_DOMAINS = {
    "live.com",
    "aol.com",
    "me.com",
    "mail.com",
    "zoho.com",
    "fastmail.com",
    "hey.com",
}
IGNORED_EMAIL_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "noreply.github.com",
    "users.noreply.github.com",
}

GITHUB_IO_REMOTE_RE = re.compile(r"\.github\.io(?:\.git)?(?:/|$|:|\s)", re.IGNORECASE)
SKIP_URL_PREFIXES = (
    "http://",
    "https://",
    "//",
    "mailto:",
    "tel:",
    "#",
    "data:",
    "javascript:",
    "blob:",
    "about:",
    "ftp://",
)


@dataclass
class CheckResult:
    check: str
    path: str
    message: str

    def format(self) -> str:
        return f"[{self.check}] {self.path}: {self.message}"


def _run_git(repo_dir: Path, args: list[str], timeout: float = 5.0) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def resolve_git_root(path_str: str | None) -> Path | None:
    if not path_str:
        return None
    target = Path(path_str)
    if not target.exists():
        return None
    if target.is_file():
        target = target.parent
    proc = _run_git(target, ["rev-parse", "--show-toplevel"])
    if proc is None or proc.returncode != 0:
        return None
    root = proc.stdout.strip()
    return Path(root) if root else None


def load_config(repo_root: Path) -> dict:
    cfg_path = repo_root / ".guardrails.json"
    if not cfg_path.is_file():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def get_git_remotes(repo_root: Path) -> list[str]:
    proc = _run_git(repo_root, ["remote", "-v"])
    if proc is None or proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def get_tracked_files(repo_root: Path) -> list[str]:
    proc = _run_git(repo_root, ["ls-files", "-z"])
    if proc is None or proc.returncode != 0:
        return []
    return [p.replace("\\", "/") for p in proc.stdout.split("\0") if p]


def get_staged_files(repo_root: Path) -> list[str]:
    proc = _run_git(repo_root, ["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"])
    if proc is None or proc.returncode != 0:
        return []
    return [p.replace("\\", "/") for p in proc.stdout.split("\0") if p]


def get_dirty_files(repo_root: Path) -> list[str]:
    """Return relative POSIX paths for non-deleted dirty/untracked files."""
    proc = _run_git(repo_root, ["status", "--porcelain", "-z"])
    if proc is None or proc.returncode != 0:
        return []
    entries = proc.stdout.split("\0")
    paths: list[str] = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        status = entry[:2]
        path = entry[3:].replace("\\", "/")
        if "R" in status or "C" in status:
            # With -z, rename/copy emits the destination path first, then source path.
            if i < len(entries):
                i += 1
        if status.strip() == "D" or status[1] == "D":
            continue
        if path:
            paths.append(path)
    return list(dict.fromkeys(paths))


def is_pages_root_repo(
    repo_root: Path,
    tracked_files: Iterable[str],
    remotes: Iterable[str],
    config: dict,
) -> bool:
    if isinstance(config.get("pages_root"), bool):
        return config["pages_root"]
    if (repo_root / ".nojekyll").exists() or ".nojekyll" in set(tracked_files):
        return True
    return any(GITHUB_IO_REMOTE_RE.search(line) for line in remotes)


def is_public_web_repo(
    repo_root: Path,
    tracked_files: Iterable[str],
    remotes: Iterable[str],
    config: dict,
) -> bool:
    if isinstance(config.get("public_web"), bool):
        return config["public_web"]
    tracked = list(tracked_files)
    if is_pages_root_repo(repo_root, tracked, remotes, config):
        return True
    return any(Path(p).suffix.lower() in WEB_HTML_EXTS for p in tracked)


def _is_personal_email(email: str, domain: str, allowed: set[str]) -> bool:
    email_l = email.lower()
    domain_l = domain.lower()
    if email_l in allowed or domain_l in allowed:
        return False
    if domain_l in IGNORED_EMAIL_DOMAINS or domain_l.endswith(".example"):
        return False
    if email_l == "noreply@github.com":
        return False
    if any(domain_l.startswith(prefix) for prefix in PERSONAL_EMAIL_PREFIXES):
        return True
    if domain_l in PERSONAL_EMAIL_DOMAINS:
        return True
    return False


def check_pii_emails(repo_root: Path, rel_paths: Iterable[str], config: dict) -> list[CheckResult]:
    allowed = {str(x).lower() for x in config.get("allowed_emails", [])}
    findings: list[CheckResult] = []
    for rel in rel_paths:
        p = Path(rel)
        if p.name.lower() in SKIP_TEXT_FILES or p.suffix.lower() not in TEXT_SCAN_EXTS:
            continue
        full = repo_root / rel
        if not full.is_file():
            continue
        try:
            if full.stat().st_size > MAX_TEXT_BYTES:
                continue
            raw = full.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw:
            continue
        text = raw.decode("utf-8", errors="replace")
        for line_no, line in enumerate(text.splitlines(), start=1):
            for match in EMAIL_RE.finditer(line):
                email = match.group(0)
                domain = match.group(1)
                if _is_personal_email(email, domain, allowed):
                    findings.append(
                        CheckResult(
                            check="pii",
                            path=f"{rel}:{line_no}",
                            message=f"personal email address exposed ({email})",
                        )
                    )
    return findings


def check_public_root_leaks(repo_root: Path, rel_paths: Iterable[str], config: dict) -> list[CheckResult]:
    allowed = {str(x).replace("\\", "/").lower() for x in config.get("allowed_public_paths", [])}
    extra_blocked = [str(x).replace("\\", "/").lower() for x in config.get("blocked_paths", [])]
    findings: list[CheckResult] = []
    for rel in rel_paths:
        norm = rel.replace("\\", "/")
        norm_l = norm.lower()
        if norm_l in allowed:
            continue
        base_l = Path(norm).name.lower()
        reason = None
        if norm_l.endswith(BLOCKED_PUBLIC_SUFFIXES):
            reason = f"blocked public-root file type ({Path(norm).suffix.lower()})"
        elif any(norm_l.startswith(d) or f"/{d}" in norm_l for d in BLOCKED_PUBLIC_DIRS):
            reason = "blocked internal directory tracked in public web root"
        elif base_l in BLOCKED_PUBLIC_BASENAMES:
            reason = f"blocked agent instruction file ({Path(norm).name}) in public web root"
        elif any(
            norm_l == pat or norm_l.startswith(pat) or (pat.startswith(".") and norm_l.endswith(pat))
            for pat in extra_blocked
        ):
            reason = "matched .guardrails.json blocked_paths"
        if reason:
            findings.append(CheckResult(check="public_root", path=norm, message=reason))
    return findings


class _AssetLinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[int, str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        line_no, _ = self.getpos()
        if tag.lower() == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").strip().lower()
            if key in {"og:image", "og:image:url", "og:image:secure_url", "twitter:image"}:
                content = attr_map.get("content", "").strip()
                if content:
                    self.refs.append((line_no, f"meta[{key}]", content))
            return
        for attr in ("src", "href"):
            val = attr_map.get(attr, "").strip()
            if val:
                self.refs.append((line_no, f"{tag.lower()}[{attr}]", val))


def _should_skip_url(raw: str) -> bool:
    if not raw:
        return True
    low = raw.lower()
    if any(low.startswith(prefix) for prefix in SKIP_URL_PREFIXES):
        return True
    if any(token in raw for token in ("{", "}", "<%", "%>", "${")):
        return True
    return False


def _resolve_local_asset(repo_root: Path, html_path: Path, raw: str) -> bool:
    clean = raw.split("#", 1)[0].split("?", 1)[0].strip()
    if not clean:
        return True
    decoded = urllib.parse.unquote(clean)
    if decoded.startswith("/"):
        candidate = (repo_root / decoded.lstrip("/")).resolve()
    else:
        candidate = (html_path.parent / decoded).resolve()
    if candidate.is_file():
        return True
    if candidate.is_dir():
        if decoded.endswith("/") or (candidate / "index.html").is_file():
            return True
    return False


def check_broken_links(repo_root: Path, rel_paths: Iterable[str]) -> list[CheckResult]:
    findings: list[CheckResult] = []
    for rel in rel_paths:
        if Path(rel).suffix.lower() not in WEB_HTML_EXTS:
            continue
        html_path = repo_root / rel
        if not html_path.is_file():
            continue
        try:
            content = html_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        parser = _AssetLinkParser()
        try:
            parser.feed(content)
        except Exception:
            continue
        for line_no, source, raw in parser.refs:
            if _should_skip_url(raw):
                continue
            if not _resolve_local_asset(repo_root, html_path, raw):
                findings.append(
                    CheckResult(
                        check="broken_links",
                        path=f"{rel}:{line_no}",
                        message=f"broken local asset link in {source} -> '{raw}'",
                    )
                )
    return findings


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def check_mirror_drift(repo_root: Path, config: dict) -> list[CheckResult]:
    pairs: list[tuple[str, str]] = list(DEFAULT_MIRROR_PAIRS)
    for item in config.get("mirror_pairs", []):
        if isinstance(item, (list, tuple)) and len(item) == 2:
            pairs.append((str(item[0]), str(item[1])))
    seen: set[tuple[str, str]] = set()
    findings: list[CheckResult] = []
    for rel_a, rel_b in pairs:
        key = (rel_a.replace("\\", "/"), rel_b.replace("\\", "/"))
        if key in seen:
            continue
        seen.add(key)
        path_a = repo_root / key[0]
        path_b = repo_root / key[1]
        if not (path_a.is_file() and path_b.is_file()):
            continue
        hash_a = _sha256(path_a)
        hash_b = _sha256(path_b)
        if hash_a != hash_b:
            findings.append(
                CheckResult(
                    check="mirror_drift",
                    path=f"{key[0]} <-> {key[1]}",
                    message=f"SHA-256 mismatch ({hash_a[:10]} != {hash_b[:10]})",
                )
            )
    return findings


def check_js_syntax(
    repo_root: Path,
    rel_paths: Iterable[str],
    deadline: float | None = None,
) -> list[CheckResult]:
    node = shutil.which("node")
    if not node:
        return []
    findings: list[CheckResult] = []
    for rel in rel_paths:
        if deadline is not None and time.monotonic() >= deadline:
            break
        if Path(rel).suffix.lower() not in {".js", ".mjs", ".cjs"}:
            continue
        full = repo_root / rel
        if not full.is_file():
            continue
        timeout = 4.0
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0.2:
                break
            timeout = min(timeout, remaining)
        try:
            proc = subprocess.run(
                [node, "--check", str(full)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "syntax error").strip().splitlines()
            short = " | ".join(line.strip() for line in detail[:3] if line.strip())
            findings.append(CheckResult(check="js_syntax", path=rel, message=short or "node --check failed"))
    return findings


def check_py_syntax(
    repo_root: Path,
    rel_paths: Iterable[str],
    deadline: float | None = None,
) -> list[CheckResult]:
    py_files = [rel for rel in rel_paths if Path(rel).suffix.lower() == ".py" and (repo_root / rel).is_file()]
    if not py_files:
        return []
    findings: list[CheckResult] = []
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_pyc = str(Path(tmpdir) / "check.pyc")
        for rel in py_files:
            if deadline is not None and time.monotonic() >= deadline:
                break
            full = repo_root / rel
            try:
                py_compile.compile(str(full), cfile=tmp_pyc, dfile=rel, doraise=True)
            except py_compile.PyCompileError as exc:
                findings.append(CheckResult(check="py_syntax", path=rel, message=str(exc.msg).strip()))
            except OSError as exc:
                findings.append(CheckResult(check="py_syntax", path=rel, message=str(exc)))
    return findings


def run_pre_push_checks(repo_root: Path) -> list[CheckResult]:
    config = load_config(repo_root)
    disabled = {str(x).lower() for x in config.get("disable_checks", [])}
    tracked = get_tracked_files(repo_root)
    staged = get_staged_files(repo_root)
    all_files = list(dict.fromkeys([*tracked, *staged]))
    remotes = get_git_remotes(repo_root)
    pages_root = is_pages_root_repo(repo_root, all_files, remotes, config)
    public_web = is_public_web_repo(repo_root, all_files, remotes, config)

    findings: list[CheckResult] = []
    if pages_root and "public_root" not in disabled:
        findings.extend(check_public_root_leaks(repo_root, all_files, config))
    if public_web and "pii" not in disabled:
        findings.extend(check_pii_emails(repo_root, all_files, config))
    if "broken_links" not in disabled:
        findings.extend(check_broken_links(repo_root, all_files))
    if "mirror_drift" not in disabled:
        findings.extend(check_mirror_drift(repo_root, config))
    if "js_syntax" not in disabled:
        findings.extend(check_js_syntax(repo_root, all_files))
    return findings


def run_stop_checks(repo_root: Path, dirty_files: list[str], budget_seconds: float = 4.5) -> list[CheckResult]:
    deadline = time.monotonic() + budget_seconds
    config = load_config(repo_root)
    disabled = {str(x).lower() for x in config.get("disable_checks", [])}
    tracked = get_tracked_files(repo_root)
    remotes = get_git_remotes(repo_root)
    public_web = is_public_web_repo(repo_root, [*tracked, *dirty_files], remotes, config)

    findings: list[CheckResult] = []
    if "py_syntax" not in disabled:
        findings.extend(check_py_syntax(repo_root, dirty_files, deadline=deadline))
    if "js_syntax" not in disabled:
        findings.extend(check_js_syntax(repo_root, dirty_files, deadline=deadline))
    if public_web:
        if "broken_links" not in disabled and time.monotonic() < deadline:
            findings.extend(check_broken_links(repo_root, dirty_files))
        if "pii" not in disabled and time.monotonic() < deadline:
            findings.extend(check_pii_emails(repo_root, dirty_files, config))
        if "mirror_drift" not in disabled and time.monotonic() < deadline:
            findings.extend(check_mirror_drift(repo_root, config))
    return findings

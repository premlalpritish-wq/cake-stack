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
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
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


# ---------------------------------------------------------------------------
# Repository PR / contribution policy preflight checks
# ---------------------------------------------------------------------------

POLICY_CANDIDATE_FILES = (
    "CONTRIBUTING.md",
    ".github/CONTRIBUTING.md",
    "docs/CONTRIBUTING.md",
    ".github/pull_request_template.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
    "pull_request_template.md",
    "PULL_REQUEST_TEMPLATE.md",
    "README.md",
)

REMOTE_POLICY_FILES = (
    "CONTRIBUTING.md",
    ".github/CONTRIBUTING.md",
    ".github/pull_request_template.md",
    ".github/PULL_REQUEST_TEMPLATE.md",
)

PR_TEMPLATE_DIRS = (
    ".github/PULL_REQUEST_TEMPLATE",
    ".github/pull_request_template",
)

MAINTAINER_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}

GITHUB_URL_RE = re.compile(
    r"^(?:https?://github\.com/|git@github\.com:)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?(?:/.*)?$",
    re.IGNORECASE,
)
GITHUB_SLUG_RE = re.compile(r"^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?$")

PR_POLICY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"\baccept(?:s|ing)?\s+issues,?\s+not\s+(?:pull\s+requests|prs)\b", re.IGNORECASE),
        "issues-only policy (accepts issues, not pull requests)",
    ),
    (
        re.compile(
            r"\b(?:do\s+not|don't|does\s+not|doesn't|not)\s+"
            r"(?:accept(?:ing)?|open|submit)\s+"
            r"(?:external\s+|outside\s+|unsolicited\s+)?(?:pull\s+requests|prs)\b"
            r"(?!\s+(?:without|before|until|unless|against|directly\s+to|to\s+the\s+main|that\s+))",
            re.IGNORECASE,
        ),
        "repository does not accept external/unsolicited pull requests",
    ),
    (
        re.compile(r"\bno\s+(?:external|outside|unsolicited)\s+(?:pull\s+requests|prs)\b", re.IGNORECASE),
        "no external/unsolicited pull requests",
    ),
    (
        re.compile(
            r"\b(?:pull\s+requests|prs)\b[^.\n]{0,80}\b"
            r"(?:by\s+(?:the\s+)?(?:repository\s+)?maintainers?\s+only|"
            r"from\s+(?:the\s+)?(?:repository\s+)?maintainers?\s+only|"
            r"maintainers?\s+only|"
            r"are\s+not\s+accepted|"
            r"will\s+be\s+closed\s+automatically)\b",
            re.IGNORECASE,
        ),
        "pull requests restricted to maintainers only or not accepted",
    ),
    (
        re.compile(r"\bissues[\s-]only\s+policy\b", re.IGNORECASE),
        "issues-only contribution policy",
    ),
    (
        re.compile(
            r"\b(?:no|not\s+accept(?:ing)?|do\s+not\s+(?:submit|open|send)|"
            r"ban(?:ned|s)?|prohibit(?:ed|s)?|forbid(?:den|s)?|reject(?:s|ed|ing)?)\b"
            r"[^.\n]{0,50}\b"
            r"(?:ai[\s-](?:generated|assisted|written)|llm[\s-](?:generated|assisted|written)|"
            r"automated\s+ai|agent[\s-](?:generated|authored|submitted)|vibe[\s-]coded)\s+"
            r"(?:pull\s+requests|prs|code|patches|contributions)\b",
            re.IGNORECASE,
        ),
        "AI/LLM-generated pull requests prohibited",
    ),
    (
        re.compile(
            r"\b(?:ai[\s-](?:generated|assisted|written)|llm[\s-](?:generated|assisted|written)|"
            r"agent[\s-](?:generated|authored|submitted))\s+"
            r"(?:pull\s+requests|prs|contributions)\b"
            r"[^.\n]{0,60}\b"
            r"(?:are\s+not\s+accepted|not\s+accepted|not\s+allowed|"
            r"prohibited|forbidden|rejected|will\s+be\s+closed)\b",
            re.IGNORECASE,
        ),
        "AI/LLM-generated pull requests prohibited",
    ),
]


def normalize_policy_text(text: str) -> str:
    """Strip basic Markdown emphasis markers and collapse whitespace for matching."""
    cleaned = re.sub(r"[*_`]+", "", text)
    cleaned = re.sub(r"[ \t\r\f\v]+", " ", cleaned)
    return cleaned


def scan_pr_policy_text(text: str, source: str) -> list[CheckResult]:
    normalized = normalize_policy_text(text)
    seen_labels: set[str] = set()
    findings: list[CheckResult] = []
    for pattern, label in PR_POLICY_PATTERNS:
        if label in seen_labels:
            continue
        match = pattern.search(normalized)
        if match:
            seen_labels.add(label)
            snippet = " ".join(match.group(0).split())
            if len(snippet) > 120:
                snippet = snippet[:117] + "..."
            findings.append(
                CheckResult(
                    check="pr_policy",
                    path=source,
                    message=f"{label} (matched: '{snippet}')",
                )
            )
    return findings


def _collect_local_policy_files(repo_root: Path) -> list[Path]:
    files: list[Path] = []
    seen: set[Path] = set()
    for rel in POLICY_CANDIDATE_FILES:
        candidate = repo_root / rel
        if candidate.is_file():
            resolved = candidate.resolve()
            if resolved not in seen:
                seen.add(resolved)
                files.append(candidate)
    for rel_dir in PR_TEMPLATE_DIRS:
        tpl_dir = repo_root / rel_dir
        if tpl_dir.is_dir():
            for child in sorted(tpl_dir.glob("*.md")):
                if child.is_file():
                    resolved = child.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        files.append(child)
    return files


def has_local_policy_files(repo_root: Path) -> bool:
    return any(
        p.name.lower() != "readme.md" for p in _collect_local_policy_files(repo_root)
    )


def check_pr_policy_local(repo_root: Path, config: dict | None = None) -> list[CheckResult]:
    cfg = config if config is not None else load_config(repo_root)
    disabled = {str(x).lower() for x in cfg.get("disable_checks", [])}
    if "pr_policy" in disabled:
        return []
    findings: list[CheckResult] = []
    for path in _collect_local_policy_files(repo_root):
        try:
            if path.stat().st_size > MAX_TEXT_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = path.relative_to(repo_root).as_posix()
        findings.extend(scan_pr_policy_text(text, rel))
    return findings


def parse_github_repo_slug(raw: str) -> str | None:
    if not raw:
        return None
    s = raw.strip()
    m = GITHUB_URL_RE.match(s)
    if m:
        return m.group(1)
    m = GITHUB_SLUG_RE.match(s)
    if m:
        slug = m.group(1)
        owner, _, name = slug.partition("/")
        if owner in {".", ".."} or name in {".", ".."}:
            return None
        return slug
    return None


def _github_headers(*, accept: str = "application/vnd.github+json") -> dict[str, str]:
    headers = {
        "User-Agent": "cake-stack-guardrails",
        "Accept": accept,
    }
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _http_get_text(url: str, *, headers: dict[str, str], deadline: float) -> tuple[int, str]:
    remaining = deadline - time.monotonic()
    if remaining <= 0.1:
        raise TimeoutError("deadline exceeded")
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=max(0.2, remaining)) as resp:
            raw = resp.read(MAX_TEXT_BYTES)
            return resp.status, raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""


def check_github_repo_policy(
    repo_slug: str,
    *,
    include_recent_prs: bool = False,
    timeout: float = 4.0,
) -> dict:
    deadline = time.monotonic() + timeout
    result: dict = {
        "repo": repo_slug,
        "verdict": "eligible",
        "archived": False,
        "disabled": False,
        "findings": [],
        "warnings": [],
        "agents_md_present": False,
        "recent_prs": None,
        "checked_files": [],
    }
    api_headers = _github_headers(accept="application/vnd.github+json")
    raw_headers = {"User-Agent": "cake-stack-guardrails"}

    try:
        status, body = _http_get_text(
            f"https://api.github.com/repos/{repo_slug}",
            headers=api_headers,
            deadline=deadline,
        )
    except Exception as exc:
        result["verdict"] = "error"
        result["warnings"].append(f"GitHub API error: {exc}")
        return result

    if status != 200:
        result["verdict"] = "error"
        result["warnings"].append(f"GitHub API returned HTTP {status} for {repo_slug}")
        return result

    try:
        repo_meta = json.loads(body)
    except ValueError as exc:
        result["verdict"] = "error"
        result["warnings"].append(f"Invalid GitHub API JSON: {exc}")
        return result

    archived = bool(repo_meta.get("archived"))
    disabled = bool(repo_meta.get("disabled"))
    default_branch = str(repo_meta.get("default_branch") or "HEAD")
    result["archived"] = archived
    result["disabled"] = disabled

    if archived:
        result["findings"].append(f"[pr_policy] {repo_slug}: repository is archived (read-only)")
    if disabled:
        result["findings"].append(f"[pr_policy] {repo_slug}: repository is disabled")

    for rel_path in REMOTE_POLICY_FILES:
        if time.monotonic() >= deadline:
            result["warnings"].append("deadline reached while fetching policy files")
            break
        raw_url = f"https://raw.githubusercontent.com/{repo_slug}/{urllib.parse.quote(default_branch, safe='')}/{rel_path}"
        try:
            f_status, f_text = _http_get_text(raw_url, headers=raw_headers, deadline=deadline)
        except Exception:
            continue
        if f_status == 200 and f_text:
            result["checked_files"].append(rel_path)
            for item in scan_pr_policy_text(f_text, rel_path):
                result["findings"].append(item.format())

    if include_recent_prs and time.monotonic() < deadline:
        try:
            c_status, c_body = _http_get_text(
                f"https://api.github.com/repos/{repo_slug}/contents",
                headers=api_headers,
                deadline=deadline,
            )
            if c_status == 200:
                entries = json.loads(c_body)
                if isinstance(entries, list):
                    names = {
                        str(e.get("name", "")).lower()
                        for e in entries
                        if isinstance(e, dict)
                    }
                    result["agents_md_present"] = bool(
                        names & {"agents.md", "claude.md", ".claude"}
                    )
        except Exception:
            pass

    if include_recent_prs and time.monotonic() < deadline:
        try:
            p_status, p_body = _http_get_text(
                f"https://api.github.com/repos/{repo_slug}/pulls?state=closed&per_page=20",
                headers=api_headers,
                deadline=deadline,
            )
            if p_status == 200:
                prs = json.loads(p_body)
                if isinstance(prs, list):
                    merged_total = 0
                    merged_external = 0
                    closed_unmerged_external = 0
                    for pr in prs:
                        if not isinstance(pr, dict):
                            continue
                        assoc = str(pr.get("author_association") or "").upper()
                        is_ext = assoc not in MAINTAINER_ASSOCIATIONS
                        if pr.get("merged_at"):
                            merged_total += 1
                            if is_ext:
                                merged_external += 1
                        elif is_ext:
                            closed_unmerged_external += 1
                    result["recent_prs"] = {
                        "sampled": len(prs),
                        "merged_total": merged_total,
                        "merged_external": merged_external,
                        "closed_unmerged_external": closed_unmerged_external,
                    }
        except Exception as exc:
            result["warnings"].append(f"Could not inspect recent PRs: {exc}")

    if result["findings"]:
        result["verdict"] = "ineligible"
    elif (
        result["recent_prs"] is not None
        and result["recent_prs"]["merged_total"] >= 5
        and result["recent_prs"]["merged_external"] == 0
    ):
        result["verdict"] = "needs_review"
        result["warnings"].append(
            f"0 of {result['recent_prs']['merged_total']} recent merged PRs are from external contributors"
        )

    if result["agents_md_present"] and (
        result["verdict"] == "ineligible"
        or (
            result["recent_prs"] is not None
            and result["recent_prs"]["merged_total"] >= 5
            and result["recent_prs"]["merged_external"] == 0
        )
    ):
        result["warnings"].append(
            "AGENTS.md/CLAUDE.md/.claude present — do NOT treat internal agent instructions as external PR permission"
        )

    return result

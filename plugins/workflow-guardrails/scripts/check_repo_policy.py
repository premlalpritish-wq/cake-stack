"""Stage 0 repository eligibility & contribution-policy preflight CLI.

Usage:
    py scripts/check_repo_policy.py <github-url|owner/repo|local-path> [--json]

Exit codes:
    0 = eligible
    1 = invalid input or network/API error
    2 = ineligible (archived, disabled, issues-only, maintainers-only, or AI-PR ban)
    3 = needs_review (no explicit ban found, but recent merges are maintainer-only)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from checks import (  # noqa: E402
    check_github_repo_policy,
    check_pr_policy_local,
    load_config,
    parse_github_repo_slug,
    resolve_git_root,
)

EXIT_CODES = {
    "eligible": 0,
    "error": 1,
    "ineligible": 2,
    "needs_review": 3,
}


def _check_local(target_path: Path) -> dict:
    repo_root = resolve_git_root(str(target_path)) or target_path.resolve()
    config = load_config(repo_root)
    findings = [f.format() for f in check_pr_policy_local(repo_root, config)]
    agents_md_present = any(
        (repo_root / name).exists() for name in ("AGENTS.md", "CLAUDE.md", ".claude")
    )
    warnings: list[str] = []
    verdict = "ineligible" if findings else "eligible"
    if agents_md_present and verdict == "ineligible":
        warnings.append(
            "AGENTS.md/CLAUDE.md/.claude present — do NOT treat internal agent instructions as external PR permission"
        )
    return {
        "repo": str(repo_root),
        "mode": "local",
        "verdict": verdict,
        "findings": findings,
        "warnings": warnings,
        "agents_md_present": agents_md_present,
        "recent_prs": None,
    }


def _print_summary(result: dict) -> None:
    verdict = str(result.get("verdict", "error")).upper()
    print(f"{verdict}: {result.get('repo')}")
    if result.get("checked_files"):
        print(f"  Checked: {', '.join(result['checked_files'])}")
    if result.get("recent_prs") is not None:
        rp = result["recent_prs"]
        print(
            f"  Recent PRs (sampled {rp['sampled']}): "
            f"merged_total={rp['merged_total']}, "
            f"merged_external={rp['merged_external']}, "
            f"closed_unmerged_external={rp['closed_unmerged_external']}"
        )
    if result.get("agents_md_present"):
        print("  Note: AGENTS.md/CLAUDE.md/.claude present")
    for finding in result.get("findings", []):
        print(f"  - {finding}")
    for warning in result.get("warnings", []):
        print(f"  ! {warning}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check whether a repository accepts external/AI-assisted PRs."
    )
    parser.add_argument("target", help="GitHub URL, owner/repo slug, or local directory path")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    args = parser.parse_args(argv)

    local_candidate = Path(args.target)
    if local_candidate.is_dir():
        result = _check_local(local_candidate)
    else:
        slug = parse_github_repo_slug(args.target)
        if not slug:
            err = {
                "repo": args.target,
                "verdict": "error",
                "findings": [],
                "warnings": [f"Not an existing directory or valid GitHub repo URL/slug: {args.target}"],
            }
            if args.as_json:
                print(json.dumps(err, indent=2))
            else:
                _print_summary(err)
            return 1
        result = check_github_repo_policy(slug, include_recent_prs=True, timeout=8.0)
        result["mode"] = "github"

    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        _print_summary(result)
    return EXIT_CODES.get(str(result.get("verdict")), 1)


if __name__ == "__main__":
    raise SystemExit(main())

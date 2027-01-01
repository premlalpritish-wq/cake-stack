"""Fault-injection tests for workflow-guardrails hooks via Windows cmd /c."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
OPTIONAL_TEST_REPO = os.environ.get("GUARDRAILS_TEST_REPO", "").strip()


def _load_hook_command(event: str) -> str:
    hooks = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))
    spec = hooks["workflow-guardrails"]
    if event == "PreToolUse":
        return spec["PreToolUse"][0]["hooks"][0]["command"]
    if event == "Stop":
        return spec["Stop"][0]["command"]
    raise ValueError(f"Unknown event: {event}")


def _run_hook(event: str, payload: dict, extra_env: dict[str, str] | None = None) -> tuple[int, dict, str]:
    cmd = _load_hook_command(event)
    shell_cmd = ["cmd", "/c", cmd] if os.name == "nt" else ["sh", "-c", cmd]
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        shell_cmd,
        cwd=str(PLUGIN_ROOT),
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=15,
        check=False,
    )
    out = proc.stdout.strip()
    data = json.loads(out) if out else {}
    return proc.returncode, data, proc.stderr


def _git(repo: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}")


def _init_repo(repo: Path, pages_root: bool = True) -> None:
    _git(repo, "init")
    _git(repo, "config", "user.email", "noreply@github.com")
    _git(repo, "config", "user.name", "Test User")
    if pages_root:
        (repo / ".nojekyll").write_text("", encoding="utf-8")
        (repo / "assets").mkdir(exist_ok=True)
        (repo / "assets" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (repo / "demo").mkdir(exist_ok=True)
        sim_html = "<!doctype html><title>demo</title><p>ok</p>\n"
        (repo / "demo" / "index.html").write_text(sim_html, encoding="utf-8")
        (repo / "demo" / "standalone.html").write_text(sim_html, encoding="utf-8")
        (repo / ".guardrails.json").write_text(
            json.dumps({"mirror_pairs": [["demo/index.html", "demo/standalone.html"]]}),
            encoding="utf-8",
        )
        (repo / "index.html").write_text(
            "<!doctype html><html><head>"
            '<meta property="og:image" content="assets/logo.png">'
            "</head><body>"
            '<a href="https://example.com">ext</a>'
            '<a href="mailto:test@example.com">mail</a>'
            '<a href="#top">anchor</a>'
            '<a href="demo/">demo</a>'
            '<img src="assets/logo.png" alt="logo">'
            '<img src="data:image/png;base64,AA==" alt="inline">'
            '<img src="{{asset_url}}" alt="tpl">'
            '<script src="app.js"></script>'
            "</body></html>\n",
            encoding="utf-8",
        )
        (repo / "app.js").write_text("console.log('ok');\n", encoding="utf-8")
    else:
        (repo / "main.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")


def _pre_push_payload(command_line: str, cwd: str) -> dict:
    return {
        "hookEventName": "PreToolUse",
        "cwd": cwd,
        "workspacePaths": [cwd],
        "toolCall": {
            "id": "toolu_test",
            "name": "run_command",
            "args": {"CommandLine": command_line},
        },
    }


def _stop_payload(
    cwd: str,
    *,
    termination_reason: str = "NO_TOOL_CALL",
    continuation_active: bool = False,
    fully_idle: bool = True,
) -> dict:
    return {
        "hookEventName": "Stop",
        "cwd": cwd,
        "workspacePaths": [cwd],
        "terminationReason": termination_reason,
        "continuationActive": continuation_active,
        "fullyIdle": fully_idle,
    }


class TestWorkflowGuardrailsHooks(unittest.TestCase):
    def test_plugin_manifest_and_hooks_contract(self) -> None:
        manifest = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("name"), "workflow-guardrails")
        self.assertNotIn("disabled", manifest)

        hooks = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))
        spec = hooks["workflow-guardrails"]
        self.assertEqual(spec["PreToolUse"][0]["matcher"], "run_command")
        self.assertIsInstance(spec["Stop"], list)
        pre_cmd = spec["PreToolUse"][0]["hooks"][0]["command"]
        stop_cmd = spec["Stop"][0]["command"]
        self.assertFalse(pre_cmd.startswith("./"))
        self.assertFalse(stop_cmd.startswith("./"))

        rules = (PLUGIN_ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8").splitlines()
        self.assertLess(len(rules), 25)

    def test_non_push_command_fast_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, data, err = _run_hook("PreToolUse", _pre_push_payload("git status", tmp))
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "allow")

    def test_clean_temp_repo_allows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo)
            code, data, err = _run_hook("PreToolUse", _pre_push_payload("git push origin main", str(repo)))
            self.assertEqual(code, 0, err)
            self.assertEqual(data, {"decision": "allow"})

    def test_optional_real_repo_allows_readonly(self) -> None:
        if not OPTIONAL_TEST_REPO:
            self.skipTest("GUARDRAILS_TEST_REPO not set")
        repo = Path(OPTIONAL_TEST_REPO)
        if not repo.is_dir():
            self.skipTest(f"GUARDRAILS_TEST_REPO not found: {repo}")
        code, data, err = _run_hook(
            "PreToolUse",
            _pre_push_payload(f'git -C "{repo}" push origin main', str(PLUGIN_ROOT)),
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(data.get("decision"), "allow", f"Unexpected finding on {repo}: {data}")

    def test_personal_email_leak_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo)
            (repo / "contact.html").write_text(
                '<p>Email me at leaked.user@gmail.com or noreply@github.com or test@example.com</p>\n',
                encoding="utf-8",
            )
            _git(repo, "add", "contact.html")
            code, data, err = _run_hook("PreToolUse", _pre_push_payload("git push", str(repo)))
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("leaked.user@gmail.com", data.get("reason", ""))
            self.assertNotIn("noreply@github.com", data.get("reason", ""))
            self.assertNotIn("example.com", data.get("reason", ""))

    def test_public_root_leaks_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo)
            (repo / "resume.pdf").write_bytes(b"%PDF-1.4")
            (repo / "AGENTS.md").write_text("# internal\n", encoding="utf-8")
            (repo / "design-reference").mkdir()
            (repo / "design-reference" / "mock.png").write_bytes(b"img")
            (repo / ".agents").mkdir()
            (repo / ".agents" / "note.md").write_text("note", encoding="utf-8")
            _git(repo, "add", "-A")
            code, data, err = _run_hook("PreToolUse", _pre_push_payload("git push", str(repo)))
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "deny")
            reason = data.get("reason", "")
            self.assertIn("resume.pdf", reason)
            self.assertIn("AGENTS.md", reason)
            self.assertIn("design-reference/mock.png", reason)
            self.assertIn(".agents/note.md", reason)

    def test_broken_local_asset_link_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo)
            (repo / "index.html").write_text(
                '<img src="assets/missing.webp" alt="broken">\n',
                encoding="utf-8",
            )
            _git(repo, "add", "index.html")
            code, data, err = _run_hook("PreToolUse", _pre_push_payload("git push", str(repo)))
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("assets/missing.webp", data.get("reason", ""))

    def test_mirror_drift_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo)
            (repo / "demo" / "standalone.html").write_text(
                "<!doctype html><title>demo</title><p>drifted</p>\n",
                encoding="utf-8",
            )
            _git(repo, "add", "demo/standalone.html")
            code, data, err = _run_hook("PreToolUse", _pre_push_payload("git push", str(repo)))
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("mirror_drift", data.get("reason", ""))

    def test_js_syntax_error_blocked_pre_push_and_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo)
            (repo / "app.js").write_text("function broken( {\n", encoding="utf-8")

            # Stop hook sees dirty file.
            code, stop_data, err = _run_hook("Stop", _stop_payload(str(repo)))
            self.assertEqual(code, 0, err)
            self.assertEqual(stop_data.get("decision"), "continue")
            self.assertIn("app.js", stop_data.get("reason", ""))

            # Pre-push hook sees tracked/staged file.
            _git(repo, "add", "app.js")
            code, push_data, err = _run_hook("PreToolUse", _pre_push_payload("git push", str(repo)))
            self.assertEqual(code, 0, err)
            self.assertEqual(push_data.get("decision"), "deny")
            self.assertIn("app.js", push_data.get("reason", ""))

    def test_py_syntax_error_blocked_on_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo, pages_root=False)
            (repo / "main.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
            code, data, err = _run_hook("Stop", _stop_payload(str(repo)))
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "continue")
            self.assertIn("main.py", data.get("reason", ""))

    def test_stop_guards_prevent_loop_and_skip_non_normal_stops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo, pages_root=False)
            (repo / "main.py").write_text("def broken(:\n    pass\n", encoding="utf-8")

            for name, kwargs in [
                ("continuationActive", {"continuation_active": True}),
                ("USER_CANCELED", {"termination_reason": "USER_CANCELED"}),
                ("fullyIdle false", {"fully_idle": False}),
            ]:
                with self.subTest(name=name):
                    code, data, err = _run_hook("Stop", _stop_payload(str(repo), **kwargs))
                    self.assertEqual(code, 0, err)
                    self.assertEqual(data, {"decision": "allow"})

    def test_dash_c_overrides_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as clean_tmp, tempfile.TemporaryDirectory() as dirty_tmp:
            clean_repo = Path(clean_tmp)
            dirty_repo = Path(dirty_tmp)
            _init_repo(clean_repo)
            _init_repo(dirty_repo)
            (dirty_repo / "leak.pdf").write_bytes(b"%PDF")
            _git(dirty_repo, "add", "leak.pdf")

            code, data, err = _run_hook(
                "PreToolUse",
                _pre_push_payload(f'git -C "{dirty_repo}" push origin main', str(clean_repo)),
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("leak.pdf", data.get("reason", ""))

    def test_docker_silent_rust_uv_sync_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, data, err = _run_hook(
                "PreToolUse",
                _pre_push_payload("docker exec dev bash -lc 'uv sync --frozen'", tmp),
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "deny")
            reason = data.get("reason", "")
            self.assertIn("CARGO_TARGET_DIR", reason)
            self.assertIn("CARGO_INCREMENTAL=0", reason)
            self.assertIn("-v", reason)
            self.assertIn("SQLX_OFFLINE=true", reason)

    def test_docker_uv_sync_with_prebuilt_wheel_skip_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, data, err = _run_hook(
                "PreToolUse",
                _pre_push_payload(
                    "docker exec dev bash -lc 'uv sync --frozen --no-install-package litellm-runtime'",
                    tmp,
                ),
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "allow")

    def test_docker_rust_build_with_hygiene_flags_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, data, err = _run_hook(
                "PreToolUse",
                _pre_push_payload(
                    "docker exec dev bash -lc 'CARGO_TARGET_DIR=/tmp/cargo-target CARGO_INCREMENTAL=0 SQLX_OFFLINE=true uv sync -v --frozen'",
                    tmp,
                ),
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "allow")

    def test_gh_pr_create_issues_only_contributing_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo, pages_root=False)
            (repo / "CONTRIBUTING.md").write_text(
                "# Contributing\n\n## TL;DR\n\n**We accept issues, not pull requests.**\n",
                encoding="utf-8",
            )
            code, data, err = _run_hook(
                "PreToolUse",
                _pre_push_payload('gh pr create --title "fix" --body "test"', str(repo)),
                extra_env={"CAKE_OFFLINE_HOOKS": "1"},
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("pr_policy", data.get("reason", ""))

    def test_gh_pr_create_pr_template_maintainers_only_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo, pages_root=False)
            tpl_dir = repo / ".github"
            tpl_dir.mkdir(exist_ok=True)
            (tpl_dir / "pull_request_template.md").write_text(
                "> **Heads up:** this repository accepts **issues, not pull requests**, "
                "from anyone but the repository maintainers.\n",
                encoding="utf-8",
            )
            code, data, err = _run_hook(
                "PreToolUse",
                _pre_push_payload('gh pr create --title "fix" --body "test"', str(repo)),
                extra_env={"CAKE_OFFLINE_HOOKS": "1"},
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("pull_request_template.md", data.get("reason", ""))

    def test_gh_pr_create_ai_ban_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo, pages_root=False)
            (repo / "CONTRIBUTING.md").write_text(
                "# Contributing\n\nWe do not accept AI-generated pull requests.\n",
                encoding="utf-8",
            )
            code, data, err = _run_hook(
                "PreToolUse",
                _pre_push_payload('gh pr create --title "fix" --body "test"', str(repo)),
                extra_env={"CAKE_OFFLINE_HOOKS": "1"},
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "deny")
            self.assertIn("AI/LLM-generated", data.get("reason", ""))

    def test_gh_pr_create_friendly_repo_and_conditional_rules_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo, pages_root=False)
            (repo / "CONTRIBUTING.md").write_text(
                "# Contributing\n\nWe welcome pull requests of all kinds. "
                "Do not submit pull requests without tests.\n",
                encoding="utf-8",
            )
            tpl_dir = repo / ".github"
            tpl_dir.mkdir(exist_ok=True)
            (tpl_dir / "pull_request_template.md").write_text(
                "<!-- AI agents may write this section. -->\n## Description\n",
                encoding="utf-8",
            )
            code, data, err = _run_hook(
                "PreToolUse",
                _pre_push_payload('gh pr create --title "fix" --body "test"', str(repo)),
                extra_env={"CAKE_OFFLINE_HOOKS": "1"},
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "allow")

    def test_gh_pr_create_disable_check_override_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _init_repo(repo, pages_root=False)
            (repo / "CONTRIBUTING.md").write_text(
                "We accept issues, not pull requests.\n",
                encoding="utf-8",
            )
            (repo / ".guardrails.json").write_text(
                json.dumps({"disable_checks": ["pr_policy"]}),
                encoding="utf-8",
            )
            code, data, err = _run_hook(
                "PreToolUse",
                _pre_push_payload('gh pr create --title "fix" --body "test"', str(repo)),
                extra_env={"CAKE_OFFLINE_HOOKS": "1"},
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "allow")

    def test_gh_repo_fork_escape_hatch_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, data, err = _run_hook(
                "PreToolUse",
                _pre_push_payload("CAKE_ALLOW_NON_PR_FORK=1 gh repo fork modelcontextprotocol/servers", tmp),
                extra_env={"CAKE_OFFLINE_HOOKS": "1"},
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(data.get("decision"), "allow")

    def test_check_repo_policy_cli_local_eligible_and_ineligible(self) -> None:
        cli = PLUGIN_ROOT / "scripts" / "check_repo_policy.py"
        with tempfile.TemporaryDirectory() as good_tmp, tempfile.TemporaryDirectory() as bad_tmp:
            good_repo = Path(good_tmp)
            bad_repo = Path(bad_tmp)
            _init_repo(good_repo, pages_root=False)
            (good_repo / "CONTRIBUTING.md").write_text(
                "We welcome pull requests!\n",
                encoding="utf-8",
            )
            _init_repo(bad_repo, pages_root=False)
            (bad_repo / "CONTRIBUTING.md").write_text(
                "**We accept issues, not pull requests.**\n",
                encoding="utf-8",
            )

            good_proc = subprocess.run(
                ["py", str(cli), str(good_repo), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=10,
                check=False,
            )
            self.assertEqual(good_proc.returncode, 0, good_proc.stderr or good_proc.stdout)
            good_json = json.loads(good_proc.stdout)
            self.assertEqual(good_json.get("verdict"), "eligible")

            bad_proc = subprocess.run(
                ["py", str(cli), str(bad_repo), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=10,
                check=False,
            )
            self.assertEqual(bad_proc.returncode, 2, bad_proc.stderr or bad_proc.stdout)
            bad_json = json.loads(bad_proc.stdout)
            self.assertEqual(bad_json.get("verdict"), "ineligible")
            self.assertTrue(bad_json.get("findings"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

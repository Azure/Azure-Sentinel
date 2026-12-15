from __future__ import annotations

import subprocess
import tempfile
import tomllib
import unittest
import unittest.mock
from pathlib import Path

from solution_manager import __version__
from solution_manager.core.onboarding import (
    AGENT_FILE_REL_PATH,
    PYPROJECT_REL_PATH,
    UPSTREAM_REPO_URL,
    _default_repo_root,
    check_agent_version,
    doctor,
    parse_agent_version,
)


REPO_ROOT = Path(__file__).resolve().parents[3]
UPSTREAM_REMOTES_OUTPUT = (
    "origin\thttps://github.com/someuser/Azure-Sentinel.git (fetch)\n"
    "origin\thttps://github.com/someuser/Azure-Sentinel.git (push)\n"
    "upstream\thttps://github.com/Azure/Azure-Sentinel.git (fetch)\n"
    "upstream\thttps://github.com/Azure/Azure-Sentinel.git (push)\n"
)


class AgentVersionTests(unittest.TestCase):
    def test_agent_markdown_pyproject_and_package_version_stay_in_sync(self) -> None:
        pyproject = tomllib.loads(
            (REPO_ROOT / PYPROJECT_REL_PATH).read_text(encoding="utf-8")
        )
        agent_text = (REPO_ROOT / AGENT_FILE_REL_PATH).read_text(encoding="utf-8")
        agent_version = parse_agent_version(agent_text)

        self.assertEqual(__version__, "1.1.0")
        self.assertEqual(pyproject["project"]["version"], __version__)
        self.assertEqual(agent_version, __version__)

    @unittest.mock.patch("solution_manager.core.onboarding.shutil.which", return_value="git")
    def test_check_agent_version_prefers_official_azure_sentinel_remote_over_fork(
        self, _which: unittest.mock.Mock
    ) -> None:
        def runner(command, **_kwargs):
            if "remote" in command:
                return subprocess.CompletedProcess(command, 0, UPSTREAM_REMOTES_OUTPUT, "")
            if "fetch" in command:
                return subprocess.CompletedProcess(command, 0, "", "")
            if "show" in command and command[-1] == f"FETCH_HEAD:{AGENT_FILE_REL_PATH}":
                return subprocess.CompletedProcess(
                    command, 0, "# XDR Solution Manager\n\n**Version:** `1.2.0`\n", ""
                )
            return subprocess.CompletedProcess(command, 1, "", "not found")

        result = check_agent_version(runner=runner, repo_root=REPO_ROOT)

        self.assertEqual(result["status"], "updateAvailable")
        self.assertTrue(result["updateAvailable"])
        self.assertFalse(result["upToDate"])
        self.assertEqual(result["currentVersion"], __version__)
        self.assertEqual(result["remoteVersion"], "1.2.0")
        self.assertEqual(result["remote"], "upstream")
        self.assertEqual(result["ref"], "upstream/master")
        self.assertTrue(result["fetched"])
        self.assertIn("1.2.0", result["message"])

    @unittest.mock.patch("solution_manager.core.onboarding.shutil.which", return_value="git")
    def test_check_agent_version_without_fetch_reads_remote_tracking_ref(
        self, _which: unittest.mock.Mock
    ) -> None:
        def runner(command, **_kwargs):
            if "remote" in command:
                return subprocess.CompletedProcess(command, 0, UPSTREAM_REMOTES_OUTPUT, "")
            if "show" in command and command[-1] == f"upstream/master:{AGENT_FILE_REL_PATH}":
                return subprocess.CompletedProcess(
                    command, 0, f"# XDR Solution Manager\n\n**Version:** `{__version__}`\n", ""
                )
            return subprocess.CompletedProcess(command, 1, "", "not found")

        result = check_agent_version(fetch=False, runner=runner, repo_root=REPO_ROOT)

        self.assertEqual(result["status"], "upToDate")
        self.assertFalse(result["fetched"])
        self.assertEqual(result["ref"], "upstream/master")

    @unittest.mock.patch("solution_manager.core.onboarding.shutil.which", return_value="git")
    def test_check_agent_version_falls_back_to_official_url_when_only_fork_remote_exists(
        self, _which: unittest.mock.Mock
    ) -> None:
        fork_only = (
            "origin\thttps://github.com/someuser/Azure-Sentinel.git (fetch)\n"
            "origin\thttps://github.com/someuser/Azure-Sentinel.git (push)\n"
            "spoof\thttps://evil-github.com/Azure/Azure-Sentinel.git (fetch)\n"
        )
        seen_commands: list[list[str]] = []

        def runner(command, **_kwargs):
            seen_commands.append(list(command))
            if "remote" in command:
                return subprocess.CompletedProcess(command, 0, fork_only, "")
            if "fetch" in command:
                return subprocess.CompletedProcess(command, 0, "", "")
            if "show" in command and command[-1] == f"FETCH_HEAD:{AGENT_FILE_REL_PATH}":
                return subprocess.CompletedProcess(
                    command,
                    0,
                    f"# XDR Solution Manager\n\n**Version:** `{__version__}`\n",
                    "",
                )
            return subprocess.CompletedProcess(command, 1, "", "not found")

        result = check_agent_version(runner=runner, repo_root=REPO_ROOT)

        self.assertEqual(result["status"], "upToDate")
        self.assertFalse(result["updateAvailable"])
        self.assertTrue(result["upToDate"])
        self.assertEqual(result["remote"], UPSTREAM_REPO_URL)
        self.assertEqual(result["ref"], "Azure/Azure-Sentinel:master")
        fetch_cmds = [cmd for cmd in seen_commands if "fetch" in cmd]
        self.assertEqual(len(fetch_cmds), 1)
        self.assertIn(UPSTREAM_REPO_URL, fetch_cmds[0])

    @unittest.mock.patch("solution_manager.core.onboarding.shutil.which", return_value="git")
    def test_check_agent_version_reports_up_to_date(
        self, _which: unittest.mock.Mock
    ) -> None:
        direct_clone = "origin\thttps://github.com/Azure/Azure-Sentinel.git (fetch)\n"

        def runner(command, **_kwargs):
            if "remote" in command:
                return subprocess.CompletedProcess(command, 0, direct_clone, "")
            if "fetch" in command:
                return subprocess.CompletedProcess(command, 0, "", "")
            if "show" in command and command[-1] == f"FETCH_HEAD:{AGENT_FILE_REL_PATH}":
                return subprocess.CompletedProcess(
                    command,
                    0,
                    f"# XDR Solution Manager\n\n**Version:** `{__version__}`\n",
                    "",
                )
            return subprocess.CompletedProcess(command, 1, "", "not found")

        result = check_agent_version(runner=runner, repo_root=REPO_ROOT)

        self.assertEqual(result["status"], "upToDate")
        self.assertFalse(result["updateAvailable"])
        self.assertTrue(result["upToDate"])
        self.assertEqual(result["remoteVersion"], __version__)
        self.assertEqual(result["remote"], "origin")

    def test_default_repo_root_falls_back_to_cwd_for_non_editable_install(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            fake_site_file = (
                tmp_path
                / "venv"
                / "Lib"
                / "site-packages"
                / "solution_manager"
                / "core"
                / "onboarding.py"
            )
            fake_site_file.parent.mkdir(parents=True, exist_ok=True)
            fake_site_file.write_text("", encoding="utf-8")

            repo_dir = tmp_path / "repo"
            nested_cwd = repo_dir / "Solutions" / "Example"
            nested_cwd.mkdir(parents=True, exist_ok=True)
            (repo_dir / ".git").write_text("gitdir: /fake\n", encoding="utf-8")

            with (
                unittest.mock.patch(
                    "solution_manager.core.onboarding.__file__", str(fake_site_file)
                ),
                unittest.mock.patch(
                    "solution_manager.core.onboarding.Path.cwd", return_value=nested_cwd
                ),
            ):
                self.assertEqual(_default_repo_root(), repo_dir)

    @unittest.mock.patch("solution_manager.core.onboarding.shutil.which", return_value="git")
    def test_check_agent_version_falls_back_to_pyproject_and_reports_ahead(
        self, _which: unittest.mock.Mock
    ) -> None:
        def runner(command, **_kwargs):
            if "remote" in command:
                return subprocess.CompletedProcess(command, 0, UPSTREAM_REMOTES_OUTPUT, "")
            if "fetch" in command:
                return subprocess.CompletedProcess(command, 0, "", "")
            if "show" in command and command[-1].endswith(AGENT_FILE_REL_PATH):
                return subprocess.CompletedProcess(command, 0, "# XDR Solution Manager\n", "")
            if "show" in command and command[-1].endswith(PYPROJECT_REL_PATH):
                return subprocess.CompletedProcess(
                    command, 0, '[project]\nname = "sentinel-xdr-migration"\nversion = "0.1.0"\n', ""
                )
            return subprocess.CompletedProcess(command, 1, "", "not found")

        result = check_agent_version(runner=runner, repo_root=REPO_ROOT)

        self.assertEqual(result["status"], "ahead")
        self.assertFalse(result["updateAvailable"])
        self.assertTrue(result["upToDate"])
        self.assertEqual(result["remoteVersion"], "0.1.0")

    @unittest.mock.patch("solution_manager.core.onboarding.shutil.which", return_value="git")
    def test_check_agent_version_returns_unknown_when_fetch_fails(
        self, _which: unittest.mock.Mock
    ) -> None:
        def runner(command, **_kwargs):
            if "remote" in command:
                return subprocess.CompletedProcess(command, 0, UPSTREAM_REMOTES_OUTPUT, "")
            if "fetch" in command:
                raise subprocess.TimeoutExpired(command, 10)
            return subprocess.CompletedProcess(command, 0, "", "")

        result = check_agent_version(runner=runner, repo_root=REPO_ROOT)

        self.assertEqual(result["status"], "unknown")
        self.assertIsNone(result["upToDate"])
        self.assertIsNone(result["updateAvailable"])
        self.assertFalse(result["fetched"])

    @unittest.mock.patch("solution_manager.core.onboarding.shutil.which", return_value="git")
    def test_check_agent_version_does_not_leak_git_fetch_stderr(
        self, _which: unittest.mock.Mock
    ) -> None:
        secret = "ghp_super_secret_token_value"

        def runner(command, **_kwargs):
            if "remote" in command:
                return subprocess.CompletedProcess(command, 0, UPSTREAM_REMOTES_OUTPUT, "")
            if "fetch" in command:
                return subprocess.CompletedProcess(
                    command,
                    128,
                    "",
                    f"fatal: Authentication failed for 'https://{secret}@github.com/org/repo.git/'",
                )
            return subprocess.CompletedProcess(command, 0, "", "")

        result = check_agent_version(runner=runner, repo_root=REPO_ROOT)

        self.assertEqual(result["status"], "unknown")
        self.assertFalse(result["fetched"])
        self.assertNotIn(secret, result["detail"])
        self.assertNotIn(secret, result["message"])

    @unittest.mock.patch("solution_manager.core.onboarding.shutil.which", return_value="git")
    def test_check_agent_version_runs_git_non_interactively(
        self, _which: unittest.mock.Mock
    ) -> None:
        seen_kwargs: list[dict[str, object]] = []

        def runner(command, **kwargs):
            seen_kwargs.append(kwargs)
            if "remote" in command:
                return subprocess.CompletedProcess(command, 0, UPSTREAM_REMOTES_OUTPUT, "")
            if "fetch" in command:
                return subprocess.CompletedProcess(command, 0, "", "")
            if "show" in command:
                return subprocess.CompletedProcess(
                    command,
                    0,
                    f"# XDR Solution Manager\n\n**Version:** `{__version__}`\n",
                    "",
                )
            return subprocess.CompletedProcess(command, 1, "", "not found")

        result = check_agent_version(runner=runner, repo_root=REPO_ROOT)

        self.assertEqual(result["status"], "upToDate")
        self.assertGreaterEqual(len(seen_kwargs), 3)
        for kwargs in seen_kwargs:
            self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")

    def test_check_agent_version_rejects_invalid_git_ref_inputs(self) -> None:
        with self.assertRaises(ValueError):
            check_agent_version(remote="--upload-pack=evil")
        with self.assertRaises(ValueError):
            check_agent_version(branch="../master")

    @unittest.mock.patch(
        "solution_manager.core.onboarding.shutil.which",
        side_effect=lambda name: name,
    )
    def test_doctor_includes_agent_version_and_action_when_outdated(
        self, _which: unittest.mock.Mock
    ) -> None:
        def runner(command, **_kwargs):
            if command[0] == "git" and "remote" in command:
                return subprocess.CompletedProcess(command, 0, UPSTREAM_REMOTES_OUTPUT, "")
            if command[0] == "git" and "fetch" in command:
                return subprocess.CompletedProcess(command, 0, "", "")
            if command[0] == "git" and "show" in command:
                return subprocess.CompletedProcess(
                    command, 0, "# XDR Solution Manager\n\n**Version:** `2.0.0`\n", ""
                )
            return subprocess.CompletedProcess(command, 0, "", "")

        with tempfile.TemporaryDirectory() as tmp:
            result = doctor(
                state_dir=Path(tmp),
                runner=runner,
                environment={},
                check_version=True,
            )

        self.assertEqual(result["toolVersion"], __version__)
        self.assertEqual(result["agentVersion"]["status"], "updateAvailable")
        self.assertEqual(result["agentVersion"]["remoteVersion"], "2.0.0")
        self.assertTrue(
            any("2.0.0" in action for action in result["recommendedActions"])
        )


if __name__ == "__main__":
    unittest.main()

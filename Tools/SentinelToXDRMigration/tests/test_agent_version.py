from __future__ import annotations

import subprocess
from subprocess import CompletedProcess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from solution_manager import __version__
from solution_manager.core.onboarding import (
    AGENT_FILE_REL_PATH,
    PYPROJECT_REL_PATH,
    check_agent_version,
    doctor,
    parse_agent_version,
)


REPO_ROOT = Path(__file__).resolve().parents[3]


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

    @mock.patch("solution_manager.core.onboarding.shutil.which", return_value="git")
    def test_check_agent_version_reports_update_available(self, _which: mock.Mock) -> None:
        def runner(command, **_kwargs):
            if "fetch" in command:
                return CompletedProcess(command, 0, "", "")
            if "show" in command and command[-1].endswith(AGENT_FILE_REL_PATH):
                return CompletedProcess(
                    command, 0, "# XDR Solution Manager\n\n**Version:** `1.2.0`\n", ""
                )
            return CompletedProcess(command, 1, "", "not found")

        result = check_agent_version(runner=runner, repo_root=REPO_ROOT)

        self.assertEqual(result["status"], "updateAvailable")
        self.assertTrue(result["updateAvailable"])
        self.assertFalse(result["upToDate"])
        self.assertEqual(result["currentVersion"], __version__)
        self.assertEqual(result["remoteVersion"], "1.2.0")
        self.assertEqual(result["ref"], "origin/master")
        self.assertTrue(result["fetched"])
        self.assertIn("1.2.0", result["message"])

    @mock.patch("solution_manager.core.onboarding.shutil.which", return_value="git")
    def test_check_agent_version_reports_up_to_date(self, _which: mock.Mock) -> None:
        def runner(command, **_kwargs):
            if "fetch" in command:
                return CompletedProcess(command, 0, "", "")
            if "show" in command and command[-1].endswith(AGENT_FILE_REL_PATH):
                return CompletedProcess(
                    command,
                    0,
                    f"# XDR Solution Manager\n\n**Version:** `{__version__}`\n",
                    "",
                )
            return CompletedProcess(command, 1, "", "not found")

        result = check_agent_version(runner=runner, repo_root=REPO_ROOT)

        self.assertEqual(result["status"], "upToDate")
        self.assertFalse(result["updateAvailable"])
        self.assertTrue(result["upToDate"])
        self.assertEqual(result["remoteVersion"], __version__)

    @mock.patch("solution_manager.core.onboarding.shutil.which", return_value="git")
    def test_check_agent_version_falls_back_to_pyproject_and_reports_ahead(
        self, _which: mock.Mock
    ) -> None:
        def runner(command, **_kwargs):
            if "fetch" in command:
                return CompletedProcess(command, 0, "", "")
            if "show" in command and command[-1].endswith(AGENT_FILE_REL_PATH):
                return CompletedProcess(command, 0, "# XDR Solution Manager\n", "")
            if "show" in command and command[-1].endswith(PYPROJECT_REL_PATH):
                return CompletedProcess(
                    command, 0, '[project]\nname = "sentinel-xdr-migration"\nversion = "0.1.0"\n', ""
                )
            return CompletedProcess(command, 1, "", "not found")

        result = check_agent_version(runner=runner, repo_root=REPO_ROOT)

        self.assertEqual(result["status"], "ahead")
        self.assertFalse(result["updateAvailable"])
        self.assertTrue(result["upToDate"])
        self.assertEqual(result["remoteVersion"], "0.1.0")

    @mock.patch("solution_manager.core.onboarding.shutil.which", return_value="git")
    def test_check_agent_version_returns_unknown_when_fetch_fails(
        self, _which: mock.Mock
    ) -> None:
        def runner(command, **_kwargs):
            if "fetch" in command:
                raise subprocess.TimeoutExpired(command, 10)
            return CompletedProcess(command, 0, "", "")

        result = check_agent_version(runner=runner, repo_root=REPO_ROOT)

        self.assertEqual(result["status"], "unknown")
        self.assertIsNone(result["upToDate"])
        self.assertIsNone(result["updateAvailable"])
        self.assertFalse(result["fetched"])

    @mock.patch("solution_manager.core.onboarding.shutil.which", return_value="git")
    def test_check_agent_version_does_not_leak_git_fetch_stderr(
        self, _which: mock.Mock
    ) -> None:
        secret = "ghp_super_secret_token_value"

        def runner(command, **_kwargs):
            if "fetch" in command:
                return CompletedProcess(
                    command,
                    128,
                    "",
                    f"fatal: Authentication failed for 'https://{secret}@github.com/org/repo.git/'",
                )
            return CompletedProcess(command, 0, "", "")

        result = check_agent_version(runner=runner, repo_root=REPO_ROOT)

        self.assertEqual(result["status"], "unknown")
        self.assertFalse(result["fetched"])
        self.assertNotIn(secret, result["detail"])
        self.assertNotIn(secret, result["message"])

    def test_check_agent_version_rejects_invalid_git_ref_inputs(self) -> None:
        with self.assertRaises(ValueError):
            check_agent_version(remote="--upload-pack=evil")
        with self.assertRaises(ValueError):
            check_agent_version(branch="../master")

    @mock.patch(
        "solution_manager.core.onboarding.shutil.which",
        side_effect=lambda name: name,
    )
    def test_doctor_includes_agent_version_and_action_when_outdated(
        self, _which: mock.Mock
    ) -> None:
        def runner(command, **_kwargs):
            if command[0] == "git" and "fetch" in command:
                return CompletedProcess(command, 0, "", "")
            if command[0] == "git" and "show" in command:
                return CompletedProcess(
                    command, 0, "# XDR Solution Manager\n\n**Version:** `2.0.0`\n", ""
                )
            return CompletedProcess(command, 0, "", "")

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

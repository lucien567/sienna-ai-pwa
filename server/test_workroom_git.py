import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from server.workroom_git import _git, _github_auth_error, _private_path, _push_args


class WorkroomGitAuthTest(unittest.TestCase):
    def test_git_push_uses_gh_credential_helper_without_global_setup(self):
        args = _push_args("origin", "refs/heads/task")
        self.assertIn("credential.helper=!gh auth git-credential", args)
        self.assertIn("push", args)

    def test_git_subprocess_receives_only_configured_gh_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            gh_config = Path(directory) / "gh"
            gh_config.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=directory, check=True)
            with patch.dict(os.environ, {"GH_CONFIG_DIR": str(gh_config), "PRIVATE_TEST_SECRET": "hidden"}):
                with patch("server.workroom_git.subprocess.run") as run:
                    run.return_value.returncode = 0
                    run.return_value.stdout = b""
                    _git(Path(directory), "status")
            environment = run.call_args.kwargs["env"]
        self.assertEqual(environment["GH_CONFIG_DIR"], str(gh_config))
        self.assertNotIn("PRIVATE_TEST_SECRET", environment)

    def test_missing_github_authorization_has_termux_relogin_instructions(self):
        error = _github_auth_error()
        self.assertIn("gh auth login --hostname github.com --web", error.detail)
        self.assertNotIn("token", error.detail.lower())

    def test_nested_bare_repository_is_private(self):
        self.assertTrue(_private_path("projects/sienna-ai-pwa.git/config"))
        self.assertTrue(_private_path("projects/sienna-ai-pwa.git/objects/pack/fixture.pack"))
        self.assertFalse(_private_path("server/workroom_git.py"))

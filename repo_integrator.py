"""Push accepted tests to a new branch of a git repository.

For an https REPO_URL, GITHUB_TOKEN is sent as an HTTP header through git's
environment-based config (GIT_CONFIG_COUNT), so the token is not part of
the clone URL, the command line, or git's error messages. A local path or
file:// URL needs no token. No pull request is opened.
"""
import base64
import os
import shutil
import tempfile
import time

from git import Repo


def _auth_env(repo_url):
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if not repo_url.startswith("https://"):
        return {}
    if not token:
        raise ValueError("GITHUB_TOKEN is required to push to an https repository")
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraHeader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        "GIT_TERMINAL_PROMPT": "0",
    }


def integrate_with_repo(repo_url, files_to_add, message="Add generated Playwright tests"):
    """Clone repo_url, write files_to_add on a new branch, commit and push it.

    Args:
        repo_url: https URL, file:// URL or local path of the target repository.
        files_to_add: dict of relative path to file content.

    Returns:
        The name of the pushed branch.
    """
    if not repo_url or not files_to_add:
        raise ValueError("A repository URL and at least one file are required")
    env = {**os.environ, **_auth_env(repo_url)}
    workdir = tempfile.mkdtemp(prefix="ai-test-gen-")
    try:
        repo = Repo.clone_from(repo_url, workdir, env=env)
        branch = f"auto-generated-tests-{int(time.time())}"
        repo.create_head(branch).checkout()
        for rel_path, content in files_to_add.items():
            full_path = os.path.join(workdir, rel_path)
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, "w", encoding="utf-8") as handle:
                handle.write(content)
        repo.index.add(list(files_to_add))
        repo.index.commit(message)
        with repo.git.custom_environment(**_auth_env(repo_url)):
            repo.remote("origin").push(refspec=f"{branch}:{branch}").raise_if_error()
        return branch
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

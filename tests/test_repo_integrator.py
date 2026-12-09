# pylint: disable=redefined-outer-name,unused-argument,use-implicit-booleaness-not-comparison
import subprocess

import pytest
from git import Repo

from repo_integrator import _auth_env, integrate_with_repo


@pytest.fixture()
def bare_repo(tmp_path):
    seed = tmp_path / "seed"
    repo = Repo.init(seed, initial_branch="main")
    (seed / "README.md").write_text("target\n")
    repo.index.add(["README.md"])
    repo.index.commit("init")
    bare = tmp_path / "target.git"
    subprocess.run(["git", "clone", "--bare", str(seed), str(bare)], check=True,
                   capture_output=True)
    return bare


def test_pushes_files_to_a_new_branch(bare_repo):
    files = {"pages/home.page.ts": "export class HomePage {}\n",
             "tests/home.spec.ts": "// test\n"}
    branch = integrate_with_repo(str(bare_repo), files)
    assert branch.startswith("auto-generated-tests-")
    listing = subprocess.run(["git", "--git-dir", str(bare_repo), "ls-tree", "-r", "--name-only",
                              branch], check=True, capture_output=True, text=True).stdout.split()
    assert listing == ["README.md", "pages/home.page.ts", "tests/home.spec.ts"]


def test_https_needs_a_token_and_keeps_it_out_of_the_url(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    with pytest.raises(ValueError, match="GITHUB_TOKEN"):
        _auth_env("https://github.com/o/r.git")
    monkeypatch.setenv("GITHUB_TOKEN", "secret-token")
    env = _auth_env("https://github.com/o/r.git")
    assert env["GIT_CONFIG_KEY_0"] == "http.extraHeader"
    assert env["GIT_CONFIG_VALUE_0"].startswith("Authorization: Basic ")
    assert "secret-token" not in env["GIT_CONFIG_VALUE_0"]
    assert _auth_env("/local/path.git") == {}


def test_nothing_to_push_is_an_error():
    with pytest.raises(ValueError):
        integrate_with_repo("/tmp/x.git", {})

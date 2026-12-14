"""scripts/set_version.py: a tagged release build writes the tag's version into the package."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import set_version  # noqa: E402


def make_repo(tmp_path, init='__version__ = "0.1.11"\n', pyproject='[project]\nname = "lck"\nversion = "0.1.11"\n'):
    (tmp_path / "lck").mkdir()
    (tmp_path / "lck" / "__init__.py").write_text('"""doc"""\n\n' + init + 'DOCS_URL = "x"\n')
    (tmp_path / "pyproject.toml").write_text(pyproject + 'requires-python = ">=3.10"\n')
    return tmp_path


def test_writes_tag_version_into_both_files(tmp_path):
    repo = make_repo(tmp_path)
    set_version.set_version("v0.1.12", repo)
    assert '__version__ = "0.1.12"' in (repo / "lck" / "__init__.py").read_text()
    text = (repo / "pyproject.toml").read_text()
    assert 'version = "0.1.12"' in text and 'requires-python = ">=3.10"' in text


def test_accepts_version_without_v(tmp_path):
    repo = make_repo(tmp_path)
    set_version.set_version("0.2.0", repo)
    assert '__version__ = "0.2.0"' in (repo / "lck" / "__init__.py").read_text()


def test_rejects_a_tag_that_is_not_a_version(tmp_path):
    repo = make_repo(tmp_path)
    with pytest.raises(SystemExit):
        set_version.set_version("windows-mac", repo)


@pytest.mark.parametrize("which", ["init", "pyproject"])
def test_fails_loudly_when_a_file_has_no_version_line(tmp_path, which):
    repo = make_repo(tmp_path, **{which: ""})
    with pytest.raises(SystemExit):
        set_version.set_version("v0.1.12", repo)


def test_runs_as_a_script(tmp_path):
    repo = make_repo(tmp_path)
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "set_version.py"), "v0.1.12", str(repo)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert '__version__ = "0.1.12"' in (repo / "lck" / "__init__.py").read_text()


def test_repo_files_hold_a_version_line_it_can_replace():
    # The real files must keep the lines the release build rewrites.
    assert set_version.INIT_RE.search((ROOT / "lck" / "__init__.py").read_text())
    assert set_version.PYPROJECT_RE.search((ROOT / "pyproject.toml").read_text())

import pytest

from repo_agent import dispatch
from repo_tools import RepoInspector


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "api.py").write_text(
        'from .validation import validate\n\ndef endpoint():\n    return validate("x")\n',
        encoding="utf-8",
    )
    (tmp_path / "app" / "validation.py").write_text(
        "def validate(value):\n    return bool(value)\n", encoding="utf-8"
    )
    (tmp_path / "README.md").write_text("This project has an endpoint\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=123")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "secrets.py").write_text("secret = 123")
    (tmp_path / "notes.txt").write_text("private text")
    return RepoInspector(tmp_path)


def test_list_allowed(repo):
    files = repo.list_files()
    assert files == ["README.md", "app/__init__.py", "app/api.py", "app/validation.py"]


def test_read_numbered_lines(repo):
    page = repo.read_file("app/api.py", 2, 2)
    assert page["lines"][1] == {"line": 3, "text": "def endpoint():"}


def test_reject_parent_traversal(repo):
    with pytest.raises(ValueError):
        repo.read_file("../private.py")


def test_reject_absolute_path(repo):
    with pytest.raises(ValueError):
        repo.read_file("/etc/passwd")


def test_reject_secret_and_nonallowlisted(repo):
    for name in (".env", "notes.txt", ".venv/secrets.py"):
        with pytest.raises(ValueError):
            repo.read_file(name)


def test_search_cites_line(repo):
    found = repo.search_code("VALIDATE")
    assert any(x["path"] == "app/api.py" and x["line"] == 1 for x in found["matches"])


def test_search_min_query_length(repo):
    with pytest.raises(ValueError):
        repo.search_code("x")


def test_local_relative_dependency(repo):
    data = repo.dependencies("app/api.py")
    assert data["imports"][0]["resolved_module"] == "app.validation"
    assert data["imports"][0]["local"] is True
    assert any(s["name"] == "endpoint" for s in data["symbols"])


def test_static_analysis_does_not_run_code(repo):
    (repo.root / "app" / "boom.py").write_text('raise RuntimeError("executed")\nimport os\n')
    data = repo.dependencies("app/boom.py")
    assert data["imports"][0]["module"] == "os"


def test_reject_symlink_file(repo, tmp_path):
    (repo.root / "app" / "linked.py").symlink_to(repo.root / "app" / "api.py")
    assert "app/linked.py" not in repo.list_files()
    with pytest.raises(ValueError):
        repo.read_file("app/linked.py")


def test_reject_symlink_directory(repo, tmp_path):
    (repo.root / "linked").symlink_to(repo.root / "app", target_is_directory=True)
    assert all(not x.startswith("linked/") for x in repo.list_files())
    with pytest.raises(ValueError):
        repo.read_file("linked/api.py")


def test_bounded_read(repo):
    with pytest.raises(ValueError):
        repo.read_file("app/api.py", 1, 101)


def test_dispatch_reject_extra_arguments(repo):
    inspected = set()
    result = dispatch(
        repo,
        "read_source",
        {"path": "app/api.py", "start_line": 1, "max_lines": 10, "user_id": "root"},
        inspected,
    )
    assert result == {"error": "invalid_tool_arguments"}
    assert inspected == set()


def test_dispatch_tracks_inspection(repo):
    inspected = set()
    result = dispatch(repo, "analyze_dependencies", {"path": "app/api.py"}, inspected)
    assert result["path"] == "app/api.py"
    assert inspected == {"app/api.py"}


def test_dispatch_reject_unknown_tool(repo):
    assert dispatch(repo, "run_shell", {}, set()) == {"error": "invalid_tool_arguments"}


def test_syntax_error_is_reported(repo):
    (repo.root / "app" / "broken.py").write_text("def bad(:\n")
    assert "parse_error" in repo.dependencies("app/broken.py")

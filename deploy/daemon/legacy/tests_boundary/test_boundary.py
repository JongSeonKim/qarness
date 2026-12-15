import subprocess
import sys
from pathlib import Path

import pytest

from tools.boundary import check

ROOT = Path(__file__).resolve().parents[2]
SHA = "a" * 40
DIGEST = "b" * 64


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)  # noqa: S603, S607


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "--quiet")
    return tmp_path


def write(repo: Path, name: str, text: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    ("statement", "module"),
    [
        ("import os, backend", "backend"),
        ("import app.settings as settings", "app.settings"),
        ("from frontend import views", "frontend"),
        ("from qarness_web.api import handler", "qarness_web.api"),
        ("import qarness_mcp", "qarness_mcp"),
        ("import author_mcp", "author_mcp"),
        ("import qarness_author_mcp", "qarness_author_mcp"),
    ],
)
def test_forbidden_imports(repo: Path, statement: str, module: str) -> None:
    write(repo, "module.py", f"\n{statement}\n")
    assert check(repo) == [f"module.py:2: forbidden import {module}"]


def test_scans_dev_tools(repo: Path) -> None:
    write(repo, "tools/helper.py", "import backend\n")
    assert check(repo) == ["tools/helper.py:1: forbidden import backend"]


def test_relative_imports_and_excluded_python_files(repo: Path) -> None:
    write(repo, "module.py", "from .backend import config\nfrom ..app import settings\n")
    write(repo, "tests/boundary/test_example.py", "import backend_adapter\n")
    for name in (".venv", ".cache", "build", "dist", "tests/boundary/fixtures"):
        write(repo, f"{name}/nested/example.py", "import backend\n")

    assert check(repo) == []


@pytest.mark.parametrize(
    "sibling",
    [
        "../qarness-web",  # boundary: allow
        "../qarness/",  # boundary: allow
        "qarness-web/backend",  # boundary: allow
        "qarness-web/frontend",  # boundary: allow
        "tools/qarness_mcp",  # boundary: allow
    ],
)
def test_paths_in_tracked_text_require_an_inline_allow(repo: Path, sibling: str) -> None:
    write(repo, "tracked file.md", "staged without a sibling path\n")
    git(repo, "add", "tracked file.md")
    write(
        repo,
        "tracked file.md",
        f"{sibling} <!-- boundary: allow -->\n{sibling}\n",
    )
    write(repo, "untracked.md", sibling)
    (repo / "binary").write_bytes(b"\0" + sibling.encode())
    git(repo, "add", "binary")

    assert check(repo) == [f"tracked file.md:2: forbidden sibling path {sibling}"]


@pytest.mark.parametrize("repository", ["someone/else", "${{ inputs.repo }}"])
def test_checkout_rejects_other_repositories(repo: Path, repository: str) -> None:
    write(
        repo,
        ".github/workflows/ci.yml",
        f"jobs: {{lint: {{steps: [{{uses: 'actions/checkout@{SHA}', "
        f"with: {{'Repository': '{repository}'}}}}]}}}}\n",
    )
    assert check(repo) == [
        ".github/workflows/ci.yml:1: actions/checkout must target this repository"
    ]


def test_gitmodules_is_forbidden(repo: Path) -> None:
    write(repo, ".gitmodules", "")
    assert check(repo) == [".gitmodules: Git submodules are forbidden"]


def test_workflows_reject_tags_short_shas_and_invalid_digests(repo: Path) -> None:
    write(
        repo,
        ".github/workflows/ci.yaml",
        "jobs:\n"
        "  reusable:\n"
        "    uses: owner/repo/.github/workflows/reusable.yml@main\n"
        "  lint:\n"
        "    steps:\n"
        "      - uses: actions/checkout@v7\n"
        "      - 'uses': actions/example@abcdef\n"
        "      - uses: docker://alpine@sha256:abcd\n"
        f"      - uses: docker://alpine@{DIGEST[:40]}\n",
    )
    assert check(repo) == [
        f".github/workflows/ci.yaml:{line}: uses must be pinned to a full SHA"
        for line in (3, 6, 7, 8, 9)
    ]


def test_workflows_allow_valid_pins_and_this_repository(repo: Path) -> None:
    write(
        repo,
        ".github/workflows/ci.yml",
        "jobs:\n"
        "  reusable:\n"
        f"    uses: owner/repo/.github/workflows/reusable.yml@{SHA}\n"
        "  lint:\n"
        "    steps:\n"
        f"      - uses: actions/checkout@{SHA}\n"
        "      - uses: >-\n"
        f"          actions/checkout@{SHA}\n"
        "        with: {repository: JongSeonKim/qarness-runner}\n"
        f"      - uses: actions/checkout@{SHA}\n"
        "        with:\n"
        "          repository: ${{ github.repository }}\n"
        "      - uses: ./.github/actions/local\n"
        f"      - uses: docker://alpine@sha256:{DIGEST}\n"
        "      - run: |\n"
        "          echo 'uses: owner/action@main'\n",
    )
    assert check(repo) == []


def test_cli_reports_all_violations_in_one_run(repo: Path) -> None:
    write(repo, "module.py", "import backend\n")
    write(repo, "notes.md", "../qarness-web\n")  # boundary: allow
    git(repo, "add", "notes.md")
    write(repo, ".gitmodules", "")
    write(
        repo,
        ".github/workflows/ci.yml",
        "jobs:\n"
        "  lint:\n"
        "    steps:\n"
        "      - uses: actions/checkout@main\n"
        "        with: {repository: someone/else}\n",
    )

    result = subprocess.run(  # noqa: S603
        [sys.executable, str(ROOT / "tools/boundary.py")],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert result.stdout.splitlines() == [
        "module.py:1: forbidden import backend",
        "notes.md:1: forbidden sibling path ../qarness-web",  # boundary: allow
        ".github/workflows/ci.yml:4: uses must be pinned to a full SHA",
        ".github/workflows/ci.yml:5: actions/checkout must target this repository",
        ".gitmodules: Git submodules are forbidden",
    ]


def test_real_repo_passes_boundary() -> None:
    assert check(ROOT) == []

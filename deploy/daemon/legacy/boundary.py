"""Check this repository's source and CI boundaries."""

import argparse
import ast
import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

FORBIDDEN_IMPORTS = frozenset(
    {"backend", "app", "frontend", "qarness_web", "qarness_mcp", "author_mcp", "qarness_author_mcp"}
)
FORBIDDEN_PATHS = (
    "../qarness-web",  # boundary: allow
    "../qarness/",  # boundary: allow
    "qarness-web/backend",  # boundary: allow
    "qarness-web/frontend",  # boundary: allow
    "tools/qarness_mcp",  # boundary: allow
)
PYTHON_EXCLUDED_DIRS = frozenset({".git", ".venv", ".cache", "build", "dist"})
INLINE_ALLOW = re.compile(r"\bboundary: allow(?=\s|-->|$)")
ACTION_PIN = re.compile(r"[^@\s]+@[0-9a-fA-F]{40}")
DOCKER_PIN = re.compile(r"docker://[^@\s]+@sha256:[0-9a-f]{64}")
THIS_REPO = "jongseonkim/qarness-runner"
THIS_REPO_EXPRESSION = re.compile(r"\$\{\{\s*github\.repository\s*\}\}", re.IGNORECASE)


def absolute_imports(tree: ast.AST) -> Iterator[tuple[str, int]]:
    """Yield absolute import names and source line numbers."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module, node.lineno


def _python_violations(root: Path) -> Iterator[str]:
    skipped = {root / ".plans", root / "tests/boundary/fixtures"}
    for directory, subdirs, files in root.walk():
        subdirs[:] = sorted(
            name
            for name in subdirs
            if name not in PYTHON_EXCLUDED_DIRS and directory / name not in skipped
        )
        for name in sorted(files):
            path = directory / name
            if path.suffix != ".py" or path.is_symlink():
                continue
            relative = path.relative_to(root)
            try:
                tree = ast.parse(path.read_bytes(), filename=str(relative))
            except SyntaxError as error:
                yield f"{relative}:{error.lineno or 1}: could not parse Python"
                continue
            for module, lineno in absolute_imports(tree):
                if module.partition(".")[0] in FORBIDDEN_IMPORTS:
                    yield f"{relative}:{lineno}: forbidden import {module}"


def _tracked_path_violations(root: Path) -> Iterator[str]:
    result = subprocess.run(
        ["git", "ls-files", "-z"],  # noqa: S607
        cwd=root,
        capture_output=True,
        check=True,
    )
    for name in dict.fromkeys(result.stdout.split(b"\0")[:-1]):
        relative = Path(os.fsdecode(name))
        path = root / relative
        if not path.parent.resolve().is_relative_to(root):
            continue
        if path.is_symlink():
            content = os.fsencode(path.readlink())
        elif path.is_file():
            content = path.read_bytes()
        else:
            continue
        if b"\0" in content:
            continue
        for lineno, line in enumerate(content.decode(errors="surrogateescape").splitlines(), 1):
            if INLINE_ALLOW.search(line):
                continue
            for fragment in FORBIDDEN_PATHS:
                if fragment in line:
                    yield f"{relative}:{lineno}: forbidden sibling path {fragment}"


def _fields(node: Node | None) -> dict[str, Node]:
    if isinstance(node, MappingNode):
        return {
            key.value.lower(): value for key, value in node.value if isinstance(key, ScalarNode)
        }
    return {}


def _workflow_uses(document: Node | None) -> Iterator[dict[str, Node]]:
    for job in _fields(_fields(document).get("jobs")).values():
        fields = _fields(job)
        if "uses" in fields:
            yield fields
        steps = fields.get("steps")
        if isinstance(steps, SequenceNode):
            for step in steps.value:
                fields = _fields(step)
                if "uses" in fields:
                    yield fields


def _is_pinned(reference: str) -> bool:
    if reference.startswith("./"):
        return True
    if reference.startswith("docker://"):
        return DOCKER_PIN.fullmatch(reference) is not None
    return ACTION_PIN.fullmatch(reference) is not None


def _workflow_violations(root: Path) -> Iterator[str]:
    workflows = root / ".github/workflows"
    if workflows.is_symlink() or workflows.parent.is_symlink() or not workflows.is_dir():
        return
    for path in sorted(workflows.iterdir()):
        if path.suffix not in {".yml", ".yaml"} or path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(root)
        try:
            document = yaml.compose(path.read_bytes(), Loader=yaml.SafeLoader)
        except yaml.YAMLError:
            yield f"{relative}: could not parse workflow YAML"
            continue
        for fields in _workflow_uses(document):
            uses = fields["uses"]
            reference = uses.value if isinstance(uses, ScalarNode) else ""
            if not _is_pinned(reference):
                yield f"{relative}:{uses.start_mark.line + 1}: uses must be pinned to a full SHA"
            if reference.partition("@")[0].lower() != "actions/checkout":
                continue
            repository = _fields(fields.get("with")).get("repository")
            if repository is None:
                continue
            target = repository.value if isinstance(repository, ScalarNode) else ""
            if target.lower() != THIS_REPO and not THIS_REPO_EXPRESSION.fullmatch(target):
                yield (
                    f"{relative}:{repository.start_mark.line + 1}: "
                    "actions/checkout must target this repository"
                )


def check(root: Path) -> list[str]:
    """Return all boundary violations in a working tree."""
    root = root.resolve()
    violations = [
        *_python_violations(root),
        *_tracked_path_violations(root),
        *_workflow_violations(root),
    ]
    gitmodules = root / ".gitmodules"
    if gitmodules.exists() or gitmodules.is_symlink():
        violations.append(".gitmodules: Git submodules are forbidden")
    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?", default=Path.cwd())
    root = parser.parse_args().root
    try:
        violations = check(root)
    except subprocess.CalledProcessError:
        parser.exit(1, "boundary: could not list tracked files with Git\n")
    except OSError as error:
        parser.exit(1, f"boundary: {error}\n")

    if violations:
        for violation in violations:
            print(violation)
        return 1
    print("Repository boundary check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

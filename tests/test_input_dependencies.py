"""Each input's dependency tree matches its imports and inherits from cats."""
import ast
import os
import re
import sys
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
INPUTS = REPO / "data" / "inputs"
INPUT_DIRS = sorted(p for p in INPUTS.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))

SKIP_DIRS = {".cache", ".local", ".terraform", ".terraform-data", ".venv", "__pycache__"}
HOST_MODULES = {"cats", "data", "flexo_deploy"}


def _toml(path: Path) -> dict:
    assert path.is_file(), f"missing {path.relative_to(REPO)}"
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _name(requirement: str) -> str:
    raw = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement).group(1)
    return re.sub(r"[-_.]+", "-", raw).lower()


def _locked(path: Path) -> dict[str, str]:
    return {_name(p["name"]): p["version"] for p in _toml(path).get("package", [])}


def _imports(root: Path) -> set[str]:
    sources = []
    for directory, dirs, files in os.walk(root):
        here = Path(directory)
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not (here == root and d == "data")]
        sources += [here / f for f in files if f.endswith(".py")]
    local = {p.stem for p in sources} | {d for p in sources for d in p.relative_to(root).parts[:-1]}
    found = set()
    for path in sources:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                found.add(node.module.split(".")[0])
    third_party = found - sys.stdlib_module_names - HOST_MODULES - local
    return {_name(m) for m in third_party}


def _declared(root: Path) -> dict[str, str]:
    return {_name(r): r for r in _toml(root / "pyproject.toml")["project"]["dependencies"]}


ROOT_DEPS = {_name(r): r for r in _toml(REPO / "pyproject.toml")["project"]["dependencies"]}
ROOT_LOCK = _locked(REPO / "uv.lock")
each_input = pytest.mark.parametrize("root", INPUT_DIRS, ids=lambda p: p.name)


def test_inputs_exist():
    assert INPUT_DIRS


@each_input
def test_declared_dependencies_match_direct_imports(root):
    assert set(_declared(root)) == _imports(root)


@each_input
def test_inherited_constraints_match_root_manifest(root):
    declared = _declared(root)
    tool = _toml(root / "pyproject.toml")["tool"]
    inherited = sorted(set(declared) & set(ROOT_DEPS))
    assert sorted(tool["cats-input"]["inherited"]) == inherited
    assert tool["cats-input"]["packaging"] == "planned"
    for name in inherited:
        assert declared[name] == ROOT_DEPS[name]
    assert sorted(tool["uv"].get("constraint-dependencies", [])) == sorted(
        f"{name}=={ROOT_LOCK[name]}" for name in inherited
    )


@each_input
def test_lock_covers_dependencies_and_keeps_inherited_versions(root):
    locked = _locked(root / "uv.lock")
    declared = _declared(root)
    assert set(declared) <= set(locked)
    for name in set(declared) & set(ROOT_DEPS):
        assert locked[name] == ROOT_LOCK[name]


def test_root_inputs_group_covers_its_members():
    root = _toml(REPO / "pyproject.toml")
    members = root["dependency-groups"]["inputs"]
    sources = root["tool"]["uv"]["sources"]
    assert members
    for member in members:
        path = REPO / sources[member]["path"]
        assert _toml(path / "pyproject.toml")["project"]["name"] == member
        assert set(_declared(path)) <= set(ROOT_LOCK)

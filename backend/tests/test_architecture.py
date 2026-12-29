"""Keep framework imports out of the extracted backend layers."""

import ast
from importlib.util import resolve_name
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LAYERS = ("entities", "core", "services", "runtime", "repositories", "integrations", "infrastructure")


def imports(path: Path):
    package = ".".join(path.parent.relative_to(ROOT).parts)
    for node in ast.walk(ast.parse(path.read_bytes())):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            yield from (f"{module}.{alias.name}" for alias in node.names)


@pytest.mark.parametrize("layer", LAYERS)
def test_layers_do_not_import_api(layer):
    forbidden = ("fastapi", "starlette", "app.api", "app.main", "app.bootstrap", "app.container")
    violations = [
        (str(path.relative_to(ROOT)), name)
        for path in (ROOT / "app" / layer).rglob("*.py")
        for name in imports(path)
        if any(name == prefix or name.startswith(prefix + ".") for prefix in forbidden)
    ]
    assert violations == []

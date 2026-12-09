"""Generate docs/reference.md: every module, class and function with its parameters and docstring.

Run after changing code so the reference stays in step:

    python scripts/gen_reference.py

It reads the source with `ast` (nothing is imported or executed).
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "concord"
OUT = ROOT / "docs" / "reference.md"

# Reading order: the Phase 1 pipeline first, then the plumbing around it.
MODULES = [
    "pipeline/templates.py",
    "pipeline/field_spec.py",
    "pipeline/spec_store.py",
    "pipeline/protocol.py",
    "pipeline/search.py",
    "pipeline/extraction.py",
    "pipeline/lab_feed.py",
    "pipeline/consistency.py",
    "pipeline/handlers.py",
    "pipeline/review.py",
    "pipeline/dataset.py",
    "pipeline/runs.py",
    "pipeline/stages.py",
    "llm.py",
    "contracts.py",
    "models.py",
    "queue.py",
    "worker.py",
    "events.py",
    "storage.py",
    "config.py",
    "api/routes/workflows.py",
    "api/routes/files.py",
    "api/routes/field_spec.py",
    "api/routes/tickets.py",
]


def signature(fn: ast.FunctionDef) -> str:
    """`name(arg: type = default, ...) -> return` from a function node."""
    args = ast.unparse(fn.args)
    ret = f" -> {ast.unparse(fn.returns)}" if fn.returns else ""
    return f"{fn.name}({args}){ret}"


def route(fn: ast.FunctionDef) -> str | None:
    """'GET /path' when the function is a FastAPI route, else None."""
    for d in fn.decorator_list:
        if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute):
            method = d.func.attr.upper()
            if method in {"GET", "POST", "PUT", "DELETE", "PATCH"} and d.args:
                return f"{method} /api/v1{ast.literal_eval(d.args[0])}"
    return None


def doc_block(node: ast.AST) -> str:
    """The node's docstring as an indented block, or a note that there is none."""
    doc = ast.get_docstring(node)
    return doc.strip() if doc else "_(no docstring)_"


def render_function(fn: ast.FunctionDef, level: str) -> list[str]:
    title = route(fn) or fn.name
    lines = [f"{level} `{title}`", "", "```python", signature(fn), "```", "", doc_block(fn), ""]
    return lines


def render_module(rel: str) -> list[str]:
    tree = ast.parse((SRC / rel).read_text(encoding="utf-8"))
    lines = [f"## `concord/{rel}`", "", doc_block(tree), ""]
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
            lines += render_function(node, "###")
        elif isinstance(node, ast.FunctionDef):
            lines += [f"### `{node.name}` (internal)", "", "```python", signature(node), "```", ""]
            lines += [doc_block(node), ""]
        elif isinstance(node, ast.ClassDef):
            bases = ", ".join(ast.unparse(b) for b in node.bases)
            lines += [f"### class `{node.name}`" + (f"({bases})" if bases else ""), ""]
            lines += [doc_block(node), ""]
            fields = [
                f"- `{ast.unparse(n.target)}: {ast.unparse(n.annotation)}`"
                + (f" = `{ast.unparse(n.value)}`" if n.value is not None else "")
                for n in node.body
                if isinstance(n, ast.AnnAssign)
            ]
            members = [
                f"- `{ast.unparse(n.targets[0])} = {ast.unparse(n.value)}`"
                for n in node.body
                if isinstance(n, ast.Assign)
                and isinstance(n.targets[0], ast.Name)
                and not n.targets[0].id.startswith("_")
                and n.targets[0].id != "model_config"
            ]
            if fields or members:
                lines += ["Fields / values:", "", *fields, *members, ""]
            for m in node.body:
                if isinstance(m, ast.FunctionDef) and (
                    not m.name.startswith("_") or m.name == "__init__"
                ):
                    lines += render_function(m, "####")
    return lines


def main() -> None:
    out = [
        "# Code reference",
        "",
        "Generated from the source by `python scripts/gen_reference.py`; do not edit by hand.",
        "Every function lists its parameters (with types and defaults) and its docstring",
        "(what it does, each parameter, what it returns, what it raises). The function",
        "bodies carry step-by-step comments; open the file to read them.",
        "",
        "Modules, in pipeline order:",
        "",
        *[f"- `concord/{m}`" for m in MODULES],
        "",
    ]
    for rel in MODULES:
        out += render_module(rel)
    OUT.write_text("\n".join(out), encoding="utf-8")
    print(f"Wrote {OUT.relative_to(ROOT)} ({len(out)} lines)")


if __name__ == "__main__":
    main()

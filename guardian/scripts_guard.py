"""Static checks for proposed scripts.

v0.1 does not execute proposal code at all. A proposal must first pass these
static checks, then wait for an Admin approval. Execution stays unimplemented
until an isolated runner exists, so the lifecycle cannot be short-circuited.
"""

from __future__ import annotations

import ast
import hashlib

MAX_CODE_CHARS = 20000

ALLOWED_IMPORTS = {
    "math", "statistics", "json", "datetime", "decimal", "fractions", "collections",
    "itertools", "functools", "typing", "dataclasses", "re", "time", "random",
}

FORBIDDEN_CALLS = {
    "eval", "exec", "compile", "open", "__import__", "input", "globals", "locals",
    "getattr", "setattr", "delattr", "vars", "breakpoint", "memoryview",
}

FORBIDDEN_ATTRS = {
    "__globals__", "__builtins__", "__subclasses__", "__class__", "__code__",
    "__dict__", "__getattribute__", "__reduce__", "__mro__",
}


def digest(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def static_check(code: str) -> dict:
    findings: list[str] = []
    if not isinstance(code, str) or not code.strip():
        return {"ok": False, "findings": ["کد خالی است."], "sha256": digest(code or "")}
    if len(code) > MAX_CODE_CHARS:
        findings.append(f"کد بیش از حد بلند است (بیش از {MAX_CODE_CHARS} نویسه).")
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        findings.append(f"خطای نگارش: {exc.msg} (خط {exc.lineno})")
        return {"ok": False, "findings": findings, "sha256": digest(code)}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in ALLOWED_IMPORTS:
                    findings.append(f"واردکردن ماژول مجاز نیست: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if node.level or root not in ALLOWED_IMPORTS:
                findings.append(f"واردکردن ماژول مجاز نیست: {node.module or '.'}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in FORBIDDEN_CALLS:
                findings.append(f"فراخوانی ممنوع: {node.func.id}()")
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRS:
            findings.append(f"دسترسی ممنوع: {node.attr}")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__") and node.attr.endswith("__"):
            if node.attr in ("__init__", "__name__", "__doc__"):
                continue
            findings.append(f"دسترسی به ویژگی داخلی ممنوع: {node.attr}")

    return {"ok": not findings, "findings": findings, "sha256": digest(code)}

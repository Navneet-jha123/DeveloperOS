"""Parse Developer OS Python sources without importing or executing them."""

from __future__ import annotations

import ast
import sys
import tokenize
from pathlib import Path


def main() -> int:
    backend = Path(__file__).resolve().parents[1] / "backend"
    roots = (backend / "app", backend / "tests")
    files = sorted(
        path
        for root in roots
        for path in root.rglob("*.py")
        if path.is_file() and "__pycache__" not in path.parts
    )
    failures: list[str] = []
    for path in files:
        relative = path.relative_to(backend).as_posix()
        try:
            with tokenize.open(path) as source_file:
                ast.parse(source_file.read(), filename=relative)
        except (OSError, UnicodeError, LookupError, SyntaxError) as exc:
            line = getattr(exc, "lineno", None)
            location = f":{line}" if line is not None else ""
            message = getattr(exc, "msg", None) or type(exc).__name__
            failures.append(f"FAILED {relative}{location} - {message}")

    if failures:
        print("\n".join(failures))
        return 1
    print(f"Python AST syntax check passed: {len(files)} source files parsed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

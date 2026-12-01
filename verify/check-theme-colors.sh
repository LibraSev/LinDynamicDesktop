#!/usr/bin/env bash
#
# 静态守住"深色模式不再出现浅色块"：禁止在 gui/*.py 的 setStyleSheet
# 里写死 #RRGGBB / rgba(...)。颜色必须来自 gui/theme.py 的 theme.colors()。
#
#   ./verify/check-theme-colors.sh
set -uo pipefail

REPO="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
PY=/usr/bin/python3
[[ -x "$PY" ]] || PY=$(command -v python3)
[[ -n "${PY:-}" ]] || { echo "需要 python3" >&2; exit 2; }

exec "$PY" - "$REPO" <<'PY_THEME'
import ast
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
pattern = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|rgba?\(")
errors: list[str] = []

for path in sorted((root / "gui").glob("*.py")):
    if path.name == "theme.py":
        continue
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == "setStyleSheet"):
            continue
        for arg in node.args:
            for sub in ast.walk(arg):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    hit = pattern.search(sub.value)
                    if hit:
                        errors.append(
                            f"{path.relative_to(root)}:{node.lineno}: "
                            f"setStyleSheet 中的硬编码颜色 {hit.group()!r}，请改用 theme.colors()"
                        )

for message in errors:
    print(f"  \033[31mFAIL\033[0m {message}")
print(f"结果: 扫描 gui/*.py，{len(errors)} 个硬编码颜色")
sys.exit(1 if errors else 0)
PY_THEME

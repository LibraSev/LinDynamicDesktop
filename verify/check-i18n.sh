#!/usr/bin/env bash
#
# 词表静态校验：JSON 合法性、key 双向对齐、占位符一致、无空值/首尾空白、
# 禁止裸 $ 与非 ${...} 花括号，并报告未使用的 key。
#
#   ./verify/check-i18n.sh
set -uo pipefail

REPO="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
PY=/usr/bin/python3
[[ -x "$PY" ]] || PY=$(command -v python3)
[[ -n "${PY:-}" ]] || { echo "需要 python3" >&2; exit 2; }

exec "$PY" - "$REPO" <<'PY_I18N'
import json
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
locales_dir = root / "locales"
errors: list[str] = []
warns: list[str] = []

PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
CJK = re.compile(r"[\u4e00-\u9fff]")

files = sorted(locales_dir.glob("*.json"))
if not files:
    print(f"  FAIL {locales_dir} 下没有 *.json 词表")
    sys.exit(1)

catalog: dict[str, dict[str, str]] = {}
for path in files:
    tag = path.stem
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        errors.append(f"{path.name}: JSON 解析失败：{exc}")
        continue
    if data.get("locale") != tag:
        errors.append(f"{path.name}: locale 字段（{data.get('locale')!r}）与文件名不一致")
    messages = data.get("messages")
    if not isinstance(messages, dict) or not messages:
        errors.append(f"{path.name}: messages 缺失或为空")
        continue
    cleaned: dict[str, str] = {}
    for key, value in messages.items():
        if not isinstance(value, str):
            errors.append(f"{tag}/{key}: 值不是字符串")
            continue
        cleaned[key] = value
    catalog[tag] = cleaned

BASE = "en"
if BASE not in catalog:
    errors.append(f"缺少基准词表 {BASE}.json")
    base: dict[str, str] = {}
else:
    base = catalog[BASE]

for tag, messages in catalog.items():
    if tag == BASE:
        continue
    for key in sorted(set(base) - set(messages)):
        errors.append(f"{tag}: 缺少 key {key}")
    for key in sorted(set(messages) - set(base)):
        errors.append(f"{tag}: 多余 key {key}")

for tag, messages in catalog.items():
    for key, text in messages.items():
        if not text.strip():
            errors.append(f"{tag}/{key}: 空值")
        elif text != text.strip():
            errors.append(f"{tag}/{key}: 首尾有空白（排版空格请写在代码里）")
        stripped = PLACEHOLDER.sub("", text)
        if "{" in stripped or "}" in stripped:
            errors.append(f"{tag}/{key}: 含非 ${{...}} 的花括号，可能与 format! 冲突")
        if re.search(r"\$(?!\{)", text):
            errors.append(f"{tag}/{key}: 裸 $ 会被 string.Template 误解析")
        if key in base:
            want = sorted(PLACEHOLDER.findall(base[key]))
            got = sorted(PLACEHOLDER.findall(text))
            if want != got:
                errors.append(f"{tag}/{key}: 占位符与 {BASE} 不一致 {got} != {want}")

sources = [
    *(root.glob("src/**/*.rs")),
    *(root.glob("gui/**/*.py")),
    *(root.glob("verify/*.py")),
]
literals: set[str] = set()
for path in sources:
    if "__pycache__" in path.parts:
        continue
    try:
        literals.update(re.findall(r'"([^"\n]*)"', path.read_text(encoding="utf-8")))
    except OSError:
        continue

for key in sorted(base):
    if key not in literals:
        warns.append(f"未使用 key：{key}")

for message in errors:
    print(f"  \033[31mFAIL\033[0m {message}")
for message in warns:
    print(f"  \033[33mWARN\033[0m {message}")

print(f"结果: {len(catalog)} 个语言, {len(base)} 个 key, {len(errors)} 失败, {len(warns)} 警告")
sys.exit(1 if errors else 0)
PY_I18N

"""Convert tezmafia/locales/<lang>.json to Fluent (.ftl), one message per key, in the JSON order.

Text is not changed: every value is written as one Fluent line, and what Fluent would change is encoded as a
placeable: a line break, a tab, a brace, and leading or trailing spaces. Placeholders `{name}` become `{$name}`.
Usage: python -I scripts/locales_to_ftl.py [--check]   (--check fails when a .ftl differs from its .json)
"""

import json
import re
import sys
from pathlib import Path

from fluent.syntax import FluentParser
from fluent.syntax import ast as fl

LOCALES = Path(__file__).resolve().parents[1] / "tezmafia" / "locales"
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}|[{}\n\r\t]")
ESCAPE = {"{": '{"{"}', "}": '{"}"}', "\n": '{"\\u000A"}', "\r": '{"\\u000D"}', "\t": '{"\\u0009"}'}


def message_id(key: str) -> str:
    """Fluent identifiers take letters, digits, '-' and '_'; keys use '.', which becomes '-'."""
    return key.replace(".", "-")


def pattern(value: str) -> str:
    lead = len(value) - len(value.lstrip(" "))
    trail = len(value) - len(value.rstrip(" "))
    body = value[lead : len(value) - trail] if trail else value[lead:]
    parts = ['{" "}'] * lead
    pos = 0
    for m in PLACEHOLDER.finditer(body):
        parts.append(body[pos : m.start()])
        parts.append("{$" + m.group(1) + "}" if m.group(1) else ESCAPE[m.group(0)])
        pos = m.end()
    parts.append(body[pos:])
    parts += ['{" "}'] * trail
    text = "".join(parts)
    return text if text else '{""}'


def convert(lang: str) -> str:
    data = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
    lines = [f"# Generated from {lang}.json by scripts/locales_to_ftl.py. Do not edit by hand.", ""]
    for key, value in data.items():
        lines.append(f"{message_id(key)} = {pattern(str(value))}")
    text = "\n".join(lines) + "\n"
    entries = FluentParser().parse(text).body
    junk = [e for e in entries if isinstance(e, fl.Junk)]
    if junk:
        raise SystemExit(f"{lang}: Fluent parser rejected {len(junk)} entries")
    return text


def main() -> int:
    check = "--check" in sys.argv[1:]
    failed = []
    for path in sorted(LOCALES.glob("*.json")):
        lang = path.stem
        text = convert(lang)
        target = LOCALES / f"{lang}.ftl"
        if check:
            if not target.is_file() or target.read_text(encoding="utf-8") != text:
                failed.append(lang)
        else:
            target.write_text(text, encoding="utf-8", newline="\n")
            print(f"{lang}: {text.count(chr(10)) - 2} messages -> {target.name}")
    if failed:
        print("out of date:", ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

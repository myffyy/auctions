#!/usr/bin/env python3
"""Fail when the second Ansible run reports changed or failed hosts."""

from __future__ import annotations

import re
import sys
from pathlib import Path

RECAP = re.compile(
    r"^(?P<host>\S+)\s*:\s*"
    r"ok=(?P<ok>\d+)\s+"
    r"changed=(?P<changed>\d+)\s+"
    r"unreachable=(?P<unreachable>\d+)\s+"
    r"failed=(?P<failed>\d+)",
    re.MULTILINE,
)


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: check_idempotence.py <ansible-log>", file=sys.stderr)
        return 2
    text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
    recaps = list(RECAP.finditer(text))
    if not recaps:
        print("Не найден итоговый recap Ansible.", file=sys.stderr)
        return 1

    failures: list[str] = []
    for match in recaps:
        host = match.group("host")
        changed = int(match.group("changed"))
        unreachable = int(match.group("unreachable"))
        failed = int(match.group("failed"))
        print(f"{host}: changed={changed} unreachable={unreachable} failed={failed}")
        if changed or unreachable or failed:
            failures.append(host)

    if failures:
        print("Повторный запуск не идемпотентен: " + ", ".join(failures), file=sys.stderr)
        return 1
    print("Идемпотентность подтверждена: changed=0, failed=0, unreachable=0.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

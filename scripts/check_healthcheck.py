#!/usr/bin/env python3
"""Проверить, что healthcheck приложения проверяет готовность /ready."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = (
    ROOT / "ansible/roles/app/templates/compose.yml.j2",
    ROOT / "docker-compose.yml",
    ROOT / "deploy/compose.yml",
)


def app_healthchecks(text: str) -> list[str]:
    """Вернуть блоки healthcheck, относящиеся к приложению (порт 8000)."""

    lines = text.splitlines()
    blocks: list[str] = []
    for index, line in enumerate(lines):
        if "healthcheck:" not in line:
            continue
        block = "\n".join(lines[index + 1 : index + 6])
        if "test:" in block and "8000" in block:
            blocks.append(block)
    return blocks


def main() -> int:
    errors: list[str] = []
    for path in FILES:
        if not path.is_file():
            errors.append(f"нет файла {path.relative_to(ROOT)}")
            continue
        blocks = app_healthchecks(path.read_text(encoding="utf-8"))
        if not blocks:
            errors.append(f"{path.relative_to(ROOT)}: не найден healthcheck приложения")
            continue
        for block in blocks:
            if "/ready" not in block:
                errors.append(
                    f"{path.relative_to(ROOT)}: healthcheck должен обращаться к /ready, "
                    "иначе контейнер остаётся healthy при недоступной БД"
                )
            if re.search(r"/health\b", block):
                errors.append(f"{path.relative_to(ROOT)}: healthcheck всё ещё использует /health")
    if errors:
        print("Ошибки проверки healthcheck:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print("Healthcheck приложения проверяет готовность /ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Проверки конфигурации наблюдаемости без запуска стека."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OBS = ROOT / "observability"

REQUIRED_ALERTS = {
    "AppDown",
    "AppNotReady",
    "DbDown",
    "TargetsDown",
    "HighErrorRate",
    "HighLatency",
    "HighClientErrorRate",
    "DiskSpaceLow",
    "DiskWillFillIn4Hours",
    "ContainerMemoryNearLimit",
    "ContainerRestarted",
}

REQUIRED_PANELS = {
    "Доступность приложений",
    "Готовность приложения (/ready)",
    "База данных доступна",
    "Запросы в секунду",
    "Ошибки 5xx в секунду",
    "Доля ошибок 5xx",
    "Время ответа p95 и p99",
    "CPU контейнеров",
    "Память контейнеров",
    "Свободное место на диске",
    "Перезапуски контейнеров",
    "Завершено продаж",
    "Сумма комиссии",
    "Сумма продаж",
    "Журналы приложения (JSON)",
}

REQUIRED_SCRAPE_JOBS = {
    "auctions-staging-app",
    "auctions-production-app",
    "node",
    "cadvisor",
    "postgres",
}

REQUIRED_FILES = [
    "compose.yml",
    "agent.compose.yml",
    "prometheus/prometheus.yml",
    "prometheus/alerts.yml",
    "alertmanager/alertmanager.yml",
    "alert-sink/sink.py",
    "loki/loki.yml",
    "grafana/provisioning/datasources/datasources.yml",
    "grafana/provisioning/dashboards/dashboards.yml",
    "grafana/dashboards/auctions.json",
]

errors: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        errors.append(message)


def check_files() -> None:
    for relative in REQUIRED_FILES:
        check((OBS / relative).is_file(), f"нет файла observability/{relative}")


def check_dashboard() -> None:
    path = OBS / "grafana/dashboards/auctions.json"
    if not path.is_file():
        return
    try:
        dashboard = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        errors.append(f"дашборд не является корректным JSON: {error}")
        return
    panels = [panel for panel in dashboard.get("panels", []) if panel.get("type") != "row"]
    titles = {panel.get("title") for panel in panels}
    for title in sorted(REQUIRED_PANELS - titles):
        errors.append(f"в дашборде нет панели «{title}»")
    ids = [panel.get("id") for panel in dashboard.get("panels", [])]
    check(len(ids) == len(set(ids)), "идентификаторы панелей дашборда повторяются")
    check(dashboard.get("uid") == "auctions-observability", "неожиданный uid дашборда")
    for panel in panels:
        grid = panel.get("gridPos", {})
        check(
            all(isinstance(grid.get(key), int) for key in ("x", "y", "w", "h")),
            f"панель «{panel.get('title')}» без корректного gridPos",
        )
        check(bool(panel.get("targets")), f"панель «{panel.get('title')}» без запросов")
    datasources = (OBS / "grafana/provisioning/datasources/datasources.yml").read_text(
        encoding="utf-8"
    )
    check("uid: prometheus" in datasources, "нет источника данных Prometheus")
    check("uid: loki" in datasources, "нет источника данных Loki")


def check_alerts() -> None:
    path = OBS / "prometheus/alerts.yml"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    for name in sorted(REQUIRED_ALERTS):
        check(
            re.search(rf"^\s*- alert: {re.escape(name)}$", text, re.MULTILINE) is not None,
            f"нет правила оповещения {name}",
        )
    check("runbook:" in text, "у правил оповещений нет ссылок на runbook")
    alertmanager = (OBS / "alertmanager/alertmanager.yml").read_text(encoding="utf-8")
    check(
        "http://alert-sink:5005/alerts" in alertmanager,
        "Alertmanager не отправляет оповещения в alert-sink",
    )


def check_prometheus() -> None:
    path = OBS / "prometheus/prometheus.yml"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    for job in sorted(REQUIRED_SCRAPE_JOBS):
        check(
            re.search(rf"^\s*- job_name: {re.escape(job)}$", text, re.MULTILINE) is not None,
            f"Prometheus не опрашивает job {job}",
        )
    check("/etc/prometheus/alerts.yml" in text, "Prometheus не подключает файл правил")


def check_compose() -> None:
    for name in ("compose.yml", "agent.compose.yml"):
        path = OBS / name
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            match = re.match(r"^\s*image:\s*(\S+)\s*$", line)
            if not match:
                continue
            image = match.group(1)
            check(":latest" not in image, f"{name}: образ без закреплённой версии: {image}")
            check(":" in image, f"{name}: образ без тега или digest: {image}")
        check(
            "GRAFANA_ADMIN_PASSWORD:?required" in text or name == "agent.compose.yml",
            f"{name}: пароль Grafana должен задаваться переменной окружения",
        )


def check_no_plaintext_secrets() -> None:
    patterns = [
        re.compile(r"(?i)(password|secret|token)\s*[:=]\s*[A-Za-z0-9_\-!]{8,}"),
    ]
    allowed = {
        "GRAFANA_ADMIN_PASSWORD",
        "GF_SECURITY_ADMIN_PASSWORD",
        "vault_grafana_admin_password",
        "password_hash",
        "session_secret",
        "admin_password",
        "wrong-password",
        "super-secret",
    }
    for path in OBS.rglob("*"):
        if not path.is_file() or path.suffix not in {".yml", ".yaml", ".py", ".json"}:
            continue
        if path.name == "sink.py":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for pattern in patterns:
                match = pattern.search(line)
                if match and not any(word in line for word in allowed):
                    errors.append(f"{path.relative_to(ROOT)}:{number}: возможный открытый секрет")


def check_alert_sink() -> None:
    path = OBS / "alert-sink/sink.py"
    if not path.is_file():
        return
    spec = importlib.util.spec_from_file_location("alert_sink", path)
    if spec is None or spec.loader is None:
        errors.append("не удалось загрузить alert-sink/sink.py")
        return
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    events = module.summarize(
        {
            "alerts": [
                {
                    "status": "firing",
                    "labels": {
                        "alertname": "DbDown",
                        "environment": "staging",
                        "severity": "critical",
                        "component": "database",
                    },
                    "annotations": {"summary": "БД недоступна", "description": "test"},
                }
            ]
        }
    )
    check(len(events) == 1, "alert-sink не разбирает webhook Alertmanager")
    if events:
        check(events[0]["alertname"] == "DbDown", "alert-sink теряет имя алерта")
        check(events[0]["environment"] == "staging", "alert-sink теряет окружение")
    check(module.summarize({"alerts": "bad"}) == [], "alert-sink не устойчив к неверному телу")
    check(isinstance(module.summarize({}), list), "alert-sink не обрабатывает пустой webhook")


def check_ansible_templates() -> None:
    role = ROOT / "ansible/roles/observability"
    promtail = role / "templates/promtail.yml.j2"
    if promtail.is_file():
        text = promtail.read_text(encoding="utf-8")
        check("environment: {{ env_name }}" in text, "Promtail не размечает журналы окружением")
        check("monitoring_host_ip" in text, "Promtail не использует адрес Loki из инвентаря")
    check(
        (role / "tasks/main.yml").is_file() and (role / "handlers/main.yml").is_file(),
        "роль observability неполная",
    )


def main() -> int:
    for checker in (
        check_files,
        check_dashboard,
        check_alerts,
        check_prometheus,
        check_compose,
        check_no_plaintext_secrets,
        check_alert_sink,
        check_ansible_templates,
    ):
        checker()
    if errors:
        print("Ошибки конфигурации наблюдаемости:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print("Конфигурация наблюдаемости согласована.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Приёмник webhook-оповещений Alertmanager для локальной демонстрации."""

from __future__ import annotations

import json
import os
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DATA_DIR = Path(os.getenv("ALERT_SINK_DATA", "/data"))
ALERTS_FILE = DATA_DIR / "alerts.jsonl"
RECENT_LIMIT = 100
_lock = threading.Lock()


def summarize(payload: dict[str, object]) -> list[dict[str, object]]:
    """Преобразовать webhook Alertmanager в компактные записи."""

    events: list[dict[str, object]] = []
    alerts = payload.get("alerts", [])
    if not isinstance(alerts, list):
        return events
    for alert in alerts:
        if not isinstance(alert, dict):
            continue
        labels = alert.get("labels", {})
        annotations = alert.get("annotations", {})
        if not isinstance(labels, dict) or not isinstance(annotations, dict):
            continue
        events.append(
            {
                "received_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "status": alert.get("status", "unknown"),
                "alertname": labels.get("alertname", "unknown"),
                "environment": labels.get("environment", ""),
                "severity": labels.get("severity", ""),
                "component": labels.get("component", ""),
                "instance": labels.get("instance", ""),
                "summary": annotations.get("summary", ""),
                "description": annotations.get("description", ""),
            }
        )
    return events


def store(events: list[dict[str, object]]) -> None:
    with _lock:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with ALERTS_FILE.open("a", encoding="utf-8") as stream:
            for event in events:
                stream.write(json.dumps(event, ensure_ascii=False) + "\n")


def recent() -> list[dict[str, object]]:
    with _lock:
        if not ALERTS_FILE.exists():
            return []
        lines = ALERTS_FILE.read_text(encoding="utf-8").splitlines()[-RECENT_LIMIT:]
    return [json.loads(line) for line in lines if line.strip()]


class Handler(BaseHTTPRequestHandler):
    server_version = "AuctionsAlertSink/1.0"

    def _send(self, status: int, payload: object) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/healthz":
            self._send(200, {"status": "ok"})
        elif self.path == "/alerts":
            self._send(200, {"alerts": recent()})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/alerts":
            self._send(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 1_000_000:
            self._send(400, {"error": "invalid body"})
            return
        try:
            payload = json.loads(self.rfile.read(length))
        except (ValueError, UnicodeDecodeError):
            self._send(400, {"error": "invalid json"})
            return
        if not isinstance(payload, dict):
            self._send(400, {"error": "object expected"})
            return
        events = summarize(payload)
        store(events)
        self._send(200, {"accepted": len(events)})

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


def main() -> None:
    host = os.getenv("ALERT_SINK_HOST", "127.0.0.1")
    server = ThreadingHTTPServer((host, 5005), Handler)  # nosec B104
    server.serve_forever()


if __name__ == "__main__":
    main()

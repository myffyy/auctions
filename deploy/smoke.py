import json
import sys
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.request import HTTPCookieProcessor, Request, build_opener


def verify(revision: str, config_path: Path) -> None:
    config = json.loads(config_path.read_text())
    opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def fetch(path: str, data: dict[str, str] | None = None) -> object:
        request = Request(
            f"http://127.0.0.1:18060{path}",
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json"},
        )
        with opener.open(request, timeout=5) as response:
            return json.load(response)

    if fetch("/health") != {"status": "ok"}:
        raise RuntimeError("Unexpected health response")
    if fetch("/version") != {"revision": revision}:
        raise RuntimeError("Unexpected running revision")
    account = fetch("/auth/login", {"username": config["username"], "password": config["password"]})
    if not isinstance(account, dict) or account.get("username") != config["username"]:
        raise RuntimeError("Smoke account could not log in")
    lot_id = config["lot_id"]
    lots = fetch("/lots")
    if not isinstance(lots, list) or not any(lot["id"] == lot_id for lot in lots):
        raise RuntimeError("Control lot is missing from the catalog")
    lot = fetch(f"/lots/{lot_id}")
    if not isinstance(lot, dict) or lot.get("id") != lot_id:
        raise RuntimeError("Control lot detail does not match the catalog")


if __name__ == "__main__":
    verify(sys.argv[1], Path(sys.argv[2]))

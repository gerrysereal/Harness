"""One-way status sender for the private ARTEX console.

Only GET the fixed loopback health endpoint, then POST a fixed two-field receipt.
No task, tool, findings, shell, model or database access.
"""

import argparse
import json
import os
import re
import sys
import time
from http.client import HTTPException
from typing import Literal
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

HEALTH_URL = "http://127.0.0.1:8787/api/health"
INGEST_PATH = "/security/artex/status"
INTERVAL_SECONDS = 60
MAX_HEALTH_BYTES = 4096
Health = Literal["ok", "unavailable"]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Request, fp: object, code: int, msg: str, headers: object, newurl: str
    ) -> None:
        # No redirected access and no forwarding of the ingestion credential.
        return None


def validate_config(url: str, token: str) -> bool:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return False
    return bool(
        parsed.scheme == "https"
        and parsed.hostname
        and port in (None, 443)
        and parsed.username is None
        and parsed.password is None
        and not parsed.query
        and not parsed.fragment
        and parsed.path == INGEST_PATH
        and re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token)
    )



def read_health() -> Health:
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(
            Request(HEALTH_URL, method="GET"), timeout=5
        ) as response:
            if response.status != 200:
                return "unavailable"
            body = response.read(MAX_HEALTH_BYTES + 1)
            if len(body) > MAX_HEALTH_BYTES:
                return "unavailable"
            result = json.loads(body)
            return "ok" if isinstance(result, dict) and result.get("ok") is True else "unavailable"
    except (OSError, URLError, ValueError, HTTPException):
        return "unavailable"


def send_status(url: str, token: str, health: Health) -> bool:
    if not validate_config(url, token):
        return False
    try:
        request = Request(
            url,
            data=json.dumps({"version": 1, "health": health}).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST",
        )
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=5) as response:
            return bool(response.status == 202)
    except (OSError, URLError, ValueError, HTTPException):
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="ARTEX health-only status connector")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--loop", action="store_true")
    args = parser.parse_args()
    url = os.environ.get("ARTEX_STATUS_INGEST_URL", "")
    token = os.environ.get("ARTEX_STATUS_TOKEN", "")
    if not validate_config(url, token):
        print("Connector configuration invalid", file=sys.stderr)
        return 2
    try:
        while True:
            health = read_health()
            delivered = send_status(url, token, health)
            print(f"ARTEX health={health} delivered={str(delivered).lower()}", flush=True)
            if args.once:
                return 0 if delivered else 1
            time.sleep(INTERVAL_SECONDS)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

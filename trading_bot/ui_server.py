from __future__ import annotations

import base64
import binascii
import hmac
import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .ui_dashboard import build_dashboard_payload

ROOT_DIR = Path(__file__).resolve().parent.parent
UI_DIR = ROOT_DIR / "ui"


class DashboardRequestHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(UI_DIR), **kwargs)

    def do_GET(self) -> None:  # pragma: no cover - exercised in integration
        path = urlparse(self.path).path
        if path == "/api/dashboard":
            if not self._is_admin_authorized():
                self._request_admin_authentication()
                return
            self._send_json(build_dashboard_payload())
            return
        if path == "/api/health":
            self._send_json({"status": "ok", "timestamp": build_dashboard_payload()["bot"]["last_updated"]})
            return
        if path == "/":
            self.send_response(302)
            self.send_header("Location", "/data")
            self.end_headers()
            return
        if path in ("/admin", "/admin/"):
            if not self._is_admin_authorized():
                self._request_admin_authentication()
                return
            index_path = UI_DIR / "index.html"
            self._send_html(index_path)
            return
        if path in ("/data", "/data/"):
            self._send_html(UI_DIR / "data.html")
            return
        super().do_GET()

    def _is_admin_authorized(self) -> bool:
        expected_username = os.getenv("BOT_UI_ADMIN_USERNAME", "")
        expected_password = os.getenv("BOT_UI_ADMIN_PASSWORD", "")
        authorization = self.headers.get("Authorization", "")
        if not expected_username or not expected_password or not authorization.startswith("Basic "):
            return False
        try:
            decoded = base64.b64decode(authorization[6:], validate=True).decode("utf-8")
            username, password = decoded.split(":", 1)
        except (binascii.Error, UnicodeDecodeError, ValueError):
            return False
        return hmac.compare_digest(username, expected_username) and hmac.compare_digest(password, expected_password)

    def _request_admin_authentication(self) -> None:
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="MidasFate Admin", charset="UTF-8"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send_html(self, path: Path) -> None:
        if not path.exists():
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(path.stat().st_size))
        self.end_headers()
        self.wfile.write(path.read_bytes())

    def _send_json(self, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return


def _create_server(host: str, port: int) -> tuple[ThreadingHTTPServer, int]:
    last_error: OSError | None = None
    for candidate in range(port, port + 20):
        try:
            server = ThreadingHTTPServer((host, candidate), DashboardRequestHandler)
            return server, candidate
        except OSError as exc:
            last_error = exc
            if exc.errno not in (48, 98):
                raise
    if last_error is not None:
        raise last_error
    raise OSError(f"No free port found starting at {port}")


def main() -> None:
    host = os.getenv("BOT_UI_HOST", "0.0.0.0")
    port = int(os.getenv("BOT_UI_PORT", "8081"))
    server, bound_port = _create_server(host, port)
    print(f"MidasFate UI running on http://{host}:{bound_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

from __future__ import annotations

import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .ui_dashboard import build_dashboard_payload

ROOT_DIR = Path(__file__).resolve().parent.parent
UI_DIR = ROOT_DIR / "ui"


class DashboardRequestHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(UI_DIR), **kwargs)

    def do_GET(self) -> None:  # pragma: no cover - exercised in integration
        if self.path == "/api/dashboard":
            self._send_json(build_dashboard_payload())
            return
        if self.path == "/api/health":
            self._send_json({"status": "ok", "timestamp": build_dashboard_payload()["bot"]["last_updated"]})
            return
        if self.path in ("/", ""):
            index_path = UI_DIR / "index.html"
            if index_path.exists():
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(index_path.read_bytes())
                return
        super().do_GET()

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

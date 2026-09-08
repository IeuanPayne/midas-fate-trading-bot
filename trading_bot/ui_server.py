from __future__ import annotations

import base64
import binascii
import hmac
import os
from collections.abc import Callable
from functools import wraps
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, redirect, request, send_from_directory
from werkzeug.serving import make_server

from . import admin_control, config
from .state_store import TradingStateStore
from .ui_dashboard import build_dashboard_payload, build_trading_log_payload

ROOT_DIR = Path(__file__).resolve().parent.parent
UI_DIR = ROOT_DIR / "ui"

app = Flask(__name__, static_folder=None)


def _state_file() -> str:
    return os.getenv("BOT_UI_STATE_FILE") or str(getattr(config, "MT5_STATE_FILE", "mt5_trading_state.db"))


def _is_admin_authorized() -> bool:
    expected_username = os.getenv("BOT_UI_ADMIN_USERNAME", "")
    expected_password = os.getenv("BOT_UI_ADMIN_PASSWORD", "")
    authorization = request.headers.get("Authorization", "")
    if not expected_username or not expected_password or not authorization.startswith("Basic "):
        return False
    try:
        decoded = base64.b64decode(authorization[6:], validate=True).decode("utf-8")
        username, password = decoded.split(":", 1)
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return False
    return hmac.compare_digest(username, expected_username) and hmac.compare_digest(password, expected_password)


def _auth_challenge() -> Response:
    response = Response(status=401)
    response.headers["WWW-Authenticate"] = 'Basic realm="MidasFate Admin", charset="UTF-8"'
    return response


def require_admin_auth(view: Callable) -> Callable:
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if not _is_admin_authorized():
            return _auth_challenge()
        return view(*args, **kwargs)

    return wrapped


def require_json_body(view: Callable) -> Callable:
    """Reject requests without an explicit JSON content-type.

    Blocks simple cross-site form submissions (CSRF) from triggering these
    state-changing endpoints, since a plain HTML form cannot set this header.
    """

    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if request.content_length and not request.is_json:
            return jsonify({"error": "expected application/json"}), 415
        return view(*args, **kwargs)

    return wrapped


@app.get("/api/health")
def api_health() -> Any:
    return jsonify({"status": "ok", "timestamp": build_dashboard_payload()["bot"]["last_updated"]})


@app.get("/api/dashboard")
@require_admin_auth
def api_dashboard() -> Any:
    return jsonify(build_dashboard_payload())


@app.get("/api/trading-log")
@require_admin_auth
def api_trading_log() -> Any:
    return jsonify(build_trading_log_payload(state_file=_state_file()))


@app.get("/api/status")
@require_admin_auth
def api_status() -> Any:
    store = TradingStateStore(_state_file())
    return jsonify(admin_control.get_control_state(store))


@app.post("/api/pause")
@require_admin_auth
@require_json_body
def api_pause() -> Any:
    store = TradingStateStore(_state_file())
    actor = (request.authorization.username if request.authorization else None) or "admin"
    return jsonify(admin_control.set_paused(store, True, actor=actor))


@app.post("/api/resume")
@require_admin_auth
@require_json_body
def api_resume() -> Any:
    store = TradingStateStore(_state_file())
    actor = (request.authorization.username if request.authorization else None) or "admin"
    return jsonify(admin_control.set_paused(store, False, actor=actor))


@app.post("/api/close-all")
@require_admin_auth
@require_json_body
def api_close_all() -> Any:
    accounts = config.resolve_mt5_accounts()
    result = admin_control.close_all_positions(accounts)
    return jsonify(result)


@app.get("/")
def root() -> Any:
    return redirect("/admin")


@app.get("/admin")
@app.get("/admin/")
@require_admin_auth
def admin_page() -> Any:
    if not (UI_DIR / "admin.html").exists():
        return Response(status=404)
    return send_from_directory(UI_DIR, "admin.html")


@app.get("/data")
@app.get("/data/")
def data_page() -> Any:
    if not (UI_DIR / "data.html").exists():
        return Response(status=404)
    return send_from_directory(UI_DIR, "data.html")


def _create_server(host: str, port: int) -> tuple[Any, int]:
    last_error: OSError | None = None
    for candidate in range(port, port + 20):
        try:
            server = make_server(host, candidate, app, threaded=True)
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

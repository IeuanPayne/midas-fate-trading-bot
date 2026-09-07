from __future__ import annotations

import base64

from trading_bot import admin_control, ui_server
from trading_bot.state_store import TradingStateStore


def _auth_header(username: str, password: str) -> dict[str, str]:
    token = base64.b64encode(f"{username}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _configure_admin_auth(monkeypatch):
    monkeypatch.setenv("BOT_UI_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("BOT_UI_ADMIN_PASSWORD", "secret")


def test_api_health_is_public(monkeypatch, tmp_path):
    monkeypatch.setattr(ui_server, "build_dashboard_payload", lambda: {"bot": {"last_updated": "now"}})
    client = ui_server.app.test_client()
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok", "timestamp": "now"}


def test_admin_routes_require_auth(monkeypatch, tmp_path):
    _configure_admin_auth(monkeypatch)
    client = ui_server.app.test_client()

    resp = client.get("/api/dashboard")
    assert resp.status_code == 401

    resp = client.get("/api/dashboard", headers=_auth_header("admin", "wrong-password"))
    assert resp.status_code == 401

    resp = client.get("/api/dashboard", headers=_auth_header("admin", "secret"))
    assert resp.status_code == 200


def test_pause_and_resume_round_trip(monkeypatch, tmp_path):
    _configure_admin_auth(monkeypatch)
    state_file = str(tmp_path / "state.db")
    monkeypatch.setenv("BOT_UI_STATE_FILE", state_file)
    client = ui_server.app.test_client()
    headers = {**_auth_header("admin", "secret"), "Content-Type": "application/json"}

    resp = client.get("/api/status", headers=_auth_header("admin", "secret"))
    assert resp.get_json()["paused"] is False

    resp = client.post("/api/pause", headers=headers, data="{}")
    assert resp.status_code == 200
    assert resp.get_json()["paused"] is True
    assert admin_control.is_paused(TradingStateStore(state_file)) is True

    resp = client.post("/api/resume", headers=headers, data="{}")
    assert resp.status_code == 200
    assert resp.get_json()["paused"] is False
    assert admin_control.is_paused(TradingStateStore(state_file)) is False


def test_pause_rejects_non_json_body(monkeypatch, tmp_path):
    _configure_admin_auth(monkeypatch)
    monkeypatch.setenv("BOT_UI_STATE_FILE", str(tmp_path / "state.db"))
    client = ui_server.app.test_client()
    headers = {**_auth_header("admin", "secret"), "Content-Type": "text/plain"}

    resp = client.post("/api/pause", headers=headers, data="paused=true")
    assert resp.status_code == 415


def test_close_all_delegates_to_admin_control(monkeypatch, tmp_path):
    _configure_admin_auth(monkeypatch)
    captured = {}

    def _fake_close_all(accounts, **kwargs):
        captured["accounts"] = accounts
        return {"closed_count": 1, "closed": [], "errors": [], "accounts_processed": 1}

    monkeypatch.setattr(ui_server.config, "resolve_mt5_accounts", lambda: [{"account": "acct-1"}])
    monkeypatch.setattr(ui_server.admin_control, "close_all_positions", _fake_close_all)

    client = ui_server.app.test_client()
    headers = {**_auth_header("admin", "secret"), "Content-Type": "application/json"}
    resp = client.post("/api/close-all", headers=headers, data="{}")

    assert resp.status_code == 200
    assert resp.get_json()["closed_count"] == 1
    assert captured["accounts"] == [{"account": "acct-1"}]


def test_trading_log_endpoint_requires_auth(monkeypatch, tmp_path):
    _configure_admin_auth(monkeypatch)
    monkeypatch.setattr(ui_server, "build_trading_log_payload", lambda state_file=None: {"entries": []})
    client = ui_server.app.test_client()

    resp = client.get("/api/trading-log")
    assert resp.status_code == 401

    resp = client.get("/api/trading-log", headers=_auth_header("admin", "secret"))
    assert resp.status_code == 200
    assert resp.get_json() == {"entries": []}

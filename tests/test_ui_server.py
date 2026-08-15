from __future__ import annotations

import base64
import os
import threading
from http.client import HTTPConnection

from trading_bot.ui_server import DashboardRequestHandler
from http.server import ThreadingHTTPServer


def _request(server: ThreadingHTTPServer, path: str, authorization: str | None = None):
    connection = HTTPConnection("127.0.0.1", server.server_port)
    headers = {"Authorization": authorization} if authorization else {}
    connection.request("GET", path, headers=headers)
    response = connection.getresponse()
    body = response.read()
    connection.close()
    return response, body


def _basic_auth(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode()).decode()
    return f"Basic {token}"


def test_admin_routes_require_server_authentication(monkeypatch):
    monkeypatch.setenv("BOT_UI_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("BOT_UI_ADMIN_PASSWORD", "test-password")
    server = ThreadingHTTPServer(("127.0.0.1", 0), DashboardRequestHandler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        admin_response, _ = _request(server, "/admin")
        api_response, _ = _request(server, "/api/dashboard")
        malformed_response, _ = _request(server, "/admin", "Basic invalid@@")

        assert admin_response.status == 401
        assert admin_response.getheader("WWW-Authenticate")
        assert api_response.status == 401
        assert malformed_response.status == 401
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_data_is_public_and_admin_routes_accept_valid_credentials(monkeypatch):
    monkeypatch.setenv("BOT_UI_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("BOT_UI_ADMIN_PASSWORD", "test-password")
    server = ThreadingHTTPServer(("127.0.0.1", 0), DashboardRequestHandler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        data_response, data_body = _request(server, "/data")
        root_response, _ = _request(server, "/")
        admin_response, admin_body = _request(server, "/admin", _basic_auth("admin", "test-password"))

        assert data_response.status == 200
        assert b"12-Month Forward Demo Testing" in data_body
        assert b"Calculated from modelled trade returns" in data_body
        assert b"112 wins, 54 losses, 7 break-even" in data_body
        assert b"Derived from cumulative returns, not MT5 equity" in data_body
        assert b"Monthly results" in data_body
        assert b"Modelled market range" not in data_body
        assert root_response.status == 302
        assert root_response.getheader("Location") == "/data"
        assert admin_response.status == 200
        assert b"MidasFate Bot Monitor" in admin_body
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
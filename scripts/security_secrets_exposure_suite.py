#!/usr/bin/env python3
"""Secrets and account exposure audit suite for the running VPS deployment.

What this script does:
- Tests whether API endpoints leak user passwords or sensitive config values.
- Tests authorization boundaries (unauthenticated and non-admin access).
- Inspects local env/SQLite stores for plaintext secret exposure.

Output behavior:
- PASS means a check did not detect exposure.
- FAIL means retrievable or insufficiently protected data was detected.
- SKIP means required credentials/paths were not provided.

Examples:
1) Full API + local checks:
     /Users/ieuanpayne/code/trading-bot-binance/.venv/bin/python scripts/security_secrets_exposure_suite.py \
         --base-url http://62.216.75.144 \
         --admin-username admin \
         --admin-password YOUR_ADMIN_PASSWORD \
         --user-username YOUR_NON_ADMIN_USER \
         --user-password YOUR_NON_ADMIN_PASSWORD \
         --env-file deployment/env/.env.production \
         --users-db deployment/env/ui-users.db \
         --state-db mt5_trading_state.db

2) API-only checks:
     /Users/ieuanpayne/code/trading-bot-binance/.venv/bin/python scripts/security_secrets_exposure_suite.py \
         --base-url http://62.216.75.144 \
         --admin-username admin \
         --admin-password YOUR_ADMIN_PASSWORD \
         --skip-local
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import stat
import sys
import time
from dataclasses import dataclass
from http import cookiejar
from pathlib import Path
from typing import Any
from urllib import error, request

SENSITIVE_CONFIG_KEYS = [
    "ADMIN_PASSWORD",
    "TV_WEBHOOK_SECRET",
    "MT5_PASSWORD",
    "MT5_ACCOUNT_PROFILES",
    "CONFIG_DB_ENCRYPTION_KEY",
    "UI_AUTH_SECRET",
    "UI_USERS_ENCRYPTION_KEY",
]


@dataclass
class HttpResponse:
    status: int
    body_text: str
    body_json: Any
    elapsed_ms: float
    network_error: str | None = None


@dataclass
class Finding:
    name: str
    status: str
    details: str


class SessionHttpClient:
    def __init__(self, base_url: str, timeout: float) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.cookies = cookiejar.CookieJar()
        self.opener = request.build_opener(request.HTTPCookieProcessor(self.cookies))

    def call(self, method: str, path: str, payload: Any | None = None) -> HttpResponse:
        normalized_path = path if path.startswith("/") else f"/{path}"
        url = f"{self.base_url}{normalized_path}"

        headers: dict[str, str] = {}
        body: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode("utf-8")

        req = request.Request(url=url, method=method.upper(), data=body, headers=headers)
        started = time.perf_counter()

        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                text = raw.decode("utf-8", errors="replace")
                parsed = _try_parse_json(text)
                return HttpResponse(resp.status, text, parsed, elapsed_ms)
        except error.HTTPError as exc:
            raw = exc.read() if hasattr(exc, "read") else b""
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            text = raw.decode("utf-8", errors="replace")
            parsed = _try_parse_json(text)
            return HttpResponse(exc.code, text, parsed, elapsed_ms)
        except Exception as exc:  # pragma: no cover - network/runtime issue
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return HttpResponse(0, "", None, elapsed_ms, network_error=str(exc))


def _try_parse_json(text: str) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}

    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def _looks_like_encrypted_blob(value: str) -> bool:
    # Expected form from ui/lib/userStore.js: iv.tag.ciphertext (base64-ish)
    parts = str(value or "").split(".")
    if len(parts) != 3:
        return False
    pattern = re.compile(r"^[A-Za-z0-9+/=]+$")
    return all(bool(pattern.match(part)) for part in parts)


def _is_world_or_group_readable(path: Path) -> bool:
    if os.name != "posix":
        return False
    mode = path.stat().st_mode
    return bool(mode & (stat.S_IRGRP | stat.S_IROTH))


def run_api_checks(args: argparse.Namespace, findings: list[Finding]) -> None:
    client = SessionHttpClient(args.base_url, args.timeout)

    def add(name: str, ok: bool, details: str) -> None:
        findings.append(Finding(name, "PASS" if ok else "FAIL", details))

    def add_skip(name: str, reason: str) -> None:
        findings.append(Finding(name, "SKIP", reason))

    for path in ("/api/users", "/api/mt5-accounts", "/api/config"):
        resp = client.call("GET", path)
        if resp.network_error:
            add(f"Unauthenticated blocked {path}", False, f"Network error: {resp.network_error}")
            continue
        add(
            f"Unauthenticated blocked {path}",
            resp.status == 401,
            f"Expected HTTP 401, got {resp.status}; body={resp.body_text!r}",
        )

    if args.user_username and args.user_password:
        login = client.call(
            "POST",
            "/api/login",
            payload={"username": args.user_username, "password": args.user_password},
        )
        if login.status != 200:
            add(
                "User login for authorization checks",
                False,
                f"Expected HTTP 200, got {login.status}; body={login.body_text!r}",
            )
        else:
            add("User login for authorization checks", True, "User login succeeded")

            users_resp = client.call("GET", "/api/users")
            add(
                "Non-admin blocked from /api/users",
                users_resp.status == 403,
                f"Expected HTTP 403, got {users_resp.status}; body={users_resp.body_text!r}",
            )

            mt5_resp = client.call("GET", "/api/mt5-accounts")
            add(
                "Non-admin blocked from /api/mt5-accounts",
                mt5_resp.status == 403,
                f"Expected HTTP 403, got {mt5_resp.status}; body={mt5_resp.body_text!r}",
            )

            config_resp = client.call("GET", "/api/config")
            if config_resp.status != 200:
                add(
                    "Authenticated /api/config access",
                    False,
                    f"Expected HTTP 200 for config endpoint, got {config_resp.status}; body={config_resp.body_text!r}",
                )
            else:
                leaked = _extract_leaked_sensitive_keys(config_resp.body_json)
                add(
                    "Sensitive keys redacted in /api/config for non-admin",
                    len(leaked) == 0,
                    "No sensitive keys leaked" if not leaked else f"Leaked keys: {', '.join(leaked)}",
                )
    else:
        add_skip("User role authorization checks", "Provide --user-username and --user-password")

    if args.admin_username and args.admin_password:
        admin_client = SessionHttpClient(args.base_url, args.timeout)
        login = admin_client.call(
            "POST",
            "/api/login",
            payload={"username": args.admin_username, "password": args.admin_password},
        )
        if login.status != 200:
            add(
                "Admin login for redaction checks",
                False,
                f"Expected HTTP 200, got {login.status}; body={login.body_text!r}",
            )
            return

        add("Admin login for redaction checks", True, "Admin login succeeded")

        users_resp = admin_client.call("GET", "/api/users")
        if users_resp.status != 200 or not isinstance(users_resp.body_json, dict):
            add(
                "Admin /api/users response available",
                False,
                f"Expected HTTP 200 JSON, got {users_resp.status}; body={users_resp.body_text!r}",
            )
        else:
            leaked_passwords = _users_api_contains_passwords(users_resp.body_json)
            add(
                "Admin /api/users redacts passwords",
                not leaked_passwords,
                "No plaintext password fields in /api/users response"
                if not leaked_passwords
                else "Password fields are present in /api/users response",
            )

        mt5_resp = admin_client.call("GET", "/api/mt5-accounts")
        if mt5_resp.status != 200 or not isinstance(mt5_resp.body_json, dict):
            add(
                "Admin /api/mt5-accounts response available",
                False,
                f"Expected HTTP 200 JSON, got {mt5_resp.status}; body={mt5_resp.body_text!r}",
            )
        else:
            leaked_fields = _mt5_accounts_api_contains_passwords(mt5_resp.body_json)
            add(
                "Admin /api/mt5-accounts redacts passwords",
                not leaked_fields,
                "No password fields in /api/mt5-accounts response"
                if not leaked_fields
                else f"Password-like fields found in account objects: {', '.join(leaked_fields)}",
            )

        config_resp = admin_client.call("GET", "/api/config")
        if config_resp.status != 200:
            add(
                "Admin /api/config response available",
                False,
                f"Expected HTTP 200, got {config_resp.status}; body={config_resp.body_text!r}",
            )
        else:
            leaked = _extract_leaked_sensitive_keys(config_resp.body_json)
            add(
                "Admin /api/config redacts sensitive keys",
                len(leaked) == 0,
                "No sensitive keys leaked" if not leaked else f"Leaked keys: {', '.join(leaked)}",
            )
    else:
        add_skip("Admin redaction checks", "Provide --admin-username and --admin-password")


def _extract_leaked_sensitive_keys(payload: Any) -> list[str]:
    if not isinstance(payload, dict):
        return []
    values = payload.get("values")
    if not isinstance(values, dict):
        return []

    leaked: list[str] = []
    for key in SENSITIVE_CONFIG_KEYS:
        raw = values.get(key)
        text = str(raw or "").strip().strip('"')
        if text:
            leaked.append(key)
    return leaked


def _users_api_contains_passwords(payload: dict[str, Any]) -> bool:
    users = payload.get("users")
    if not isinstance(users, list):
        return False

    for user in users:
        if isinstance(user, dict) and "password" in user and str(user.get("password") or ""):
            return True
    return False


def _mt5_accounts_api_contains_passwords(payload: dict[str, Any]) -> list[str]:
    accounts = payload.get("accounts")
    if not isinstance(accounts, list):
        return []

    bad_fields: set[str] = set()
    for account in accounts:
        if not isinstance(account, dict):
            continue
        for key in account.keys():
            if "password" in str(key).lower() and key != "hasPassword":
                bad_fields.add(str(key))
    return sorted(bad_fields)


def run_local_file_db_checks(args: argparse.Namespace, findings: list[Finding]) -> None:
    def add(name: str, ok: bool, details: str) -> None:
        findings.append(Finding(name, "PASS" if ok else "FAIL", details))

    def add_skip(name: str, reason: str) -> None:
        findings.append(Finding(name, "SKIP", reason))

    env_path = Path(args.env_file)
    if not env_path.is_absolute():
        env_path = (Path.cwd() / env_path).resolve()

    if env_path.exists():
        env_values = _read_env_file(env_path)

        mt5_profiles = env_values.get("MT5_ACCOUNT_PROFILES", "")
        contains_profile_password = '"password"' in mt5_profiles or "'password'" in mt5_profiles
        add(
            "MT5 profiles not stored with plaintext passwords in env",
            not contains_profile_password,
            "No password field detected in MT5_ACCOUNT_PROFILES"
            if not contains_profile_password
            else f"MT5_ACCOUNT_PROFILES appears to contain plaintext passwords in {env_path}",
        )

        for key in ["TV_WEBHOOK_SECRET", "MT5_PASSWORD", "CONFIG_DB_ENCRYPTION_KEY"]:
            value = str(env_values.get(key, "")).strip().strip('"')
            add(
                f"{key} not stored plaintext in env",
                value == "",
                f"{key} is not set in env" if value == "" else f"{key} is present as plaintext in {env_path}",
            )

        if os.name == "posix":
            readable = _is_world_or_group_readable(env_path)
            add(
                "Env file permissions are private",
                not readable,
                "Env file is not group/world-readable"
                if not readable
                else f"Env file permissions are too open for {env_path}",
            )
        else:
            add_skip("Env file permission ACL check", "Non-posix OS: inspect ACLs manually")
    else:
        add_skip("Env plaintext checks", f"Env file not found: {env_path}")

    users_db = Path(args.users_db)
    if not users_db.is_absolute():
        users_db = (Path.cwd() / users_db).resolve()

    if users_db.exists():
        try:
            conn = sqlite3.connect(str(users_db))
            cur = conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users'")
            has_users = cur.fetchone() is not None
            if not has_users:
                add("Users DB schema exists", False, f"No users table found in {users_db}")
            else:
                add("Users DB schema exists", True, "Users table found")

                cur.execute("PRAGMA table_info(users)")
                columns = [str(row[1]) for row in cur.fetchall()]
                add(
                    "Users table has no plaintext password column",
                    "password" not in [c.lower() for c in columns],
                    "No plaintext password column"
                    if "password" not in [c.lower() for c in columns]
                    else "Found plaintext password column in users table",
                )

                if "password_enc" in columns:
                    cur.execute("SELECT password_enc FROM users LIMIT 50")
                    samples = [str(row[0] or "") for row in cur.fetchall()]
                    looks_encrypted = all(_looks_like_encrypted_blob(value) for value in samples if value)
                    add(
                        "Stored user secrets are encrypted blobs",
                        looks_encrypted,
                        "password_enc values look encrypted"
                        if looks_encrypted
                        else "Some password_enc values do not look encrypted",
                    )
                else:
                    add("Stored user secrets are encrypted blobs", False, "password_enc column is missing")
            conn.close()
        except Exception as exc:
            add("Users DB inspection", False, f"Failed reading users DB: {exc}")
    else:
        add_skip("Users DB inspection", f"Users DB not found: {users_db}")

    state_db = Path(args.state_db)
    if not state_db.is_absolute():
        state_db = (Path.cwd() / state_db).resolve()

    if state_db.exists():
        try:
            conn = sqlite3.connect(str(state_db))
            cur = conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='runtime_state'")
            has_runtime = cur.fetchone() is not None
            if not has_runtime:
                add_skip("State DB sensitive payload scan", "runtime_state table not found")
            else:
                cur.execute(
                    """
                    SELECT state_key, payload
                    FROM runtime_state
                    WHERE lower(payload) LIKE '%password%'
                       OR lower(payload) LIKE '%secret%'
                       OR lower(payload) LIKE '%token%'
                    LIMIT 20
                    """
                )
                rows = cur.fetchall()
                add(
                    "State DB payloads do not contain obvious secrets",
                    len(rows) == 0,
                    "No obvious secret-like strings in runtime_state payloads"
                    if len(rows) == 0
                    else f"Found {len(rows)} runtime_state rows containing secret-like text",
                )
            conn.close()
        except Exception as exc:
            add("State DB inspection", False, f"Failed reading state DB: {exc}")
    else:
        add_skip("State DB inspection", f"State DB not found: {state_db}")


def print_report(findings: list[Finding]) -> int:
    width = max((len(item.name) for item in findings), default=10)
    counts = {"PASS": 0, "FAIL": 0, "SKIP": 0}

    print("\nSecrets Exposure Security Suite")
    print("-" * (width + 45))
    for item in findings:
        counts[item.status] = counts.get(item.status, 0) + 1
        print(f"[{item.status:<4}] {item.name:<{width}}  {item.details}")
    print("-" * (width + 45))
    print(f"PASS={counts['PASS']}  FAIL={counts['FAIL']}  SKIP={counts['SKIP']}")

    return 1 if counts["FAIL"] > 0 else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Check whether user accounts/passwords can be retrieved via API, env files, or SQLite stores. "
            "This is an audit tool: FAIL means retrievable or insufficiently protected."
        )
    )

    parser.add_argument("--base-url", default="http://127.0.0.1:3000", help="UI base URL for API checks")
    parser.add_argument("--timeout", type=float, default=6.0, help="HTTP timeout in seconds")

    parser.add_argument("--user-username", default="", help="Non-admin username for authorization checks")
    parser.add_argument("--user-password", default="", help="Non-admin password for authorization checks")
    parser.add_argument("--admin-username", default="", help="Admin username for redaction checks")
    parser.add_argument("--admin-password", default="", help="Admin password for redaction checks")

    parser.add_argument(
        "--env-file",
        default="deployment/env/.env.production",
        help="Path to deployed env file to inspect for plaintext secrets",
    )
    parser.add_argument(
        "--users-db",
        default="deployment/env/ui-users.db",
        help="Path to UI users SQLite DB",
    )
    parser.add_argument(
        "--state-db",
        default="mt5_trading_state.db",
        help="Path to bot state SQLite DB",
    )

    parser.add_argument(
        "--skip-api",
        action="store_true",
        help="Skip remote API checks (run local file/DB checks only)",
    )
    parser.add_argument(
        "--skip-local",
        action="store_true",
        help="Skip local file/DB checks (run API checks only)",
    )

    return parser


def main() -> int:
    args = build_parser().parse_args()
    findings: list[Finding] = []

    print("Running secrets exposure security suite...")

    if not args.skip_api:
        run_api_checks(args, findings)
    if not args.skip_local:
        run_local_file_db_checks(args, findings)

    return print_report(findings)


if __name__ == "__main__":
    sys.exit(main())

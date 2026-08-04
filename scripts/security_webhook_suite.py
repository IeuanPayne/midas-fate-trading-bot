#!/usr/bin/env python3
"""Webhook security test suite for a running TradingView->MT5 bot endpoint.

What this script does:
- Runs safe-by-default HTTP security checks against the webhook listener.
- Verifies rejection behavior for bad secrets, malformed payloads, and allowlist
    violations.
- Can optionally run a replay/duplicate test with a valid payload.

Safety:
- Default mode avoids valid trade payloads.
- The replay test is dangerous and can place live trades when enabled.

Examples:
1) Safe webhook suite against VPS:
     /Users/ieuanpayne/code/trading-bot-binance/.venv/bin/python scripts/security_webhook_suite.py \
         --base-url http://62.216.75.144 \
         --webhook-path /tradingview/webhook \
         --secret YOUR_WEBHOOK_SECRET \
         --allowed-symbols XAUUSD,EURAUD \
         --allowed-timeframes 5m \
         --flood-count 50

2) Dangerous replay/duplicate check (can place live orders):
     /Users/ieuanpayne/code/trading-bot-binance/.venv/bin/python scripts/security_webhook_suite.py \
         --base-url http://62.216.75.144 \
         --webhook-path /tradingview/webhook \
         --secret YOUR_WEBHOOK_SECRET \
         --dangerous-replay-test \
         --dangerous-symbol XAUUSD \
         --dangerous-timeframe 5m \
         --dangerous-side buy
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib import error, request


@dataclass
class Response:
    status: int
    body_text: str
    body_json: Any
    elapsed_ms: float
    network_error: str | None = None


@dataclass
class TestResult:
    name: str
    status: str
    details: str


def _normalize_path(path: str) -> str:
    if not path:
        return "/"
    return path if path.startswith("/") else f"/{path}"


def _parse_csv(value: str) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _pick_disallowed_symbol(allowed_symbols: list[str]) -> str:
    candidates = ["BTCUSDT", "ETHUSD", "EURUSD", "XAGUSD"]
    upper_allowed = {item.upper() for item in allowed_symbols}
    for candidate in candidates:
        if candidate.upper() not in upper_allowed:
            return candidate
    return "NOTALLOWED"


def _pick_disallowed_timeframe(allowed_timeframes: list[str]) -> str:
    candidates = ["1m", "3m", "15m", "1h"]
    lower_allowed = {item.lower() for item in allowed_timeframes}
    for candidate in candidates:
        if candidate.lower() not in lower_allowed:
            return candidate
    return "99m"


def _http_json(
    method: str,
    url: str,
    *,
    json_payload: Any | None = None,
    raw_body: bytes | None = None,
    timeout: float = 5.0,
) -> Response:
    if json_payload is not None and raw_body is not None:
        raise ValueError("Provide json_payload or raw_body, not both")

    if json_payload is not None:
        body = json.dumps(json_payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
    elif raw_body is not None:
        body = raw_body
        headers = {"Content-Type": "application/json"}
    else:
        body = None
        headers = {}

    req = request.Request(url=url, data=body, method=method.upper(), headers=headers)

    started = time.perf_counter()
    try:
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            text = raw.decode("utf-8", errors="replace")
            parsed: Any
            try:
                parsed = json.loads(text) if text else None
            except json.JSONDecodeError:
                parsed = None
            return Response(status=resp.status, body_text=text, body_json=parsed, elapsed_ms=elapsed_ms)
    except error.HTTPError as exc:
        raw = exc.read() if hasattr(exc, "read") else b""
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        text = raw.decode("utf-8", errors="replace")
        parsed = None
        try:
            parsed = json.loads(text) if text else None
        except json.JSONDecodeError:
            parsed = None
        return Response(status=exc.code, body_text=text, body_json=parsed, elapsed_ms=elapsed_ms)
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return Response(status=0, body_text="", body_json=None, elapsed_ms=elapsed_ms, network_error=str(exc))


def _ok(condition: bool, details_ok: str, details_fail: str) -> tuple[bool, str]:
    return (True, details_ok) if condition else (False, details_fail)


def _assert_status(resp: Response, expected: int) -> tuple[bool, str]:
    return _ok(
        resp.status == expected,
        f"HTTP {resp.status} in {resp.elapsed_ms:.1f}ms",
        f"Expected HTTP {expected}, got {resp.status}; body={resp.body_text!r}",
    )


def _assert_status_and_error(resp: Response, expected_status: int, expected_error_fragment: str) -> tuple[bool, str]:
    if resp.network_error:
        return False, f"Network error: {resp.network_error}"
    if resp.status != expected_status:
        return False, f"Expected HTTP {expected_status}, got {resp.status}; body={resp.body_text!r}"

    payload = resp.body_json if isinstance(resp.body_json, dict) else {}
    error_value = str(payload.get("error", ""))
    if expected_error_fragment not in error_value:
        return (
            False,
            f"Expected error containing {expected_error_fragment!r}, got {error_value!r}; body={resp.body_text!r}",
        )
    return True, f"HTTP {resp.status} error={error_value!r} ({resp.elapsed_ms:.1f}ms)"


def run_suite(args: argparse.Namespace) -> list[TestResult]:
    results: list[TestResult] = []

    base_url = args.base_url.rstrip("/")
    webhook_path = _normalize_path(args.webhook_path)
    webhook_url = f"{base_url}{webhook_path}"
    root_url = f"{base_url}/"
    wrong_path_url = f"{base_url}{webhook_path.rstrip('/')}/wrong"

    allowed_symbols = _parse_csv(args.allowed_symbols)
    allowed_timeframes = _parse_csv(args.allowed_timeframes)

    def add_result(name: str, passed: bool, details: str) -> None:
        results.append(TestResult(name=name, status="PASS" if passed else "FAIL", details=details))

    def add_skip(name: str, reason: str) -> None:
        results.append(TestResult(name=name, status="SKIP", details=reason))

    # Baseline endpoint behavior.
    resp = _http_json("GET", root_url, timeout=args.timeout)
    passed, details = _assert_status(resp, 200)
    add_result("Root GET health", passed, details)

    resp = _http_json("HEAD", root_url, timeout=args.timeout)
    passed, details = _assert_status(resp, 200)
    add_result("Root HEAD health", passed, details)

    # Path/method handling.
    resp = _http_json("POST", wrong_path_url, json_payload={"any": "thing"}, timeout=args.timeout)
    passed, details = _assert_status_and_error(resp, 404, "not_found")
    add_result("Wrong webhook path rejected", passed, details)

    resp = _http_json("POST", webhook_url, raw_body=b"", timeout=args.timeout)
    passed, details = _assert_status_and_error(resp, 400, "empty_body")
    add_result("Empty body rejected", passed, details)

    resp = _http_json("POST", webhook_url, raw_body=b"{bad-json}", timeout=args.timeout)
    passed, details = _assert_status(resp, 400)
    if passed:
        details = f"HTTP 400 in {resp.elapsed_ms:.1f}ms"
    add_result("Malformed JSON rejected", passed, details)

    resp = _http_json("POST", webhook_url, json_payload=["not-an-object"], timeout=args.timeout)
    passed, details = _assert_status_and_error(resp, 400, "JSON payload must be an object")
    add_result("JSON array payload rejected", passed, details)

    # Auth and validation checks with intentionally non-tradable payloads.
    bad_secret_payload = {
        "secret": "invalid-secret",
        "strategy_id": "sec-suite",
        "signal_id": f"sec-bad-secret-{uuid.uuid4().hex[:8]}",
        "symbol": "XAUUSD",
        "timeframe": "5m",
        "side": "buy",
    }
    resp = _http_json("POST", webhook_url, json_payload=bad_secret_payload, timeout=args.timeout)
    passed, details = _assert_status_and_error(resp, 400, "invalid secret")
    add_result("Invalid secret rejected", passed, details)

    if not args.secret:
        add_skip("Valid secret + missing symbol rejected", "Provide --secret to run this check")
        add_skip("Valid secret + invalid side rejected", "Provide --secret to run this check")
        add_skip("Valid secret + disallowed symbol rejected", "Provide --secret and --allowed-symbols")
        add_skip("Valid secret + disallowed timeframe rejected", "Provide --secret and --allowed-timeframes")
    else:
        payload_missing_symbol = {
            "secret": args.secret,
            "strategy_id": "sec-suite",
            "signal_id": f"sec-missing-symbol-{uuid.uuid4().hex[:8]}",
            "timeframe": "5m",
            "side": "buy",
        }
        resp = _http_json("POST", webhook_url, json_payload=payload_missing_symbol, timeout=args.timeout)
        passed, details = _assert_status_and_error(resp, 400, "symbol is required")
        add_result("Valid secret + missing symbol rejected", passed, details)

        payload_invalid_side = {
            "secret": args.secret,
            "strategy_id": "sec-suite",
            "signal_id": f"sec-invalid-side-{uuid.uuid4().hex[:8]}",
            "symbol": "XAUUSD",
            "timeframe": "5m",
            "side": "hold",
        }
        resp = _http_json("POST", webhook_url, json_payload=payload_invalid_side, timeout=args.timeout)
        passed, details = _assert_status_and_error(resp, 400, "side must be one of")
        add_result("Valid secret + invalid side rejected", passed, details)

        if allowed_symbols:
            disallowed_symbol = _pick_disallowed_symbol(allowed_symbols)
            payload_disallowed_symbol = {
                "secret": args.secret,
                "strategy_id": "sec-suite",
                "signal_id": f"sec-disallowed-symbol-{uuid.uuid4().hex[:8]}",
                "symbol": disallowed_symbol,
                "timeframe": allowed_timeframes[0] if allowed_timeframes else "5m",
                "side": "buy",
            }
            resp = _http_json("POST", webhook_url, json_payload=payload_disallowed_symbol, timeout=args.timeout)
            passed, details = _assert_status_and_error(resp, 400, "is not allowed")
            add_result("Valid secret + disallowed symbol rejected", passed, details)
        else:
            add_skip("Valid secret + disallowed symbol rejected", "Provide --allowed-symbols to verify allowlist enforcement")

        if allowed_timeframes:
            disallowed_timeframe = _pick_disallowed_timeframe(allowed_timeframes)
            payload_disallowed_timeframe = {
                "secret": args.secret,
                "strategy_id": "sec-suite",
                "signal_id": f"sec-disallowed-timeframe-{uuid.uuid4().hex[:8]}",
                "symbol": allowed_symbols[0] if allowed_symbols else "XAUUSD",
                "timeframe": disallowed_timeframe,
                "side": "buy",
            }
            resp = _http_json("POST", webhook_url, json_payload=payload_disallowed_timeframe, timeout=args.timeout)
            passed, details = _assert_status_and_error(resp, 400, "is not allowed")
            add_result("Valid secret + disallowed timeframe rejected", passed, details)
        else:
            add_skip(
                "Valid secret + disallowed timeframe rejected",
                "Provide --allowed-timeframes to verify timeframe allowlist enforcement",
            )

    # Basic abuse-resilience flood with invalid secret.
    if args.flood_count > 0:
        flood_failures = 0
        max_ms = 0.0
        for index in range(args.flood_count):
            payload = {
                "secret": "invalid-secret",
                "strategy_id": "sec-suite",
                "signal_id": f"sec-flood-{index}-{uuid.uuid4().hex[:6]}",
                "symbol": "XAUUSD",
                "timeframe": "5m",
                "side": "buy",
            }
            resp = _http_json("POST", webhook_url, json_payload=payload, timeout=args.timeout)
            max_ms = max(max_ms, resp.elapsed_ms)
            if resp.status != 400:
                flood_failures += 1

        passed, details = _ok(
            flood_failures == 0,
            f"{args.flood_count} invalid requests all rejected as HTTP 400 (max latency {max_ms:.1f}ms)",
            f"{flood_failures}/{args.flood_count} invalid requests were not HTTP 400",
        )
        add_result("Invalid-secret flood resilience", passed, details)
    else:
        add_skip("Invalid-secret flood resilience", "Use --flood-count N to enable")

    # Optional replay/duplicate check. This can place real orders if payload passes all gates.
    if args.dangerous_replay_test:
        if not args.secret:
            add_result(
                "Dangerous replay/duplicate test",
                False,
                "--dangerous-replay-test requires --secret",
            )
        elif not args.dangerous_symbol or not args.dangerous_timeframe:
            add_result(
                "Dangerous replay/duplicate test",
                False,
                "Set --dangerous-symbol and --dangerous-timeframe",
            )
        else:
            replay_signal_id = f"sec-replay-{uuid.uuid4().hex[:10]}"
            payload = {
                "secret": args.secret,
                "strategy_id": "sec-suite",
                "signal_id": replay_signal_id,
                "symbol": args.dangerous_symbol,
                "timeframe": args.dangerous_timeframe,
                "side": args.dangerous_side,
            }
            first = _http_json("POST", webhook_url, json_payload=payload, timeout=args.timeout)
            second = _http_json("POST", webhook_url, json_payload=payload, timeout=args.timeout)

            if first.status != 200:
                add_result(
                    "Dangerous replay/duplicate test",
                    False,
                    f"First request expected HTTP 200, got {first.status}; body={first.body_text!r}",
                )
            elif second.status != 200:
                add_result(
                    "Dangerous replay/duplicate test",
                    False,
                    f"Second request expected HTTP 200, got {second.status}; body={second.body_text!r}",
                )
            else:
                duplicate_detected = False
                if isinstance(second.body_json, dict):
                    if second.body_json.get("status") == "duplicate":
                        duplicate_detected = True
                    if second.body_json.get("status") == "multi":
                        items = second.body_json.get("results")
                        if isinstance(items, list):
                            duplicate_detected = any(
                                isinstance(item, dict) and item.get("status") == "duplicate" for item in items
                            )

                passed, details = _ok(
                    duplicate_detected,
                    f"Replay detected for signal_id={replay_signal_id}",
                    f"Replay did not show duplicate status; second body={second.body_text!r}",
                )
                add_result("Dangerous replay/duplicate test", passed, details)
    else:
        add_skip(
            "Dangerous replay/duplicate test",
            "Disabled by default. Enable with --dangerous-replay-test (can place live trades).",
        )

    return results


def print_report(results: list[TestResult]) -> int:
    name_width = max(len(item.name) for item in results) if results else 10
    summary = {"PASS": 0, "FAIL": 0, "SKIP": 0}

    print("\nSecurity Webhook Test Suite Results")
    print("-" * (name_width + 40))
    for item in results:
        summary[item.status] = summary.get(item.status, 0) + 1
        print(f"[{item.status:<4}] {item.name:<{name_width}}  {item.details}")

    print("-" * (name_width + 40))
    print(f"PASS={summary['PASS']}  FAIL={summary['FAIL']}  SKIP={summary['SKIP']}")

    return 1 if summary["FAIL"] > 0 else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run security-focused tests against a running TradingView webhook bot. "
            "Safe checks run by default and avoid valid trade payloads."
        )
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8080", help="Base URL of the running bot")
    parser.add_argument("--webhook-path", default="/tradingview/webhook", help="Webhook path")
    parser.add_argument("--secret", default="", help="Webhook secret for validation checks")
    parser.add_argument(
        "--allowed-symbols",
        default="",
        help="CSV of configured TV_ALLOWED_SYMBOLS for allowlist enforcement checks",
    )
    parser.add_argument(
        "--allowed-timeframes",
        default="",
        help="CSV of configured TV_ALLOWED_TIMEFRAMES for allowlist enforcement checks",
    )
    parser.add_argument("--timeout", type=float, default=5.0, help="HTTP request timeout in seconds")
    parser.add_argument(
        "--flood-count",
        type=int,
        default=20,
        help="Number of invalid-secret requests for basic abuse-resilience checks",
    )

    parser.add_argument(
        "--dangerous-replay-test",
        action="store_true",
        help="Enable replay/duplicate test with a valid payload (can place real orders)",
    )
    parser.add_argument("--dangerous-symbol", default="", help="Symbol for dangerous replay test")
    parser.add_argument("--dangerous-timeframe", default="", help="Timeframe for dangerous replay test")
    parser.add_argument(
        "--dangerous-side",
        choices=["buy", "sell", "long", "short"],
        default="buy",
        help="Side for dangerous replay test payload",
    )

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    print("Running webhook security suite...")
    print(f"Target: {args.base_url.rstrip('/')}{_normalize_path(args.webhook_path)}")
    print("Mode: safe-by-default (no valid trade payloads unless dangerous replay test is enabled)")

    results = run_suite(args)
    return print_report(results)


if __name__ == "__main__":
    sys.exit(main())

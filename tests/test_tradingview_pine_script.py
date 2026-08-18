from __future__ import annotations

import json
import re
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "tradingview_playbit_ema.pine"


def _pine_source() -> str:
    return SCRIPT_PATH.read_text(encoding="utf-8")


def test_pine_script_defaults_to_anchor_close_touch_mode():
    source = _pine_source()

    assert 'touchEmaSource = input.string("Anchor Close", "Touch EMA"' in source
    assert '"Anchor High", "Anchor Close"' in source
    assert 'anchorEmaLen = input.int(200, "Anchor EMA Length", minval=1)' in source


def test_pine_script_uses_wick_touch_logic():
    source = _pine_source()

    assert "touchedEma = low <= touchEma and high >= touchEma" in source
    assert "referenceLine = touchEma" in source
    assert "if touchedEma" in source
    assert "if close > referenceLine" in source
    assert "else if close < referenceLine" in source
    assert "useAnchorBandTouch" not in source
    assert "anchorBandTop and high >= anchorBandBottom" not in source
    assert "bodyTouchEma = math.min(open, close) <= touchEma and math.max(open, close) >= touchEma" not in source


def test_pine_script_does_not_use_rearm_or_distance_gates():
    source = _pine_source()

    assert "Rearm Distance From Touch EMA (%)" not in source
    assert "Max Close Distance To Touch EMA (%)" not in source
    assert "Max EMA Channel Width (%)" not in source
    assert "longTouchArmed" not in source
    assert "shortTouchArmed" not in source


def test_pine_script_supports_anchor_color_modes():
    source = _pine_source()

    assert 'anchorColorMode = input.string("Price Relative", "Anchor Color Mode", options=["Fixed", "Slope", "Price Relative"])' in source
    assert "anchorBull = anchorColorMode == \"Fixed\" ? true : anchorColorMode == \"Slope\" ? anchorSlopeUp : close >= anchorClose" in source
    assert "activeAnchorHighColor = anchorBull ? anchorHighColor : anchorBearHighColor" in source
    assert "activeAnchorCloseColor = anchorBull ? anchorCloseColor : anchorBearCloseColor" in source


def test_pine_script_plots_anchor_band_with_active_colors():
    source = _pine_source()

    assert "pAnchorHigh = plot(showAnchorBand ? anchorHigh : na, color=activeAnchorHighColor, linewidth=anchorLineWidth" in source
    assert "pAnchorClose = plot(showAnchorBand ? anchorClose : na, color=activeAnchorCloseColor, linewidth=anchorLineWidth" in source
    assert "fill(pAnchorHigh, pAnchorClose, color=showAnchorBand ? color.new(activeAnchorCloseColor, anchorFillTransparency) : na, fillgaps=true)" in source


def test_pine_script_spec_v2_confirm_buffer_requires_clearance_past_band():
    source = _pine_source()

    assert 'specConfirmBuffer = input.float(0.5, "Spec Confirm Buffer (price units, 0 = off)", minval=0.0' in source
    assert "confirmed = specEntryOnTouch ? touched : touched and close >= specTop + specConfirmBuffer" in source
    assert "confirmed = specEntryOnTouch ? touched : touched and close <= specBot - specConfirmBuffer" in source


def test_pine_script_spec_v2_chop_filter_gates_arming_on_anchor_slope():
    source = _pine_source()

    assert 'specChopFilterLookback = input.int(20, "Chop Filter Lookback Bars", minval=1)' in source
    assert 'specChopFilterMinSlope = input.float(0.0, "Chop Filter Min Anchor Slope (price units, 0 = off)", minval=0.0' in source
    assert "specAnchorSlopeDistance = math.abs(anchorClose - nz(anchorClose[specChopFilterLookback], anchorClose))" in source
    assert "specIsTrending = specChopFilterMinSlope <= 0 or specAnchorSlopeDistance >= specChopFilterMinSlope" in source
    assert 'else if specLastOuterState == "BELOW" and specState == "ABOVE"' in source
    assert 'else if specLastOuterState == "ABOVE" and specState == "BELOW"' in source


def test_pine_script_spec_v2_chop_filter_retries_arm_instead_of_losing_state():
    source = _pine_source()

    # A chop-blocked reversal must not permanently overwrite specLastOuterState,
    # otherwise the state machine forgets the breakout and never retries the arm.
    assert 'if specLastOuterState == "IN_CHANNEL"' in source
    assert source.count("specLastOuterState := specState") == 3


def test_pine_script_long_and_short_alert_payloads_are_valid_json_templates():
    source = _pine_source()
    payloads = re.findall(r"alertcondition\([^\n]+message='([^']+)'\)", source)

    assert len(payloads) == 2

    for payload in payloads:
        rendered = (
            payload.replace("{{ticker}}", "XAUUSD")
            .replace("{{interval}}", "15m")
            .replace("{{timenow}}", "2026-07-21T23:15:00Z")
            .replace("YOUR_TV_WEBHOOK_SECRET", "test-secret")
        )
        decoded = json.loads(rendered)

        assert decoded["secret"] == "test-secret"
        assert decoded["symbol"] == "XAUUSD"
        assert decoded["timeframe"] == "15m"
        assert decoded["strategy_id"] == "pb-ema"
        assert decoded["side"] in {"buy", "sell"}

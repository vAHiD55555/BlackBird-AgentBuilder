"""Deterministic market-regime classifier.

The model may explain a regime, but it never computes the gate. These rules are
small, testable and produce the same answer for the same data.

WAIT (UNKNOWN) is the default: stale data, too few points, flat prices or
ambiguous evidence all return UNKNOWN.
"""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass

from .contracts import MarketSnapshot, RegimeResult

LABELS = ("TREND_UP", "TREND_DOWN", "RANGE", "HIGH_VOLATILITY", "LOW_LIQUIDITY", "UNKNOWN")

# Thresholds are configurable constants, not hidden magic.
TREND_THRESHOLD = 0.004          # 0.4% net move across the window
HIGH_VOL_THRESHOLD = 0.012       # 1.2% stdev / mean
RANGE_VOL_MAX = 0.006
MIN_POINTS = 5


@dataclass(frozen=True)
class RegimePolicy:
    max_age_s: float = 120.0
    min_confidence: float = 0.60
    trend_threshold: float = TREND_THRESHOLD
    high_vol_threshold: float = HIGH_VOL_THRESHOLD
    range_vol_max: float = RANGE_VOL_MAX
    min_points: int = MIN_POINTS


def _features(closes: tuple[float, ...]) -> dict:
    first, last = closes[0], closes[-1]
    mean = statistics.fmean(closes)
    vol = (statistics.pstdev(closes) / mean) if mean else 1.0
    move = (last - first) / first if first else 0.0
    return {"move": move, "vol": vol, "mean": mean, "points": len(closes)}


def classify(
    snapshot: MarketSnapshot | None,
    policy: RegimePolicy | None = None,
    now: float | None = None,
) -> RegimeResult:
    policy = policy or RegimePolicy()
    now = now if now is not None else time.time()

    if snapshot is None:
        return RegimeResult("UNKNOWN", 0.0, "داده بازار در دسترس نیست؛ منتظر می‌مانم.", False, {})

    age = snapshot.age_s(now)
    if age > policy.max_age_s:
        return RegimeResult(
            "UNKNOWN", 0.0,
            f"داده بازار کهنه است ({int(age)} ثانیه). تصمیم‌گیری متوقف است.",
            False, {"age_s": age},
        )

    closes = tuple(c for c in snapshot.closes if c > 0)
    if len(closes) < policy.min_points:
        return RegimeResult(
            "UNKNOWN", 0.0,
            f"تعداد نقاط داده کافی نیست ({len(closes)}).",
            False, {"points": len(closes)},
        )

    f = _features(closes)
    move, vol = f["move"], f["vol"]

    if vol >= policy.high_vol_threshold:
        confidence = min(0.95, 0.60 + (vol - policy.high_vol_threshold) * 20)
        return RegimeResult(
            "HIGH_VOLATILITY", round(confidence, 2),
            f"نوسان بالا ({vol * 100:.1f}%).",
            True, f,
        )

    if abs(move) >= policy.trend_threshold and vol < policy.high_vol_threshold:
        direction = "TREND_UP" if move > 0 else "TREND_DOWN"
        confidence = min(0.95, 0.60 + abs(move) * 20)
        word = "صعودی" if move > 0 else "نزولی"
        return RegimeResult(
            direction, round(confidence, 2),
            f"روند {word} به اندازه {move * 100:.2f}% با نوسان {vol * 100:.1f}%.",
            True, f,
        )

    if vol <= policy.range_vol_max and abs(move) < policy.trend_threshold:
        confidence = min(0.90, 0.60 + (policy.range_vol_max - vol) * 20)
        return RegimeResult(
            "RANGE", round(confidence, 2),
            f"بازار خنثی؛ تغییر خالص {move * 100:.2f}% و نوسان {vol * 100:.1f}%.",
            True, f,
        )

    return RegimeResult(
        "UNKNOWN", 0.0,
        f"شواهد کافی برای تشخیص رژیم نیست (تغییر {move * 100:.2f}%، نوسان {vol * 100:.1f}%).",
        True, f,
    )


def gated_label(result: RegimeResult, min_confidence: float) -> str:
    """Collapse low-confidence or bad-data results to UNKNOWN."""
    if not result.data_ok or result.label == "UNKNOWN":
        return "UNKNOWN"
    if result.confidence < min_confidence:
        return "UNKNOWN"
    return result.label

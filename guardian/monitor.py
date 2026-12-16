"""Independent passive monitoring probes.

A probe is one read-only GET against an explicitly configured target. The
target list is deployment configuration, never model or request input, so this
module cannot be turned into an arbitrary URL fetcher by chat output.

The same probes can be run by the Guardian API (ADMIN only) or by
``scripts/monitor_probe.py`` from a separate host/cron job. Only status,
latency and response headers are used; response bodies are not retained.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Iterable
from urllib.parse import urlparse, urlunsplit

from .security.passive import Finding, analyze_headers

MAX_TARGETS = 20
DEFAULT_TIMEOUT_S = 5.0
MIN_TIMEOUT_S = 0.1
MAX_TIMEOUT_S = 30.0

# transport(url, timeout_s) -> (http_status, headers, latency_ms)
Transport = Callable[[str, float], tuple[int, dict[str, str], float]]


@dataclass(frozen=True)
class ProbeResult:
    target: str
    checked_at: float
    latency_ms: float | None
    status: int | None
    reachable: bool
    healthy: bool
    findings: tuple[Finding, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict:
        return {
            "target": self.target,
            "checked_at": self.checked_at,
            "latency_ms": self.latency_ms,
            "status": self.status,
            "reachable": self.reachable,
            "healthy": self.healthy,
            "findings": [finding.__dict__ for finding in self.findings],
        }


@dataclass(frozen=True)
class MonitorReport:
    checked_at: float
    results: tuple[ProbeResult, ...] = ()

    @property
    def reachable_count(self) -> int:
        return sum(1 for result in self.results if result.reachable)

    @property
    def healthy_count(self) -> int:
        return sum(1 for result in self.results if result.healthy)

    @property
    def ok(self) -> bool:
        return bool(self.results) and self.healthy_count == len(self.results)

    def to_dict(self) -> dict:
        return {
            "checked_at": self.checked_at,
            "configured_targets": len(self.results),
            "reachable_targets": self.reachable_count,
            "healthy_targets": self.healthy_count,
            "ok": self.ok,
            "targets": [result.to_dict() for result in self.results],
        }


def parse_monitor_targets(raw: str | Iterable[str] | None) -> tuple[str, ...]:
    """Return valid, de-duplicated configured targets (at most MAX_TARGETS)."""
    values: list[str] = []
    if raw is None:
        return ()
    items = raw.split(",") if isinstance(raw, str) else list(raw)
    seen: set[str] = set()
    for item in items:
        canonical = _canonical_target(str(item))
        if canonical and canonical not in seen:
            seen.add(canonical)
            values.append(canonical)
        if len(values) >= MAX_TARGETS:
            break
    return tuple(values)


def _canonical_target(value: str) -> str | None:
    candidate = (value or "").strip()
    if not candidate or any(char.isspace() for char in candidate):
        return None
    parsed = urlparse(candidate)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        return None
    if parsed.username or parsed.password:
        return None
    return urlunsplit((scheme, parsed.netloc, parsed.path or "/", parsed.query, ""))


def _clamp_timeout(timeout_s: float) -> float:
    try:
        timeout = float(timeout_s)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_S
    return max(MIN_TIMEOUT_S, min(timeout, MAX_TIMEOUT_S))


def _urllib_transport(url: str, timeout_s: float) -> tuple[int, dict[str, str], float]:
    started = time.monotonic()
    request = urllib.request.Request(
        url, method="GET", headers={"User-Agent": "BlackBird-Guardian-Monitor/0.1"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            headers = {key.lower(): value for key, value in response.headers.items()}
            return int(response.status), headers, (time.monotonic() - started) * 1000.0
    except urllib.error.HTTPError as exc:
        headers = {key.lower(): value for key, value in exc.headers.items()} if exc.headers else {}
        return int(exc.code), headers, (time.monotonic() - started) * 1000.0


def probe_target(
    target: str,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    transport: Transport | None = None,
    checked_at: float | None = None,
) -> ProbeResult:
    """Probe one configured target. Network failures are findings, not errors."""
    checked_at = time.time() if checked_at is None else float(checked_at)
    raw_target = (target or "").strip()
    canonical = _canonical_target(raw_target)
    if canonical is None:
        return ProbeResult(
            target=raw_target,
            checked_at=checked_at,
            latency_ms=None,
            status=None,
            reachable=False,
            healthy=False,
            findings=(Finding(
                "monitor:invalid_target", "high",
                "نشانی مانیتورینگ معتبر نیست.",
                "نشانی کامل با طرح http/https و بدون نام کاربری/رمز وارد کن.",
            ),),
        )

    timeout = _clamp_timeout(timeout_s)
    started = time.monotonic()
    try:
        status_value, headers_value, latency_value = (transport or _urllib_transport)(
            canonical, timeout
        )
        status = int(status_value)
        headers = {
            str(key).lower(): str(value)
            for key, value in dict(headers_value or {}).items()
        }
        latency_ms = (
            max(0.0, float(latency_value))
            if latency_value is not None
            else (time.monotonic() - started) * 1000.0
        )
    except Exception as exc:  # A probe must report failure, never crash Guardian.
        return ProbeResult(
            target=canonical,
            checked_at=checked_at,
            latency_ms=(time.monotonic() - started) * 1000.0,
            status=None,
            reachable=False,
            healthy=False,
            findings=(Finding(
                "monitor:unreachable", "high",
                f"مقصد در دسترس نیست ({type(exc).__name__}).",
                "شبکه، نشانی و سلامت سرویس مقصد را بررسی کن.",
            ),),
        )

    findings: list[Finding] = list(analyze_headers(headers))
    if canonical.startswith("http://"):
        findings.append(Finding(
            "monitor:non_https", "high",
            "مقصد مانیتورینگ از HTTPS استفاده نمی‌کند.",
            "برای استقرار عمومی HTTPS را اجباری کن.",
        ))

    if status >= 500:
        findings.append(Finding(
            "monitor:service_error", "high",
            f"مقصد خطای سرور {status} برگرداند.",
            "لاگ و سلامت سرویس مقصد را بررسی کن.",
        ))
    elif status == 404:
        findings.append(Finding(
            "monitor:not_found", "medium",
            "مسیر پیکربندی‌شده در مقصد پیدا نشد.",
            "نشانی کامل مقصد مانیتورینگ را بررسی کن.",
        ))
    elif status in (401, 403):
        findings.append(Finding(
            "monitor:auth_protected", "info",
            "مقصد با احراز هویت محافظت می‌شود.",
            "برای پروب سلامت، یک مسیر عمومی مانند /healthz تنظیم کن.",
        ))
    elif status >= 400:
        findings.append(Finding(
            "monitor:client_error", "medium",
            f"مقصد خطای درخواست {status} برگرداند.",
            "نشانی و تنظیمات مقصد را بررسی کن.",
        ))

    healthy = 200 <= status < 400
    return ProbeResult(
        target=canonical,
        checked_at=checked_at,
        latency_ms=round(latency_ms, 1),
        status=status,
        reachable=True,
        healthy=healthy,
        findings=tuple(findings),
    )


def run_probes(
    targets: str | Iterable[str] | None,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    transport: Transport | None = None,
    checked_at: float | None = None,
) -> MonitorReport:
    """Run passive probes for configured targets, preserving invalid entries."""
    checked_at = time.time() if checked_at is None else float(checked_at)
    if targets is None:
        raw_values: list[str] = []
    elif isinstance(targets, str):
        raw_values = targets.split(",")
    else:
        raw_values = [str(target) for target in targets]

    seen: set[str] = set()
    unique: list[str] = []
    for value in raw_values:
        cleaned = value.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            unique.append(cleaned)
        if len(unique) >= MAX_TARGETS:
            break

    timeout = _clamp_timeout(timeout_s)
    return MonitorReport(
        checked_at=checked_at,
        results=tuple(
            probe_target(target, timeout_s=timeout, transport=transport,
                         checked_at=checked_at)
            for target in unique
        ),
    )

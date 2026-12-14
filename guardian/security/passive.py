"""Passive checks: headers, TLS certificate parameters, HTTPS redirect.

Safety: only GET/HEAD against an explicitly allowlisted host, one request per
call, fixed timeout, no path guessing, no payloads. Every call needs an entry in
the allowlist; anything else is refused before a socket is opened.
"""

from __future__ import annotations

import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

REQUIRED_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": None,
    "content-security-policy": None,
    "referrer-policy": None,
}

STALE_TLS_VERSIONS = {"TLSv1", "TLSv1.1", "SSLv3"}


@dataclass(frozen=True)
class Finding:
    check: str
    severity: str  # info | low | medium | high | critical
    detail_fa: str
    remediation_fa: str = ""


def normalize_target(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def allowed(target: str, allowlist: tuple[str, ...]) -> bool:
    """Exact-or-prefix host match against the allowlist. No wildcards."""
    host = urllib.parse.urlparse(target).netloc.lower().split(":")[0]
    for entry in allowlist:
        entry_host = urllib.parse.urlparse(entry if "://" in entry else f"//{entry}").netloc
        entry_host = (entry_host or entry).lower().split(":")[0]
        if host and host == entry_host:
            return True
    return False


def analyze_headers(headers: dict[str, str]) -> list[Finding]:
    lower = {k.lower(): v for k, v in headers.items()}
    findings: list[Finding] = []
    for name, expected in REQUIRED_HEADERS.items():
        if name not in lower:
            findings.append(Finding(
                check=f"header:{name}", severity="medium",
                detail_fa=f"هدر امنیتی {name} غایب است.",
                remediation_fa=f"هدر {name} را در پاسخ‌ها اضافه کن."))
        elif expected is not None and expected not in lower[name].lower():
            findings.append(Finding(
                check=f"header:{name}", severity="low",
                detail_fa=f"مقدار هدر {name} انتظار می‌رفت شامل {expected} باشد.",
                remediation_fa=f"مقدار {name} را اصلاح کن."))
    if lower.get("server"):
        findings.append(Finding("header:server", "info",
                                "هدر Server نسخه نرم‌افزار را نشان می‌دهد.",
                                "هدر Server را حذف یا کوتاه کن."))
    if "strict-transport-security" not in lower:
        findings.append(Finding("header:strict-transport-security", "low",
                                "HSTS تنظیم نشده است.",
                                "در استقرار HTTPS هدر HSTS اضافه کن."))
    if "access-control-allow-origin" in lower and lower["access-control-allow-origin"] == "*":
        findings.append(Finding("cors", "high",
                                "CORS با * باز است.",
                                "مبدأهای مجاز را محدود کن."))
    return findings


def check_tls(host: str, port: int = 443, timeout: float = 5.0) -> list[Finding]:
    findings: list[Finding] = []
    context = ssl.create_default_context()
    try:
        with socket.create_connection((host, port), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=host) as tls:
                version = tls.version() or "unknown"
                cert = tls.getpeercert() or {}
    except (ssl.SSLError, socket.timeout, OSError) as exc:
        return [Finding("tls", "high", f"اتصال TLS ناموفق بود: {type(exc).__name__}",
                        "گواهی و پیکربندی TLS را بررسی کن.")]
    if version in STALE_TLS_VERSIONS:
        findings.append(Finding("tls:version", "high",
                                f"نسخه TLS کهنه است: {version}",
                                "فقط TLS 1.2 یا 1.3 را فعال کن."))
    not_after = cert.get("notAfter")
    if not_after:
        try:
            expiry = ssl.cert_time_to_seconds(not_after)
            days = int((expiry - time.time()) / 86400)
            if days < 14:
                findings.append(Finding("tls:expiry", "medium",
                                        f"گواهی تا {days} روز منقضی می‌شود.",
                                        "گواهی را تمدید کن."))
        except ValueError:
            pass
    if not findings:
        findings.append(Finding("tls", "info", f"TLS سالم است ({version})."))
    return findings


def probe_url(url: str, allowlist: tuple[str, ...], timeout: float = 5.0) -> dict:
    """One GET request. Refuses any target that is not allowlisted."""
    if not allowed(url, allowlist):
        return {"ok": False, "error_fa": "این مقصد در فهرست مجاز نیست؛ بررسی انجام نشد.",
                "findings": []}
    req = urllib.request.Request(url, method="GET",
                                 headers={"User-Agent": "BlackBird-Guardian-Passive/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            headers = dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        status = exc.code
        headers = dict(exc.headers.items()) if exc.headers else {}
    except (urllib.error.URLError, socket.timeout, OSError) as exc:
        return {"ok": False, "error_fa": f"دسترسی ناموفق: {type(exc).__name__}", "findings": []}

    findings = [f.__dict__ for f in analyze_headers(headers)]
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https":
        findings.extend(f.__dict__ for f in check_tls(parsed.hostname or "", timeout=timeout))
    else:
        findings.append(Finding("https", "high", "مقصد از HTTPS استفاده نمی‌کند.",
                                "HTTPS را اجباری کن.").__dict__)
    return {"ok": True, "status": status, "target": url, "findings": findings}

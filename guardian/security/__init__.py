"""Controlled security assessment of Guardian's own infrastructure.

v0.1 scope is passive only: read response headers, check TLS parameters, and
compare the result with a small expected policy. No active exploitation, no
fuzzing, no DoS, no third-party targets. The target allowlist is mandatory.
"""

from .passive import Finding, analyze_headers, check_tls, probe_url

__all__ = ["Finding", "analyze_headers", "check_tls", "probe_url"]

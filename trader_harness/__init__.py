"""BlackBird Trader Harness — standalone paper-only AI trader service.

The harness is an external client of BlackBird Core. Core keeps every final
risk decision, limit, kill switch, paper-mode enforcement and audit. The
harness never holds exchange keys and has no live-trading path.
"""

__version__ = "0.1.0"

"""BlackBird Guardian — provider-independent operations agent (v0.1, paper only).

Every external dependency sits behind an adapter in this package:

- inference  -> guardian.model
- Core       -> guardian.core
- market     -> guardian.core (market snapshot) / fixtures
- storage    -> guardian.store (sqlite3, portable file)
- hosting    -> the HTTP service itself (any host that runs Python)

No module below imports a vendor SDK. Only the HTTP adapters know a vendor URL.
"""

__version__ = "0.1.0"
AGENT_IDENTITY = "BLACKBIRD_OPERATOR"

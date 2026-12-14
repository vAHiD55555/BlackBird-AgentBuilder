# BlackBird Guardian — Product Vision

## Mission
Build a continuously available, conversational operations agent that helps operate and support BlackBird. It monitors the system, interprets market conditions, and activates only pre-designed, registered strategies through a narrow, authenticated control interface.

## Product outcomes
- The owner can chat with Guardian from a mobile browser.
- Guardian can report service health, market-data freshness, strategy state, paper-trading state, and recent incidents.
- Guardian can select and activate an approved strategy when market-regime evidence and deterministic risk gates permit it.
- Guardian can diagnose failures and perform approved low-risk runbooks.
- Guardian can propose new scripts, test them in isolation, and submit evidence for Admin approval.
- All actions are traceable and reversible where possible.

## Out of scope for v0.1
- Live trading or custody of exchange withdrawal credentials.
- Autonomous editing of BlackBird Core.
- Arbitrary shell, package installation, or unrestricted filesystem/network access.
- Self-approval or self-modification of permissions.
- Training or hosting a large language model locally.
- Guaranteeing profitability or predicting market direction with certainty.

## Initial market-regime vocabulary
Use these as labels, not hardcoded trading truth:
- TREND_UP
- TREND_DOWN
- RANGE
- HIGH_VOLATILITY
- LOW_LIQUIDITY
- UNKNOWN

Regime detection must use real, timestamped market data and measurable features. It must include confidence, data-quality status, and a reason summary. Strategy mapping must be configurable and must fall back to WAIT.

## User experience
A mobile-first chat and operations console:
- Natural-language chat with conversation history.
- Current Guardian status and last heartbeat.
- Market-data health and detected regime.
- Active strategy and reason for selection.
- Approval inbox for proposed scripts and sensitive actions.
- Audit timeline and emergency pause control.

## Definition of success
The first release is successful only when it can be deployed, authenticated, converse with the owner, read real BlackBird status/market data, choose among existing paper strategies, safely request activation, and demonstrate auditability and fail-closed behavior in tests.

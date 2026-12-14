# BlackBird-AgentBuilder

A handover-ready project for building **BlackBird Guardian**: a conversational, online operations agent that supervises BlackBird and can activate approved pre-designed strategies under strict policy controls.

## Start here
1. Read [VISION/CONVERSATION_HANDOVER_FA.md](VISION/CONVERSATION_HANDOVER_FA.md).
2. Read [VISION/PROJECT_VISION.md](VISION/PROJECT_VISION.md) and [VISION/ARCHITECTURE.md](VISION/ARCHITECTURE.md).
3. Execute [DoIt/MASTER_PROMPT.md](DoIt/MASTER_PROMPT.md) in an engineering agent.
4. Follow [DoIt/ACCEPTANCE_TESTS.md](DoIt/ACCEPTANCE_TESTS.md).

## Non-negotiable rules
- First complete assigned tasks using existing approved tools and scripts.
- Do not invent completion, test results, deployment status, or repository state.
- Paper trading only in the initial release.
- Guardian may select/activate only registered strategies through a narrow BlackBird Core interface.
- Guardian may draft new scripts, test them in isolation, and submit them for human approval; it may not approve or execute its own unapproved code.
- No arbitrary shell execution, self-granted permissions, or direct live-trading authority.
- Preserve the existing BlackBird Core; integrate through documented APIs/adapters.

## Status
Documentation handover and build instructions. No agent has been deployed yet.

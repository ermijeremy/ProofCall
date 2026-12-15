# Opt-in BeSingularity agent-led training

15 December 2026. Local implementation on `feat/besingularity-agent-led-v3`; no production activation, carrier calls, commits or pushes.

The dashboard retains its existing training analysis UI and deterministic aggregates. TeleExpert owns the authoritative TOML and live conversation. This repository sends an explicit mode and accepts validated post-call results; it does not copy agent instructions.

## Selection and compatibility

`RecruitmentConfig.training_execution_mode` accepts `baseline` (default), `classifier_free`, or `agent_led`, only for `post_orientation_sales_training`. Baseline metadata omits the new field for compatibility. Experimental modes require the backend to advertise the exact mode in `training_execution_modes`. Preparation rejects a backend without that capability or a preview pinned to another mode. Changing campaign configuration invalidates its prepared assistant through the existing revision mechanism.

For an authorized **separate development campaign**, set:

```json
{
  "purpose": "post_orientation_sales_training",
  "training_execution_mode": "agent_led"
}
```

This is a partial configuration example, not a complete create request. Supply the existing required future date, confirmed day period and approved callback. Prepare the new assistant and inspect the preview before any separately authorized test call. No existing campaign was switched by this implementation.

## Post-call evidence

Agent-led reports use `execution_mode: "agent_led"` and `analysis_contract_version: 2`. Independently assessed delivery components must reference actual passive audio event IDs and matching response IDs from TeleExpert. A model's own annotation does not prove delivery. Missing or unknown contracts cannot be stored as validated completed invitations. Existing baseline reports retain their old contract.

The worker preserves mode, contract and content provenance. Individual validated reports and existing aggregates remain compatible; disputed fields are unknown rather than silently promoted from runtime claims. Post-call processing never blocks live speech or initiates another call.

## Verification and rollback

```bash
.venv/bin/pytest tests/integration/test_post_orientation_training.py tests/integration/test_training_intelligence.py tests/integration/test_training_migrations.py -q
```

The development checks passed **43 tests**. They use simulated providers and synthetic contacts, not carrier calls. Runtime prompt/voice behavior, held-out Amharic accuracy and real-device delivery require separate qualification.

Rollback selects `baseline` and prepares a new development assistant. TeleExpert keeps a frozen baseline TOML; existing definitions without the mode remain baseline. Do not alter running calls or real contact preferences to perform rollback testing.

See the companion TeleExpert report at `docs/campaigns/agent-led-implementation.md` for the root causes, architecture, tool boundaries, measured experiments and outstanding release gates.

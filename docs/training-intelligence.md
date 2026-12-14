# Post-orientation training intelligence

The training campaign has a separate **Training intelligence** dashboard view. It reads validated per-call revisions, uses shared filters for analytics/exports, and queues reanalysis or retranscription without placing telephone calls. Existing sales campaigns retain their own runtime, extraction and UI.

Start the analysis worker in the intended isolated environment with:

```bash
.venv/bin/python -m app.intelligence_worker
```

The worker uses the existing TeleExpert connection and Gemini configuration. It does not dial, approve schedules or bulk-reprocess historical training calls. The new tables are additive and registered by the existing `init_db()` bootstrap with an idempotent additive SQLite upgrade; do not run fixture tools against a real workspace database.

Standalone aggregate instructions: `app/intelligence/content/training_cross_call.toml`.
Individual analysis instructions live in TeleExpert's `agent_content/besingularity_post_call_intelligence.toml`; historical training facts remain pinned even when analysis instructions change.

Validation:

```bash
.venv/bin/python -m pytest tests/integration/test_training_intelligence.py tests/integration/test_post_orientation_training.py tests/integration/test_training_migrations.py -q
node --test tests/js/recruitment.test.cjs
```

Browser and pilot-size test fixtures are under `tests/browser/`. They use synthetic data and a fake provider. The browser fixture uses a private temporary SQLite file, separately from all existing databases.

The full A–L engineering report, API/metric definitions, evidence, setup, test limitations, staging checks and rollback instructions are in the sibling workspace's [TeleExpert report](../../TeleExpert/docs/campaigns/post-call-intelligence-report.md).

No production activation or real outbound calls were performed. Native Amharic/audio accuracy and actual provider behavior still require authorized staging evaluation. The original branch's 38 broader dashboard test failures were independently reproduced rather than silently omitted.

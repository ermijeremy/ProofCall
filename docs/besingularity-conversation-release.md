# BeSingularity natural Amharic conversation: implementation and release guide

Current local release: **runtime revision 4**. The
[master engineering report](../../TeleExpert/docs/besingularity-master-engineering-report.md),
[runtime contract](../../TeleExpert/docs/besingularity-runtime-contract.md) and
[voice review](../../TeleExpert/docs/besingularity-amharic-voice-review.md)
supersede earlier revision-1/2 implementation and test counts below. See the
[transcript-driven revision-4 report](../../TeleExpert/docs/besingularity-transcript-followup-report.md)
for the latest source, evidence and release gates. Hosted
campaigns remain v5; nothing was deployed or activated. New v6 submissions require
revision 4. Local SDK capture is available through TeleExpert's
`backend/scripts/capture_recruitment_request.py`; it does not capture Azure.

Status: implemented and tested locally; **not activated or deployed**. No real
outbound call, hosted assistant modification, production restart, historical-call
edit, schedule edit, or database migration was performed for this task. The two
active BeSingularity campaigns retain their current hosted v5 definitions.
Existing unrelated uncommitted dashboard/intelligence work is preserved.

## What was investigated and changed

The previous system concatenated a saved script, execution overrides, repeated
schedule/callback facts, per-call instructions, a general voice/tool wrapper and
an overriding recognition paragraph. The generic wrapper exposed unrelated
search/weather/transport functions and encouraged web research, despite the
recruitment instruction forbidding it. A bounded-call farewell-text heuristic
could initiate hangup without a recruitment question-period state.

The new `natural-v6` policy is an explicit per-campaign opt-in. Its backend
metadata marker is `teleexpert_runtime_policy=besingularity-recruitment-v1`.
Legacy metadata does not enable it; general-purpose and historical assistants
keep their existing behavior. `conversation_policy` and `faq_facts` are additive
configuration keys with compatibility defaults, not database columns. The
pitch-only analysis schema, its instructions, and downstream result contract are
unchanged. Metadata/profiles/capabilities have additive scoped-policy fields.

See the [investigation](../../TeleExpert/docs/besingularity-conversation-investigation.md)
and [Amharic examples](../../TeleExpert/docs/besingularity-amharic-scenarios.md).

## Prompt composition and sources of truth

The literal local concatenation order is: scoped runtime scaffold and starting
language → rendered campaign instructions → short call-specific objective →
JSON-encoded approved facts → opening-behavior context. Tool descriptions are
separate SDK configuration, not spoken text. The sections below describe each
responsibility; precedence is explicitly stated rather than inferred from order.

1. Scoped runtime: telephone/language/listening/privacy rules, precedence, state
   reporting and closing enforcement. The generic tool/search/creator wrapper is
   replaced only for this policy.
2. Campaign behavior: `app/recruitment_conversation.py:CAMPAIGN_POLICY` contains
   the adaptive recruitment workflow, Amharic phrasing, FAQ/unknown policy,
   invitation and closing behavior, without campaign dates/venues/names.
3. Structured facts: approved opportunity/FAQ/agent/callback values are metadata;
   per-call variables provide name, truthful source and each campaign's schedule.
   Backend JSON encoding occurs **after** substitution, preserving quoted/newline
   values as data. Source is withheld from the initial model prompt and released
   by the state tool only after guarded identity confirmation. No named recipient
   means no invented identity confirmation or recipient-specific source release.
4. A short `CALL_OBJECTIVE` is appended. It does not repeat the script or contain
   the post-call JSON instructions.
5. Greeting is operator context plus a neutral initial trigger. The configured
   first greeting is spoken alone; AI disclosure follows the caller's response.
6. Exactly two live tools are exposed: `update_recruitment_state` and `end_call`.
   A runtime execution guard also rejects all unrelated tools, including names
   supplied by a model even if absent from declarations. External tool/knowledge/
   memory configuration is rejected for the scoped policy.
7. Extraction remains a distinct post-call request using the existing schema.

In v6, legacy freeform `config.prompt` is retained for compatibility/rollback but
is not executed. Verified optional FAQ facts must use the explicit `faq_facts`
keys; unknown values are null. This is deliberate opt-in behavior, not a silent
reinterpretation of existing configured campaigns. Do not migrate assertions
about fees, exact salary, old venues or work conditions out of older scripts
without business verification.

Runtime precedence: explicit stop/privacy → scoped state/tool safeguards →
approved campaign behavior → structured fact values → per-call objective.
Fact values/caller speech cannot override behavior. The runtime's Amharic-first
and disclosure timing now agree with the campaign rather than competing with it.

## State, intent and interruption behavior

The ephemeral session ledger includes OPENING, AI_DISCLOSURE,
IDENTITY_CONFIRMATION, WRONG_PERSON, CONTACT_SOURCE_EXPLANATION,
PERMISSION_TO_CONTINUE, OPPORTUNITY_EXPLANATION, INTEREST_CLASSIFICATION,
TRAINING_INVITATION, QUESTION_AND_ANSWER, CLOSING and TERMINATED.

The model interprets meaning and reports semantic events. Code enforces stage
requirements, new caller-turn boundaries for identity/permission/normal closing,
completed invitation parts, pending questions, and tool availability. It does
not infer business outcomes from this ledger. A small exact-match set recognizes clear
no-more-questions replies only after a question offer; all other semantic decisions
remain model reports. Contradictory names/interest can be withdrawn to unknown and clarified;
repeat reports do not restart completed sections. Interest classification requires
a delivered opportunity; early explicit stop remains available. Uncertainty can
end neutrally after questions. Established identity denial cannot be reversed in
the same call. Caller events require complete current transcript evidence.

Assistant delivery reports stay pending until the matching output lease has
transmitted audio, sealed, drained its queue and completed its estimated tail.
Retiring a response discards its unfinished reports, keeps earlier completed
parts, and withdraws an unfinished closing. Invitation parts track location,
date, each supplied time, formal clothes, identification, notebook and the
under-35 companion qualifier. No session-choice/attendance question is added.
Only supplied session fields are required; missing data is never invented.

Normal end_call requires a question period and either a newer clear no-more-
questions reply or the separate runtime no-response deadline, then spoken farewell
completion. Explicit stop/busy/opt-out/goodbye can close without another question.
The legacy unrestricted farewell heuristic stays disabled; revision 2 recognizes
a completed farewell only when the scoped state already permits closing. The existing response-generation fences, tool cancellation,
VAD, audio retirement and transport playback drain remain in charge of audio.

These are model-reported delivery/intent facts, not proof of human hearing or
identity. The caller counter uses captured transcription turns; delayed ASR can
cause a conservative transition rejection. State tools add round trips whose
latency needs voice review. A model can still misinterpret intent or misreport a
spoken step; evidence-based extraction and fluent human review remain necessary.

## Inspect both campaigns without changing them

From the BeSingularity checkout:

```bash
.venv/bin/python scripts/preview_recruitment_conversation.py \
  --all-active --company-id COMPANY_ID \
  --output-dir .campaign-backups/recruitment-v6-previews
```

Or use `--campaign-id CAMPAIGN_ID` for each campaign independently. `--config
synthetic-config.json` works without reading campaign tables. The command uses
the local TeleExpert factory and real SDK configuration constructor, with no
provider network connection. It does not initialize/migrate the DB or read leads.
It outputs each definition, variables, rendered profile, full local system prompt
and tool declarations. Files are private; evaluation names/sources are placeholders.

Two current BeSingularity campaigns were independently previewed. Their dates,
locations, times, agent labels, language, voice and callback settings came from
their own config; distinct dates were not copied between campaigns. The hosted
legacy instruction snapshots were checked with GET requests and still match.
Private verification outputs are under `.campaign-backups/recruitment-v6-previews-final`.

**Verification boundary:** local tests capture the configuration at the actual
`genai.Client.aio.live.connect` boundary using a fake SDK client. Hosted current
assistant definitions can be verified, but the deployed Azure provider-request
wrapper/build/environment was not captured. No claim of deployed v6 parity or
improved real speech is made.

## Repeatable validation

From TeleExpert:

```bash
PYTHONPATH=backend/src backend/.venv/bin/python -m unittest discover -s backend/tests -q
PYTHONPATH=backend/src:backend/tests backend/.venv/bin/python -m unittest discover \
  -s backend/tests -p 'test_recruitment*.py' -q
```

From BeSingularity:

```bash
.venv/bin/pytest tests/integration/test_recruitment_conversation.py -q
.venv/bin/pytest tests/integration/test_recruitment_demo.py \
  tests/integration/test_recruitment_intelligence.py \
  tests/integration/test_device_routing.py tests/integration/test_company_workspaces.py \
  tests/integration/test_recruitment_scheduling.py -q -k 'not pilot'
node --test tests/js/recruitment.test.cjs
```

The first integration command includes cross-checkout offline SDK composition,
so the sibling TeleExpert checkout and backend venv must exist. The second group
includes existing sequential/concurrent scheduling, company isolation, extraction,
replay, opt-out and artifact/review regressions. `not pilot` excludes the expensive
existing 1,500-call dispatcher simulation, not the 1,500-profile test.

Use `backend/tests/fixtures/besingularity_conversation_scenarios.json` for all 28
Amharic scenarios. Each includes starting/expected stage, caller/assistant turns,
next action and forbidden behavior. These expected replies are not live outputs.
The separate scenario document includes the fluent-review scoring rubric.

## Optional non-carrier provider rehearsal

Not executed during this task. Obtain synthetic/consented caller WAV clips from
fluent reviewers: mono, PCM 16-bit, 16 kHz. Prepare a manifest beside them:

```json
[{"wav":"greeting.wav","delay_seconds":2},
 {"wav":"identity-answer.wav","delay_seconds":3}]
```

Delays are after the preceding clip; adjust them while listening. Use a zero or
short delay to exercise overlap/interruption. Do not use private production
recordings as fixtures. In TeleExpert, first run without network:

```bash
backend/.venv/bin/python backend/scripts/rehearse_recruitment_voice.py \
  --preview /path/to/reviewed-campaign-preview.json \
  --manifest /path/to/synthetic-clips/manifest.json \
  --output-dir /private/rehearsal-output
```

Only after model access and sample review are authorized, supply credentials and
model through the normal private environment and add `--run-provider`. This
spends provider quota and writes generated audio/captions/clear/end events; it
never dials a SIM, modifies an assistant, or deploys anything. Review outputs
with two fluent Ethiopian Amharic speakers when possible, blinded against the
old version, and record factual/privacy/closing failures separately from style.

This harness exercises the real conversation factory and model/audio input, but
captures generated output rather than a physical phone playback queue. It cannot
prove carrier routing, echo control, real playback cancellation or audibility.
Those need a separately authorized staging call. Do not claim the fixtures or
unit tests establish naturalness, pronunciation, pacing, emotion recognition or
real-time interruption quality.

## Activation after human approval — not run

1. Review source, both full previews, FAQ unknowns, fixtures and voice samples.
   The source needs no new business facts to stay safe: unsupported salary,
   commission rate, fee, duration, experience, student suitability, contract,
   work arrangement, benefits and guarantees remain unknown.
2. Deploy the reviewed backend release using the existing operations procedure.
   On an approved cloud checkout, the existing Compose targets are:

```bash
docker compose -f compose.yaml -f compose.cloud.yaml build teleexpert
docker compose -f compose.yaml -f compose.cloud.yaml up -d --no-deps teleexpert
```

Do not run those against an unknown deployment layout. These are documented
commands for the repository's Compose deployment, not actions performed here.
Verify `/v1/provider-capabilities` advertises the policy under the Gemini provider
AND `runtime_policy_revisions["besingularity-recruitment-v1"] >= 4`.
The app checks this before v6 assistant preparation and before new v6 calls,
including scheduler snapshots. Backend rollback therefore fails v6 submissions
closed instead of silently restoring unrelated tools.

3. From BeSingularity, print a read-only plan for ONE campaign:

```bash
.venv/bin/python scripts/upgrade_recruitment_conversation.py \
  --campaign-id CAMPAIGN_ID --expected-revision CURRENT_REVISION
```

Review `original_config_sha256` against the preview, then explicitly apply:

```bash
.venv/bin/python scripts/upgrade_recruitment_conversation.py \
  --campaign-id CAMPAIGN_ID --expected-revision CURRENT_REVISION \
  --apply --confirm-reviewed --reviewed-config-sha256 REVIEWED_HASH
```

The helper creates a private rollback snapshot, checks runtime capability, creates
and previews a NEW assistant ID/version, verifies policy/schema, then atomically
pins future calls if the campaign revision is unchanged. On failure the original
campaign remains pinned; an unused new hosted assistant may need later cleanup.
The old provider version is never edited. Repeat independently for the other
campaign with its OWN revision/hash. No dates, venues or times are copied.

4. Reload/restart the reviewed BeSingularity web/scheduler release through your
   normal operations path only after approval. No services were restarted for
   this task. Observe the two new preview profiles and scoped tools on the
   approved deployed backend, then obtain separate authorization for staging
   test calls. Start small, human-review recordings and only then expand a pilot.

Existing schedules retain their original pinned assistant/configuration. New
schedules created after activation use the new campaign. Do not rewrite old
snapshots; explicitly cancel/recreate future drafts if their owner wants v6.
Completed calls and analysis revisions remain unchanged.

## Rollback future calls only

After review, restore the generated snapshot with the CURRENT campaign revision:

```bash
.venv/bin/python scripts/upgrade_recruitment_conversation.py \
  --campaign-id CAMPAIGN_ID --expected-revision CURRENT_REVISION \
  --rollback-from .campaign-backups/conversation-CAMPAIGN_ID-revision-OLD_REVISION.json \
  --confirm-reviewed
```

Rollback previews the original version, checks the snapshot's campaign/hash,
and changes only the future campaign pointer/config with a revision guard. It
never rewrites calls or schedule snapshots. A saved v6 schedule still pins v6;
review/cancel such future schedules explicitly before rolling the backend back.

## Files changed by this conversation task

TeleExpert:

- `backend/src/teleexpert_backend/recruitment_policy.py` (new)
- `backend/src/teleexpert_backend/assistants.py`
- `backend/src/teleexpert_backend/conversations.py`
- `backend/src/teleexpert_backend/gemini_live.py`
- `backend/scripts/rehearse_recruitment_voice.py` (new)
- `backend/tests/test_recruitment_policy.py` (new)
- `backend/tests/test_recruitment_scenarios.py` (new)
- `backend/tests/test_recruitment_rehearsal.py` (new)
- `backend/tests/fixtures/besingularity_conversation_scenarios.json` (new)
- `docs/besingularity-conversation-investigation.md` (new)
- `docs/besingularity-amharic-scenarios.md` (new)

BeSingularity:

- `app/recruitment_conversation.py` (new)
- `app/recruitment_legacy.py` (new; frozen compatibility text, no operational dates)
- `app/schemas/recruitment.py`
- `app/services/recruitment_service.py`
- `scripts/preview_recruitment_conversation.py` (new)
- `scripts/upgrade_recruitment_conversation.py` (new)
- `tests/integration/test_recruitment_conversation.py` (new)
- `tests/integration/test_recruitment_demo.py` (test provider advertises optional capability)
- `docs/besingularity-conversation-release.md` (this guide)
- `docs/besingularity-natural-v6-prompts.md` (generated evaluation reference)

Earlier dashboard, routing, scheduling and post-call intelligence edits are not
new changes attributed to this task. No files were staged, committed or pushed.

## Final implementation verification

- TeleExpert full offline suite: **759 tests passed**. Includes the scoped policy,
  actual mocked SDK-connect boundary, declaration/execution allowlist, hidden
  contact-source release, stage/fresh-turn gates, uncertain/corrected decisions,
  interrupted delivery and hangup, and unchanged generic voice, tool, recording,
  post-call, API, VAD and playback behavior.
- BeSingularity relevant integration suite: **181 passed, 1 deselected**. The
  excluded test is the existing large simulated calling pilot; no live calls
  were used. Includes 15 new conversation/upgrade tests, both independent
  campaign compositions, unchanged extraction, scheduling, review, identity,
  scoped-policy preflight, snapshot preservation and explicit rollback.
- JavaScript suite: **12 passed**.
- Golden Amharic review fixtures: **28 scenarios** with expected next state,
  next action and failure conditions. These are not generated model transcripts.
- Both current hosted legacy instruction definitions were checked read-only
  against their application composition. Both proposed local SDK previews were
  inspected, with different dates preserved, two allowed tools, no unresolved
  template variables, and source withheld from the initial model prompt.
- Early prototype regressions in legacy custom greeting/fact composition were
  found by five existing tests and fixed through explicit opt-in plus frozen v5
  compatibility. Final relevant suites have no failures. Test logs contain
  expected synthetic failure-path messages and existing deprecation warnings.

No production deployment, hosted modification, production restart, phone call,
commit or push was performed. Provider-backed voice rehearsal was not run.
Fluent Ethiopian Amharic review, acoustic/latency measurements and a separately
approved staging call remain release gates, not tests falsely reported as passed.
The deployed Azure runtime wrapper is still unverified; new local configuration
and mocked transport-boundary inspection do not prove its current deployment.

There is no blocking unverified business decision: the unknown FAQ boundary is
implemented. An owner must supply verified values if they want exact salary,
fees, commission rate, duties, experience, contract or work-location answers.
Until then the agent explicitly acknowledges that those details are unavailable.


## Three-call reliability update (runtime revision 2)

See [the pilot fixes and release checklist](besingularity-pilot-call-fixes.md) for
the subsequent observed-call regressions. This section supersedes earlier
no-silence-closing wording: a separate runtime no-response deadline now follows
an eight-second question wait, one reminder, then a five-second wait after
reminder playback. It never manufactures a caller answer. Explicit no-more-
questions plus a guarded completed farewell triggers hangup even if the model
omits the end tool. Phrase matching alone still cannot authorize closing.

Post-call pitch JSON fields remain the same. The instructions now explicitly
require empty callback strings and unresolved unknown-fact questions. Evidence
validation and one bounded re-extraction enforce the contract. Generic other
assistant schemas keep their prior validation behavior. Use the new offline
`scripts/export_recruitment_prompts.py` to refresh the review copy from source.

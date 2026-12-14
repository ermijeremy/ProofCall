# BeSingularity pilot call fixes — runtime revision 2

Implemented locally on 2026-12-11. **Not deployed or activated.** The currently
hosted campaigns still use their immutable v5 assistant definitions. No service
restart, hosted write, outbound call, commit, push, historical result rewrite or
schedule change was performed. The operator attributed gateway disconnections
to internet connectivity and explicitly excluded that issue from this update.

## Findings and corresponding changes

| Pilot evidence | Change | Verification |
|---|---|---|
| Farewell did not establish a prompt automatic carrier hangup | A completed farewell authorizes automatic hangup only when the recruitment state permits closing. The model need not remember another end tool invocation. Existing queue drainage and device-tail handling remain responsible for finishing the audio. | State tests plus a real call-engine/queue integration with a fake carrier transport verify audio precedes the command. |
| No reply after question offer could leave the line open | After actual question playback: wait 8 seconds, request one brief question check; after its playback, wait 5 seconds, request farewell and hangup. Existing VAD activity and caller captions defer/cancel the appropriate deadline. | Silence, playout backlog, speech, questions, interruption, shutdown and non-recruitment isolation tests. |
| Returned goodbye preceded abnormal `end_call` text in assistant captions | Common returned Amharic goodbyes preserve a committed closing. Further generated output is suppressed while hangup drains; real questions still withdraw closing. Instructions forbid internal speech. | Exact returned-goodbye regression with unexpected generated audio, and real-question cancellation test. This cannot prove the old caption was audible, or guarantee arbitrary future model output. |
| Unknown fee question was omitted from unresolved findings | Explicit unknown-information responses require unresolved-question findings and caller evidence. Missing findings fail validation and get one re-extraction. Prompt forbids promising that training staff will supply unverified information. | Amharic fee-question regression in both repositories and read-only replay of the real first call. |
| Literal `"null"` callback made an interested outcome invalid | Normalize only known empty-value string sentinels when outcome/evidence do not claim an actual callback. Contradictory callback claims still fail. JSON fields are unchanged. | Positive and contradictory-sentinel tests, plus read-only real-call replay. |
| Analysis provider request failed | Existing transient retries now also recognize transport exceptions and status-code variants. Recruitment output failing JSON/schema/evidence/consistency checks gets one bounded re-extraction. No carrier redial occurs. Safe logs record error type and allowlisted status only. | Fake provider transient failure, invalid evidence, successful repair and exhausted-repair tests. The original hosted provider failure's exact cause remains unverified without server logs. |
| Evidence indexes referenced the wrong speaker/turn | Validate exact quotes and speaker roles. Correct an index only if an exact quote uniquely matches the required speaker. Reject fabricated/ambiguous evidence. Do not cite a pitch as proof that an invitation never occurred. | Unique-index repair, repeated quotes, wrong-speaker, absent invitation and ingestion tests. |
| Conversation sounded repetitive or vague | Avoid repeating a generic AI label. Keep the truthful source and fresh permission boundary, short natural sentences, relaxed pace, fact-based FAQ answers and interrupted-point recovery. | Source-composed campaign previews and existing scenarios. Fluent Amharic listening remains necessary. |
| A previous source update could be mistaken for an active hosted fix | Require `runtime_policy_revisions["besingularity-recruitment-v1"] >= 2`, in addition to the policy marker, during preparation, upgrade and new v6 call submission. | Old revision blocked before activation; supported fake provider succeeds. |

## Closing behavior

A clear no-more-questions answer permits exactly one spoken farewell and then
an automatic carrier hangup command. A small context-limited exact-match set
covers clear Amharic/English no-question replies; it does not interpret arbitrary
intent, identity or business decisions. A sentence containing a real question
is not classified as a no-question answer by this shortcut.

Silence is its own `no_response` exit, never an invented reply or a change to
interest/identity. Its timer starts after the real transport queue drains, not
when Gemini finishes generating. The waiting interval excludes reminder audio
and provider turnaround. A caller's question revokes a timeout closing; the
agent answers and resumes the appropriate discussion. Timers exist only after
a committed question offer, not while waiting for identity, permission or sales
interest. They reuse existing VAD and do not introduce another speech detector.

A provider that does not respond to a silence-control request within 20 seconds
uses failed-session cleanup. If a carrier hangup command fails, the engine marks
`carrier_hangup_failed`, performs bounded cleanup and does not present that as
successful termination. A broken connection can prevent any application from
physically disconnecting a remote phone; the result must remain visibly failed.

New transcript/quality metadata `agent_hangup` records `requested`, `command_sent`
and `failed`. `command_sent` proves command submission, **not Android Telecom
acknowledgment**. Correlate it with carrier disconnect timing in staging.

## Read-only replay of the actual three calls

Only GET requests were used. No analysis retry or stored-data update was run.

- `7db4559e…`: empty callback sentinel now normalizes safely. The missing unresolved
  fee question is detected; the old incomplete analysis remains review-required.
- `35cb103e…`: absent analysis remains review-required. No fabricated outcome is
  substituted for a provider failure.
- `98a8934c…`: confirmed identity and disinterest quotes locate their correct
  transcript turns. The unsupported absence citation is removed; no callback is
  invented. This path can validate with the saved authoritative transcript.

The new backend can request corrected extraction for a **newly processed** call.
Historical results and existing assistant versions remain unchanged until an
explicitly requested analysis retry/review or activation.

## Changed source for this follow-up

TeleExpert:

- `backend/src/teleexpert_backend/gemini_live.py`: guarded farewell fallback,
  question silence control, activity and goodbye handling, watchdog and cleanup.
- `backend/src/teleexpert_backend/recruitment_policy.py`: runtime-only silence exit
  and updated voice/tool rules.
- `backend/src/teleexpert_backend/conversations.py`: playback waiter/VAD reuse and
  revision capability.
- `backend/src/teleexpert_backend/call_engine.py`: real playout waiter and hangup
  telemetry/failure cleanup.
- `backend/src/teleexpert_backend/results.py`, `interviews.py`: additive hangup
  provenance in artifacts and transcript quality.
- `backend/src/teleexpert_backend/recruitment_analysis.py`, `analysis.py`: evidence
  grounding, safe sentinel handling, consistency and bounded provider repair.
- `backend/tests/test_recruitment_call_fixes.py`: 23 new regression/integration tests.

BeSingularity:

- `app/recruitment_conversation.py`: conversational/unknown-fact instructions,
  required revision and capability predicate.
- `app/schemas/recruitment.py`: stronger extraction instructions, unchanged JSON
  fields and enum meanings.
- `app/schemas/recruitment_intelligence.py`: conservative sentinel normalization.
- `app/services/recruitment_intelligence.py`: normalized validation, unknown-answer
  review flag, and removal of false negative-invitation citations.
- `app/services/recruitment_service.py`: grounding before ready status, revision
  checks before preparation/submission.
- `scripts/upgrade_recruitment_conversation.py`: revision-aware controlled upgrade.
- `scripts/export_recruitment_prompts.py`: offline, source-generated prompt export.
- `tests/integration/test_recruitment_conversation.py`, `test_recruitment_demo.py`:
  new ingestion/capability regressions and revised fake provider capability.

Other uncommitted work predated this follow-up and was preserved.

## Reproduce validation

From TeleExpert:

```bash
PYTHONPATH=backend/src backend/.venv/bin/python -m unittest discover -s backend/tests -q
PYTHONPATH=backend/src backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_recruitment_call_fixes.py' -q
```

From BeSingularity:

```bash
.venv/bin/pytest tests/integration/test_recruitment_conversation.py \
  tests/integration/test_recruitment_demo.py \
  tests/integration/test_recruitment_intelligence.py \
  tests/integration/test_device_routing.py \
  tests/integration/test_company_workspaces.py \
  tests/integration/test_recruitment_scheduling.py \
  -q --disable-warnings -k 'not pilot'
node --test tests/js/recruitment.test.cjs
.venv/bin/python scripts/export_recruitment_prompts.py
```

Both owned campaigns were composed offline through the local backend SDK
configuration again. Their separate dates remain intact, only the two scoped
tools are present, and no caller records are embedded in the previews. Private
outputs are in `.campaign-backups/recruitment-runtime-revision2-previews/`.

## Activation and real-phone release gates

Follow [the existing deployment/rollback guide](besingularity-conversation-release.md)
with runtime revision **2**. Deploy the backend before activation, verify the
revision capability, review each campaign's preview and config hash, then create
and pin a **new** assistant version per campaign using the explicit upgrade
helper. Existing scheduled snapshots retain their older version; inspect/review
future schedules separately rather than silently replacing them.

Before declaring production-ready, run approved staging calls covering:

1. Interested, wrong person and not interested, each ending with a clear no-more-
   questions reply. Verify farewell audio completes, a hangup command is recorded,
   and Android actually disconnects without the customer hanging up.
2. Silence after the question offer and after the reminder; verify 8/5-second
   waits start after playout and no false interest/identity/callback is recorded.
3. A real question just before/during farewell, versus a returned goodbye. The
   question resumes conversation; the goodbye does not trigger another utterance.
4. Unknown fees/salary, truthful contact source, no internal tool speech and
   valid exact speaker/index citations in the resulting dashboard findings.
5. Supported provider transient failure/recovery and exhausted analysis retry:
   no duplicate phone call, invalid analysis stays review-required.
6. Two devices and sequential scheduling: no mixed session state, no automatic
   campaign migration, no duplicate submissions. Existing automated routing and
   scheduling regressions pass; a live multi-device pilot is separate.

Listen to saved audio with fluent Ethiopian Amharic reviewers for pronunciation,
pacing, naturalness, awkward labels and any instruction leakage. A transcript
alone cannot establish those qualities. Automated tests do not prove a model
will never hallucinate or a phone will always have connectivity.

No real calls or provider-backed voice rehearsal were run for this update. The
hosted v5 calls are evidence for regressions, not proof of the new deployment.

## Final local verification results

- Full TeleExpert backend: **782 passed**. Log:
  `/tmp/besingularity-call-fixes-backend-release-final.log`.
- BeSingularity relevant integration suite: **188 passed, 1 deselected** (the
  existing larger simulated pilot). Log:
  `/tmp/besingularity-call-fixes-app-release.log`.
- After the last negative-invitation citation change, the affected conversation
  and intelligence tests were rerun: **54 passed**. Log:
  `/tmp/besingularity-call-fixes-app-grounding-final.log`.
- JavaScript: **12 passed**. Log: `/tmp/besingularity-call-fixes-js.log`.
- New backend regressions: **23 passed**, including the queue/carrier integration
  and failed-hangup resource cleanup.
- Source compilation, Markdown generation, both campaign SDK previews and
  `git diff --check` passed. Existing deprecation warnings remain; no unhandled
  task exception appeared in the final backend run.

These are local code/transport-boundary checks. They do not establish production
voice naturalness, actual carrier hangup, or that the hosted provider has been
updated. No commit, push or deployment was performed.

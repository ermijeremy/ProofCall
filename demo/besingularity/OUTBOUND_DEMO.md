# Dashboard → local TeleExpert outbound demo

Work branch: `feat/proofcall-local-outbound-demo`, in its own worktree. The
working incoming TeleExpert demo remains separate and keeps its original route.
This branch does not rebuild, restart or modify the TeleExpert container/APK.

## Run

Use the project's virtual environment. Configure a private `.env` with:

- `TELEEXPERT_BASE_URL=http://127.0.0.1:8080`
- `TELEEXPERT_API_KEY`: the existing local demo **tenant** API key.
- `PROOFCALL_RECRUITMENT_OPERATOR_TOKEN`: a separate 32+ character operator token.
- `CALLPROOF_DATABASE_URL`: a fresh SQLite database for this dashboard.
- `CALLPROOF_SCHEDULER_ENABLED=false`
- `PROOFCALL_RECRUITMENT_WEBHOOK_URL=` (polling is sufficient locally).

Start and prepare (neither command places a call):

```bash
.venv/bin/python scripts/run_recruitment_demo.py
# In another terminal:
.venv/bin/python scripts/prepare_outbound_demo.py
```

Open `http://127.0.0.1:8767/recruitment`, unlock with the operator token,
and select **BeSingularity outbound demo — Henok**. The private token-only file
`.env.operator-token` was created for this local setup; it is excluded from Git.

The startup warning about the legacy local intelligence engine does not apply
to recruitment: TeleExpert provides live conversation and structured analysis.
No Gemini key is needed in ProofCall itself for this workflow.

## Place one controlled test call

1. Keep the gateway phone connected over USB, device control ready and gateway
   armed. The dashboard should say the phone is connected and idle.
2. Select the prepared Henok campaign. Review its prompt, opening and sample
   invitation details. If edited, save and prepare again.
3. Add Henok's **second/test phone number**, using full international format.
   Use a contact source that truthfully describes the arranged demo and check
   the permission box. Do not enter the gateway SIM's own number.
4. Select the contact, choose **Review and place one call**, and confirm.
   The gateway phone now dials the test phone. Answer on the test phone; you no
   longer need to call the gateway from it.
5. Follow progress, cancel if needed, and inspect the result after hangup.
   An incomplete or missing analysis is flagged for review, not treated as
   recruitment success. The integration does not automatically redial.

The phone readiness check verifies tenant gateway status. It does not prove
carrier connectivity, audio routing, provider quota or successful outbound
Telecom ownership. The first operator-confirmed outbound call is still required
for full live validation. The previous incoming demo alone does not prove this.

`outbound-prompt.md` is the outbound adaptation of the tested incoming script.
`outbound-campaign.json` supplies fixed demo settings and language behavior.
The preparation script refreshes the opening from the prompt. It preserves
existing campaign edits on repeated runs; use the dashboard to update them.
The default `Amharic` language setting starts in Amharic and honors an explicitly
chosen language. `Auto` follows detected speech instead.

The incoming demo prompt/binding is never updated by these scripts. If this
outbound workflow fails, stop submitting new calls, cancel any active attempt,
and use the original incoming demo described in `FALLBACK.md`. Do not re-enroll
or reinstall the phone as a response to a dashboard error.

## Voice selection

The Agent voice dropdown uses the Gemini Live voices reported by the connected
TeleExpert server. An empty value uses its default. Selecting a voice changes
campaign configuration, so save and prepare a new assistant revision before
calling. Existing calls retain their selected assistant version and voice.
Older saved campaigns without a voice field keep the server default.

The local TeleExpert deployment now enables Kore, Puck, Aoede, Charon and Fenrir
through `TELEEXPERT_ALLOWED_LIVE_VOICES` in its local Compose override. The four
additional voices each generated audio in a provider preflight. Kore remains
the default. A voice-policy change requires a backend restart; changing an
individual campaign voice only needs saving and preparing that campaign.

## Calling the same demo contact again

A provider-confirmed completed call releases the contact's active-call slot,
even if structured analysis is missing or invalid. Its result remains marked
`needs_review`; completion is not recruitment success. A terminal webhook alone
with missing analysis does not release an uncertain call: authoritative provider
polling must confirm completion. Active and unknown submissions stay blocked.
A new call requires an idle phone, an eligible selected contact and a fresh
operator confirmation; a warning highlights previous unverified analysis.
There is no automatic redial. Existing opt-outs remain enforced.

Voice choices display Google's published synthetic voice labels: Kore and Aoede
are Female; Puck, Charon and Fenrir are Male. Only display labels change; the
provider receives the original voice ID. Reference:
https://firebase.google.com/docs/ai-logic/live-api/configuration

## Recover missing analysis without another call

A completed call can retain its transcript while post-call extraction fails.
TeleExpert's configured analysis provider returned a 503 capacity error during
investigation. A simpler generation schema succeeded in a synthetic test; the
original full schema still validates every result locally. The analyzer now
retries transient request failures once within bounded timeouts.

**Retry analysis (no call)** reprocesses the retained transcript through the
configured external analysis provider. It does not dial, re-transcribe audio,
change the pinned assistant/schema, or fabricate missing answers. Only completed
calls are eligible. A successful result is retained and subsequent retries reuse
it. The provider route is `POST /v1/calls/{call_id}/analysis/retry` with `{}` and
requires tenant ownership plus `calls:write`. Concurrent retries are rejected.
ProofCall exposes an operator-protected equivalent for its saved request ID and
validates the returned analysis against the original assistant/version.

Reprocessing sends the saved conversation to the external analysis provider
again. Obtain explicit approval for that recovery when required. During this
investigation, automatic approval review blocked retrying the real saved call;
that retry was not executed pending the user's approval. Synthetic-only tests
and service checks were completed separately.

## Import contacts from Excel

In step 2, select or save a campaign and download the Excel template. Fill the
first worksheet with `Name` and `Phone number` columns, then save it as `.xlsx`.
Amharic names are supported. Format phone cells as Text to retain `+` and leading
zeros. Ethiopian `09…`, `07…`, nine-digit mobile numbers and `251…` mobile numbers
are normalized to `+251…`; other countries must use `+country-code` format.

Choose the file, enter the actual source of the list and click **Preview
spreadsheet**. Review normalized numbers and row errors. Duplicates and contacts
marked do-not-call are skipped. Correct invalid rows in Excel and preview again,
or import only the valid rows. Confirm permission and click **Import valid
contacts**. Contacts are stored in the campaign; select one to review and place
a call separately. Importing never dials. Reimporting the same numbers skips them.

Limits: 2 MB compressed, 20 MB expanded, 1,000 rows after the header, headers in
the first 30 columns. Only the first worksheet is read. Formulas are rejected in
name/phone cells; use plain values. Older `.xls` and macro workbooks are unsupported.

## Organized local campaigns

The active list contains Henok demo, Bezawit demo and Standard recruitment.
The two demos retain their operator-edited scripts. Standard recruitment uses
`standard-prompt.md` and all eight supported variables, including the selected
contact's name/source and the campaign's venue/date/session values. Review the
sample training settings, save edits and prepare the assistant before calling.
Existing calls retain their original snapshots and pinned assistant versions.

Duplicate campaigns are archived, with contacts and call history retained. Use
**Show archived campaigns** to inspect them; new calls from archived campaigns
are blocked. `scripts/organize_recruitment_campaigns.py` performs the local
cleanup, backs up SQLite in the private ignored `.campaign-backups/` directory
and refuses to proceed while any prior call has a nonterminal status. It never
dials. Do not rerun it after intentionally creating other active campaigns.

### Multiple caller devices

Enroll each physical phone separately in the same TeleExpert project and gateway
pool, then arm each phone. Enrollment codes are one-use setup credentials; call
requests select stable gateway IDs, never enrollment codes.

The recruitment console's **Call from** selector supports automatic routing or a
specific available phone. Readiness is calculated for the selected pool. Busy,
offline, missing, and unknown-status devices cannot be selected for a new call.
TeleExpert reserves devices atomically; if another operator takes a phone after
our availability check, its accepted request can queue for that exact phone.
The console displays this waiting state and never silently changes devices.

**Active calls** spans the company's campaigns. Each call has independent
status and end/cancel controls. Other available phones can place another call.
Actual assignments and the caller label at submission time are preserved with
the call. Historical rows remain readable after the nullable SQLite schema upgrade.
The backend API key must include `gateways:read` and `gateways:select`, in addition
to the campaign/calling permissions already used by this integration.

Company workspaces use the integration's default pool unless the operator sets
`PROOFCALL_COMPANY_GATEWAY_GROUPS` to a JSON object mapping company IDs to allowed
pool IDs, for example `{"co_alpha":["grp_alpha"],"co_beta":["grp_beta"]}`. When this
map is nonempty, unlisted companies cannot list devices or initiate new calls.
The administrator integration endpoint can inspect all pools belonging to its
TeleExpert tenant. Credentials remain on the server. Device/pool access must be
configured before onboarding companies that require separate caller fleets.

Selection is immutable once a call request exists. Reconcile uncertain submissions
with **Check original submission** rather than changing device and redialing.
A phone's SIM/carrier determines outgoing caller ID; choosing a device does not
select a dual-SIM subscription or provision an arbitrary caller number.

Offline verification:

```bash
.venv/bin/python -m pytest tests/integration/test_device_routing.py -q
node --test tests/js/recruitment.test.cjs
.venv/bin/python tests/browser/recruitment_console.py /tmp/recruitment-browser
```

The Chrome walkthrough uses an isolated database and a simulated provider. It
checks two overlapping device-targeted calls, a failed status lookup alongside
healthy calls, stale device availability, isolated cancellation, company access,
and mobile layout. Real audio acceptance requires two armed phones: verify each
individually, then run overlapping conversations, end one, and confirm the other
continues with separate recordings/results. A connection status of `ready` alone
does not establish audible speech.

## Scheduled campaigns and the 1,500-contact pilot

In the call desk, select a caller pool and either an available phone or Automatic.
Use **Schedule this contact** for an appointment or **Schedule campaign** for all
eligible contacts (up to 2,000). Choose the IANA time zone, start, expiry, weekdays,
daily calling hours, concurrency and attempt limit. Preview reports the fixed
eligible selection and first permitted time. Save a draft, then approve it in
**Schedules**. Saving alone never starts calls. Drafts can be edited; active
runs can be paused, resumed or cancelled. Cancel affects unsubmitted contacts;
accepted calls continue and remain available in call history. Contacts/attempts
are paginated and each attempt links to its ordinary call review.

An appointment means **not before** the chosen time, subject to its calling window,
available phones and provider capacity. An offline or busy phone leaves the
contact pending. Automatic mode uses separate idle phones concurrently; selecting
one phone serializes that route. Manual calls and other schedules share capacity;
TeleExpert remains the authoritative allocator. Concurrency is a per-run ceiling,
not a promise that that many phones exist. Expiry ends pending work without a
late catch-up burst. Current contact permission and company opt-outs are checked
again immediately before dispatch. The saved assistant/version and instructions
are fixed when the draft is created; changing campaign settings does not silently
rewrite approved work. Archive or provider-context changes pause it.

Run the web app and worker with the **same checkout, .env, persistent database,
provider credentials and company pool map**. Do not use a temporary/in-memory
SQLite database. Back up the SQLite database with SQLite's backup API before an
upgrade. Startup adds the four scheduling tables without deleting existing data.

```bash
.venv/bin/python scripts/install_scheduled_worker.py --start
systemctl --user status proofcall-scheduled-worker.service
journalctl --user -u proofcall-scheduled-worker.service -n 50
```

On a non-systemd host supervise `.venv/bin/python -m app.scheduled_worker` in the
repository working directory with restart-on-failure. The process runs without
a browser and renews a database lease. A second worker sharing the database cannot
dispatch simultaneously. Keep one web/worker deployment per persistent database;
separate database copies cannot coordinate phone reservations or deduplication.
A user service depends on the user's session; an administrator can configure
system service hosting or user lingering for operation after logout. A laptop
that is off/asleep cannot place scheduled calls.

`PROOFCALL_SCHEDULED_CALLS_ENABLED=false` is the default. Draft preparation and
worker heartbeat work while disabled. After real-call acceptance, set it to
`true` in the shared `.env`, restart **both** dashboard and worker, then explicitly
approve the intended draft. This feature does not use the legacy
`CALLPROOF_SCHEDULER_ENABLED` interview worker; keep that false. Emergency stop:
pause the run or set the new flag false and restart both services. Already
accepted calls must be ended separately through their active-call controls.

The worker starts at most `PROOFCALL_SCHEDULE_STARTS_PER_MINUTE` new attempts per
minute across its provider context (default 10; range 1–60), with at most 20 new
submissions per poll. Match this to the hosted provider's actual account limits.
Phone capacity, backend queue admission and account credits still limit throughput.
A submitted request is persisted before HTTP. Uncertain acceptance retains the
original ID and route and uses the provider's idempotency window. After that
window it needs review and continues blocking another call to the same person.
Do not delete unresolved records or bypass them with a fresh request ID.

Default attempt limit is one. Optional retries (maximum three total attempts,
minimum 30 minutes apart) apply only to explicit pre-answer busy/no-answer outcomes.
Connected calls, unknown failures and ambiguous submissions are never automatically
redialed. Three consecutive technical failures or rejected submissions pause the
run. Inspect the ordinary call review/provider logs before resuming. A stale
heartbeat or an offline worker means due calls wait. Refresh shows current status.

Pilot rollout: first resolve the known hosted greeting/disconnection problem,
verify one real complete conversation, then verify overlapping calls using two
phones. Run a small approved batch and inspect audio, results and opt-outs before
approving the 1,500-person batch. The software simulation does not validate real
phone audio, SIM/operator call limits or hosted account capacity. A rough estimate
for 1,500 three-minute calls is 75 phone-hours: about 15 hours with five continuously
available phones, before retries, downtime and calling-window restrictions.


## Workspace navigation and call history

The workspace has separate Call desk, Schedules, Call history & analysis, and
Campaign settings pages. Schedule creation opens the Schedules page after saving.
Find drafts there and use Edit draft or Approve schedule. Approval uses an in-app
confirmation with the first allowed calling time, window, time zone, caller route
and concurrency. Cancel, pause, end-call, submission recovery and unsaved-change
confirmations also use explicit action labels. Escape or Cancel dismisses a
confirmation without applying it. Action results appear in dismissible success
or error notifications; transient background refresh errors appear inline.

Call history displays 10 calls per page by default, with 20/50 options and Previous
and Next controls. Search filters the current campaign's saved calls and returns
to page one. Paging resets the review selection; choose a call to open its saved
analysis, transcript and recording. Statistics and exports continue to include the
complete campaign history. Pagination bounds the rendered history list; the
existing workspace endpoint still supplies campaign-wide records for statistics.
No saved calls are deleted or excluded from exports by changing pages.

## Pitch-only recruitment intelligence

The workspace now includes **Overview**, **Candidates & review**, and
**Follow-ups**. Findings record only identity, sales interest, orientation
invitation, outcome, explicit callback/opt-out/questions, summary and evidence.
Unknown speech remains unknown; invitation does not mean attendance.

Listen to saved audio before accepting/correcting a call in the review queue.
Corrections have a reviewer, reason and version; originals are retained. Candidate
profiles retain earlier verified answers even if a later call goes unanswered.

Explicit callback tasks can create a draft through the existing scheduling
form. Choose the actual date, time zone and caller phone, preview and save, then
approve separately from Schedules. No relative callback wording is silently
converted into an automatic call. Follow-up status tracks linked schedules.

The independent `proofcall-intelligence-worker.service` processes saved evidence
and does not dial. Install with
`.venv/bin/python scripts/install_intelligence_worker.py --start`.

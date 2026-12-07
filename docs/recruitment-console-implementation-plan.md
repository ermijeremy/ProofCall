# BeSingularity recruitment console implementation plan

## Objective and scope

Replace the long, mixed-purpose recruitment page with a professional console for
the existing three-path Amharic recruitment demo. Keep the current FastAPI,
Jinja, JavaScript, SQLite and TeleExpert integration. No framework migration,
Android changes, automatic calls, production deployment, commits or pushes.
Preserve existing companies, sessions, campaigns, contacts, call snapshots,
recordings and unrelated working changes.

## Findings verified before implementation

- Recruitment and questionnaire fields share one form. The recruitment label
  rule uses display:grid and overrides hidden labels; reproduced in Chrome.
- Operators must scroll through configuration, raw prompts and spreadsheet
  import to reach the selected-contact call action.
- Saving invalidates the prepared assistant, requiring another manual action.
- Results already have a strict extraction schema and a no-redial retry path,
  but recruitment findings have no per-field evidence contract.
- The recruitment API exposes extracted analysis, not transcript/audio routes.
  The existing TeleExpert client already supports both artifacts.
- The saved completed call has no caller transcript turns. The console must
  distinguish insufficient transcription from a negative recruitment answer.
- Existing calling safeguards include scoped authentication, CSRF, pinned
  assistant versions, immutable call snapshots, durable idempotency and opt-out
  suppression. All must remain intact.

## User experience

### Call desk

Default landing view with company branding, connected-phone status, campaign
selector, concise outcome totals, search/filterable contacts and selected-contact
review. One active call per connected gateway; no parallel-call promise.
Add-contact and Excel-import interfaces live in accessible dialogs. Show the
last outcome and opt-out status for each contact. Use one Review call action,
followed by an explicit confirmation dialog displaying the actual recipient,
source and orientation details. Submission retries retain the same request ID.

### Call history and review

Searchable call list with separate transport and analysis states. Selecting a
call opens summary, recruitment findings, supporting caller evidence, outstanding
questions and follow-up guidance. Provide transcript and audio tabs plus JSON,
plain-text transcript, combined WAV and CSV exports. Keep audio DOM stable during
polling. Timestamp links seek the audio; transcript timestamps are recognition
or collection offsets, not precise word alignments or receiving-side measurements.
Analysis retry reuses the saved call, never the dialing endpoint.

### Demo settings

Show campaign title, agent name, orientation venue/date/session wording, explicit
clock convention, true default contact source, callback number, language and voice.
Keep the three-path script controlled by the application, with readable preview
tabs for interested/wrong-person/not-interested paths. Caller answers select the
branch; preview selection never changes call behavior. No questionnaire editor,
raw prompt, API credential or provider ID in routine use.

Save and prepare is one deliberate action performing existing save and prepare
operations sequentially. Display partial success accurately if preparation fails.
Unsaved edits block calling. Preparation never dials. Warn about incomplete or
past orientation details before calling, without rewriting old call snapshots.
Existing questionnaire APIs remain available for compatibility; the focused UI
does not silently convert those campaigns.

## Data and analysis contract

1. Keep existing outcome, interest, work preference, attendance, session,
   callback, opt-out, unresolved questions and summary fields.
2. Add backward-compatible identity/invitation states and bounded evidence
   entries containing field name, caller quote and transcript turn index.
3. Resolve schema references into TeleExpert's supported inline JSON Schema.
4. Extract only stated facts; acknowledgments are context-dependent. An agent
   invitation is not attendance agreement. Missing speech is unknown, not no.
5. Validate evidence against the saved caller transcript before presenting it as
   verified. Reject non-caller turns, out-of-range indexes and nonmatching quotes.
   Legacy results remain readable and show evidence unavailable.
6. Separate ready analysis, missing caller transcript, pending analysis and failed
   analysis. Do not invent a summary when extraction is unavailable.
7. Compute campaign totals in application code from stored calls. Distinguish
   call attempts from unique contacts and business outcomes from call completion.
8. Keep callback phone number in campaign configuration, with the current number
   as a backward-compatible default. Pass it as a normal assistant variable.

## API and security

- Add scoped GET routes for review data, transcript JSON/text, WAV and CSV.
- Resolve artifacts using the saved provider call ID, never a browser-supplied
  path or URL. Reuse workspace ownership checks for every call route.
- Proxy provider artifacts server-side; do not expose tenant keys or filesystem
  paths. Use no-store responses, bounded transcript parsing, safe filenames and
  spreadsheet-formula-safe CSV cells.
- Missing artifacts return a clear unavailable state. Provider failure must not
  turn into an empty successful transcript or a negative candidate finding.
- Preserve original transcript and audio locally. Do not regenerate historical
  calls, modify their pinned assistant or silently replace results.

## Implementation sequence

1. Write this plan before implementation and inspect current tests/contracts.
2. Extend campaign configuration and analysis schema compatibly.
3. Add review/export services and authenticated routes, with source-evidence
   validation and explicit missing-transcript diagnostics.
4. Replace the recruitment template/styles with responsive navigation, call desk,
   settings, contact/import dialogs and a persistent review pane.
5. Rework frontend state management: explicit selected campaign/contact/call,
   dirty settings protection, combined preparation, existing idempotent calling,
   refresh/retry/cancel handling and stable audio playback.
6. Add API/service regression tests and JavaScript workflow tests. Preserve
   existing call-submission, tenant-isolation and import tests.
7. Run a local browser walkthrough at desktop and narrow widths using synthetic
   data: setup, previews, import, contact selection, confirmation cancellation,
   call states, evidence links, missing artifacts, exports and analysis retry.
   Browser checks must not place a real telephone call.
8. Verify live saved evidence read-only. Restart only the isolated local dashboard
   after verification; do not restart the voice backend or production containers.

## Acceptance checks

- No questionnaire/source duplicates or raw prompt on the recruitment screen.
- Keyboard-accessible navigation/dialogs, visible focus, readable Amharic and
  English, useful empty/loading/error states, no horizontal mobile overflow.
- Settings save and prepare without dialing; failed preparation remains obvious.
- Explicit real-call confirmation and duplicate-submission protection preserved.
- Three branch previews match configured facts and do not force a branch.
- Each call has independent connection and analysis status.
- Transcript/audio accessible only within the authorized company; missing caller
  turns explain unavailable analysis without claiming silence or disinterest.
- Evidence points to actual caller text; unsupported claims are labelled missing.
- Audio persists during polling; exports contain accurate labels and safe cells.
- Old campaigns/results remain readable; no database reset or destructive migration.
- Report actual test results and any remaining real-call validation limits.

## Operational limits

UI and simulated-provider tests do not prove Amharic recognition quality, real
telephone interruption timing, or receiving-side audible-stop latency. A later
authorized real call is required for those checks. Existing recordings cannot
create missing transcription automatically; offer review of audio and an explicit
analysis retry, explaining when transcription itself is insufficient.

## Operator workflow

Open the existing local dashboard at http://127.0.0.1:8767 and sign in with the
existing company account. The account and password are unchanged.

1. Open **Demo settings** and select the recruitment campaign. Review the true
   contact source, location, Gregorian date, session wording, clock convention,
   callback number, agent name and voice. New demos begin with blank location,
   date and contact source rather than silently accepting sample facts.
2. Choose **Save and prepare demo**. This updates the assistant and extraction
   contract for future calls. Preparation never dials. A successful save followed
   by failed preparation is reported explicitly; retry preparation before calling.
3. On **Call desk**, add a named contact or import an Excel spreadsheet. Ethiopian
   09/07 numbers normalize to +251. Import preview shows invalid rows, and import
   itself never starts calls. Select a contact and use **Edit contact details**
   to correct a source/name. The existing number cannot change, outstanding calls
   block edits, and editing never removes a permanent opt-out.
4. Connect and arm the USB gateway. Check **Phone ready**, select a contact, then
   **Review call**. Review the actual details and choose **Place real call**.
   Closing the confirmation does not dial. Do not submit a second intention when
   the first acceptance is uncertain; reconcile the existing submission instead.
5. The history view tracks connection and analysis separately. Select a finished
   call, read its summary, examine findings and click a caller quotation to find
   its source turn. Unverified or historical evidence is labelled unavailable.
6. Open **Conversation & audio** to play the combined recording or download WAV,
   transcript TXT or JSON. Offsets locate turns approximately. Missing caller
   transcription is explicitly distinguished from silence or disinterest.
7. **Retry analysis · no call** reprocesses an existing completed call when its
   transcript is sufficient and extraction failed. It cannot reconstruct missing
   caller transcription. Historical calls retain their original assistant schema;
   newly prepared calls receive the expanded evidence contract.
8. **Export results CSV** exports the selected campaign's attempts, saved recipient
   details, outcomes and follow-up fields. Formula-like cells are escaped for
   spreadsheet safety. Counts distinguish contacts from call attempts.

All artifact routes enforce the existing workspace ownership checks. The browser
never receives provider credentials or local recording paths. Polling does not
replace the audio element. Contact edits affect future calls; historical call
names, sources, variables and orientation details come from immutable snapshots.

## Verification commands and evidence

```sh
.venv/bin/python -m pytest tests/integration/test_recruitment_demo.py tests/integration/test_company_workspaces.py -q --disable-warnings
node --test tests/js/recruitment.test.cjs
.venv/bin/python tests/browser/recruitment_console.py
```

The browser script requires locally installed Google Chrome and the existing
websockets dependency. It creates an isolated in-memory database, uses a fake
telephone provider, and never touches real call records or dials a telephone.
Screenshots and a synthetic spreadsheet are saved under
`/tmp/recruitment-console-browser` by default. It covers responsive layouts,
script previews, combined preparation, Excel import, contact creation/editing,
confirmation cancellation, evidence navigation, audio persistence during polling,
and exactly one confirmed fake call.

Validation on 2026-12-01:

- 72 recruitment/company-access API tests passed.
- 10 deterministic JavaScript tests passed.
- The Chrome walkthrough passed with zero uncaught JavaScript errors.
- The new inline extraction schema passed the real TeleExpert schema validator.
- A real Gemini post-call extraction request using synthetic Amharic turns passed
  and returned a quote matching its caller transcript turn.
- The broad legacy suite stops on three route/batch-expectation failures. Those
  same three tests also fail in a clean archive of unchanged HEAD. They are outside
  this recruitment-console change; detailed logs are in
  `/tmp/recruitment-console-full-tests.log` and
  `/tmp/recruitment-console-baseline-tests.log`.

A new authorized real telephone call is still needed to assess actual caller
transcription, pronunciation and interruption behavior. The existing saved call
with no caller transcript remains explicitly insufficient for recruitment analysis.
No historical result is invented or regenerated automatically.

Local activation verification:

- Only the isolated dashboard on port 8767 was restarted; voice backend and
  production containers were untouched.
- Existing saved contact and call counts were preserved.
- Saved-call review, TXT export and CSV export returned successful responses.
- Combined saved audio returned HTTP 206 for a byte-range request with a valid
  RIFF/WAV header, confirming the authenticated playback path.
- At handoff the USB phone is disconnected (no authorized ADB device), and the
  console correctly reports it offline. Reconnect/arm it before a real call.

## Company sign-in correction

Opening `/login` now stays on the sign-in page even with an existing company
session. A current-account panel offers explicit Continue and Sign out actions,
and another company's credentials can be submitted directly. Successful sign-in
replaces the previous browser session; first-login password changes and explicit
`?change=1` flows remain enforced. Opening a different company's workspace leads
to `/login?switch=1` instead of leaving an inaccessible blank console. The company
creation screen includes a clear Company sign in link next to the generated
credentials. No company, campaign or call data is deleted for a fresh sign-in.

Verification: 11 company-workspace tests passed, and the real Chrome walkthrough
passed account switching between two isolated test companies, forced first-login
password change, explicit password change, wrong-workspace routing, Continue and
Sign out. The changed sign-in page and versioned script are served by the existing
local dashboard without restarting any service.

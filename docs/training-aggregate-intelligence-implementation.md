# Training campaign intelligence — implementation report

Implemented for the BeSingularity post-orientation five-day sales-training invitation campaign. This change does not add recruitment screening, registration, attendance confirmation or automatic follow-up. Existing individual AI reports remain compatible.

## Investigation and root causes

The existing architecture already had durable individual-analysis jobs, immutable revisions, one authoritative head per call, scope-specific aggregate snapshots, leased background workers, access-controlled APIs and paginated call review. Reusing these was safer and simpler than introducing another model or service.

Concrete problems found and corrected:

- Recipient reach used connected lead IDs. A wrong person answering therefore counted as the intended recipient being reached.
- Component totals included ineligible calls. These could make legitimate wrong-person or orientation-denied exits look like invitation failures.
- Daily activity used the UTC date although the interface used Addis Ababa dates.
- Question counts lacked distinct-call totals and a consolidated location topic; duplicated extraction segments could inflate instances.
- The summary packet contained question examples but no incident, concern, outcome or component evidence. The model could not cite a rare privacy incident or an omitted room number.
- Summary freshness was always reported as current. Newly completed calls hid the previous report rather than explaining its earlier scope.
- Empty default API filters and omitted internal defaults produced different cache keys for the same population. Generated summaries could consequently appear missing in the dashboard.
- Content assessment and audio-delivery uncertainty were conflated. A validated missing start-time statement could disappear from the aggregate model's evidence packet because delivery was uncertain.
- The initial aggregate prompt could invent a privacy interpretation for ordinary wrong-person calls. Actual Gemini evaluation exposed this; new validation requires matching critical-disclosure evidence.
- A failed summary request could prevent already available statistics from rendering because the interface used a fail-fast grouped request.

## Ownership and contracts

The existing individual AI analyst performs semantic question classification and grounded conversation interpretation. The aggregate AI writes the executive summary, significant findings and justified recommendations. The backend computes counts, rates, eligibility, deduplication and source references; it validates output and persists snapshots. The frontend renders these contracts without interpreting conversations.

No new classifier, model, orchestration framework, database table or distributed service was added. No individual summary text is parsed to calculate statistics.

The overview contract is now `training-analytics-3`. It preserves the earlier internal fields and adds:

- `metrics`: explicit reached-recipient, eligibility, orientation, completion and coverage quantities.
- `funnel`, `stage_calls`, `outcome_calls`: nested counts and authorized call references.
- `conversation_outcomes` and `telephony_outcomes`: separate conversation and connection populations.
- `topics`: question instances, distinct calls, unique recipients, resolution, unresolved calls, approved subtopics and original examples.
- `component_calls` and `component_evidence`: content issues with delivery uncertainty preserved separately.
- `concern_counts`: statement instances, affected calls and affected recipients.
- `follow_up`: actual callback requests and persisted suppression status. A callback request does not create a schedule.
- `source_revisions` and canonical `scope`: internal versioned snapshot inputs.

The aggregate narrative contract remains compatible with the existing worker:

```text
executive_summary: English text, at most 120 words
findings: zero to five {topic, observation, metric_refs, evidence_refs}
recommendations: zero to three {action, reason, metric_refs, evidence_refs}
```

Findings may describe recurring concerns, unresolved knowledge needs, material invitation issues or contact-list problems. These are relevance-selected findings rather than mandatory empty panels. Major operational incidents also have an independent deterministic display, so model failure cannot conceal them.

## Metric definitions

All default dashboard statistics use the same filtered call-attempt population. A retry is another immutable request ID. Recipients use stable campaign lead IDs, never inferred names or telephone-number matching.

| Metric | Definition |
|---|---|
| Call attempts | All matching training call requests, including unprocessed attempts |
| Connected calls | Trusted connection timestamp or positive measured duration |
| Connection rate | Connected attempts / selected attempts |
| Unique targeted recipients | Distinct lead IDs across selected attempts |
| Unique recipients reached | Distinct intended lead IDs with trusted connection and confirmed identity on at least one selected attempt |
| Recipient reach rate | Unique intended recipients reached / unique targeted recipients |
| Meaningful conversations | Connected calls with evidence-eligible caller speech |
| Identity / permission / orientation funnel stages | Cumulative connected, confirmed identity, granted permission, then orientation yes |
| Eligible invitation opportunities | Connected, identity confirmed, permission granted, orientation yes; terminal refusal, unavailability, callback, busy or stop before invitation starts is excluded |
| Complete invitations | Eligible nested calls with correct complete invitation content and matching delivery evidence |
| Partial invitations | Validated partial invitation status, retained independently from the primary outcome |
| Unknown delivery | Analyzed calls whose invitation delivery is unknown; unanalyzed calls remain separately visible through coverage |
| Completion rate | Complete authorized invitations / eligible invitation opportunities |
| Recipient invitation reach | Unique recipients receiving a complete authorized invitation / unique targeted recipients |
| Analysis coverage | Authoritative validated analysis heads / selected attempts |
| Question resolution | Adequately answered instances / non-duplicated caller question instances |

Zero denominators return a null percentage and display an em dash. Missing analysis never establishes refusal, attendance or failed invitation delivery. A later wrong-person attempt does not erase an earlier successful reach when evaluating all selected attempts.

The legacy API `count_unit=recipients` remains available with its documented **latest matching attempt per lead** semantics. The redesigned dashboard uses all attempts and separately displays deduplicated recipients, avoiding ambiguous unit switching.

Invitation component statistics include eligible opportunities only. Confirmed content omissions, incorrect statements and unknown audio delivery are different facts. Full internal component and quality records remain available; detailed performance scores are not restored to the business dashboard.

## Semantic questions and original evidence

The individual AI classifies Amharic questions into the approved semantic taxonomy. Aggregation consolidates `building_room` into the broad `location` group while retaining the underlying approved subtopics. Employment questions in varied wording therefore share the existing employment topic without keyword matching or a second classification call.

Question instances marked `transcription_duplication` are excluded. Identical call/turn/quote segments are counted once. Distinct calls and recipients are sets, so repeated questions never inflate recipient counts. Legitimate repeated questions remain question instances.

The UI shows the leading seven topics, with additional topics expandable. Each topic exposes original Amharic questions, answer status, an existing AI answer summary or original answer, and authorized call links. Structured individual records remain the source of truth. Broader novel semantic clustering beyond the approved taxonomy is not introduced; an `other` topic can still require review.

## Prompt, evidence and validation

The editable prompt is `app/intelligence/content/training_cross_call.toml`, version `training-cross-call-4`. It requests a concise English interpretation, material findings, and only necessary actions. It prohibits attendance assumptions, candidate screening, persuasion after refusal, opt-out recontact, generic recommendations, personal identifiers and fabricated causality.

The model receives bounded statistics and minimized structured examples, not complete transcripts or caller identities. Original quotations stay in authorized local records. Names, email addresses and numeric identifiers are minimized in example meanings using the existing redactor.

A server-owned metric catalog supplies topic, concern, component, outcome and critical-incident counts. Numeric values are rendered from this catalog rather than accepted as arbitrary model statistics. Free narrative rejects digits and Ethiopic text. Each finding/recommendation must cite existing scope-local evidence and a matching metric namespace. For example, `component:room:0` requires a `component.room.*` metric. Unknown references, excessive arrays and long summaries fail validation.

Privacy/disclosure claims require a validated critical incident. An ordinary wrong-person outcome does not authorize a privacy finding. Every supplied critical kind must be represented in a grounded finding. Strict structural validation cannot formally prove every English implication; original call evidence remains available for review. The real-model scenarios below test representative semantic failures as well as schema validity.

## Refresh, failure and compatibility

Snapshot identity includes canonical filter scope, analytics version, source data version, prompt hash and configured model. Empty defaults do not split equivalent scopes. Only the newest validated head per call contributes; previous revisions are not double-counted.

Initial generation is explicit. When a dashboard scope is read, a new snapshot can be queued automatically after ten additional analyzed calls, a correction to an already analyzed source, or changed critical incidents. This avoids a generation for every call. Explicit refresh is also available. Existing lease/CAS handling deduplicates worker execution; transient or validation failures retry at most three times with validation feedback.

A ready summary is not repeatedly regenerated by automatic checks. A failed snapshot does not endlessly requeue on reads. The previous compatible valid summary for the same filter scope remains visible with its actual source counts and an earlier-scope label; current statistics remain separate. A different filtered scope never silently inherits an unfiltered narrative. Expired/deleted evidence invalidates derived snapshots through the existing authorized retention flow.

The API exposes generation time, summary scope/counts, current metrics, freshness and authorized evidence lookup. Technical snapshot/model/hash information remains outside the primary header. Pending summaries are polled while the view is open. Summary HTTP failures preserve independently loaded statistics and calls.

No historical retranscription or bulk reprocessing is required. Existing structured analyses and successful heads are reused. Older individual reports keep their existing selected-call upgrade behavior. No new schema migration is needed.

## Dashboard and operational workflows

The primary view now shows:

1. Campaign title, date range/filter scope and compact update status.
2. Six KPIs: attempts, connected calls, intended recipients reached, orientation-confirmed calls, complete invitations and completion rate.
3. One AI executive summary.
4. Seven nested funnel stages and mutually exclusive connected-conversation outcomes, with unconnected outcomes identified separately.
5. Populated frequently asked questions, significant AI findings, material incidents and actions.
6. Collapsed advanced coverage, component statistics, connection outcomes and definitions.
7. Paginated individual call review and collapsed daily activity in Addis Ababa time.

Funnel stages, KPI populations, outcome bars and topics use server-side filters shared with statistics, summaries, call pages and exports. Supporting-call buttons open the existing concise individual report. Callback requests remain distinguishable from AI improvement recommendations. Suppression status comes from the stored lead flag; acknowledging an opt-out does not establish persistence. No recommendation executes itself.

Keyboard-accessible buttons and native expandable sections, visible focus, accessible progress labels, readable Ethiopic quotes and responsive wrapping are retained. Optional empty panels are hidden. Detailed agent-performance sections and per-call advanced controls remain removed as previously requested. CSV/Excel remain authorized call-level exports; print/PDF can capture the displayed aggregate report. This change does not add an AI narrative worksheet to Excel.

## Before and after

The earlier view counted connected wrong-person phones as reached recipients, mixed ineligible calls into component totals, omitted supporting incident evidence and always reported summary freshness as current. The new view separates those populations and shows only grounded, populated findings.

Controlled examples:

- Four wrong-person calls and one complete invitation: five attempts, five connected calls, **one** intended recipient reached, one eligible opportunity, one complete invitation. Wrong-person exits are not four incomplete invitation failures.
- Three complete attempts to one recipient: three attempts and **one** unique reached recipient.
- Four partial invitations missing start time and room details: two grounded component counts, one consolidated information finding, and a specific correction recommendation.
- One analyzed call among eight attempts: all eight remain in totals; analysis coverage is limited, and the other calls are not invented as failed or unexecuted.
- A privacy incident among otherwise complete calls: the incident remains visible and linked even alongside positive campaign statistics.

Before/after screenshots in `docs/evidence/aggregate-{before,after}-{desktop,mobile}.png` use synthetic data. They demonstrate the view, not production outcomes.

## Verification

Executed evidence is recorded in the final test summary below. Automated coverage includes recipient deduplication, nested stages, component eligibility, duplicated questions, semantic location grouping, zero denominators, time-zone boundaries, low coverage, stale/failing summaries, corrected heads, meaningful batch refresh, critical changes, matching source/metric references, default-filter canonicalization, telephony separation and pilot-sized context.

Existing workspace/company ownership, CSRF, reprocessing authorization, retention and export tests are included in the regression run. No new route bypasses the shared access boundary. The individual-report and saved-recording browser checks remain intact.

The opt-in runner `scripts/evaluate_training_aggregate.py` uses only checked-in synthetic individual analyses and a temporary database. `docs/evidence/training-aggregate-ai-evaluation.json` records actual Gemini outputs, model, prompt hash, counts and validation results for scenarios A–H. Initial failures and misinterpretations were investigated and corrected before the final run; this is not evidence of universal LLM factual correctness.

The 1,500-attempt SQLite test completed aggregation in **0.991 seconds** on this workstation and produced **3,645 bytes** of aggregate model context in that fixture. Full transcripts were excluded. This is a controlled database/context-size check, not a production load or telephone-throughput guarantee. SQL query/serialization work still grows with the filtered cohort; a larger deployment may justify a materialized rollup after measuring real workload.

## Modified files for this assignment

- `app/services/training_intelligence.py`: metric semantics, source packets, evidence validation, canonical/versioned scopes, freshness and refresh.
- `app/api/routes/recruitment.py`: validated stage filter; existing access/export boundaries preserved.
- `app/intelligence/content/training_cross_call.toml`: concise grounded aggregate policy.
- `app/dashboard/templates/recruitment.html`: hierarchy and conditional panels.
- `app/dashboard/static/training-intelligence.js` and `.css`: metrics, drill-downs, topics, incidents/actions, progressive disclosure, resilience and responsive rendering.
- `tests/integration/test_training_aggregate_business.py`: new regression/acceptance and pilot-size tests.
- `tests/integration/test_training_intelligence.py`: cache test updated for the stricter evidence contract.
- `tests/browser/check_training_intelligence.py` and `training_intelligence_fixture.py`: synthetic UI and summary-outage verification; opt-in actual AI summary.
- `scripts/evaluate_training_aggregate.py`: reproducible eight-scenario model evaluation.
- This report and synthetic evidence/screenshots.

Other pre-existing individual-report and speech changes remain uncommitted and preserved. This assignment does not alter the live voice model, speech instructions, campaign facts, scheduled calls or production deployment. No real outbound call or bulk historical reprocessing was initiated.


## Final execution results

- Regression suite: **91 passed** in 45.76 seconds (existing deprecation warnings retained).
- Final focused aggregate/validation suite: **50 passed** in 25.69 seconds after the last validation and ordering changes.
- Actual Gemini scenarios: **all eight ready**, each with the current prompt hash. Successful/no-significant-findings scenarios returned empty findings and recommendations. Rare privacy incidents and recurring missing details produced grounded findings and actions.
- Headless Chromium: 27 synthetic calls, 25 rows on page one and two on the next page; stage/outcome/topic navigation, original Amharic evidence, unchanged individual-report footer, controlled non-autoplay recording, summary-outage resilience, and no mobile horizontal overflow or runtime exceptions.
- Desktop and mobile screenshots were inspected, including expanded questions, material incidents, actions and the AI summary. Repeated identical representative quotes are displayed once; question counts remain unchanged.
- JavaScript syntax and whitespace/diff checks passed.
- The local dashboard was reloaded; login and the authorized training overview returned HTTP 200 with analytics version `training-analytics-3`.

Remaining limits: these are controlled synthetic acceptance scenarios, not an exhaustive proof of every model interpretation or a production load test. Semantic grouping uses the established AI taxonomy rather than an additional open-ended clustering model. Suppression state is confirmed from storage; callback requests have no inferred schedule. The aggregate view never asserts training attendance. No production deployment, real outbound calls or historical bulk reprocessing occurred. Existing work remains uncommitted.

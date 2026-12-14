# Post-orientation training campaign

Create a new campaign in Campaign settings and choose **Post-orientation training
invitation**. This is separate from sales recruitment; the original campaign and
script remain available. Existing campaigns cannot be converted across types.

Set the actual Gregorian training start date, confirm that Ethiopian daytime
03:00 means 09:00 EAT, and use the existing approved company callback number.
The approved date phrase currently requires tomorrow in Africa/Addis_Ababa;
other dates, missing inputs and stale scheduled jobs block rather than guess.
Contacts require real intended names and existing consent records.

Save and prepare against a backend advertising
`besingularity-post-orientation-v1` revision 1. The backend owns the standalone
`besingularity_post_orientation_training.toml`; no live prompt is copied into
this dashboard. Edits are read for each newly prepared call and pinned per call.
Only recipient name enters call model variables. The backend releases invitation
facts after identity, permission and BeSingularity orientation are confirmed.

The UI displays permission, previous orientation, training invitation delivery,
volunteered availability, refusal, callback and opt-out. Invitation delivery is
separate from attendance. Analysis failure, missing transcript and unknown or
partial delivery remain visible. Sales analysis and KPIs stay separate.
Existing device selection and sequential/concurrent scheduling use the shared
orchestration; automatic calls still require explicit schedule approval.

Canonical architecture, mapping, verification limits, setup and rollback are in
TeleExpert's `docs/campaigns/post-orientation-integration.md`. Neither application
was deployed/restarted and no live campaign was activated by this implementation.
Optional company search uses a training-specific policy and the shared verified-source service; only canonical public-company topics can reach retrieval. Real Gemini and
telephone Amharic audio validation remains required before production use.

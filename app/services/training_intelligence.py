"""Training-only durable artifacts and deterministic analytics. Never places calls.

All revisions preserve original quotes. Only the newest validated head counts.
Provider context mismatches fail closed; no current campaign facts replace history.
"""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from copy import deepcopy
import hashlib
import json
import math
import re
import statistics
import os
from uuid import uuid4
from sqlalchemy import select, update, or_, delete
from sqlalchemy.orm import defer
from sqlalchemy.exc import IntegrityError
from app.models.recruitment import (
    RecruitmentCall as Call,
    RecruitmentCampaign as Campaign,
    RecruitmentLead as Lead,
)
from app.models.training_intelligence import (
    TrainingAnalysisJob as Job,
    TrainingAnalysisRevision as Revision,
    TrainingAnalysisHead as Head,
    TrainingAnalyticsSnapshot as Snapshot,
    TrainingArtifactTombstone as Tombstone,
    utcnow,
)
from app.schemas.training import TrainingResult

PURPOSE = "post_orientation_sales_training"


class UpstreamAnalysisUnavailable(ValueError):
    """Terminal provider extraction failure; retrying None cannot repair it."""
VERSION = "training-analytics-2"
TERMINAL = {
    "completed",
    "failed",
    "cancelled",
    "canceled",
    "busy",
    "no_answer",
    "not_answered",
}
PARTS = (
    "training_type",
    "start_date",
    "duration",
    "start_time",
    "city",
    "venue",
    "building",
    "room",
    "identification",
    "free_training",
)
WEIGHTS = {
    "adherence": 15,
    "factual_accuracy": 15,
    "completeness": 15,
    "understanding": 10,
    "question_answering": 10,
    "amharic_naturalness": 10,
    "privacy": 10,
    "termination": 5,
    "conciseness": 5,
    "interruption_handling": 5,
}
TOPICS = (
    "company",
    "orientation",
    "training_type",
    "start_date",
    "start_time",
    "duration",
    "location",
    "building_room",
    "fees",
    "identification",
    "materials",
    "transportation",
    "curriculum",
    "employment",
    "certificates",
    "availability",
    "alternatives",
    "callback",
    "other",
)


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, default=str, allow_nan=False
        ).encode()
    ).hexdigest()


def training(call):
    return call.campaign_snapshot.get("purpose") == PURPOSE


def campaign(db, campaign_id):
    value = db.get(Campaign, campaign_id)
    if not value:
        raise LookupError("Campaign not found")
    if value.config.get("purpose") != PURPOSE:
        raise ValueError(
            "Training intelligence requires a post-orientation training campaign"
        )
    return value


def stage(db, current, payload, force=False):
    if not training(current) or db.get(Tombstone, current.request_id):
        return
    result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
    # Persist trusted operational observations even before analysis arrives.
    safe = {
        "status": payload.get("status", current.status),
        "analysis": result.get("analysis"),
        "connected_at": payload.get("connected_at"),
        "timing": result.get("timing")
        or {
            k: payload.get(k)
            for k in ("duration_seconds", "duration_measurement", "duration_source")
        },
        "processing": payload.get("analysis_processing")
        or result.get("analysis_processing")
        or {},
        "disposition": result.get("disposition") or payload.get("disposition"),
        "artifacts": payload.get("artifact_availability") or {},
        "transcript_quality": result.get("transcript_quality")
        or payload.get("transcript_quality")
        or {},
        "source_version": digest(result.get("transcript"))
        if result.get("transcript")
        else None,
    }
    if safe["status"] not in TERMINAL:
        return
    if len(json.dumps(safe, default=str).encode()) > 250000:
        raise ValueError("Training analysis exceeds size limit")
    fingerprint = digest(safe)
    job = db.get(Job, current.request_id)
    if (
        job
        and not force
        and (
            job.fingerprint == fingerprint
            or (
                job.status in {"pending", "processing"}
                and job.payload.get("mode")
                in {"regenerate_analysis", "regenerate_transcript"}
            )
        )
    ):
        return
    if not job:
        db.add(
            Job(request_id=current.request_id, fingerprint=fingerprint, payload=safe)
        )
    else:
        job.fingerprint, job.payload = fingerprint, safe
        job.generation += 1
        job.status = "pending"
        job.attempts = 0
        job.due_at = utcnow()
        job.lease_token = job.lease_until = job.last_error = None


def validate(analysis, transcript):
    value = TrainingResult.model_validate(analysis).model_dump(exclude_none=True)
    intelligence = value.get("intelligence")
    if not intelligence:
        raise ValueError("Legacy analysis requires explicit reprocessing")
    turns = transcript.get("turns", [])

    def anchor(quote, index, role, optional=False):
        if optional and index == -1 and quote == "":
            return
        if (
            type(index) is not int
            or not 0 <= index < len(turns)
            or turns[index].get("role") != role
            or not quote.strip()
            or quote not in turns[index].get("text", "")
        ):
            raise ValueError("Invalid analysis evidence")
        if role == "caller" and turns[index].get("evidence_eligible") is False:
            raise ValueError("Uncertain caller evidence")

    for e in value["evidence"]:
        anchor(e["quote"], e["turn_index"], e["speaker"])
    seen = set()
    for q in intelligence["questions"]:
        anchor(q["quote"], q["turn_index"], "caller")
        if q["id"] in seen:
            raise ValueError("Duplicate question ID")
        seen.add(q["id"])
        anchor(
            q["answer_quote"],
            q["answer_turn_index"],
            "assistant",
            q["status"] in {"unanswered", "information_unavailable", "cannot_evaluate"},
        )
        if q["answer_turn_index"] >= 0 and q["answer_turn_index"] <= q["turn_index"]:
            raise ValueError("Answer precedes question")
    for s in intelligence["statements"]:
        anchor(s["quote"], s["turn_index"], "caller")
    if len(intelligence["components"]) != 10 or {
        c["part"] for c in intelligence["components"]
    } != set(PARTS):
        raise ValueError("Incomplete invitation rubric")
    for c in intelligence["components"]:
        anchor(
            c["quote"],
            c["turn_index"],
            "assistant",
            c["status"] in {"missing", "uncertain"},
        )
    if len(intelligence["quality"]) != 10 or {
        c["dimension"] for c in intelligence["quality"]
    } != set(WEIGHTS):
        raise ValueError("Incomplete quality rubric")
    for q in intelligence["quality"]:
        anchor(q["quote"], q["turn_index"], "assistant", q["status"] != "evaluated")
        if (
            q["dimension"] in {"amharic_naturalness", "interruption_handling"}
            and q["status"] == "evaluated"
        ):
            raise ValueError("Audio assessment unavailable")
    for c in intelligence["critical_violations"]:
        anchor(c["quote"], c["turn_index"], "assistant")
    if turns and not re.search("[A-Za-z]", intelligence["short_summary"]):
        raise ValueError("English summary required")
    return value


def report_for(analysis, transcript):
    # A provider report is usable only when bound to this exact transcript.
    report = transcript.get("training_report") or {}
    if (
        report.get("version") != "training-validation-2"
        or not transcript.get("transcript_version")
        or report.get("transcript_version") != transcript.get("transcript_version")
        or report.get("call_id") != transcript.get("call_id")
    ):
        raise ValueError("Missing or stale delivery validation report")
    if {c.get("part") for c in report.get("components", [])} != set(PARTS) or len(
        report["components"]
    ) != 10:
        raise ValueError("Incomplete delivery report")
    if any(
        c.get("status")
        not in {"correct", "incorrect", "partial", "missing", "uncertain"}
        for c in report["components"]
    ):
        raise ValueError("Invalid component status")
    runtime=transcript.get('recruitment_runtime',{})
    if runtime.get('execution_mode')=='agent_led':
        if runtime.get('analysis_contract_version')!=2:
            raise ValueError('Unsupported agent-led evidence contract')
        audio={e.get('event_id'):e.get('response_id') for e in runtime.get('audio_delivery_events',[]) if isinstance(e,dict)}
        turns=transcript.get('turns',[])
        for component in report['components']:
            if component['status']!='correct':continue
            index=component.get('turn_index')
            response=turns[index].get('response_id') if type(index) is int and 0<=index<len(turns) else None
            references=component.get('delivery_event_ids',[])
            if not response or not references or any(audio.get(identity)!=response for identity in references):
                raise ValueError('Agent-led delivery requires matching passive audio evidence')
    return deepcopy(report)


def process_jobs(db, client, limit=10, now=None):
    from app.services import recruitment_service as calls

    now = now or utcnow()
    count = 0

    def eligible():
        return or_(
            Job.status == "pending",
            (Job.status == "processing") & (Job.lease_until < now),
        )

    ids = db.scalars(
        select(Job.request_id)
        .where(Job.due_at <= now, eligible())
        .order_by(Job.due_at, Job.request_id)
        .limit(min(limit, 100))
    ).all()
    for request_id in ids:
        token = uuid4().hex
        changed = db.execute(
            update(Job)
            .where(Job.request_id == request_id, Job.due_at <= now, eligible())
            .values(
                status="processing",
                lease_token=token,
                lease_until=now + timedelta(seconds=360),
            )
        )
        db.commit()
        if changed.rowcount != 1:
            continue
        job = db.get(Job, request_id)
        db.refresh(job)
        generation = job.generation
        try:
            current = db.get(Call, request_id)
            if not training(current):
                raise ValueError("Campaign scope changed")
            if current.context_hash != calls.context_hash(client):
                raise ValueError(
                    "Restore original provider context before processing historical artifacts"
                )
            source = deepcopy(job.payload)
            mode = source.get("mode", "refresh_artifacts")
            latest = {}
            if mode in {"regenerate_analysis", "regenerate_transcript"}:
                latest = client.reprocess_training_analysis(
                    current.provider_call_id,
                    retranscribe=mode == "regenerate_transcript",
                )
                result = latest.get("result") or {}
                if result.get("analysis_error"):
                    raise ValueError(
                        "Provider reprocessing failed; prior validated revision retained"
                    )
                source["analysis"] = result.get("analysis")
            else:
                # Signed terminal inboxes intentionally omit phone/timing data.
                # Recover operational facts with a read-only owned-call lookup.
                from app.integrations.teleexpert_client import TeleExpertError

                try:
                    latest = client.get_call(current.provider_call_id)
                except TeleExpertError:
                    latest = {}  # Preserve known facts; never infer a connection.
            if latest:
                if latest.get("id") != current.provider_call_id:
                    raise ValueError("Operational metadata belongs to another call")
                for field in ("assistant_id", "assistant_version"):
                    expected = current.request_payload.get(field)
                    if expected is not None and latest.get(field) != expected:
                        raise ValueError(
                            "Operational metadata assistant version mismatch"
                        )
                result = latest.get("result") or {}
                if result.get("analysis") is not None:
                    source["analysis"] = result["analysis"]
                if latest.get("connected_at"):
                    source["connected_at"] = latest["connected_at"]
                timing = result.get("timing") or {
                    key: latest.get(key)
                    for key in (
                        "duration_seconds",
                        "duration_measurement",
                        "duration_source",
                    )
                }
                if timing.get("duration_measurement") == "measured":
                    source["timing"] = timing
                if latest.get("artifact_availability"):
                    source["artifacts"] = latest["artifact_availability"]
                if result.get("disposition") or latest.get("disposition"):
                    source["disposition"] = (
                        result.get("disposition") or latest["disposition"]
                    )
            # Immutable artifact GET; this path never submits a telephone call.
            # GET only, immutable call ID; no dial/submit action on this path.
            transcript = client.get_transcript(current.provider_call_id)
            if len(json.dumps(transcript, ensure_ascii=False).encode()) > 2000000:
                raise ValueError("Transcript exceeds artifact limit")
            if not isinstance(source.get('analysis'), dict):
                if (latest.get('result') or {}).get('analysis_error'):
                    raise UpstreamAnalysisUnavailable('TeleExpert analysis failed evidence validation. Regenerate analysis after reviewing the transcript; no validated summary was stored.')
                raise ValueError('TeleExpert analysis is not available yet; no validated summary was stored')
            analysis = validate(source["analysis"], transcript)
            report = report_for(analysis, transcript)
            if transcript.get("call_id") != current.provider_call_id:
                raise ValueError("Artifact belongs to another call")
            fingerprint = digest(
                {
                    "analysis": analysis,
                    "transcript": transcript.get("transcript_version"),
                    "report": report,
                    "version": VERSION,
                    "operational": {
                        key: source.get(key)
                        for key in (
                            "connected_at",
                            "timing",
                            "disposition",
                            "artifacts",
                        )
                    },
                }
            )
            db.expire_all()
            claimed = db.execute(
                update(Job)
                .where(
                    Job.request_id == request_id,
                    Job.lease_token == token,
                    Job.generation == generation,
                    Job.lease_until > utcnow(),
                )
                .values(
                    status="done", lease_token=None, lease_until=None, last_error=None
                )
            )
            if claimed.rowcount != 1:
                db.rollback()
                continue
            revision = db.scalar(
                select(Revision).where(
                    Revision.request_id == request_id,
                    Revision.fingerprint == fingerprint,
                )
            )
            if not revision:
                revision = Revision(
                    id=uuid4().hex,
                    request_id=request_id,
                    fingerprint=fingerprint,
                    transcript=transcript,
                    analysis=analysis,
                    report=report,
                    provenance={
                        "version": VERSION,
                        "campaign": transcript.get("training_campaign", {}),
                        "usage": transcript.get("analysis_usage", []),
                        "operational": {
                            k: v
                            for k, v in source.items()
                            if k not in {"analysis", "processing"}
                        },
                        "meaningful_caller": any(
                            t.get("role") == "caller"
                            and t.get("text", "").strip()
                            and t.get("evidence_eligible") is not False
                            for t in transcript.get("turns", [])
                        ),
                        "runtime_exit": transcript.get("recruitment_runtime", {}).get(
                            "exit_reason"
                        ),
                        "execution_mode": transcript.get('recruitment_runtime',{}).get('execution_mode','baseline'),
                        "analysis_contract_version": transcript.get('recruitment_runtime',{}).get('analysis_contract_version',1),
                        "transcript_version": transcript.get("transcript_version"),
                    },
                )
                db.add(revision)
                db.flush()
            if mode in {"regenerate_analysis", "regenerate_transcript"}:
                current.result = analysis
                current.result_state = "ready"
            head = db.get(Head, request_id)
            if not head:
                db.add(Head(request_id=request_id, revision_id=revision.id))
            else:
                head.revision_id = revision.id
                head.verified_at = utcnow()
            db.commit()
            count += 1
        except Exception as exc:
            db.rollback()
            from app.integrations.teleexpert_client import TeleExpertHTTPError

            if isinstance(exc, TeleExpertHTTPError) and exc.status_code == 410:
                invalidate_derived(db, request_id)
                continue
            # Sanitized errors only; provider bodies may contain private evidence.
            message = (
                str(exc)
                if isinstance(exc, ValueError)
                else "Artifact service unavailable; bounded retry retained"
            )
            job = db.get(Job, request_id)
            if job and job.lease_token == token and job.generation == generation:
                job.attempts += 1
                job.status = "failed" if isinstance(exc,UpstreamAnalysisUnavailable) or job.attempts >= 3 else "pending"
                job.due_at = now + timedelta(seconds=30 * 2**job.attempts)
                job.last_error = message[:300]
                job.lease_until = job.lease_token = None
                db.commit()
    return count


def reprocess(
    db, campaign_id, request_id, client=None, regenerate=False, retranscribe=False
):
    campaign(db, campaign_id)
    current = db.get(Call, request_id)
    if not current or current.campaign_id != campaign_id or not training(current):
        raise LookupError("Training call not found")
    if db.get(Tombstone, request_id):
        raise ValueError("Training artifacts were removed; reprocessing is blocked")
    if current.status not in TERMINAL:
        raise ValueError("Only terminal calls can be reprocessed")
    old_job = db.get(Job, request_id)
    head = db.get(Head, request_id)
    previous = db.get(Revision, head.revision_id) if head else None
    operational_facts = (
        previous.provenance.get("operational", {})
        if previous
        else old_job.payload
        if old_job
        else {}
    )
    stage(
        db,
        current,
        {
            "status": current.status,
            "connected_at": operational_facts.get("connected_at"),
            "artifact_availability": operational_facts.get("artifacts", {}),
            "disposition": operational_facts.get("disposition"),
            "result": {
                "analysis": current.result,
                "timing": operational_facts.get("timing", {}),
            },
        },
        force=True,
    )
    job = db.get(Job, request_id)
    if not job:
        db.flush()
        job = db.get(Job, request_id)
    mode = (
        "regenerate_transcript"
        if retranscribe
        else "regenerate_analysis"
        if regenerate
        else "refresh_artifacts"
    )
    job.payload = {**job.payload, "mode": mode}
    job.fingerprint = digest(job.payload)
    db.commit()
    return {
        "request_id": request_id,
        "status": "pending",
        "mode": mode,
        "telephone_calls_created": 0,
    }


def cohort(
    db,
    campaign_id,
    *,
    start=None,
    end=None,
    outcome="",
    device="",
    source="",
    processing="",
    needs_review=False,
    identity="",
    permission="",
    orientation="",
    invitation="",
    assistant_version=None,
    prompt_version="",
    duration_min=None,
    duration_max=None,
    transcript_status="",
    question_topic="",
    has_callback=None,
    critical_violation=False,
    min_quality=None,
    connection="",
    count_unit="attempts",
):
    campaign(db, campaign_id)
    query = (
        select(Call, Revision, Job, Lead)
        .options(defer(Revision.transcript))
        .join(Lead, Lead.lead_id == Call.lead_id)
        .outerjoin(Head, Head.request_id == Call.request_id)
        .outerjoin(Revision, Revision.id == Head.revision_id)
        .outerjoin(Job, Job.request_id == Call.request_id)
        .where(Call.campaign_id == campaign_id)
    )
    if start:
        query = query.where(Call.created_at >= start)
    if end:
        query = query.where(Call.created_at < end)
    if device:
        query = query.where(Call.assigned_gateway_id == device)
    if source:
        query = query.where(Lead.contact_source == source)
    rows = []
    for c, r, j, lead in db.execute(
        query.order_by(Call.created_at.desc(), Call.request_id)
    ):
        if not training(c):
            continue
        if outcome and (not r or r.analysis["outcome"] != outcome):
            continue
        a = r.analysis if r else {}
        report = r.report if r else {}
        op = r.provenance.get("operational", {}) if r else j.payload if j else {}
        for_check = (
            (identity, a.get("identity_status")),
            (permission, a.get("permission_status")),
            (orientation, a.get("orientation_attendance")),
            (invitation, report.get("invitation_status")),
            (transcript_status, a.get("transcript_status")),
            (prompt_version, report.get("prompt_version")),
        )
        if any(selected and selected != actual for selected, actual in for_check):
            continue
        if (
            assistant_version is not None
            and c.request_payload.get(
                "assistant_version", c.request_payload.get("version")
            )
            != assistant_version
        ):
            continue
        if question_topic and not any(
            q["topic"] == question_topic
            for q in a.get("intelligence", {}).get("questions", [])
        ):
            continue
        if has_callback is not None and bool(a.get("callback_request")) != has_callback:
            continue
        if critical_violation and not report.get("quality", {}).get(
            "critical_violations"
        ):
            continue
        score = report.get("quality", {}).get("overall_score")
        if min_quality is not None and (score is None or score < min_quality):
            continue
        answered, seconds = operational(op)
        if connection and connection != (
            "connected"
            if answered
            else "unanswered"
            if op.get("disposition")
            in {"no_answer", "not_answered", "busy", "missed", "timeout"}
            else "unknown"
        ):
            continue
        if duration_min is not None and (seconds is None or seconds < duration_min):
            continue
        if duration_max is not None and (seconds is None or seconds > duration_max):
            continue
        state = j.status if j else "not_queued"
        if processing and state != processing:
            continue
        if (
            needs_review
            and r
            and not r.analysis.get("recognition_uncertainties")
            and not r.report["quality"].get("critical_violations")
            and not any(
                p["status"] in {"uncertain", "incorrect"}
                for p in r.report["components"]
            )
        ):
            continue
        rows.append((c, r, j, lead))
    if count_unit == "recipients":
        selected = {}
        for row in rows:
            selected.setdefault(row[0].lead_id, row)
        return list(selected.values())
    return rows


def operational(op):
    timing = op.get("timing", {})
    seconds = timing.get("connected_duration_seconds", timing.get("duration_seconds"))
    measured = (
        timing.get("duration_measurement") == "measured"
        and type(seconds) in {int, float}
        and math.isfinite(seconds)
        and 0 <= seconds <= 86400
    )
    try:
        stamp = datetime.fromisoformat(
            str(op.get("connected_at")).replace("Z", "+00:00")
        )
        answered = stamp.tzinfo is not None and stamp <= datetime.now(timezone.utc)
    except (ValueError, TypeError):
        answered = False
    return answered or (measured and seconds > 0), float(seconds) if measured else None


def rate(n, d):
    return {"numerator": n, "denominator": d, "value": n / d if d else None}


def row_view(c, r, j, lead):
    a = r.analysis if r else {}
    report = r.report if r else {}
    return {
        "request_id": c.request_id,
        "recipient_id": c.lead_id,
        "recipient": lead.name,
        "created_at": c.created_at.isoformat() + "Z",
        "status": c.status,
        "outcome": a.get("outcome", "unknown"),
        "identity": a.get("identity_status", "unknown"),
        "orientation": a.get("orientation_attendance", "unknown"),
        "invitation": report.get("invitation_status", "unknown"),
        "availability": a.get("attendance_availability", "unknown"),
        "summary": a.get("intelligence", {}).get(
            "short_summary", "Analysis not available."
        ),
        "processing": j.status if j else "not_queued",
        "processing_error": j.last_error if j else None,
        "revision": r.id if r else None,
        "quality_score": report.get("quality", {}).get("overall_score"),
        "quality_coverage": report.get("quality", {}).get("coverage"),
        "critical_violations": len(
            report.get("quality", {}).get("critical_violations", [])
        ),
    }


def calls_page(db, campaign_id, offset=0, limit=25, **filters):
    rows = cohort(db, campaign_id, **filters)
    return {
        "total": len(rows),
        "offset": offset,
        "limit": limit,
        "items": [row_view(*r) for r in rows[offset : offset + limit]],
    }


def detail(db, campaign_id, request_id):
    campaign(db, campaign_id)
    current = db.get(Call, request_id)
    if not current or current.campaign_id != campaign_id or not training(current):
        raise LookupError("Training call not found")
    head = db.get(Head, request_id)
    r = db.get(Revision, head.revision_id) if head else None
    lead = db.get(Lead, current.lead_id)
    job = db.get(Job, request_id)
    return {
        **row_view(current, r, job, lead),
        "analysis": r.analysis if r else None,
        "validation": r.report if r else None,
        "transcript": r.transcript if r else None,
        "provenance": r.provenance if r else None,
        "revisions": [
            {
                "id": v.id,
                "created_at": v.created_at.isoformat() + "Z",
                "transcript_version": v.transcript.get("transcript_version"),
            }
            for v in db.scalars(
                select(Revision)
                .where(Revision.request_id == request_id)
                .order_by(Revision.created_at.desc())
            )
        ],
    }


def overview(db, campaign_id, **filters):
    rows = cohort(db, campaign_id, **filters)
    outcomes = Counter()
    processing = Counter()
    components = {p: Counter() for p in PARTS}
    topics = {}
    concerns = Counter()
    concern_examples = defaultdict(list)
    quality = defaultdict(list)
    violations = Counter()
    violation_examples = defaultdict(list)
    days = defaultdict(Counter)
    funnel = Counter()
    unique = defaultdict(set)
    connected = meaningful = duration_n = 0
    duration = 0.0
    quality_scores = []
    tokens = 0
    token_observations = 0
    usage_calls = 0
    independent = defaultdict(Counter)
    terminal_reasons = Counter()
    durations = []
    artifact_states = Counter()
    recognition_uncertain = 0
    for c, r, j, lead in rows:
        processing[j.status if j else "not_queued"] += 1
        unique["attempts"].add(c.lead_id)
        op = r.provenance.get("operational", {}) if r else (j.payload if j else {})
        answered, seconds = operational(op)
        if answered:
            connected += 1
            unique["connected"].add(c.lead_id)
        if seconds is not None:
            duration += seconds
            duration_n += 1
            durations.append(seconds)
        artifacts = op.get("artifacts", {})
        for kind in ("audio", "transcript"):
            artifact_states[
                kind + ":" + str(artifacts.get(kind, {}).get("state", "unknown"))
            ] += 1
        day = c.created_at.date().isoformat()
        days[day]["attempts"] += 1
        if not r:
            outcomes["unknown"] += 1
            continue
        a = r.analysis
        info = a["intelligence"]
        report = r.report
        outcomes[a["outcome"]] += 1
        for field in (
            "identity_status",
            "permission_status",
            "orientation_attendance",
            "attendance_availability",
            "training_declined",
            "transcript_status",
        ):
            independent[field][a.get(field, "unknown")] += 1
        recognition_uncertain += int(bool(a.get("recognition_uncertainties")))
        runtime = {"exit_reason": r.provenance.get("runtime_exit")}
        terminal_reasons[runtime.get("exit_reason") or "unknown"] += 1
        caller = r.provenance.get("meaningful_caller") is True
        if answered and caller:
            meaningful += 1
            unique["meaningful"].add(c.lead_id)
        requirements = (
            a["identity_status"] == "confirmed",
            a["permission_status"] == "granted",
            a["orientation_attendance"] == "yes",
            report["invitation_status"] in {"completed", "partial"},
            report["invitation_status"] == "completed",
        )
        eligible = answered
        for key, ok in zip(
            (
                "identity_confirmed",
                "permission_granted",
                "orientation_attended",
                "invitation_started",
                "invitation_completed",
            ),
            requirements,
        ):
            eligible = eligible and ok
            if eligible:
                funnel[key] += 1
                unique[key].add(c.lead_id)
        early_exit = (
            bool(a.get("callback_request"))
            or a.get("training_declined") == "yes"
            or runtime.get("exit_reason") in {"stop", "busy", "do_not_contact"}
        )
        if answered and all(requirements[:3]) and (requirements[3] or not early_exit):
            funnel["eligible_for_invitation"] += 1
            unique["eligible_for_invitation"].add(c.lead_id)
        for component in report["components"]:
            components[component["part"]][component["status"]] += 1
        for q in info["questions"]:
            if q["repeat_reason"] == "transcription_duplication":
                continue
            topic = topics.setdefault(
                q["topic"],
                {
                    "questions": 0,
                    "recipients": set(),
                    "states": Counter(),
                    "examples": [],
                    "repeats": 0,
                    "days": defaultdict(Counter),
                },
            )
            topic["questions"] += 1
            topic["recipients"].add(c.lead_id)
            topic["states"][q["status"]] += 1
            topic["days"][day]["questions"] += 1
            topic["days"][day]["resolved"] += int(q["status"] == "correct")
            if q["repeat_reason"] not in {"unknown", "transcription_duplication"}:
                topic["repeats"] += 1
            if len(topic["examples"]) < 3:
                topic["examples"].append(
                    {
                        "request_id": c.request_id,
                        "turn_index": q["turn_index"],
                        "quote": q["quote"],
                        "english_meaning": redact_model_evidence(
                            q["english_meaning"], lead.name
                        ),
                        "answer_status": q["status"],
                    }
                )
        for s in info["statements"]:
            if s["kind"] == "concern":
                concerns[s["topic"]] += 1
                if len(concern_examples[s["topic"]]) < 3:
                    concern_examples[s["topic"]].append(
                        {
                            "request_id": c.request_id,
                            "turn_index": s["turn_index"],
                            "quote": s["quote"],
                            "english_meaning": redact_model_evidence(
                                s["english_meaning"], lead.name
                            ),
                        }
                    )
        for q in report["quality"]["dimensions"]:
            if q["status"] == "evaluated":
                quality[q["dimension"]].append(q["score"])
        for v in report["quality"]["critical_violations"]:
            violations[v["kind"]] += 1
            if len(violation_examples[v["kind"]]) < 3:
                violation_examples[v["kind"]].append(
                    {
                        "request_id": c.request_id,
                        "turn_index": v["turn_index"],
                        "quote": v["quote"],
                    }
                )
        score = report["quality"].get("overall_score")
        if score is not None:
            quality_scores.append(score)
        usage = r.provenance.get("usage") or []
        if usage:
            usage_calls += 1
        for u in usage:
            token_observations += int(
                any(type(u.get(k)) is int for k in ("input_tokens", "output_tokens"))
            )
            tokens += sum(
                v
                for k in ("input_tokens", "output_tokens")
                if type(v := u.get(k)) is int and v >= 0
            )
        days[day]["completed_invitations"] += int(
            report["invitation_status"] == "completed"
        )
    funnel = {
        k: ({"connected": connected}.get(k, funnel.get(k, 0)))
        for k in (
            "connected",
            "identity_confirmed",
            "permission_granted",
            "orientation_attended",
            "eligible_for_invitation",
            "invitation_started",
            "invitation_completed",
        )
    }
    attempts = len(rows)
    analyzed = sum(r is not None for _, r, _, _ in rows)
    topic_rows = []
    for name, t in sorted(topics.items(), key=lambda item: -item[1]["questions"]):
        topic_rows.append(
            {
                "topic": name,
                "questions": t["questions"],
                "unique_recipients": len(t["recipients"]),
                "answer_states": dict(t["states"]),
                "resolution_rate": rate(t["states"]["correct"], t["questions"]),
                "repeats": t["repeats"],
                "trends": [
                    {"date": day, **counts} for day, counts in sorted(t["days"].items())
                ],
                "examples": t["examples"],
            }
        )
    metrics = {
        "attempts": attempts,
        "unique_recipients": len(unique["attempts"]),
        "connected": connected,
        "meaningful_conversations": meaningful,
        "analyzed": analyzed,
        "analysis_coverage": rate(analyzed, attempts),
        "connection_rate": rate(connected, attempts),
        "invitation_completion_rate": rate(
            funnel["invitation_completed"], funnel["eligible_for_invitation"]
        ),
        "average_measured_duration_seconds": duration / duration_n
        if duration_n
        else None,
        "duration_observations": duration_n,
        "callback_requests": outcomes["callback_requested"],
        "do_not_contact": outcomes["do_not_contact"],
        "stopped": outcomes["stop_requested"],
        "busy": outcomes["busy"],
        "training_declined": independent["training_declined"]["yes"],
        "voluntary_unavailable": independent["attendance_availability"]["unavailable"],
        "partial_invitations": outcomes["training_invitation_partial"],
        "technical_failures": sum(c.status == "failed" for c, _, _, _ in rows),
        "processing_failures": processing["failed"],
        "median_measured_duration_seconds": statistics.median(durations)
        if durations
        else None,
        "total_measured_duration_seconds": sum(durations),
        "unanswered": sum(
            (j.payload if j else {}).get("disposition")
            in {"no_answer", "not_answered", "missed", "timeout"}
            for c, r, j, lead in rows
        ),
        "unique_recipients_reached": len(unique["connected"]),
        "incomplete_conversations": outcomes["incomplete"],
        "recognition_uncertainty_calls": recognition_uncertain,
        "sufficient_delivery_evidence": sum(
            r is not None
            and all(v["status"] != "uncertain" for v in r.report["components"])
            for c, r, j, lead in rows
        ),
        "invitation_reach_rate": rate(
            len(unique["invitation_completed"]), len(unique["attempts"])
        ),
        "identity_confirmation_rate": rate(funnel["identity_confirmed"], connected),
        "orientation_confirmation_rate": rate(
            funnel["orientation_attended"], funnel["permission_granted"]
        ),
    }
    return {
        "version": VERSION,
        "scope": {
            "campaign_id": campaign_id,
            **{
                k: v.isoformat() if isinstance(v, datetime) else v
                for k, v in filters.items()
            },
        },
        "data_version": digest(
            [
                (
                    c.request_id,
                    r.id if r else None,
                    j.generation if j else 0,
                    j.status if j else None,
                )
                for c, r, j, lead in rows
            ]
        ),
        "metrics": metrics,
        "unique_recipients_by_stage": {k: len(v) for k, v in unique.items()},
        "funnel": dict(funnel),
        "outcomes": dict(outcomes),
        "processing": dict(processing),
        "components": {
            k: {**dict(v), "unprocessed": attempts - analyzed}
            for k, v in components.items()
        },
        "topics": topic_rows,
        "concerns": dict(concerns),
        "independent_facts": {k: dict(v) for k, v in independent.items()},
        "terminal_reasons": dict(terminal_reasons),
        "artifact_states": dict(artifact_states),
        "quality": {
            k: {"mean": sum(v) / len(v), "observations": len(v)}
            for k, v in quality.items()
        },
        "overall_quality": {
            "mean": sum(quality_scores) / len(quality_scores)
            if quality_scores
            else None,
            "observations": len(quality_scores),
        },
        "critical_violations": dict(violations),
        "critical_evidence": dict(violation_examples),
        "concern_evidence": dict(concern_examples),
        "trends": [{"date": k, **v} for k, v in sorted(days.items())],
        "weekly_trends": weekly_trends(days),
        "usage": {
            "reported_tokens": tokens if token_observations else None,
            "token_observations": token_observations,
            "calls_with_usage": usage_calls,
            "provider_cost": None,
            "cost_status": "not_reported",
        },
        "definitions": {
            "attempt": "One immutable request ID; a retry is another attempt.",
            "unique_recipient": "Stable campaign lead ID; never inferred from a name.",
            "meaningful_conversation": "Trusted connection evidence and at least one evidence-eligible caller turn.",
            "eligibility": "Trusted connection, identity confirmed, permission granted and orientation yes. Terminal requests before invitation starts are excluded. Unknown authorization is excluded, never assumed yes.",
            "count_unit": "Attempts includes all matching request IDs. Recipients selects the latest matching attempt per stable lead ID across every report and export.",
            "completion": "All ten components correct and matched to transport delivery; this is not attendance.",
            "quality": "Weighted applicable evidence only; no pronunciation or native accent claims.",
        },
        "limitations": [
            "Unprocessed attempts remain in denominators and unknown outcomes.",
            "Transport output is not proof of hearing.",
            "No verified native-speaker audio assessment.",
        ],
    }


def redact_model_evidence(text, recipient_name):
    """Keep original quotes local; minimize identifiers in cross-call model inputs."""
    if recipient_name:
        text = re.sub(
            re.escape(recipient_name), "[recipient]", text, flags=re.IGNORECASE
        )
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[email]", text)
    return re.sub(r"(?<!\w)(?:\+251|0)[\d -]{8,15}(?!\w)", "[phone]", text)


def weekly_trends(days):
    weeks = defaultdict(Counter)
    for day, counts in days.items():
        date = datetime.fromisoformat(day)
        year, week, _ = date.isocalendar()
        weeks[f"{year}-W{week:02d}"].update(counts)
    return [{"week": k, **v} for k, v in sorted(weeks.items())]


def narrative_prompt():
    import tomllib
    from pathlib import Path

    raw = (
        Path(__file__).resolve().parents[1]
        / "intelligence/content/training_cross_call.toml"
    ).read_bytes()
    p = tomllib.loads(raw.decode())
    p["sha256"] = hashlib.sha256(raw).hexdigest()
    return p


def summary(db, campaign_id, refresh=False, **filters):
    from app.intelligence.providers.gemini import DEFAULT_MODEL

    data = overview(db, campaign_id, **filters)
    scope_hash = digest(data["scope"])
    p = narrative_prompt()
    configured_model = os.environ.get("GEMINI_MODEL", DEFAULT_MODEL)
    sid = digest(
        {
            "scope": scope_hash,
            "data": data["data_version"],
            "prompt": p["sha256"],
            "model": configured_model,
        }
    )
    existing = db.get(Snapshot, sid)
    if not existing:
        # Bounded structured evidence only. No names, numbers, or raw transcripts.
        examples = []
        evidence_lookup = {}
        for t in data["topics"][:12]:
            for i, e in enumerate(t["examples"][:2]):
                ref = f"{t['topic']}:{i}"
                examples.append(
                    {
                        "id": ref,
                        "topic": t["topic"],
                        "meaning": e["english_meaning"],
                        "answer_status": e["answer_status"],
                    }
                )
                evidence_lookup[ref] = {
                    "request_id": e["request_id"],
                    "turn_index": e["turn_index"],
                }
        payload = {
            "state": "not_generated",
            "configured_model": configured_model,
            "prompt": p,
            "metrics": data["metrics"],
            "topics": [
                {k: v for k, v in t.items() if k != "examples"}
                for t in data["topics"][:20]
            ],
            "concerns": data["concerns"],
            "critical_violations": data["critical_violations"],
            "examples": examples,
            "evidence_lookup": evidence_lookup,
            "components": data["components"],
            "quality": data["quality"],
            "narrative": None,
            "usage": {"provider_cost": None, "cost_status": "not_reported"},
            "limitations": data["limitations"],
        }
        existing = Snapshot(
            id=sid,
            campaign_id=campaign_id,
            scope_hash=scope_hash,
            data_version=data["data_version"],
            payload=payload,
        )
        db.add(existing)
    if refresh and existing.payload["state"] not in {"pending", "processing"}:
        existing.state = "pending"
        existing.due_at = utcnow()
        existing.payload = {
            **existing.payload,
            "state": "pending",
            "attempts": 0,
            "due_at": utcnow().isoformat(),
        }
    try:
        db.commit()
    except IntegrityError:
        # Two operators may first open exactly the same scope together. The
        # deterministic primary key deduplicates their snapshot creation.
        db.rollback()
        existing = db.get(Snapshot, sid)
        if existing is None:
            raise
        if refresh and existing.state not in {"pending", "processing"}:
            existing.state = "pending"
            existing.due_at = utcnow()
            existing.payload = {
                **existing.payload,
                "state": "pending",
                "attempts": 0,
                "due_at": utcnow().isoformat(),
            }
            db.commit()
    return {
        "id": sid,
        "state": existing.payload["state"],
        "data_version": data["data_version"],
        "stale": False,
        "created_at": existing.created_at.isoformat() + "Z",
        "narrative": existing.payload.get("narrative"),
        "error": existing.payload.get("error"),
        "metrics": data["metrics"],
        "evidence_lookup": existing.payload.get("evidence_lookup", {}),
        "limitations": existing.payload["limitations"],
        "usage": existing.payload["usage"],
    }


def validate_narrative(value, payload):
    if not isinstance(value, dict) or set(value) != {
        "executive_summary",
        "findings",
        "recommendations",
    }:
        raise ValueError("Invalid narrative structure")
    metrics = set(payload["metrics"])
    evidence = {e["id"] for e in payload["examples"]}

    def prose(text):
        if (
            not isinstance(text, str)
            or len(text) > 2500
            or re.search(r"[0-9\u1200-\u137f]", text)
        ):
            raise ValueError("Narrative must be English without numeric claims")

    prose(value["executive_summary"])
    for field, maximum, keys in (
        ("findings", 8, {"topic", "observation", "metric_refs", "evidence_refs"}),
        ("recommendations", 5, {"action", "reason", "metric_refs", "evidence_refs"}),
    ):
        if not isinstance(value[field], list) or len(value[field]) > maximum:
            raise ValueError("Unbounded narrative")
        for row in value[field]:
            if not isinstance(row, dict) or set(row) != keys:
                raise ValueError("Invalid finding structure")
            refs = row["metric_refs"]
            ev = row["evidence_refs"]
            if (
                not isinstance(refs, list)
                or not refs
                or not set(refs) <= metrics
                or not isinstance(ev, list)
                or not set(ev) <= evidence
            ):
                raise ValueError("Unknown narrative reference")
            for key in keys - {"metric_refs", "evidence_refs"}:
                prose(row[key])
    return value


def process_summaries(db, provider=None, limit=2, now=None):
    now = now or utcnow()
    processed = 0
    # Small bounded queue; CAS stops two workers from submitting one snapshot.
    snapshots = db.scalars(
        select(Snapshot)
        .where(
            Snapshot.due_at <= now,
            or_(
                Snapshot.state == "pending",
                (Snapshot.state == "processing") & (Snapshot.lease_until < now),
            ),
        )
        .order_by(Snapshot.created_at)
        .limit(min(limit, 20))
    ).all()
    for item in snapshots:
        p = item.payload
        if (
            p.get("state") not in {"pending", "processing"}
            or datetime.fromisoformat(p.get("due_at", now.isoformat())) > now
        ):
            continue
        token = uuid4().hex
        claimed = {
            **p,
            "state": "processing",
            "token": token,
            "due_at": (now + timedelta(minutes=5)).isoformat(),
        }
        changed = db.execute(
            update(Snapshot)
            .where(
                Snapshot.id == item.id,
                Snapshot.due_at <= now,
                or_(
                    Snapshot.state == "pending",
                    (Snapshot.state == "processing") & (Snapshot.lease_until < now),
                ),
            )
            .values(
                payload=claimed,
                state="processing",
                lease_token=token,
                lease_until=now + timedelta(minutes=5),
            )
        )
        db.commit()
        if changed.rowcount != 1:
            continue
        try:
            if provider is None:
                from app.intelligence.registry import get_engine

                actual_provider = get_engine().provider
            else:
                actual_provider = provider
            model_input = {
                k: p[k]
                for k in (
                    "metrics",
                    "topics",
                    "concerns",
                    "critical_violations",
                    "components",
                    "quality",
                    "examples",
                    "limitations",
                )
            }
            encoded = json.dumps(model_input, ensure_ascii=False)
            if len(encoded.encode()) > 64000:
                raise ValueError("Narrative context exceeds limit")
            narrative = validate_narrative(
                actual_provider.complete_json(
                    system=p["prompt"]["instructions"], user=encoded
                ),
                p,
            )
            final = {
                **claimed,
                "state": "ready",
                "narrative": narrative,
                "provider": getattr(actual_provider, "name", "unknown"),
                "model": getattr(actual_provider, "model", "not_reported"),
            }
        except Exception:
            attempts = p.get("attempts", 0) + 1
            final = {
                **claimed,
                "state": "failed" if attempts >= 3 else "pending",
                "attempts": attempts,
                "due_at": (now + timedelta(seconds=60 * 2**attempts)).isoformat(),
                "error": "Narrative generation unavailable or failed evidence validation. Deterministic metrics remain available.",
            }
        final["usage"] = {
            **final["usage"],
            "completion_invocations": p.get("usage", {}).get(
                "completion_invocations", 0
            )
            + 1,
        }
        db.execute(
            update(Snapshot)
            .where(
                Snapshot.id == item.id,
                Snapshot.lease_token == token,
                Snapshot.lease_until > utcnow(),
            )
            .values(
                payload=final,
                state=final["state"],
                lease_token=None,
                lease_until=None,
                due_at=datetime.fromisoformat(final.get("due_at", now.isoformat())),
            )
        )
        db.commit()
        processed += 1
        if processed >= limit:
            break
    return processed


def invalidate_derived(db, request_id):
    """Called only by an authorized artifact-deletion flow, never by an LLM."""
    call = db.get(Call, request_id)
    if not call or not training(call):
        raise LookupError("Training call not found")
    if not db.get(Tombstone, request_id):
        db.add(Tombstone(request_id=request_id))
    call.result = None
    call.result_state = "unavailable"
    call.error = "Training artifacts are no longer retained."
    db.execute(delete(Head).where(Head.request_id == request_id))
    db.execute(delete(Revision).where(Revision.request_id == request_id))
    db.execute(delete(Job).where(Job.request_id == request_id))
    db.execute(delete(Snapshot).where(Snapshot.campaign_id == call.campaign_id))
    from app.models.recruitment import RecruitmentEvent

    for event in db.scalars(
        select(RecruitmentEvent).where(
            RecruitmentEvent.provider_call_id == call.provider_call_id
        )
    ):
        event.payload = {}
        event.processed = True
    db.commit()


def check_retention(db, client, limit=5, now=None):
    """Bounded read-only upstream verification; only authoritative 410 removes derivatives.

    Caller data is never sent to a new service. Ambiguous outages and 404s keep
    evidence and fail visibly instead of assuming a retention deletion.
    """
    from app.integrations.teleexpert_client import TeleExpertHTTPError
    from app.services import recruitment_service as calls

    now = now or utcnow()
    checked = 0
    heads = db.scalars(
        select(Head)
        .where(Head.verified_at < now - timedelta(days=1))
        .order_by(Head.verified_at)
        .limit(min(limit, 20))
    ).all()
    for head in heads:
        current = db.get(Call, head.request_id)
        if (
            not current
            or not training(current)
            or current.context_hash != calls.context_hash(client)
        ):
            continue
        try:
            client.get_transcript(current.provider_call_id)
            head.verified_at = now
            db.commit()
            checked += 1
        except TeleExpertHTTPError as exc:
            if exc.status_code == 410:
                invalidate_derived(db, head.request_id)
            else:
                head.verified_at = now
                db.commit()
        except Exception:
            db.rollback()
    return checked

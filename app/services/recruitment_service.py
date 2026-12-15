"""Single-contact recruitment orchestration for TeleExpert Vapi-parity.

No local LLM, worker-verification rules, synthetic dialing fallback or auto-redial.
"""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import ValidationError
from app.ethiopian_schedule import spoken_schedule
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agent_content_loader import content_identity
from app.core.config import settings
from app.recruitment_preflight import validate_activation
from app.recruitment_conversation import CALL_OBJECTIVE,RUNTIME_POLICY,supports_runtime,profile_ready
from app.integrations.teleexpert_client import TeleExpertClient, TeleExpertError, TeleExpertHTTPError
from app.models.recruitment import RecruitmentCampaign, RecruitmentCall, RecruitmentEvent, RecruitmentLead
from app.schemas.recruitment import RecruitmentConfig, RecruitmentLeadInput, RecruitmentOutcome, assistant_payload, validate_campaign_result

TERMINAL = {"completed", "failed", "cancelled", "rejected"}
PROVIDER_STATES = {"queued", "rate_wait", "dispatching", "dialing", "not_answered", "retry_wait",
                   "in_progress", "processing", "completed", "failed", "cancelled"}
PROVIDER_ID = re.compile(r"^[0-9a-f]{32}$")
PHASE = {name: i for i, name in enumerate(("queued", "rate_wait", "dispatching", "dialing", "not_answered",
                                          "retry_wait", "in_progress", "processing"))}


class RecruitmentConflict(ValueError):
    pass


class AgentContentMismatch(ValueError):
    """No new call may use a stale or unverifiable instruction snapshot."""


def campaign(db: Session, campaign_id: str) -> RecruitmentCampaign:
    value = db.get(RecruitmentCampaign, campaign_id)
    if value is None:
        raise LookupError("Recruitment campaign not found")
    return value


def call(db: Session, request_id: str) -> RecruitmentCall:
    value = db.get(RecruitmentCall, request_id)
    if value is None:
        raise LookupError("Recruitment call not found")
    return value


def connection_ready(client: TeleExpertClient) -> None:
    parsed = urlsplit(client.base_url)
    if not parsed.hostname or parsed.scheme not in {"http", "https"} or not client.api_key:
        raise ValueError("Configure TELEEXPERT_BASE_URL and a tenant TELEEXPERT_API_KEY before calling")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Use a base URL without embedded credentials, query or fragment")


def context_hash(client: TeleExpertClient) -> str:
    # A key must never be replayed against a different tenant or callback secret.
    context = [client.base_url, client.api_key, settings.teleexpert_webhook_secret]
    return hashlib.sha256(json.dumps(context).encode()).hexdigest()


def device_inventory(client: TeleExpertClient, company_id: str | None = None,
                     gateway_group_id: str = "") -> dict:
    connection_ready(client)
    groups = client.gateway_groups().get("gateway_groups")
    gateways = client.gateways().get("gateways")
    if (not isinstance(groups, list) or not isinstance(gateways, list) or
            any(not isinstance(g, dict) or not isinstance(g.get("id"), str) for g in groups + gateways)):
        raise TeleExpertError("Invalid gateway status response")
    default = next((g["id"] for g in groups if g.get("default") is True), "")
    assignments = settings.recruitment_company_gateway_groups
    if company_id and assignments:
        allowed = assignments.get(company_id, [])
    else:
        # Existing installations share the integration's default pool only.
        # Other pools require an explicit server-side company assignment.
        allowed = [default] if company_id else [g["id"] for g in groups]
    permitted = [{"id": g["id"], "name": str(g.get("name") or g["id"])[:200],
                  "default": g["id"] == default} for g in groups if g["id"] in allowed]
    permitted_ids = {g["id"] for g in permitted}
    selected = gateway_group_id or (default if default in permitted_ids else next(iter(allowed), ""))
    if selected not in permitted_ids:
        raise ValueError("No authorized gateway pool is available. Ask your administrator to configure device access.")
    devices = []
    for g in gateways:
        memberships = g.get("group_ids")
        if not isinstance(memberships, list):
            memberships = [g.get("group_id")]
        if selected not in memberships:
            continue
        identity = g["id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", identity):
            raise TeleExpertError("Invalid gateway identity")
        status = g.get("status")
        devices.append({"id": identity, "name": str(g.get("name") or "Phone")[:200],
                        "label": f"{str(g.get('name') or 'Phone')[:200]} · {identity[-8:]}",
                        "status": status if isinstance(status, str) and status in {"idle", "busy", "offline"} else "unknown"})
    idle = sum(g["status"] == "idle" for g in devices)
    online = sum(g["status"] in {"idle", "busy"} for g in devices)
    return {"gateway_group_id": selected, "groups": permitted, "devices": devices,
            "status": "ready" if idle else "busy" if online else "offline",
            "gateway_count": online, "idle_gateway_count": idle,
            "busy_gateway_count": sum(g["status"] == "busy" for g in devices),
            "offline_gateway_count": sum(g["status"] == "offline" for g in devices)}


def connection_status(client: TeleExpertClient, company_id: str | None = None,
                      gateway_group_id: str = "") -> dict:
    inventory = device_inventory(client, company_id, gateway_group_id)
    capabilities = client.provider_capabilities()
    provider = next((p for p in capabilities.get("providers", [])
                     if isinstance(p, dict) and p.get("id") == "gemini_live"), {})
    voices = provider.get("voices", [])
    voices = [v for v in voices if isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", v)] if isinstance(voices, list) else []
    return {**inventory,
            "provider": capabilities.get("default_provider", "unknown"),
            "voices": voices, "default_voice": provider.get("default_voice", "")}


def replay_deadline(client: TeleExpertClient, created_at: datetime) -> datetime:
    capabilities = client.provider_capabilities()
    submission = capabilities.get("call_submission")
    ttl = submission.get("idempotency_ttl_seconds") if isinstance(submission, dict) else None
    if type(ttl) is not int or ttl < 60:
        raise ValueError("Provider must report its durable call-submission idempotency window")
    return created_at + timedelta(seconds=min(ttl - 30, 20 * 3600))


def variables(config: RecruitmentConfig, lead: RecruitmentLead | None = None, *, include_callback: bool = True) -> dict:
    if config.purpose == "post_orientation_sales_training":
        return {"recipient_name": lead.name if lead else "Sandbox preview recipient"}
    data = config.model_dump(mode="json")
    schedule = spoken_schedule(config) if config.purpose == "recruitment" else {}
    return {key: schedule.get(key, data[key]) for key in ("training_location", "training_date", "session_one", "session_two", "clock_convention", "timezone")} | {
        "recipient_name": lead.name if lead else "Demo recipient",
        "contact_source": lead.contact_source if lead else config.contact_source,
        **({"callback_number": config.callback_number} if include_callback else {}),
    }


def save_campaign(db: Session, config: RecruitmentConfig, campaign_id: str | None = None,
                  expected_revision: int | None = None, company_id: str | None = None) -> RecruitmentCampaign:
    if campaign_id is None:
        value = RecruitmentCampaign(campaign_id=f"recruit_{uuid4().hex}", company_id=company_id, config=config.model_dump(mode="json"))
        db.add(value)
        db.commit()
        return value
    previous = campaign(db, campaign_id)
    if (previous.config.get('purpose') == 'post_orientation_sales_training') != (config.purpose == 'post_orientation_sales_training'):
        raise ValueError('Create a separate campaign for the new training script; existing campaign type is preserved')
    result = db.execute(update(RecruitmentCampaign).where(
        RecruitmentCampaign.campaign_id == campaign_id,
        RecruitmentCampaign.revision == expected_revision,
    ).values(config=config.model_dump(mode="json"), revision=RecruitmentCampaign.revision + 1,
             assistant_id=None, assistant_version=None))
    if result.rowcount != 1:
        db.rollback()
        raise RecruitmentConflict("Campaign changed; reload before saving")
    db.commit()
    db.expire_all()
    return campaign(db, campaign_id)


def current_agent_content(preview):
    """Both pinned instructions and backend controls must use our active snapshot."""
    identity = content_identity()
    return (preview.get('agent_content') == identity
            and preview.get('backend_agent_content') == identity)


def prepare_assistant(db: Session, campaign_id: str, client: TeleExpertClient, *, refresh_contract=False) -> RecruitmentCampaign:
    connection_ready(client)
    current = campaign(db, campaign_id)
    revision = current.revision
    config = RecruitmentConfig.model_validate(current.config)
    validate_activation(config)
    original_assistant=current.assistant_id
    if config.purpose == 'post_orientation_sales_training':
        from app.schemas.training import supports
        if not supports(client.provider_capabilities(),config.training_execution_mode):
            raise RecruitmentConflict('Backend does not support the post-orientation training runtime')
    if config.purpose=='recruitment' and (config.conversation_policy=='natural-v6' or not current.assistant_id or refresh_contract):
        capabilities=client.provider_capabilities()
        if not supports_runtime(capabilities):
            raise RecruitmentConflict('Deploy and verify the recruitment runtime policy before preparing this version')
    if current.assistant_id and not refresh_contract:
        # Preview verifies that the pinned version, variables, provider and
        # analysis prerequisites remain usable; it never places a phone call.
        preview=client.preview_assistant(current.assistant_id, current.assistant_version,
                                 variables(config, include_callback="callback_number" in current.config))
        if config.purpose=='recruitment' and config.conversation_policy=='natural-v6' and preview.get('profile',{}).get('runtime_policy')!=RUNTIME_POLICY:
            raise RecruitmentConflict('Pinned assistant is missing the required recruitment runtime policy')
        if config.purpose == 'post_orientation_sales_training':
            from app.schemas.training import POLICY
            if preview.get('profile',{}).get('runtime_policy') != POLICY:
                raise RecruitmentConflict('Pinned assistant has the wrong campaign policy')
            if preview.get('profile',{}).get('training_execution_mode','baseline')!=config.training_execution_mode:
                raise RecruitmentConflict('Pinned assistant has a different training execution mode; prepare a fresh version')
        if config.purpose != 'recruitment' or (profile_ready(preview.get('profile',{})) and current_agent_content(preview)):
            return current
    response = client.create_assistant(assistant_payload(config))
    assistant_id, version = response.get("id"), response.get("version")
    if not isinstance(assistant_id, str) or not re.fullmatch(r"asst_[0-9a-f]{32}", assistant_id):
        raise ValueError("Provider did not return a valid assistant ID")
    if type(version) is not int or version < 1:
        raise ValueError("Provider did not return a valid assistant version")
    preview = client.preview_assistant(assistant_id, version, variables(config))
    if config.purpose=='recruitment' and preview.get('profile',{}).get('runtime_policy')!=RUNTIME_POLICY:
        raise RecruitmentConflict('Backend preview did not apply the required recruitment runtime policy')
    if config.purpose=='recruitment' and not profile_ready(preview.get('profile',{})):
        raise RecruitmentConflict('Backend preview lacks the required privacy and structured schedule contract')
    if config.purpose == 'recruitment' and not current_agent_content(preview):
        raise RecruitmentConflict('Agent content differs between dashboard and backend; activate the same content before preparing calls')
    if config.purpose == 'post_orientation_sales_training':
        from app.schemas.training import POLICY
        if preview.get('profile',{}).get('runtime_policy') != POLICY:
            raise RecruitmentConflict('Training campaign preview has the wrong runtime')
    result = db.execute(update(RecruitmentCampaign).where(
        RecruitmentCampaign.campaign_id == campaign_id,
        RecruitmentCampaign.revision == revision,
        RecruitmentCampaign.assistant_id == original_assistant if original_assistant else RecruitmentCampaign.assistant_id.is_(None),
    ).values(assistant_id=assistant_id, assistant_version=version,
             revision=revision+1 if original_assistant else revision, config=config.model_dump(mode="json")))
    if result.rowcount != 1:
        db.rollback()
        raise RecruitmentConflict("Campaign changed during assistant preparation; reload it")
    db.commit()
    db.expire_all()
    return campaign(db, campaign_id)


def add_lead(db: Session, campaign_id: str, data: RecruitmentLeadInput) -> RecruitmentLead:
    campaign(db, campaign_id)
    if not data.contact_permission:
        raise ValueError("Only add a contact you have permission to call")
    existing = db.scalar(select(RecruitmentLead).where(
        RecruitmentLead.campaign_id == campaign_id, RecruitmentLead.phone_number == data.phone_number))
    if existing:
        raise RecruitmentConflict("This contact is already in the campaign")
    value = RecruitmentLead(lead_id=f"lead_{uuid4().hex}", campaign_id=campaign_id, **data.model_dump())
    db.add(value)
    db.flush()
    from app.services.recruitment_intelligence import ensure_member
    ensure_member(db, value)
    db.commit()
    return value


def same_selection(existing: RecruitmentCall, gateway_id: str, gateway_group_id: str) -> None:
    if (existing.request_payload.get("gateway_id", "") != gateway_id or
            (gateway_group_id and existing.request_payload.get("gateway_group_id", "") != gateway_group_id)):
        raise RecruitmentConflict("This request already uses another caller device or pool. Reconcile the original call before changing devices.")


def new_call(db: Session, campaign_id: str, lead_id: str, request_id: str,
             client: TeleExpertClient, gateway_id: str = "", gateway_group_id: str = "",
             *, snapshot: dict | None = None, dispatch: bool = True) -> RecruitmentCall:
    existing = db.get(RecruitmentCall, request_id)
    if existing:
        if existing.campaign_id != campaign_id or existing.lead_id != lead_id:
            raise RecruitmentConflict("Request ID already belongs to another intended call")
        same_selection(existing, gateway_id, gateway_group_id)
        return existing
    current = campaign(db, campaign_id)
    lead = db.get(RecruitmentLead, lead_id)
    if current.archived:
        raise RecruitmentConflict("This campaign is archived. Select an active campaign before calling")
    if lead is None or lead.campaign_id != campaign_id:
        raise LookupError("Contact not found in this campaign")
    suppressed = db.scalar(select(RecruitmentLead.lead_id).join(RecruitmentCampaign).where(
        RecruitmentCampaign.company_id == current.company_id,
        RecruitmentLead.phone_number == lead.phone_number, RecruitmentLead.do_not_contact.is_(True)).limit(1))
    if not lead.contact_permission or suppressed:
        raise RecruitmentConflict("This contact is not eligible to call")
    if not current.assistant_id and snapshot is None:
        raise RecruitmentConflict("Prepare the current campaign assistant before calling")
    connection_ready(client)
    inventory = device_inventory(client, current.company_id, gateway_group_id)
    device = next((g for g in inventory["devices"] if g["id"] == gateway_id), None)
    if gateway_id and device is None:
        raise ValueError("Caller device does not belong to the authorized pool")
    if gateway_id and device["status"] != "idle":
        raise RecruitmentConflict("Selected caller device is busy, offline, or unavailable. Choose an available phone.")
    if not gateway_id and inventory["status"] != "ready":
        raise RecruitmentConflict("No available phone in the selected pool. Connect and arm a phone or wait for a current call.")
    # Leave margin for transit; never assume the server uses its default 24h.
    replay_until = replay_deadline(client, datetime.utcnow())
    config_data = snapshot["config"] if snapshot else current.config
    config = RecruitmentConfig.model_validate(config_data)
    validate_activation(config)
    if config.purpose == 'post_orientation_sales_training':
        from app.schemas.training import supports
        if not lead.name.strip(): raise ValueError('Training requires the intended recipient name')
        if not supports(client.provider_capabilities()): raise RecruitmentConflict('Training runtime unavailable')
    if config.purpose=='recruitment':
        if not supports_runtime(client.provider_capabilities()):
            raise RecruitmentConflict('Required recruitment runtime is unavailable; no call submitted')
        preview=client.preview_assistant(snapshot['assistant_id'] if snapshot else current.assistant_id,
            snapshot['assistant_version'] if snapshot else current.assistant_version,variables(config,lead))
        if not profile_ready(preview.get('profile',{})):
            raise RecruitmentConflict('Prepare an updated campaign version before calling; the pinned assistant lacks the required privacy and schedule checks')
        if not current_agent_content(preview):
            raise AgentContentMismatch('Agent instructions are outdated or differ from the backend. Prepare the campaign again; recreate old schedule drafts before calling.')
    payload = {
        "gateway_group_id": inventory["gateway_group_id"],
        "phone_number": lead.phone_number, "assistant_id": snapshot["assistant_id"] if snapshot else current.assistant_id,
        "assistant_version": snapshot["assistant_version"] if snapshot else current.assistant_version,
        "variables": variables(config, lead, include_callback="callback_number" in config_data),
        "task": ("" if config.purpose == "post_orientation_sales_training" else "Run the configured company questionnaire and record only actual answers." if config.purpose == 'questionnaire' else
                 CALL_OBJECTIVE),
        "response_format": "both", "retries": 0, "answer_timeout_seconds": 45,
        "consent_evidence": {"captured_at": lead.created_at.replace(tzinfo=UTC).timestamp(),
                             "method": "operator_attestation", "reference": lead.contact_source},
    }
    if gateway_id:
        payload["gateway_id"] = gateway_id
    if settings.recruitment_webhook_url:
        if len(settings.teleexpert_webhook_secret) < 32:
            raise ValueError("Configure a webhook secret of at least 32 characters")
        payload["webhook"] = {"url": settings.recruitment_webhook_url}
    value = RecruitmentCall(
        request_id=request_id, campaign_id=campaign_id, lead_id=lead_id,
        active_lead_id=hashlib.sha256(lead.phone_number.encode()).hexdigest(),
        request_payload=payload, context_hash=context_hash(client),
        replay_until=replay_until,
        campaign_snapshot={"revision": snapshot["revision"] if snapshot else current.revision, **config_data},
        requested_gateway_label=device["label"] if device else None,
        routing_snapshot={"pool_name": next(g["name"] for g in inventory["groups"] if g["id"] == inventory["gateway_group_id"]),
                          "device_labels": {g["id"]: g["label"] for g in inventory["devices"]}},
    )
    db.add(value)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        existing = db.get(RecruitmentCall, request_id)
        if existing and existing.campaign_id == campaign_id and existing.lead_id == lead_id:
            same_selection(existing, gateway_id, gateway_group_id)
            return existing
        raise RecruitmentConflict("This contact already has an outstanding call; resolve it first") from exc
    return _dispatch(db, value, client) if dispatch else value


def resume_submission(db: Session, request_id: str, client: TeleExpertClient) -> RecruitmentCall:
    current = call(db, request_id)
    if current.provider_call_id or current.status in TERMINAL:
        return current
    now = datetime.utcnow()
    if now >= current.replay_until:
        raise RecruitmentConflict("Submission replay window expired; reconcile with TeleExpert before another call")
    if current.context_hash != context_hash(client):
        raise RecruitmentConflict("Provider or credential configuration changed; restore the original context to reconcile")
    saved_pool = current.request_payload.get("gateway_group_id", "")
    if saved_pool:
        inventory = device_inventory(client, campaign(db, current.campaign_id).company_id, saved_pool)
        requested = current.request_payload.get("gateway_id")
        if requested and not any(d["id"] == requested for d in inventory["devices"]):
            raise RecruitmentConflict("The original caller device no longer belongs to the authorized pool")
    if now >= replay_deadline(client, current.created_at):
        raise RecruitmentConflict("Provider idempotency retention changed; reconcile the existing call before replay")
    claim = db.execute(update(RecruitmentCall).where(
        RecruitmentCall.request_id == request_id,
        (RecruitmentCall.status == "submission_unknown") |
        ((RecruitmentCall.status == "submitting") & (RecruitmentCall.updated_at < now - timedelta(minutes=2))),
    ).values(status="submitting", updated_at=now))
    if claim.rowcount != 1:
        db.rollback()
        raise RecruitmentConflict("Submission is still in progress; wait before checking it again")
    db.commit()
    db.refresh(current)
    return _dispatch(db, current, client)


def _dispatch(db: Session, current: RecruitmentCall, client: TeleExpertClient) -> RecruitmentCall:
    payload = json.loads(json.dumps(current.request_payload))
    if "webhook" in payload:
        payload["webhook"]["secret"] = settings.teleexpert_webhook_secret
    try:
        response = client.submit_assistant_call(payload, current.request_id)
        provider_id = response.get("id")
        state = response.get("status")
        if (not isinstance(provider_id, str) or not PROVIDER_ID.fullmatch(provider_id) or
                not isinstance(state, str) or state not in PROVIDER_STATES):
            raise TeleExpertError("Invalid call acceptance response")
        current.provider_call_id = provider_id
        db.commit()
        apply_status(db, current, response)
        drain_events(db)
    except TeleExpertHTTPError as exc:
        if 400 <= exc.status_code < 500 and exc.status_code not in {408, 409, 429}:
            current.status = "rejected"
            current.active_lead_id = None
            current.error = f"TeleExpert rejected the request ({exc.status_code}); check tenant permissions and campaign setup."
        else:
            current.status = "submission_unknown"
            current.error = "Acceptance is unresolved. Check the same submission; do not create another call."
        current.updated_at = datetime.utcnow()
        db.commit()
    except TeleExpertError:
        current.status = "submission_unknown"
        current.error = "Acceptance is unresolved. Check the same submission; do not create another call."
        current.updated_at = datetime.utcnow()
        db.commit()
    return current


def apply_status(db: Session, current: RecruitmentCall, payload: dict, *, authoritative: bool = False) -> RecruitmentCall:
    if payload.get("id") != current.provider_call_id:
        raise ValueError("Provider call ID does not match the intended call")
    status = payload.get("status")
    if not isinstance(status, str) or status not in PROVIDER_STATES:
        raise ValueError("Unknown provider call status")
    for _ in range(3):
        # Polling and webhook workers may have read different snapshots. Claim
        # the exact version read before writing; a late poll cannot rewind it.
        db.refresh(current)
        if current.campaign_snapshot.get('purpose')=='post_orientation_sales_training':
            from app.models.training_intelligence import TrainingArtifactTombstone
            if db.get(TrainingArtifactTombstone,current.request_id):return current
        if current.status in TERMINAL and status != current.status:
            return current
        timestamp = payload.get("updated_at")
        provider_time = None
        if isinstance(timestamp, str):
            try:
                parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                if parsed.tzinfo is not None:
                    provider_time = parsed.astimezone(UTC).replace(tzinfo=None)
            except ValueError:
                pass
        if provider_time and current.provider_updated_at and provider_time < current.provider_updated_at:
            return current
        if (not provider_time and status not in TERMINAL and
                PHASE.get(status, -1) < PHASE.get(current.status, -1)):
            return current
        runtime_result = payload.get('result') if isinstance(payload.get('result'), dict) else {}
        runtime_quality = runtime_result.get('transcript_quality', {})
        runtime = (payload.get('runtime_recruitment') or
                   (runtime_quality.get('recruitment_runtime', {}) if isinstance(runtime_quality, dict) else {}))
        if (authoritative and payload.get('assistant_id') == current.request_payload.get('assistant_id')
                and payload.get('assistant_version') == current.request_payload.get('assistant_version')
                and isinstance(runtime, dict) and runtime.get('do_not_contact') is True):
            lead = db.get(RecruitmentLead, current.lead_id)
            if lead:
                owner = campaign(db, current.campaign_id).company_id
                owned = (select(RecruitmentCampaign.campaign_id).where(RecruitmentCampaign.company_id == owner)
                         if owner else [current.campaign_id])
                db.execute(update(RecruitmentLead).where(RecruitmentLead.campaign_id.in_(owned),
                    RecruitmentLead.phone_number == lead.phone_number).values(do_not_contact=True))
        previous_update = current.updated_at
        values = {"status": status, "updated_at": datetime.utcnow(), "error": None}
        assigned = payload.get("gateway_id")
        if isinstance(assigned, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,200}", assigned):
            requested = current.request_payload.get("gateway_id")
            if requested and assigned != requested:
                raise ValueError("Provider assigned a different caller device than requested")
            if current.assigned_gateway_id and assigned != current.assigned_gateway_id:
                raise ValueError("Provider changed the assigned caller device")
            values["assigned_gateway_id"] = assigned
        if provider_time:
            values["provider_updated_at"] = provider_time
        outcome = None
        # Post-call transcription owns no telephone resources. Release the
        # contact only after a direct provider lookup confirms a dated hangup;
        # an undated processing event or webhook cannot resolve ownership.
        if authoritative and status == "processing":
            disconnected = payload.get("disconnected_at")
            if isinstance(disconnected, str):
                try:
                    ended = datetime.fromisoformat(disconnected.replace("Z", "+00:00"))
                    if ended.tzinfo is not None and ended <= datetime.now(UTC):
                        values["active_lead_id"] = None
                except ValueError:
                    pass
        if status in TERMINAL:
            if status == "completed":
                result = payload.get("result")
                result = result if isinstance(result, dict) else {}
                try:
                    if (payload.get("assistant_id") != current.request_payload["assistant_id"] or
                            payload.get("assistant_version") != current.request_payload["assistant_version"]):
                        raise ValueError("Unexpected assistant version")
                    outcome = validate_campaign_result(RecruitmentConfig.model_validate(
                        {k: v for k, v in current.campaign_snapshot.items() if k != 'revision'}), result.get("analysis"))
                    values.update(result=outcome.model_dump(), result_state="ready", active_lead_id=None)
                    if isinstance(runtime, dict) and runtime.get('do_not_contact') is True and not outcome.do_not_contact:
                        values.update(result_state='needs_review', error='Runtime opt-out was preserved; analysis disagrees and requires review.')
                    if getattr(outcome, "recognition_uncertainties", []):
                        values.update(result_state="needs_review", error="Some caller wording is uncertain. Review the saved audio before treating the findings as confirmed.")
                    transcript = result.get("transcript")
                    quality = result.get("transcript_quality")
                    source = quality.get("caller_transcript_source") if isinstance(quality, dict) else None
                    if source is None and isinstance(transcript, dict):
                        source = transcript.get("caller_transcript_source")
                    if source in {"conversation_fallback", "mixed", "unavailable"}:
                        values.update(result_state="needs_review", error=(
                            "Analysis uses fallback caller recognition. Verify important findings against the recording before treating them as confirmed."))
                    if isinstance(quality, dict) and quality.get("call_failure_reason"):
                        values.update(result_state="needs_review", error=(
                            "The voice session ended after a provider or audio transport failure. Review the saved conversation; a disconnected call does not establish task completion."))
                    # A valid JSON shape alone does not make cited findings
                    # trustworthy. Reuse the intelligence pipeline's existing
                    # speaker/context/quote validation before showing 'ready'.
                    if current.campaign_snapshot.get('purpose') == 'post_orientation_sales_training':
                        if not isinstance(transcript, dict):
                            values.update(result_state='needs_review', error='Training transcript is unavailable.')
                    elif isinstance(transcript, dict) and isinstance(transcript.get('turns'), list):
                        from app.services.recruitment_intelligence import validate_findings
                        evidence_transcript = {
                            'state': 'available', 'source': source,
                            'recruitment_runtime': transcript.get('recruitment_runtime', {}),
                            'turns': [{**turn, 'index': index} for index, turn in enumerate(transcript['turns'])
                                      if isinstance(turn, dict)]}
                        _, _, evidence, issues = validate_findings(outcome.model_dump(), evidence_transcript)
                        if issues:
                            values.update(result_state='needs_review', error=(
                                'Analysis evidence or recognition requires review. Compare the findings with the saved transcript and recording.'))
                        else:
                            values['result']['evidence'] = [{k: v for k, v in item.items() if k != 'role'} for item in evidence]
                    elif current.campaign_snapshot.get('conversation_policy') == 'natural-v6':
                        values.update(result_state='needs_review', error='Transcript evidence is unavailable for validation.')
                except (ValidationError, ValueError):
                    if current.result_state != "ready":
                        analysis_error = result.get("analysis_error")
                        errors = {
                            "analysis provider temporarily unavailable": "The call ended, but TeleExpert's analysis provider is temporarily unavailable. Retry analysis to reprocess the saved transcript without another call.",
                            "analysis provider timed out": "The call ended, but TeleExpert's analysis timed out. Retry analysis to reprocess the saved transcript without another call.",
                            "analysis provider request failed": "The call ended, but TeleExpert could not generate analysis. Retry analysis to reprocess the saved transcript without another call.",
                        }
                        values.update(result_state="needs_review" if authoritative else "pending", error=(
                            errors.get(analysis_error, "The conversation ended, but valid recruitment analysis from the pinned assistant "
                            "is unavailable. Review in TeleExpert.") if isinstance(analysis_error, str) else
                            "The conversation ended, but valid recruitment analysis from the pinned assistant is unavailable. Review in TeleExpert."))
                    # A confirmed ended carrier call no longer owns the contact's
                    # active-call slot, even when its analysis still needs review.
                    # A webhook alone does not release an uncertain submission.
                    if authoritative:
                        values["active_lead_id"] = None
            else:
                values.update(active_lead_id=None, result_state="not_available", error=("Call cancelled." if status == "cancelled"
                              else "The call did not complete. Check TeleExpert for the technical reason."))
        changed = db.execute(update(RecruitmentCall).where(
            RecruitmentCall.request_id == current.request_id,
            RecruitmentCall.updated_at == previous_update,
        ).values(**values).execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            db.rollback()
            continue
        if outcome and outcome.do_not_contact:
            lead = db.get(RecruitmentLead, current.lead_id)
            owner = campaign(db, current.campaign_id).company_id
            db.execute(update(RecruitmentLead).where(RecruitmentLead.phone_number == lead.phone_number)
                       .where(RecruitmentLead.campaign_id.in_(select(RecruitmentCampaign.campaign_id).where(RecruitmentCampaign.company_id == owner)))
                       .values(do_not_contact=True))
        from app.services.recruitment_intelligence import stage
        stage(db, current, payload)
        from app.services.training_intelligence import stage as stage_training
        stage_training(db,current,payload)
        db.commit()
        db.refresh(current)
        return current
    raise RecruitmentConflict("Call status changed concurrently; refresh it again")


def sync_call(db: Session, request_id: str, client: TeleExpertClient) -> RecruitmentCall:
    current = call(db, request_id)
    if not current.provider_call_id:
        return current
    if current.context_hash != context_hash(client):
        raise RecruitmentConflict("Restore the original provider/credential context before synchronizing this call")
    try:
        return apply_status(db, current, client.get_call(current.provider_call_id), authoritative=True)
    except TeleExpertError:
        current.error = "Status could not be refreshed. The existing call has not been redialed."
        db.commit()
        return current


def retry_call_analysis(db: Session, request_id: str, client: TeleExpertClient) -> RecruitmentCall:
    current = call(db, request_id)
    if current.status != "completed" or not current.provider_call_id:
        raise RecruitmentConflict("Analysis retry requires a completed provider call")
    if current.context_hash != context_hash(client):
        raise RecruitmentConflict("Restore the original provider context before retrying analysis")
    if current.result_state == "ready":
        return current
    payload=client.retry_analysis(current.provider_call_id)
    from app.models.recruitment_intelligence import RecruitmentAnalysisJob
    job=db.get(RecruitmentAnalysisJob,request_id)
    if job:
        job.status='waiting_for_analysis';job.attempts=0;job.due_at=datetime.utcnow()
        job.lease_token=job.lease_until=None
        db.commit()
    return apply_status(db, current, payload, authoritative=True)


def reconcile_call_dial(db: Session, request_id: str, client: TeleExpertClient) -> RecruitmentCall:
    current=call(db,request_id)
    if not current.provider_call_id or current.context_hash!=context_hash(client):
        raise RecruitmentConflict('Restore the original provider context before reconciling this phone')
    return apply_status(db,current,client.reconcile_dial(current.provider_call_id),authoritative=True)


def cancel_call(db: Session, request_id: str, client: TeleExpertClient) -> RecruitmentCall:
    current = call(db, request_id)
    if current.status in TERMINAL:
        return current
    if not current.provider_call_id:
        raise RecruitmentConflict("Resolve the existing submission before cancelling it in TeleExpert")
    if current.context_hash != context_hash(client):
        raise RecruitmentConflict("Restore the original provider/credential context before cancelling this call")
    return apply_status(db, current, client.cancel_call(current.provider_call_id))


def drain_events(db: Session) -> int:
    processed = 0
    for event in db.scalars(select(RecruitmentEvent).where(RecruitmentEvent.processed.is_(False))).all():
        current = db.scalar(select(RecruitmentCall).where(RecruitmentCall.provider_call_id == event.provider_call_id))
        if current:
            apply_status(db, current, event.payload)
            event.processed = True
            event.payload = {}  # Keep event/hash audit, not another transcript copy.
            db.commit()
            processed += 1
        elif event.received_at < datetime.utcnow() - timedelta(days=1):
            event.payload = {}
            event.processed = True
            db.commit()
    return processed


def reconcile(db: Session, client: TeleExpertClient | None = None) -> None:
    """Repair received events and poll known active calls; never originate calls."""
    drain_events(db)
    pending = db.scalars(select(RecruitmentCall).where(
        RecruitmentCall.provider_call_id.is_not(None),
        (RecruitmentCall.active_lead_id.is_not(None)) | (RecruitmentCall.status == "processing"),
        (~RecruitmentCall.status.in_(TERMINAL)) | (RecruitmentCall.result_state.in_(("pending", "needs_review"))))).all()
    if not pending:
        return
    owns_client = client is None
    client = client or TeleExpertClient()
    try:
        for current in pending:
            try:
                sync_call(db, current.request_id, client)
            except (RecruitmentConflict, ValueError):
                db.rollback()
                current.error = "Status requires review: check provider configuration and the saved call contract."
                db.commit()
    finally:
        if owns_client:
            client.http_client.close()


def campaign_view(current: RecruitmentCampaign) -> dict:
    return {"campaign_id": current.campaign_id, "revision": current.revision, "archived": current.archived, "config": current.config,
            "assistant_id": current.assistant_id, "assistant_version": current.assistant_version}


def public_analysis(current):
    value=current.result
    if current.campaign_snapshot.get('purpose','recruitment')!='recruitment' or not isinstance(value,dict): return value
    from app.schemas.recruitment_intelligence import PitchResult, PitchFindings
    fields=set(PitchResult.model_fields)
    result={k:v for k,v in value.items() if k in fields}
    evidence=value.get('evidence',[])
    result['evidence']=[e for e in evidence if isinstance(e,dict) and e.get('field') in set(PitchFindings.model_fields)-{'summary'}] if isinstance(evidence,list) else []
    return result


def call_view(current: RecruitmentCall) -> dict:
    return {"request_id": current.request_id, "lead_id": current.lead_id, "campaign_id": current.campaign_id,
            "gateway_group_id": current.request_payload.get("gateway_group_id", ""),
            "requested_gateway_id": current.request_payload.get("gateway_id", ""),
            "requested_gateway_label": current.requested_gateway_label,
            "assigned_gateway_id": current.assigned_gateway_id,
            "assigned_gateway_label": (current.routing_snapshot or {}).get("device_labels", {}).get(current.assigned_gateway_id),
            "gateway_group_name": (current.routing_snapshot or {}).get("pool_name"),
            "selection_mode": "specific" if current.request_payload.get("gateway_id") else "automatic",
            "scheduled_job_id": (current.routing_snapshot or {}).get("scheduled_job_id"),
            "contact_name": current.request_payload.get("variables", {}).get("recipient_name", ""),
            "contact_source": current.request_payload.get("variables", {}).get("contact_source", ""),
            "phone_number": current.request_payload.get("phone_number", ""),
            "purpose": current.campaign_snapshot.get('purpose', 'recruitment'),
            "questions": current.campaign_snapshot.get('questions', []),
            "company_name": current.campaign_snapshot.get('company_name', 'BeSingularity'),
            "provider_call_id": current.provider_call_id, "status": current.status,
            "outstanding": current.active_lead_id is not None,
            "result_state": current.result_state, "result": public_analysis(current), "error": current.error,
            "assistant_id": current.request_payload["assistant_id"],
            "assistant_version": current.request_payload["assistant_version"],
            "campaign_revision": current.campaign_snapshot["revision"],
            "training": ({"campaign_id":"post_orientation_sales_training", "start_date_iso":current.campaign_snapshot.get("training_start_date_iso","")} if current.campaign_snapshot.get("purpose") == "post_orientation_sales_training" else {key: current.request_payload["variables"][key] for key in
                         ("training_location", "training_date", "session_one", "session_two", "clock_convention")}),
            "created_at": current.created_at.replace(tzinfo=UTC).isoformat(),
            "updated_at": current.updated_at.replace(tzinfo=UTC).isoformat()}


def active_calls(db: Session, company_id: str | None = None) -> dict:
    query = select(RecruitmentCall).join(RecruitmentCampaign).where(
        RecruitmentCall.status.not_in(TERMINAL))
    if company_id:
        query = query.where(RecruitmentCampaign.company_id == company_id)
    calls = db.scalars(query.order_by(RecruitmentCall.created_at.desc())).all()
    return {"calls": [call_view(c) for c in calls]}


def workspace(db: Session, campaign_id: str) -> dict:
    current = campaign(db, campaign_id)
    leads = db.scalars(select(RecruitmentLead).where(RecruitmentLead.campaign_id == campaign_id)
                       .order_by(RecruitmentLead.created_at)).all()
    calls = db.scalars(select(RecruitmentCall).where(RecruitmentCall.campaign_id == campaign_id)
                       .order_by(RecruitmentCall.created_at.desc())).all()
    intelligence_stats = None
    if current.config.get('purpose','recruitment')=='recruitment':
        from app.services.recruitment_intelligence import cohort
        profiles, _, _, _ = cohort(db,campaign_id)
        intelligence_stats = [['Contacts',len(leads)],
            ['Verified interested',sum(p['findings']['interest']=='yes' and p['findings']['identity_status']=='confirmed' for p in profiles)],
            ['Need review / follow-up',sum(bool(p['review_count'] or p['outstanding_actions']) for p in profiles)],
            ['Call requests',len(calls)]]
    if current.config.get('purpose') == 'post_orientation_sales_training':
        latest = {}
        for item in calls: latest.setdefault(item.lead_id,item)
        intelligence_stats = [['Contacts',len(leads)],
            ['Training invitations delivered',sum(c.result_state == 'ready' and (c.result or {}).get('training_invitation_status') == 'completed' for c in latest.values())],
            ['Need review',sum(c.result_state == 'needs_review' for c in latest.values())],
            ['Call requests',len(calls)]]
    return {"intelligence_stats":intelligence_stats, "campaign": campaign_view(current), "leads": [
        {"lead_id": lead.lead_id, "name": lead.name, "phone_number": lead.phone_number,
         "contact_source": lead.contact_source, "contact_permission": lead.contact_permission,
         "do_not_contact": lead.do_not_contact} for lead in leads],
        "calls": [call_view(item) for item in calls]}

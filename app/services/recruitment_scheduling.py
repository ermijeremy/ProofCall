"""Durable recruitment schedules. The database is the outbox; TeleExpert owns phones."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
import hashlib
from uuid import uuid4
from zoneinfo import ZoneInfo
from types import SimpleNamespace

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.ethiopian_schedule import ethiopian_date, validate_ethiopian_date
from app.integrations.teleexpert_client import TeleExpertClient, TeleExpertError
from app.models.recruitment import (RecruitmentCampaign, RecruitmentCall, RecruitmentLead,
    ScheduledRun, ScheduledContact, ScheduledAttempt, ScheduleWorkerState)
from app.schemas.recruitment import RecruitmentConfig
from app.schemas.scheduling import ScheduleInput
from app.services import recruitment_service as calls

JOB_TERMINAL = {'completed', 'failed', 'cancelled', 'suppressed', 'expired', 'needs_review'}
LEASE_SECONDS = 90
MAX_DISPATCH_PER_TICK = 20


def utcnow():
    return datetime.now(UTC).replace(tzinfo=None)


def iso(value):
    return value.replace(tzinfo=UTC).isoformat() if value else None


def to_utc(value: datetime, timezone: str) -> datetime:
    zone = ZoneInfo(timezone)
    if value.tzinfo:
        return value.astimezone(UTC).replace(tzinfo=None)
    first, second = value.replace(tzinfo=zone, fold=0), value.replace(tzinfo=zone, fold=1)
    if first.utcoffset() != second.utcoffset():
        raise ValueError('This local time is ambiguous or nonexistent. Supply an explicit UTC offset.')
    if first.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != value:
        raise ValueError('This local time does not exist in the selected zone')
    return first.astimezone(UTC).replace(tzinfo=None)


def in_window(run: ScheduledRun, now: datetime) -> bool:
    local = now.replace(tzinfo=UTC).astimezone(ZoneInfo(run.options['timezone']))
    return (run.start_at <= now < run.expires_at and local.weekday() in run.options['weekdays']
            and run.options['window_start'] <= local.strftime('%H:%M') < run.options['window_end'])


def first_window(start, end, options):
    """Find the first permitted instant without silently accepting an empty plan."""
    zone = ZoneInfo(options['timezone'])
    run = SimpleNamespace(start_at=start, expires_at=end, options=options)
    if in_window(run, start): return start
    day = start.replace(tzinfo=UTC).astimezone(zone).date()
    for offset in range(92):
        local_day = day + timedelta(days=offset)
        if local_day.weekday() not in options['weekdays']: continue
        midnight = datetime.combine(local_day, datetime.min.time()).replace(tzinfo=zone)
        next_midnight = datetime.combine(local_day+timedelta(days=1), datetime.min.time()).replace(tzinfo=zone)
        candidate = max(start, midnight.astimezone(UTC).replace(tzinfo=None))
        stop = min(end, next_midnight.astimezone(UTC).replace(tzinfo=None))
        # UTC traversal covers repeated and skipped local minutes at DST changes.
        if candidate.second or candidate.microsecond:
            candidate = candidate.replace(second=0, microsecond=0)+timedelta(minutes=1)
        while candidate < stop:
            if in_window(run, candidate): return candidate
            candidate += timedelta(minutes=1)
    raise ValueError('No permitted calling window exists before expiry; adjust the dates, weekdays or hours')


def eligible(db, campaign, lead):
    if not lead.contact_permission or lead.do_not_contact:
        return False
    return not db.scalar(select(RecruitmentLead.lead_id).join(RecruitmentCampaign).where(
        RecruitmentCampaign.company_id == campaign.company_id,
        RecruitmentLead.phone_number == lead.phone_number, RecruitmentLead.do_not_contact.is_(True)).limit(1))


def contact_key(company, phone):
    return hashlib.sha256((str(company) + ':' + phone).encode()).hexdigest()


def preview(db: Session, campaign_id: str, data: ScheduleInput, client, now=None):
    now = now or utcnow()
    campaign = calls.campaign(db, campaign_id)
    if campaign.archived or not campaign.assistant_id:
        raise ValueError('Prepare an active campaign before scheduling')
    start, end = to_utc(data.start_at, data.timezone), to_utc(data.expires_at, data.timezone)
    if start < now - timedelta(minutes=1) or end <= max(start, now) or end - start > timedelta(days=90):
        raise ValueError('Choose a current/future start and a later expiry within 90 days')
    first = first_window(start, end, data.model_dump())
    inventory = calls.device_inventory(client, campaign.company_id, data.gateway_group_id)
    if data.gateway_id and not any(d['id'] == data.gateway_id for d in inventory['devices']):
        raise ValueError('The caller device does not belong to the authorized pool')
    query = select(RecruitmentLead).where(RecruitmentLead.campaign_id == campaign_id)
    if not data.all_eligible:
        query = query.where(RecruitmentLead.lead_id.in_(data.lead_ids))
    leads = list(db.scalars(query.order_by(RecruitmentLead.created_at, RecruitmentLead.lead_id)))
    if not data.all_eligible and len(leads) != len(data.lead_ids):
        raise ValueError('Some contacts do not belong to this campaign')
    if len(leads) > 2000:
        raise ValueError('Select at most 2,000 contacts per run')
    blocked = set(db.scalars(select(RecruitmentLead.phone_number).join(RecruitmentCampaign).where(
        RecruitmentCampaign.company_id == campaign.company_id, RecruitmentLead.do_not_contact.is_(True))))
    pending = set(db.scalars(select(ScheduledContact.open_contact_key).where(ScheduledContact.open_contact_key.is_not(None))))
    outstanding = set(db.scalars(select(RecruitmentLead.phone_number)
        .join(RecruitmentCall, RecruitmentCall.lead_id == RecruitmentLead.lead_id)
        .join(RecruitmentCampaign, RecruitmentCampaign.campaign_id == RecruitmentLead.campaign_id)
        .where(RecruitmentCall.active_lead_id.is_not(None), RecruitmentCampaign.company_id == campaign.company_id)))
    chosen, seen = [], set()
    for lead in leads:
        if (not lead.contact_permission or lead.phone_number in blocked or lead.phone_number in seen or
                lead.phone_number in outstanding or contact_key(campaign.company_id, lead.phone_number) in pending):
            continue
        chosen.append(lead.lead_id); seen.add(lead.phone_number)
    if not chosen:
        raise ValueError('No eligible, unscheduled contacts remain in this selection')
    return {'lead_ids': chosen, 'eligible_count': len(chosen), 'skipped_count': len(leads)-len(chosen),
            'start_at': iso(start), 'first_call_at': iso(first), 'expires_at': iso(end), 'gateway_group_id': inventory['gateway_group_id'],
            'timezone': data.timezone, 'worker': worker_health(db)}


def create_run(db, campaign_id, data, client, now=None, *, commit=True, prepared_plan=None):
    plan = prepared_plan or preview(db, campaign_id, data, client, now)
    campaign = calls.campaign(db, campaign_id)
    options = data.model_dump(mode='json', exclude={'lead_ids', 'all_eligible'})
    options['gateway_group_id'] = plan['gateway_group_id']
    run = ScheduledRun(id='run_'+uuid4().hex, campaign_id=campaign_id, options=options,
        start_at=to_utc(data.start_at, data.timezone), expires_at=to_utc(data.expires_at, data.timezone),
        provider_context=calls.context_hash(client), target_snapshot={'config': campaign.config,
            'assistant_id': campaign.assistant_id, 'assistant_version': campaign.assistant_version, 'revision': campaign.revision})
    db.add(run); db.flush()
    leads = db.scalars(select(RecruitmentLead).where(RecruitmentLead.lead_id.in_(plan['lead_ids']))
        .order_by(RecruitmentLead.created_at, RecruitmentLead.lead_id))
    for position, lead in enumerate(leads):
        db.add(ScheduledContact(id='job_'+uuid4().hex, run_id=run.id, lead_id=lead.lead_id, position=position,
            open_contact_key=contact_key(campaign.company_id, lead.phone_number), due_at=run.start_at))
    try:
        if commit: db.commit()
        else: db.flush()
    except IntegrityError:
        db.rollback()
        raise calls.RecruitmentConflict('Some contacts were scheduled concurrently. Preview the selection again.') from None
    return run_view(db, run)


def get_run(db, run_id, company_id=None):
    run = db.get(ScheduledRun, run_id)
    if run is None or (company_id and calls.campaign(db, run.campaign_id).company_id != company_id):
        raise LookupError('Scheduled run not found')
    return run


def run_view(db, run):
    counts = dict(db.execute(select(ScheduledContact.status, func.count()).where(
        ScheduledContact.run_id == run.id).group_by(ScheduledContact.status)).all())
    campaign = db.get(RecruitmentCampaign, run.campaign_id)
    title = campaign.config.get('name', 'Scheduled calls')
    if sum(counts.values()) == 1:
        title = db.scalar(select(RecruitmentLead.name).join(ScheduledContact,
            ScheduledContact.lead_id == RecruitmentLead.lead_id).where(ScheduledContact.run_id == run.id)) or title
    return {'id': run.id, 'campaign_id': run.campaign_id, 'title': title, 'status': run.status, 'revision': run.revision,
            'start_at': iso(run.start_at), 'first_call_at': iso(first_window(run.start_at, run.expires_at, run.options)),
            'expires_at': iso(run.expires_at), 'options': run.options,
            'assistant_id': run.target_snapshot['assistant_id'], 'assistant_version': run.target_snapshot['assistant_version'],
            'counts': counts, 'total': sum(counts.values()), 'last_error': run.last_error,
            'created_at': iso(run.created_at)}


def list_runs(db, company_id=None, offset=0, limit=20):
    query = select(ScheduledRun).join(RecruitmentCampaign)
    if company_id:
        query = query.where(RecruitmentCampaign.company_id == company_id)
    return {'runs': [run_view(db, r) for r in db.scalars(query.order_by(ScheduledRun.created_at.desc(), ScheduledRun.id).offset(offset).limit(limit))],
            'total': db.scalar(select(func.count()).select_from(query.subquery())), 'offset': offset, 'limit': limit,
            'worker': worker_health(db)}


def jobs_view(db, run, offset=0, limit=50):
    rows = db.scalars(select(ScheduledContact).where(ScheduledContact.run_id == run.id)
        .order_by(ScheduledContact.due_at, ScheduledContact.position, ScheduledContact.id).offset(offset).limit(limit)).all()
    result = []
    for j in rows:
        lead = db.get(RecruitmentLead, j.lead_id)
        attempts = db.scalars(select(ScheduledAttempt).where(ScheduledAttempt.job_id == j.id).order_by(ScheduledAttempt.created_at)).all()
        result.append({'id': j.id, 'lead_id': j.lead_id, 'name': lead.name, 'phone_number': lead.phone_number,
            'status': j.status, 'due_at': iso(j.due_at), 'attempt_count': j.attempt_count, 'last_error': j.last_error,
            'attempts': [{'request_id': a.request_id, 'number': a.number, 'status': a.status,
                          'ever_connected': a.ever_connected} for a in attempts]})
    return {'jobs': result, 'offset': offset, 'limit': limit,
            'total': db.scalar(select(func.count()).select_from(ScheduledContact).where(ScheduledContact.run_id == run.id))}


def change_run(db, run, action, revision, client, now=None):
    now = now or utcnow()
    if run.revision != revision:
        raise calls.RecruitmentConflict('Schedule changed. Refresh before editing it.')
    if run.status in {'completed', 'cancelled'}:
        raise calls.RecruitmentConflict('This schedule is already closed')
    if action == 'activate':
        if not settings.recruitment_scheduled_calls_enabled:
            raise calls.RecruitmentConflict('Automatic calling is disabled. An administrator must enable the dedicated worker after pilot acceptance.')
        if run.expires_at <= now:
            raise calls.RecruitmentConflict('This schedule has expired')
        campaign = calls.campaign(db, run.campaign_id)
        if campaign.archived or run.provider_context != calls.context_hash(client):
            raise calls.RecruitmentConflict('Campaign or provider connection changed; review this schedule')
        calls.device_inventory(client, campaign.company_id, run.options['gateway_group_id'])
        client.preview_assistant(run.target_snapshot['assistant_id'], run.target_snapshot['assistant_version'],
            calls.variables(RecruitmentConfig.model_validate(run.target_snapshot['config'])))
    status = {'activate': 'active', 'pause': 'paused', 'cancel': 'cancelled'}[action]
    changed = db.execute(update(ScheduledRun).where(ScheduledRun.id == run.id, ScheduledRun.revision == revision)
        .values(status=status, revision=revision+1, last_error=None, failure_streak=0, updated_at=now))
    if changed.rowcount != 1:
        db.rollback(); raise calls.RecruitmentConflict('Schedule changed concurrently')
    if action == 'cancel':
        db.execute(update(ScheduledContact).where(ScheduledContact.run_id == run.id,
            ScheduledContact.status.in_(['pending', 'retry_wait'])).values(status='cancelled', open_contact_key=None))
    db.commit(); db.refresh(run)
    return run_view(db, run)


def reschedule(db, run, data, revision, client, now=None):
    if run.status != 'draft' or run.revision != revision:
        raise calls.RecruitmentConflict('Only an unchanged draft can be rescheduled; pause or cancel active work separately')
    if db.scalar(select(func.count()).select_from(ScheduledAttempt).join(ScheduledContact).where(ScheduledContact.run_id == run.id)):
        raise calls.RecruitmentConflict('A schedule with attempts cannot be edited')
    # Existing jobs are fixed; validate routing/times without treating its own jobs as duplicate selection.
    start, end = to_utc(data.start_at, data.timezone), to_utc(data.expires_at, data.timezone)
    if start < (now or utcnow())-timedelta(minutes=1) or end <= start or end-start > timedelta(days=90):
        raise ValueError('Choose a future start and later expiry within 90 days')
    first_window(start, end, data.model_dump())
    calls.device_inventory(client, calls.campaign(db, run.campaign_id).company_id, data.gateway_group_id)
    if data.gateway_id != run.options['gateway_id'] or data.gateway_group_id != run.options['gateway_group_id']:
        raise ValueError('Create a new draft to change the caller route')
    values = data.model_dump(mode='json', exclude={'lead_ids', 'all_eligible'})
    result = db.execute(update(ScheduledRun).where(ScheduledRun.id == run.id, ScheduledRun.revision == revision,
        ScheduledRun.status == 'draft').values(options=values, start_at=start, expires_at=end, revision=revision+1))
    if result.rowcount != 1:
        db.rollback(); raise calls.RecruitmentConflict('Schedule changed concurrently')
    db.execute(update(ScheduledContact).where(ScheduledContact.run_id == run.id).values(due_at=start))
    db.commit(); db.refresh(run)
    return run_view(db, run)


def worker_health(db):
    state = db.get(ScheduleWorkerState, 'dispatch')
    now = utcnow()
    return {'enabled': settings.recruitment_scheduled_calls_enabled,
            'heartbeat_at': iso(state.heartbeat_at) if state else None,
            'online': bool(state and state.heartbeat_at and now-state.heartbeat_at < timedelta(seconds=90)),
            'last_error': state.last_error if state else None}


def acquire_worker(db, now):
    if db.get(ScheduleWorkerState, 'dispatch') is None:
        db.add(ScheduleWorkerState(id='dispatch'))
        try: db.commit()
        except IntegrityError: db.rollback()
    token = str(uuid4())
    changed = db.execute(update(ScheduleWorkerState).where(ScheduleWorkerState.id == 'dispatch',
        or_(ScheduleWorkerState.lease_until.is_(None), ScheduleWorkerState.lease_until <= now))
        .values(token=token, lease_until=now+timedelta(seconds=LEASE_SECONDS), heartbeat_at=now, last_error=None))
    db.commit()
    return token if changed.rowcount == 1 else None


def renew_worker(db, token, now):
    changed = db.execute(update(ScheduleWorkerState).where(ScheduleWorkerState.id == 'dispatch',
        ScheduleWorkerState.token == token, ScheduleWorkerState.lease_until > now)
        .values(lease_until=now+timedelta(seconds=LEASE_SECONDS), heartbeat_at=now))
    db.commit()
    return changed.rowcount == 1


def finish_job(job, status, reason=None):
    job.status = status; job.last_error = reason; job.open_contact_key = None
    job.claim_token = None; job.claim_until = None; job.updated_at = utcnow()


def reconcile_job(db, job, client, now):
    run = db.get(ScheduledRun, job.run_id)
    call = db.get(RecruitmentCall, job.current_request_id) if job.current_request_id else None
    if call is None:
        return
    if run.provider_context != calls.context_hash(client):
        job.last_error = 'Provider connection changed; original call requires review'
        db.commit(); return
    attempt = db.get(ScheduledAttempt, call.request_id)
    if attempt is None:
        attempt = ScheduledAttempt(request_id=call.request_id, job_id=job.id, number=job.attempt_count+1)
        db.add(attempt); job.attempt_count += 1; db.commit()
    raw = {}
    connected_before = call.status in {'in_progress', 'processing', 'completed'}
    if call.provider_call_id:
        try:
            raw = client.get_call(call.provider_call_id)
            calls.apply_status(db, call, raw, authoritative=True)
        except (TeleExpertError, ValueError):
            job.last_error = 'Call status unavailable; original attempt retained. No redial.'; db.commit(); return
    elif call.status not in calls.TERMINAL and (job.claim_until is None or job.claim_until <= now):
        if call.replay_until <= now:
            job.status = 'needs_review'
            job.last_error = 'Submission unresolved beyond the replay window. Do not redial.'
            db.commit(); return
        if call.status not in calls.TERMINAL:
            if run.status != 'active' or not settings.recruitment_scheduled_calls_enabled or not in_window(run, now):
                job.last_error = 'Original submission uncertain; replay waits for an active authorized calling window'
                db.commit(); return
            try:
                calls.resume_submission(db, call.request_id, client)
            except (calls.RecruitmentConflict, ValueError, TeleExpertError):
                job.last_error = 'Original submission could not be reconciled; no new attempt was made.'
                db.commit(); return
    if attempt:
        attempt.status = call.status
        attempt.ever_connected = (attempt.ever_connected or connected_before or bool(raw.get('connected_at'))
                                  or call.status in {'in_progress', 'processing', 'completed'})
    if call.status in calls.TERMINAL:
        if call.status == 'completed':
            finish_job(job, 'completed'); run.failure_streak = 0
        elif call.status in {'cancelled', 'rejected'}:
            finish_job(job, 'cancelled' if call.status == 'cancelled' else 'needs_review', call.error)
            if call.status == 'rejected':
                run.failure_streak += 1
                if run.failure_streak >= 3 and run.status == 'active':
                    run.status = 'paused'; run.revision += 1
                    run.last_error = 'Paused after three rejected submissions. Review provider permissions and campaign setup.'
        else:
            # Only narrowly identified pre-answer outcomes are eligible for another carrier attempt.
            error = raw.get('error') if call.provider_call_id else None
            retryable = isinstance(error, str) and error in {'busy', 'missed', 'call was not answered before timeout'}
            if (retryable and not (attempt and attempt.ever_connected) and
                    job.attempt_count < run.options['max_attempts'] and run.status != 'cancelled'):
                job.status = 'retry_wait'; job.due_at = now+timedelta(minutes=run.options['retry_minutes'])
                job.current_request_id = None; job.reserved_gateway_id = None; job.claim_until = None
                job.last_error = 'Waiting for the approved no-answer retry interval'
            else:
                finish_job(job, 'failed', 'Call failed; no automatic redial' if not retryable else 'Attempt limit reached')
            if retryable:
                run.failure_streak = 0
            if not retryable:
                run.failure_streak += 1
                if run.failure_streak >= 3 and run.status == 'active':
                    run.status = 'paused'; run.revision += 1
                    run.last_error = 'Paused after three technical failures. Verify voice/device health before resuming.'
    elif call.status == 'processing' and call.active_lead_id is None:
        job.status = 'processing'; job.claim_until = None
    elif call.provider_call_id:
        job.status = 'accepted'; job.claim_until = None
    db.commit()


def available_devices(db, inventory, context):
    available = {d['id'] for d in inventory['devices'] if d['status'] == 'idle'}
    unknown = 0
    for call in db.scalars(select(RecruitmentCall).where(RecruitmentCall.context_hash == context,
            RecruitmentCall.active_lead_id.is_not(None))):
        if call.request_payload.get('gateway_group_id', inventory['gateway_group_id']) != inventory['gateway_group_id']:
            continue
        device = call.assigned_gateway_id or call.request_payload.get('gateway_id')
        if device: available.discard(device)
        else: unknown += 1
    for job in db.scalars(select(ScheduledContact).where(ScheduledContact.status == 'preparing')):
        if job.reserved_gateway_id: available.discard(job.reserved_gateway_id)
    return sorted(available)[unknown:]


def dispatch_job(db, run, job, device, client, token, now, clock=utcnow):
    if not renew_worker(db, token, clock()): return False
    rid = str(uuid4())
    claim = db.execute(update(ScheduledContact).where(ScheduledContact.id == job.id,
        ScheduledContact.status.in_(['pending', 'retry_wait'])).values(status='preparing',
        current_request_id=rid, reserved_gateway_id=device, claim_token=token,
        claim_until=now+timedelta(seconds=LEASE_SECONDS), updated_at=now))
    db.commit()
    if claim.rowcount != 1: return False
    db.refresh(job)
    try:
        prepared = calls.new_call(db, run.campaign_id, job.lead_id, rid, client, device,
            run.options['gateway_group_id'], snapshot=run.target_snapshot, dispatch=False)
        prepared.routing_snapshot = {**prepared.routing_snapshot, 'scheduled_job_id': job.id}
        db.add(ScheduledAttempt(request_id=rid, job_id=job.id, number=job.attempt_count+1, created_at=now))
        job.attempt_count += 1; db.commit()
        db.refresh(run); db.refresh(job)
        if not renew_worker(db, token, clock()) or job.claim_token != token:
            return False
        if (run.status != 'active' or not in_window(run, clock()) or
                not settings.recruitment_scheduled_calls_enabled):
            # This worker knows it has not sent the POST. Close only this unsent intention.
            prepared.status = 'cancelled'; prepared.active_lead_id = None
            db.get(ScheduledAttempt, rid).status = 'not_sent'
            job.attempt_count -= 1; job.current_request_id = None
            job.status = 'pending'; job.reserved_gateway_id = None; job.claim_until = None
            if run.status == 'cancelled': finish_job(job, 'cancelled')
            elif run.expires_at <= clock(): finish_job(job, 'expired')
            db.commit(); return False
        db.get(ScheduledAttempt, rid).status = 'submitting'
        db.commit()
        calls._dispatch(db, prepared, client)
        attempt = db.get(ScheduledAttempt, rid)
        attempt.status = prepared.status
        attempt.ever_connected = prepared.status in {'in_progress', 'processing', 'completed'}
        job.status = 'accepted' if prepared.provider_call_id else 'preparing'
        job.claim_until = now+timedelta(seconds=LEASE_SECONDS)
        job.last_error = None; run.updated_at = now; db.commit()
        return True
    except calls.RecruitmentConflict:
        db.rollback(); db.refresh(job)
        if db.get(RecruitmentCall, rid):
            job.last_error = 'Original request retained for reconciliation'; db.commit(); return False
        job.status = 'pending'; job.current_request_id = None; job.reserved_gateway_id = None
        job.due_at = now+timedelta(seconds=30); job.last_error = 'Waiting for contact/device availability'; db.commit()
    except (ValueError, TeleExpertError) as error:
        db.rollback(); db.refresh(job)
        if db.get(RecruitmentCall, rid):
            job.last_error = 'Dispatch needs reconciliation; original request retained'; db.commit()
        else:
            job.status = 'pending'; job.current_request_id = None; job.reserved_gateway_id = None
            job.claim_token = None; job.claim_until = None
            run.status = 'paused'; run.revision += 1
            run.last_error = (str(error) if isinstance(error, calls.AgentContentMismatch) else
                'Submission setup failed before sending. Review campaign/provider configuration, then resume.')
            job.last_error = run.last_error; db.commit()
    return False


def tick(db: Session, client: TeleExpertClient, now=None):
    clock = (lambda: now) if now is not None else utcnow
    now = clock()
    token = acquire_worker(db, now)
    if not token: return 0
    dispatched = 0
    try:
        # Reconciliation never invents a new attempt, including after pause/cancel.
        for job in list(db.scalars(select(ScheduledContact).where(
                or_(ScheduledContact.status.in_(['preparing', 'accepted', 'processing']),
                    (ScheduledContact.status == 'needs_review') & ScheduledContact.open_contact_key.is_not(None))))):
            if not renew_worker(db, token, clock()): return dispatched
            if job.current_request_id and db.get(RecruitmentCall, job.current_request_id):
                reconcile_job(db, job, client, now)
            elif job.claim_until and job.claim_until <= now:
                job.status = 'pending'; job.current_request_id = None; job.reserved_gateway_id = None
                owner_run = db.get(ScheduledRun, job.run_id)
                if owner_run.status == 'cancelled': finish_job(job, 'cancelled')
                elif owner_run.expires_at <= now: finish_job(job, 'expired')
                db.commit()
        if not settings.recruitment_scheduled_calls_enabled: return 0
        runs = list(db.scalars(select(ScheduledRun).where(ScheduledRun.status.in_(['active', 'paused']))
            .order_by(ScheduledRun.updated_at, ScheduledRun.created_at)))
        for run in runs:
            db.execute(update(ScheduledContact).where(ScheduledContact.run_id == run.id,
                ScheduledContact.status.in_(['pending', 'retry_wait']), run.expires_at <= now)
                .values(status='expired', open_contact_key=None, last_error='Scheduling deadline passed'))
        db.commit()
        starts = db.scalar(select(func.count()).select_from(ScheduledAttempt).join(ScheduledContact).join(ScheduledRun)
            .where(ScheduledRun.provider_context == calls.context_hash(client),
                   ScheduledAttempt.created_at > now-timedelta(minutes=1), ScheduledAttempt.status != 'not_sent'))
        dispatch_limit = min(MAX_DISPATCH_PER_TICK, max(0, settings.recruitment_schedule_starts_per_minute-starts))
        inventories = {}
        progress = True
        while progress and dispatched < dispatch_limit:
            progress = False
            for index, run in enumerate(runs):
                if index % 50 == 0 and not renew_worker(db, token, clock()): return dispatched
                db.refresh(run)
                if run.status != 'active' or not in_window(run, now): continue
                campaign = calls.campaign(db, run.campaign_id)
                if campaign.archived or calls.context_hash(client) != run.provider_context:
                    run.status = 'paused'; run.last_error = 'Campaign or provider connection changed'; run.revision += 1; db.commit(); continue
                config = RecruitmentConfig.model_validate(run.target_snapshot['config'])
                local_day = now.replace(tzinfo=UTC).astimezone(ZoneInfo(run.options['timezone'])).date()
                past_event = config.purpose == 'recruitment' and (
                    validate_ethiopian_date(config.training_date) < ethiopian_date(local_day) if config.training_calendar == 'ethiopian'
                    else config.training_date < local_day.isoformat())
                if past_event:
                    run.status = 'paused'; run.last_error = 'Training date has passed; review the campaign'; run.revision += 1; db.commit(); continue
                jobs = list(db.scalars(select(ScheduledContact).where(ScheduledContact.run_id == run.id,
                    ScheduledContact.status.in_(['preparing', 'accepted']))))
                occupied = sum(1 for j in jobs if j.status == 'preparing' or
                    (db.get(RecruitmentCall, j.current_request_id) and db.get(RecruitmentCall, j.current_request_id).active_lead_id))
                if occupied >= run.options['max_concurrent']: continue
                job = db.scalar(select(ScheduledContact).where(ScheduledContact.run_id == run.id,
                    ScheduledContact.status.in_(['pending', 'retry_wait']), ScheduledContact.due_at <= now)
                    .order_by(ScheduledContact.due_at, ScheduledContact.position, ScheduledContact.id).limit(1))
                if job is None: continue
                lead = db.get(RecruitmentLead, job.lead_id)
                if not eligible(db, campaign, lead):
                    finish_job(job, 'suppressed', 'Contact permission withdrawn or opted out'); db.commit(); progress = True; continue
                try:
                    route = (campaign.company_id, run.options['gateway_group_id'])
                    if route not in inventories:
                        inventories[route] = calls.device_inventory(client, *route)
                    inventory = inventories[route]
                    devices = available_devices(db, inventory, run.provider_context)
                    requested = run.options['gateway_id']
                    if requested: devices = [d for d in devices if d == requested]
                    if not devices:
                        job.last_error = 'Waiting for an available authorized phone'; db.commit(); continue
                    if dispatch_job(db, run, job, devices[0], client, token, now, clock):
                        dispatched += 1; progress = True
                except (ValueError, TeleExpertError):
                    run.last_error = 'Device status or routing unavailable; pending contacts retained'; db.commit()
                if dispatched >= dispatch_limit: break
        for run in runs:
            unfinished = db.scalar(select(func.count()).select_from(ScheduledContact).where(
                ScheduledContact.run_id == run.id, ScheduledContact.status.not_in(JOB_TERMINAL)))
            if not unfinished and run.status in {'active', 'paused'}:
                run.status = 'completed'; db.commit()
        return dispatched
    except Exception:
        db.rollback()
        db.execute(update(ScheduleWorkerState).where(ScheduleWorkerState.token == token)
            .values(last_error='Worker poll failed; inspect server logs'))
        db.commit(); raise
    finally:
        db.execute(update(ScheduleWorkerState).where(ScheduleWorkerState.token == token)
            .values(token=None, lease_until=None, heartbeat_at=utcnow()))
        db.commit()

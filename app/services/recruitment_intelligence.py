"""Pitch findings with immutable evidence, optimistic review and durable follow-ups.

This service never submits telephone calls. The ordinary scheduler remains the
only dispatcher for approved callback drafts.
"""
import hashlib
import json
import math
import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from app.models.recruitment import RecruitmentCampaign, RecruitmentLead, RecruitmentCall, ScheduledRun, ScheduledContact
from app.models.recruitment_intelligence import (
    RecruitmentCandidate as Candidate, RecruitmentMembership as Membership,
    RecruitmentCallFacts as Facts, RecruitmentAnalysisJob as Job,
    RecruitmentAnalysisRevision as Revision, RecruitmentAnalysisHead as Head,
    RecruitmentReviewDecision as Decision, RecruitmentFollowUp as FollowUp,
    RecruitmentAudit as Audit, RecruitmentAnalysisWorker as Worker)
from app.schemas.recruitment_intelligence import PitchFindings, PitchResult, pitch_outcome, historical_pitch_result
from app.services import recruitment_service as calls

FIELDS = tuple(PitchFindings.model_fields)
EVIDENCE_FIELDS = set(FIELDS) - {'summary'}
VALIDATOR_VERSION = 'pitch-v2-focused'
GOOD_SOURCES = {'gemini_transcribe_live', 'gemini_transcribe_postcall'}
TERMINAL = {'completed', 'failed', 'cancelled', 'rejected'}


def uid(prefix): return prefix + '_' + uuid4().hex

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()

def iso(value): return value.isoformat() + 'Z' if value else None

def empty(): return PitchFindings().model_dump()


def audit(db, company_id, actor, entity, entity_id, before, after, reason):
    db.add(Audit(id=uid('audit'), company_id=company_id, actor=actor, entity=entity,
                 entity_id=entity_id, before=before, after=after, reason=reason))


def ensure_member(db, lead):
    member = db.get(Membership, lead.lead_id)
    if member: return member
    campaign = calls.campaign(db, lead.campaign_id)
    candidate = Candidate(id=uid('candidate'), company_id=campaign.company_id, name=lead.name)
    db.add(candidate); db.flush()
    member = Membership(lead_id=lead.lead_id, candidate_id=candidate.id, campaign_id=lead.campaign_id)
    db.add(member); db.flush()
    return member



def ensure_members(db, leads):
    if not leads: return
    ids=[l.lead_id for l in leads]
    existing=set(db.scalars(select(Membership.lead_id).where(Membership.lead_id.in_(ids))).all())
    companies={c.campaign_id:c.company_id for c in db.scalars(select(RecruitmentCampaign).where(RecruitmentCampaign.campaign_id.in_({l.campaign_id for l in leads}))).all()}
    pairs=[]
    for lead in leads:
        if lead.lead_id in existing: continue
        candidate=Candidate(id=uid('candidate'),company_id=companies[lead.campaign_id],name=lead.name)
        db.add(candidate);pairs.append((lead,candidate))
    db.flush()
    db.add_all([Membership(lead_id=l.lead_id,candidate_id=c.id,campaign_id=l.campaign_id) for l,c in pairs])
    db.flush()

def stage(db, current, payload):
    """Transactional inbox hook; bounded whitelisted content, no network calls."""
    if current.campaign_snapshot.get('purpose', 'recruitment') != 'recruitment': return
    result = payload.get('result')
    result = result if isinstance(result, dict) else {}
    facts = db.get(Facts, current.request_id)
    if not facts:
        facts = Facts(request_id=current.request_id); db.add(facts)
    status = payload.get('status', current.status)
    if status in {'dialing', 'ringing', 'in_progress', 'processing', 'completed'}:
        # Completed alone does not prove the phone dialled or answered.
        if status in {'dialing', 'ringing', 'in_progress'}: facts.dialled = True
    connected=False
    try:
        stamp=datetime.fromisoformat(str(payload.get('connected_at')).replace('Z','+00:00'))
        connected=stamp.tzinfo is not None and stamp<=datetime.now(UTC)
    except ValueError: pass
    if status == 'in_progress' or connected:
        facts.dialled = facts.answered = True
    timing = result.get('timing')
    timing = timing if isinstance(timing, dict) else payload
    seconds = timing.get('duration_seconds', timing.get('connected_duration_seconds'))
    if timing.get('duration_measurement') == 'measured' and type(seconds) in {int,float} and math.isfinite(seconds) and 0 <= seconds <= 86400:
        facts.connected_seconds = float(seconds)
        if seconds > 0: facts.dialled = facts.answered = True
    disposition = result.get('disposition', payload.get('disposition'))
    if disposition in {'busy','no_answer','missed','timeout'} and facts.answered is not True:
        facts.dialled, facts.answered = True, False
    quality = result.get('transcript_quality')
    quality = quality if isinstance(quality, dict) else {}
    if quality.get('call_failure_reason') or status == 'failed':
        facts.technical_error = 'Voice or transport failure reported; review provider record.'
    if status not in TERMINAL: return
    safe = {'status': status, 'analysis': result.get('analysis'),
            'assistant_id': payload.get('assistant_id'), 'assistant_version': payload.get('assistant_version'),
            'source': quality.get('caller_transcript_source'), 'analysis_error': bool(result.get('analysis_error')),
            'transcript_fingerprint':digest(result.get('transcript')) if result.get('transcript') else None}
    # Reject oversized arbitrary provider analysis without persisting it.
    if len(json.dumps(safe, default=str).encode()) > 65536: safe['analysis'] = None
    fingerprint = digest(safe)
    job = db.get(Job, current.request_id)
    if job and job.fingerprint == fingerprint and job.status!='waiting_for_analysis': return
    if not job:
        db.add(Job(request_id=current.request_id, fingerprint=fingerprint, payload=safe))
    else:
        job.fingerprint, job.payload = fingerprint, safe
        job.status, job.due_at, job.attempts = 'pending', datetime.utcnow(), 0
        job.lease_token = job.lease_until = None


def focused_findings(value):
    return {**empty(), **{k:v for k,v in (value or {}).items() if k in FIELDS}}


def invitation_delivery(transcript):
    runtime=transcript.get('recruitment_runtime',{})
    if not isinstance(runtime,dict) or runtime.get('active') is not True: return 'unknown'
    if runtime.get('invitation_available') is False: return 'not_delivered'
    required=runtime.get('required_parts',[]);delivered=runtime.get('invitation_parts',[])
    if any(not isinstance(v,list) or any(not isinstance(part,str) for part in v) for v in (required,delivered)):
        return 'unknown'
    required=set(required);delivered=set(delivered)
    if not required: return 'unknown'
    if not required-delivered: return 'complete'
    return 'partial' if required & delivered else 'not_delivered'


def call_delivery(db,request_id):
    head=db.get(Head,request_id)
    revision=db.get(Revision,head.latest_revision_id) if head else None
    return invitation_delivery(revision.transcript) if revision else 'unknown'


def retire_question_tasks(db):
    for task in db.scalars(select(FollowUp).where(FollowUp.kind=='answer_question',FollowUp.open_key.is_not(None))):
        before=task_view(task)
        task.status='cancelled';task.open_key=None;task.version+=1;task.updated_at=datetime.utcnow()
        company_id=calls.campaign(db,task.campaign_id).company_id
        audit(db,company_id,'analysis-worker','follow_up',task.id,before,task_view(task),
              'Unanswered-question tracking removed at operator request; historical record retained.')


def validate_findings(raw, transcript, pinned=True):
    """Shape validation and conservative citation checks. Never infer missing answers."""
    accepted, claims, issues, evidence = empty(), {}, [], []
    if not isinstance(raw, dict): return claims, accepted, evidence, ['Analysis unavailable']
    try:
        if 'work_preference' in raw:
            from app.schemas.recruitment import RecruitmentOutcome
            RecruitmentOutcome.model_validate(raw)
        raw = PitchResult.model_validate(historical_pitch_result(raw)).model_dump()
        if not set(FIELDS)|{'outcome','evidence','recognition_uncertainties'} <= set(raw):
            raise ValueError('Incomplete pitch contract')
    except ValueError:
        return {}, accepted, evidence, ['Analysis does not match the complete pitch contract']
    proposed = {k: raw[k] for k in FIELDS if k in raw}
    try:
        claims = PitchFindings.model_validate(proposed).model_dump()
    except ValueError:
        return proposed, accepted, evidence, ['Analysis does not match the pitch fields']
    if not pinned: issues.append('Assistant version does not match the original call')
    if transcript.get('state','available')!='available': issues.append('Caller transcript unavailable or insufficient')
    if transcript.get('source') not in GOOD_SOURCES:
        issues.append('Caller transcription requires recording review')
    uncertain = raw.get('recognition_uncertainties')
    if uncertain or transcript.get('review_required') is True: issues.append('Recognition uncertainty reported')
    turns = transcript.get('turns', [])
    by_index = {t.get('index'): t for t in turns}
    for item in raw.get('evidence', []) if isinstance(raw.get('evidence'),list) else []:
        if not isinstance(item,dict) or item.get('field') not in EVIDENCE_FIELDS: continue
        field, quote, index = item['field'], item.get('quote'), item.get('turn_index')
        if field == 'invitation_status' and claims.get(field) == 'not_offered':
            # A pitch quote cannot prove absence of an invitation. Preserve
            # the whole-transcript negative finding without a false citation.
            continue
        role = 'assistant' if field == 'invitation_status' else 'caller'
        turn = by_index.get(index) if type(index) is int else None
        if not isinstance(quote,str) or not quote.strip() or len(quote)>500: continue
        if not turn or turn.get('role') != role or quote not in turn.get('text',''):
            matches = [t for t in turns if t.get('role') == role and quote in t.get('text','')]
            if len(matches)!=1: continue
            turn, index = matches[0], matches[0]['index']
        if field in {'identity_status','interest'}:
            short = re.sub(r'[^\w\u1200-\u137f ]','',quote.lower()).strip()
            if short in {'okay','ok','እሺ','አመሰግናለሁ','thanks','thank you'}: continue
            # A bare yes/no needs its immediately preceding relevant question.
            if short in {'yes','no','አዎ','አዎን','አይ','አይደለሁም','አዎ ነኝ'}:
                previous = by_index.get(index-1, {})
                context = previous.get('text','').lower()
                terms = ('interest','sales','ፍላጎት','ሽያጭ','ሽይጭ') if field=='interest' else ('speaking','am i','is this','ነዎት','ነህ','ነሽ','ነዎ','ነዎት')
                if previous.get('role')!='assistant' or not any(t in context for t in terms): continue
        evidence.append({'field': field, 'quote': quote, 'turn_index': index, 'role': role})
    validated = {e['field'] for e in evidence}
    blocked = bool(issues)
    for field in EVIDENCE_FIELDS:
        value = claims[field]
        meaningful = value not in ('unknown','',False,[])
        # Absence has no exact quotation. Keep an uncited negative invitation
        # unknown without invalidating a clearly evidenced rejection/identity.
        if field=='invitation_status' and value=='not_offered' and field not in validated: continue
        if meaningful:
            if field not in validated: issues.append(f'{field}: missing or ambiguous transcript evidence')
            elif not blocked: accepted[field] = value
    if accepted['identity_status'] != 'confirmed':
        if accepted['interest'] != 'unknown': issues.append('Interest cannot be assigned to an unconfirmed recipient')
        accepted['interest'] = 'unknown'
    if raw.get('outcome') and raw['outcome'] != pitch_outcome(claims):
        issues.append('Reported outcome conflicts with pitch findings')
    # Summary is descriptive, not an independent source of candidate facts.
    if not issues: accepted['summary'] = claims['summary']
    return claims, accepted, evidence, sorted(set(issues))


def sync_followups(db, current, findings, actor="analysis-worker"):
    lead = db.get(RecruitmentLead, current.lead_id)
    member = ensure_member(db, lead)
    company_id = calls.campaign(db, lead.campaign_id).company_id
    if findings.get('do_not_contact'):
        campaign_ids = select(RecruitmentCampaign.campaign_id).where(RecruitmentCampaign.company_id == company_id)
        db.execute(update(RecruitmentLead).where(RecruitmentLead.campaign_id.in_(campaign_ids),
            RecruitmentLead.phone_number == lead.phone_number).values(do_not_contact=True))
        lead.do_not_contact = True
        # Existing scheduler checks suppression at dispatch. Keep its audit and
        # accepted calls intact; cancel only unsubmitted work through that path.
    desired = {}
    if not lead.do_not_contact:
        if findings.get('callback_request') and findings.get('identity_status')!='wrong_person': desired['callback'] = findings['callback_request']
        if findings.get('identity_status')=='wrong_person': desired['verify_contact'] = 'Verify the intended recipient and contact number before further outreach.'
        if findings.get('interest')=='yes' and findings.get('identity_status')=='confirmed' and call_delivery(db,current.request_id)!='complete':
            desired['orientation_details'] = 'Interested candidate; training invitation has not been verified.'
    task_leads=[lead.lead_id]
    if lead.do_not_contact:
        task_leads=list(db.scalars(select(RecruitmentLead.lead_id).join(RecruitmentCampaign).where(RecruitmentCampaign.company_id==company_id,RecruitmentLead.phone_number==lead.phone_number)))
    tasks = db.scalars(select(FollowUp).where(FollowUp.lead_id.in_(task_leads), FollowUp.open_key.is_not(None))).all()
    for task in tasks:
        if lead.do_not_contact or (task.source_call_id==current.request_id and task.kind not in desired):
            before=task_view(task)
            if task.schedule_run_id:
                run=db.get(ScheduledRun,task.schedule_run_id)
                if run and run.status not in {'completed','cancelled'}:
                    run.status='cancelled';run.revision+=1
                    db.execute(update(ScheduledContact).where(ScheduledContact.run_id==run.id,ScheduledContact.status.in_(['pending','retry_wait'])).values(status='cancelled',open_contact_key=None))
            task.status, task.open_key, task.version = 'cancelled', None, task.version+1
            task.updated_at=datetime.utcnow()
            audit(db,company_id,actor,'follow_up',task.id,before,task_view(task),'Accepted findings no longer support this action')
    for task in tasks:
        resolved=(task.kind=='orientation_details' and call_delivery(db,current.request_id)=='complete') or (task.kind=='verify_contact' and findings.get('identity_status')=='confirmed')
        if resolved and task.open_key:
            before=task_view(task);task.status='completed';task.open_key=None;task.version+=1;task.updated_at=datetime.utcnow()
            audit(db,company_id,actor,'follow_up',task.id,before,task_view(task),'Later accepted evidence resolved this action')
    existing = {t.kind for t in tasks if t.open_key}
    existing.update(db.scalars(select(FollowUp.kind).where(FollowUp.source_call_id==current.request_id)))
    for kind, description in desired.items():
        if kind not in existing:
            key = digest([company_id, member.candidate_id, lead.campaign_id, kind])
            task=FollowUp(id=uid('followup'), campaign_id=lead.campaign_id, lead_id=lead.lead_id,
                source_call_id=current.request_id, open_key=key, kind=kind, description=description)
            db.add(task);db.flush()
            audit(db,company_id,actor,'follow_up',task.id,{},task_view(task),'Created from accepted call findings: '+current.request_id)


def save_revision(db, current, job, transcript):
    raw = job.payload.get('analysis')
    pinned = (job.payload.get('assistant_id') == current.request_payload.get('assistant_id') and
              job.payload.get('assistant_version') == current.request_payload.get('assistant_version'))
    claims, accepted, evidence, issues = validate_findings(raw, transcript, pinned)
    fingerprint = digest([VALIDATOR_VERSION, job.fingerprint, transcript])
    previous = db.scalar(select(Revision).where(Revision.request_id==current.request_id, Revision.fingerprint==fingerprint))
    if previous: return previous
    revision = Revision(id=uid('analysis'), request_id=current.request_id, fingerprint=fingerprint,
        raw_analysis=raw, transcript=transcript, claims=claims, accepted=accepted, evidence=evidence, issues=issues,
        provenance={'contract':VALIDATOR_VERSION,'provider_call_id':current.provider_call_id,
            'assistant_id':job.payload.get('assistant_id'),'assistant_version':job.payload.get('assistant_version'),
            'transcript_hash':digest(transcript),'source':transcript.get('source','unknown')})
    db.add(revision); db.flush()
    head = db.get(Head,current.request_id)
    if not head:
        head=Head(request_id=current.request_id, latest_revision_id=revision.id, version=1,
                  state='needs_review' if issues else 'validated', effective=accepted,
                  field_sources={k:revision.id for k,v in accepted.items() if v not in ('unknown','',False,[])})
        db.add(head)
    else:
        expected_version=head.version
        values={'latest_revision_id':revision.id,'version':expected_version+1,
                'state':'needs_review' if issues or head.human_override else 'validated'}
        if not head.human_override:
            effective=dict(head.effective);sources=dict(head.field_sources)
            for key,value in accepted.items():
                if value not in ('unknown','',False,[]):
                    effective[key]=value;sources[key]=revision.id
            if effective['identity_status']=='wrong_person':
                effective['interest']='unknown';sources.pop('interest',None)
            values.update(effective=effective,field_sources=sources)
        changed=db.execute(update(Head).where(Head.request_id==current.request_id,Head.version==expected_version).values(**values))
        if changed.rowcount!=1:
            raise calls.RecruitmentConflict('A reviewer changed the findings during processing; retry safely')
        db.refresh(head)
    db.flush()
    sync_followups(db,current,head.effective)
    return revision


def process_jobs(db, client, limit=10, now=None):
    from app.services.recruitment_review import transcript as fetch_transcript
    now = now or datetime.utcnow()
    ids = db.scalars(select(Job.request_id).where(Job.due_at<=now,
        or_(Job.status=='pending', (Job.status=='processing') & (Job.lease_until<now)))
        .order_by(Job.due_at,Job.request_id).limit(limit)).all()
    count=0
    for request_id in ids:
        token=uuid4().hex
        changed=db.execute(update(Job).where(Job.request_id==request_id, Job.due_at<=now,
            or_(Job.status=='pending',(Job.status=='processing') & (Job.lease_until<now)))
            .values(status='processing',lease_token=token,lease_until=now+timedelta(seconds=90)))
        db.commit()
        if changed.rowcount!=1: continue
        job=db.get(Job,request_id); db.refresh(job)
        fingerprint=job.fingerprint
        current=calls.call(db,request_id)
        heartbeat(db)
        try:
            # Read immutable artifacts outside a write transaction.
            if current.provider_call_id and current.context_hash!=calls.context_hash(client):
                transcript={'state':'unavailable','turns':[],'source':'unknown',
                    'message':'Restore the original provider configuration to access historical artifacts.'}
            else:
                transcript=fetch_transcript(current,client)
            db.expire_all(); job=db.get(Job,request_id)
            if job.lease_token!=token or job.fingerprint!=fingerprint: continue
            changed=db.execute(update(Job).where(Job.request_id==request_id,Job.lease_token==token,
                Job.fingerprint==fingerprint,Job.lease_until>datetime.utcnow()).values(status='done',lease_token=None,lease_until=None))
            if changed.rowcount!=1: db.rollback(); continue
            current=calls.call(db,request_id)
            save_revision(db,current,job,transcript)
            job.last_error=None
            # Missing analysis/transcript is revisited with read-only GETs.
            if not job.payload.get('analysis') or transcript.get('state') in {'unavailable','pending','error'}:
                job.attempts+=1
                if job.attempts<8:
                    job.status='pending';job.due_at=datetime.utcnow()+timedelta(seconds=min(3600,30*2**job.attempts))
                else:
                    job.status='failed';job.last_error='Artifact or analysis unavailable after bounded recovery; manual reprocessing required.'
            db.commit();count+=1
        except Exception:
            db.rollback()
            failed_job=db.get(Job,request_id)
            attempts=failed_job.attempts+1 if failed_job else 8
            db.execute(update(Job).where(Job.request_id==request_id,Job.lease_token==token).values(
                status='failed' if attempts>=8 else 'pending',attempts=Job.attempts+1,
                due_at=now+timedelta(seconds=min(3600,30*2**min(attempts,8))),
                lease_token=None,lease_until=None,last_error=('Artifact processing exhausted bounded recovery; manual reprocessing required.'
                    if attempts>=8 else 'Artifact processing failed; durable job retained.')))
            db.commit()
    return count


def backfill(db):
    """Additive migration. Existing legacy results are provisional until verified."""
    campaigns={c.campaign_id:c for c in db.scalars(select(RecruitmentCampaign)).all() if c.config.get('purpose','recruitment')=='recruitment'}
    ensure_members(db,db.scalars(select(RecruitmentLead).where(RecruitmentLead.campaign_id.in_(campaigns))).all())
    jobs=set(db.scalars(select(Job.request_id)).all())
    for current in db.scalars(select(RecruitmentCall).where(RecruitmentCall.campaign_id.in_(campaigns),RecruitmentCall.status.in_(TERMINAL))).all():
        if current.request_id not in jobs:
            stage(db,current,{'status':current.status,'assistant_id':current.request_payload.get('assistant_id'),
                'assistant_version':current.request_payload.get('assistant_version'),'result':{'analysis':current.result}})
    retire_question_tasks(db)
    db.commit()


def review_view(db, request_id):
    calls.call(db,request_id)
    head=db.get(Head,request_id); job=db.get(Job,request_id)
    revisions=db.scalars(select(Revision).where(Revision.request_id==request_id).order_by(Revision.created_at.desc(),Revision.id)).all()
    decisions=db.scalars(select(Decision).where(Decision.request_id==request_id).order_by(Decision.created_at.desc())).all()
    return {'request_id':request_id,'version':head.version if head else None,'state':head.state if head else 'pending',
        'effective':focused_findings(head.effective) if head else empty(),'invitation_delivery':call_delivery(db,request_id),'field_sources':{k:v for k,v in head.field_sources.items() if k in FIELDS} if head else {},'human_override':head.human_override if head else False,
        'job_state':job.status if job else 'not_queued','processing_error':job.last_error if job else None,'revisions':[{'id':r.id,'created_at':iso(r.created_at),
            'claims':focused_findings(r.claims),'accepted':focused_findings(r.accepted),'issues':r.issues,'evidence':[e for e in r.evidence if e.get('field') in EVIDENCE_FIELDS],'provenance':r.provenance,
            'transcript':r.transcript} for r in revisions],
        'decisions':[{'id':d.id,'actor':d.actor,'findings':focused_findings(d.findings),'reason':d.reason,'created_at':iso(d.created_at)} for d in decisions]}


def review(db, request_id, data, actor):
    current=calls.call(db,request_id)
    head=db.get(Head,request_id)
    if not head: raise calls.RecruitmentConflict('Analysis is pending. Refresh before reviewing.')
    findings=data.findings.model_dump()
    if findings['identity_status']!='confirmed' and findings['interest']!='unknown':
        raise ValueError('Interest requires confirmation of the intended recipient')
    before=dict(head.effective)
    changed=db.execute(update(Head).where(Head.request_id==request_id,Head.version==data.expected_version).values(
        version=Head.version+1,effective=findings,state='reviewed',human_override=True,reviewed_at=datetime.utcnow(),
        field_sources={k:'human:'+actor for k in findings}))
    if changed.rowcount!=1:
        db.rollback();raise calls.RecruitmentConflict('Findings changed. Refresh and review the latest revision.')
    db.add(Decision(id=uid('review'),request_id=request_id,analysis_revision_id=head.latest_revision_id,
        actor=actor,findings=findings,reason=data.reason))
    audit(db,calls.campaign(db,current.campaign_id).company_id,actor,'analysis',request_id,before,findings,data.reason)
    sync_followups(db,current,findings,actor)
    db.commit()
    return review_view(db,request_id)


def cohort(db, campaign_id, start=None, end=None, source='', device=''):
    campaign=calls.campaign(db,campaign_id)
    if start and end and start.tzinfo and end.tzinfo and start>=end: raise ValueError('The start date must precede the exclusive end date')
    if campaign.config.get('purpose','recruitment')!='recruitment': raise ValueError('Recruitment intelligence is available for recruitment campaigns')
    leads=db.scalars(select(RecruitmentLead).where(RecruitmentLead.campaign_id==campaign_id).order_by(RecruitmentLead.name,RecruitmentLead.lead_id)).all()
    if source: leads=[l for l in leads if l.contact_source==source]
    selected={l.lead_id for l in leads}
    query=select(RecruitmentCall).where(RecruitmentCall.campaign_id==campaign_id)
    for bound,lower in ((start,True),(end,False)):
        if bound:
            if bound.tzinfo is None: raise ValueError('Date filters need an explicit UTC offset')
            bound=bound.astimezone(UTC).replace(tzinfo=None)
            query=query.where(RecruitmentCall.created_at>=bound if lower else RecruitmentCall.created_at<bound)
    records=db.scalars(query.order_by(RecruitmentCall.created_at,RecruitmentCall.request_id)).all()
    records=[c for c in records if c.lead_id in selected and (not device or c.assigned_gateway_id==device or c.request_payload.get('gateway_id')==device)]
    if device or start or end:
        selected={c.lead_id for c in records};leads=[l for l in leads if l.lead_id in selected]
    heads={h.request_id:h for h in db.scalars(select(Head).join(RecruitmentCall,RecruitmentCall.request_id==Head.request_id).where(RecruitmentCall.campaign_id==campaign_id)).all()}
    facts={f.request_id:f for f in db.scalars(select(Facts).join(RecruitmentCall,RecruitmentCall.request_id==Facts.request_id).where(RecruitmentCall.campaign_id==campaign_id)).all()}
    members={m.lead_id:m.candidate_id for m in db.scalars(select(Membership).where(Membership.campaign_id==campaign_id)).all()}
    # Detect shared numbers across this company without merging people.
    phones={}
    for lead, member in db.execute(select(RecruitmentLead,Membership).join(Membership,Membership.lead_id==RecruitmentLead.lead_id)
            .join(RecruitmentCampaign,RecruitmentCampaign.campaign_id==RecruitmentLead.campaign_id)
            .where(RecruitmentCampaign.company_id==campaign.company_id)):
        phones.setdefault(lead.phone_number,set()).add(member.candidate_id)
    open_tasks={}
    for task in db.scalars(select(FollowUp).where(FollowUp.campaign_id==campaign_id,FollowUp.open_key.is_not(None),FollowUp.kind!='answer_question')):
        open_tasks.setdefault(task.lead_id,[]).append(task_view(task))
    by_lead={}
    for c in records: by_lead.setdefault(c.lead_id,[]).append(c)
    snapshots={r.id:r.transcript for r in db.scalars(select(Revision).where(Revision.id.in_([h.latest_revision_id for h in heads.values()])))}
    profiles=[]
    for lead in leads:
        findings=empty();sources={};history=by_lead.get(lead.lead_id,[])
        pending=0; delivery='unknown'; delivery_source=None
        for c in history:
            head=heads.get(c.request_id)
            if not head:
                if c.status in TERMINAL: pending+=1
                continue
            if head.state=='needs_review': pending+=1
            value=head.effective
            observed=invitation_delivery(snapshots.get(head.latest_revision_id,{}))
            if observed=='complete' or (observed!='unknown' and delivery!='complete'):
                delivery=observed;delivery_source=c.request_id
            for field in ('identity_status','interest','invitation_status'):
                if value.get(field,'unknown')!='unknown':
                    findings[field]=value[field]; sources[field]=c.request_id
            if value.get('conversation_status','unknown')!='unknown' or value.get('identity_status')=='confirmed':
                findings['conversation_status']=value.get('conversation_status','unknown')
                sources['conversation_status']=c.request_id
            # Prevent a later wrong-recipient finding from attaching the earlier
            # recipient's interest to the current number without verification.
            if value.get('identity_status')=='wrong_person':
                findings['interest']='unknown';sources.pop('interest',None)
                findings['invitation_status']='unknown';delivery='unknown';delivery_source=None
            if value.get('callback_request'):
                findings['callback_request']=value['callback_request'];sources['callback_request']=c.request_id
            if value.get('summary'): findings['summary']=value['summary']
        findings['do_not_contact']=lead.do_not_contact
        last=history[-1] if history else None
        profiles.append({'lead_id':lead.lead_id,'candidate_id':members.get(lead.lead_id),'name':lead.name,
            'phone_number':lead.phone_number,'contact_source':lead.contact_source,'findings':findings,
            'outcome':pitch_outcome({**findings,'callback_request':findings['callback_request'] if any(t['kind']=='callback' for t in open_tasks.get(lead.lead_id,[])) else ''}),
            'invitation_delivery':delivery,'delivery_source':delivery_source,
            'outstanding_actions':open_tasks.get(lead.lead_id,[]),'field_sources':sources,'review_count':pending,
            'possible_duplicates':sorted(phones.get(lead.phone_number,set())-{members.get(lead.lead_id)}),
            'attempt_count':len(history),'last_attempt':{'request_id':last.request_id,'status':last.status,'created_at':iso(last.created_at)} if last else None})
    from app.services.recruitment_summaries import candidate_summary
    for profile in profiles: profile['summary']=candidate_summary(profile)
    return profiles,records,heads,facts


def candidates(db,campaign_id,offset=0,limit=50,search='',outcome='',needs_review=False,funnel='',**filters):
    profiles,_,_,_=cohort(db,campaign_id,**filters)
    if search:
        needle=search.casefold();profiles=[p for p in profiles if needle in (p['name']+' '+p['phone_number']).casefold()]
    if outcome: profiles=[p for p in profiles if p['outcome']==outcome]
    if needs_review: profiles=[p for p in profiles if p['review_count']]
    if funnel:
        if funnel not in {'identity_confirmed','interested','invitation_delivered'}: raise ValueError('Unknown funnel stage')
        profiles=[p for p in profiles if p['findings']['identity_status']=='confirmed' and
            (funnel=='identity_confirmed' or p['findings']['interest']=='yes') and
            (funnel!='invitation_delivered' or p['invitation_delivery']=='complete')]
    return {'items':profiles[offset:offset+limit],'total':len(profiles),'offset':offset,'limit':limit}


def overview(db,campaign_id,**filters):
    profiles,records,heads,facts=cohort(db,campaign_id,**filters)
    dialled=sum(facts[c.request_id].dialled is True for c in records if c.request_id in facts)
    answered=sum(facts[c.request_id].answered is True for c in records if c.request_id in facts)
    dispositions=sum(facts[c.request_id].answered is not None for c in records if c.request_id in facts)
    seconds=[facts[c.request_id].connected_seconds for c in records if c.request_id in facts and facts[c.request_id].connected_seconds is not None]
    confirmed=[p for p in profiles if p['findings']['identity_status']=='confirmed']
    interested=[p for p in confirmed if p['findings']['interest']=='yes']
    invited=[p for p in interested if p['invitation_delivery']=='complete']
    known_interest=[p for p in confirmed if p['findings']['interest']!='unknown']
    interested_ids={p['lead_id'] for p in interested}
    worker=db.get(Worker,'analysis')
    worker_health={'online':bool(worker and worker.heartbeat_at and datetime.utcnow()-worker.heartbeat_at<timedelta(seconds=120)),
                   'heartbeat_at':iso(worker.heartbeat_at) if worker else None,'last_error':worker.last_error if worker else None}
    report={'worker':worker_health,'candidate_count':len(profiles),'call_requests':len(records),'dialled':dialled,'answered':answered,
        'answer_rate':{'numerator':answered,'denominator':dispositions,'unknown':len(records)-dispositions},
        'mean_connected_seconds':sum(seconds)/len(seconds) if seconds else None,'measured_duration_count':len(seconds),
        'funnel':{'identity_confirmed':len(confirmed),'interested':len(interested),'invitation_delivered':len(invited)},
        'invited_without_established_interest':sum(p['invitation_delivery']=='complete' and p['lead_id'] not in interested_ids for p in profiles),
        'interest_rate':{'numerator':len(interested),'denominator':len(known_interest),'unknown':len(confirmed)-len(known_interest)},
        'outcomes':{o:sum(p['outcome']==o for p in profiles) for o in ['interested','not_interested','wrong_person','callback_requested','stop_requested','busy','permission_declined','incomplete']},
        'quality':{'needs_review':sum(heads[c.request_id].state=='needs_review' for c in records if c.request_id in heads),
            'pending':sum(c.status in TERMINAL and c.request_id not in heads for c in records),
            'reviewed':sum(heads[c.request_id].state=='reviewed' for c in records if c.request_id in heads),
            'validated':sum(heads[c.request_id].state=='validated' for c in records if c.request_id in heads),
            'technical_failures':sum(bool(facts[c.request_id].technical_error) for c in records if c.request_id in facts)},
        'sources':sorted({p['contact_source'] for p in profiles}),
        'devices':sorted({c.assigned_gateway_id or c.request_payload.get('gateway_id','') for c in records}-{''}),
        'definitions':'Candidate findings use accepted evidence within this cohort. Last attempt is separate. Invitation is not attendance. Validated findings can still contain unknown fields. Opt-outs reflect current suppression. End date is exclusive.'}

    from app.services.recruitment_summaries import campaign_summary
    report.update(campaign_summary(report,profiles,records))
    return report


def review_queue(db,campaign_id,offset=0,limit=50):
    calls.campaign(db,campaign_id)
    query=select(RecruitmentCall,Head).outerjoin(Head,Head.request_id==RecruitmentCall.request_id).where(
        RecruitmentCall.campaign_id==campaign_id,RecruitmentCall.status.in_(TERMINAL),or_(Head.state=='needs_review',Head.request_id.is_(None)))
    rows=db.execute(query.order_by(RecruitmentCall.created_at.desc(),RecruitmentCall.request_id)).all()
    names={l.lead_id:l.name for l in db.scalars(select(RecruitmentLead).where(RecruitmentLead.campaign_id==campaign_id)).all()}
    return {'items':[{'request_id':c.request_id,'name':names.get(c.lead_id,''),'status':c.status,
        'state':h.state if h else 'pending','created_at':iso(c.created_at)} for c,h in rows[offset:offset+limit]],'total':len(rows),'offset':offset,'limit':limit}


def get_followup(db,campaign_id,task_id):
    calls.campaign(db,campaign_id)
    task=db.get(FollowUp,task_id)
    if not task or task.campaign_id!=campaign_id or task.kind=='answer_question': raise LookupError('Follow-up not found')
    return task


def task_view(task, name=''):
    return {'id':task.id,'lead_id':task.lead_id,'name':name,'source_call_id':task.source_call_id,'kind':task.kind,
        'description':task.description,'status':task.status,'version':task.version,'owner':task.owner,
        'due_at':iso(task.due_at),'schedule_run_id':task.schedule_run_id,'updated_at':iso(task.updated_at)}


def followups(db,campaign_id,offset=0,limit=50,status='',owner=''):
    calls.campaign(db,campaign_id)
    query=select(FollowUp,RecruitmentLead.name).join(RecruitmentLead,RecruitmentLead.lead_id==FollowUp.lead_id).where(FollowUp.campaign_id==campaign_id,FollowUp.kind!='answer_question')
    if status: query=query.where(FollowUp.status==status)
    if owner: query=query.where(FollowUp.owner==owner)
    values=db.execute(query.order_by(FollowUp.due_at,FollowUp.created_at,FollowUp.id)).all()
    return {'items':[task_view(t,n) for t,n in values[offset:offset+limit]],'total':len(values),'offset':offset,'limit':limit}


def update_followup(db,campaign_id,task_id,data,actor):
    task=get_followup(db,campaign_id,task_id)
    if data.due_at and data.due_at.tzinfo is None: raise ValueError('Due time requires an explicit UTC offset')
    if task.schedule_run_id:
        run=db.get(ScheduledRun,task.schedule_run_id)
        if run and run.status in {'draft','active','paused'}:
            raise calls.RecruitmentConflict('Manage the linked schedule before changing this follow-up')
    lead=db.get(RecruitmentLead,task.lead_id)
    if lead.do_not_contact and data.status in {'open','in_progress'}: raise ValueError('This contact opted out')
    before=task_view(task)
    open_key=digest([calls.campaign(db,campaign_id).company_id,ensure_member(db,lead).candidate_id,campaign_id,task.kind]) if data.status in {'open','in_progress'} else None
    changed=db.execute(update(FollowUp).where(FollowUp.id==task_id,FollowUp.version==data.expected_version).values(
        status=data.status,owner=data.owner,due_at=data.due_at.astimezone(UTC).replace(tzinfo=None) if data.due_at else None,
        version=FollowUp.version+1,open_key=open_key,updated_at=datetime.utcnow()))
    if changed.rowcount!=1: db.rollback();raise calls.RecruitmentConflict('Follow-up changed; refresh before saving')
    db.flush();db.refresh(task)
    audit(db,calls.campaign(db,campaign_id).company_id,actor,'follow_up',task_id,before,task_view(task),data.reason)
    try: db.commit()
    except IntegrityError:
        db.rollback();raise calls.RecruitmentConflict('An open follow-up of this kind already exists') from None
    return task_view(task)


def callback_draft(db,campaign_id,task_id,data,actor,client):
    from app.services import recruitment_scheduling as scheduling
    task=get_followup(db,campaign_id,task_id)
    if task.schedule_run_id:
        return scheduling.run_view(db,db.get(ScheduledRun,task.schedule_run_id))
    if task.kind!='callback' or task.status not in {'open','in_progress'}: raise ValueError('Only open requested callbacks can create a schedule draft')
    if data.schedule.all_eligible or data.schedule.lead_ids!=[task.lead_id]: raise ValueError('Callback draft must select only this contact')
    if data.schedule.max_concurrent!=1: raise ValueError('A callback draft uses one simultaneous call')
    plan=scheduling.preview(db,campaign_id,data.schedule,client)
    before=task_view(task)
    changed=db.execute(update(FollowUp).where(FollowUp.id==task_id,FollowUp.version==data.expected_version,
        FollowUp.schedule_run_id.is_(None)).values(version=FollowUp.version+1,status='awaiting_approval',updated_at=datetime.utcnow()))
    if changed.rowcount!=1: db.rollback();raise calls.RecruitmentConflict('Follow-up changed; refresh before scheduling')
    try:
        result=scheduling.create_run(db,campaign_id,data.schedule,client,commit=False,prepared_plan=plan)
        db.refresh(task);task.schedule_run_id=result['id']
        audit(db,calls.campaign(db,campaign_id).company_id,actor,'follow_up',task_id,before,
              {'schedule_run_id':result['id'],'status':'awaiting_approval'},'Created callback draft; separate schedule approval required')
        db.commit()
    except Exception: db.rollback();raise
    return result


def link_candidate(db,campaign_id,lead_id,data,actor):
    campaign=calls.campaign(db,campaign_id);lead=db.get(RecruitmentLead,lead_id)
    target=db.get(Candidate,data.target_candidate_id)
    if not lead or lead.campaign_id!=campaign_id or not target or target.company_id!=campaign.company_id: raise LookupError('Candidate not found')
    member=ensure_member(db,lead)
    if member.candidate_id==target.id: return {'candidate_id':target.id}
    if db.scalar(select(Membership.lead_id).where(Membership.candidate_id==target.id,Membership.campaign_id==campaign_id)):
        raise calls.RecruitmentConflict('These candidates already have separate contacts in the same campaign')
    if db.scalar(select(FollowUp.id).where(FollowUp.lead_id==lead_id,FollowUp.open_key.is_not(None))):
        raise calls.RecruitmentConflict('Resolve open follow-ups before linking this candidate')
    before={'candidate_id':member.candidate_id}
    changed=db.execute(update(Membership).where(Membership.lead_id==lead_id,Membership.candidate_id==member.candidate_id).values(candidate_id=target.id))
    if changed.rowcount!=1: db.rollback();raise calls.RecruitmentConflict('Candidate membership changed. Refresh before linking.')
    audit(db,campaign.company_id,actor,'candidate_membership',lead_id,before,{'candidate_id':target.id},data.reason)
    db.commit();return {'candidate_id':target.id}



def reconcile_followups(db):
    """Reflect actual schedule progress; GET endpoints do not mutate tasks."""
    rows=db.execute(select(FollowUp,ScheduledRun).join(ScheduledRun,ScheduledRun.id==FollowUp.schedule_run_id)
        .where(FollowUp.open_key.is_not(None))).all()
    for task,run in rows:
        state={'draft':'awaiting_approval','active':'scheduled','paused':'schedule_paused','cancelled':'cancelled'}.get(run.status)
        if run.status=='completed':
            states=list(db.scalars(select(ScheduledContact.status).where(ScheduledContact.run_id==run.id)))
            state='completed' if states and all(s=='completed' for s in states) else 'needs_attention'
        if not state or task.status==state: continue
        before=task_view(task)
        values={'status':state,'version':task.version+1,'updated_at':datetime.utcnow()}
        if state in {'completed','cancelled'}: values['open_key']=None
        changed=db.execute(update(FollowUp).where(FollowUp.id==task.id,FollowUp.version==task.version).values(**values))
        if changed.rowcount==1:
            db.refresh(task)
            audit(db,calls.campaign(db,task.campaign_id).company_id,'analysis-worker','follow_up',task.id,before,task_view(task),'Reconciled linked schedule progress')
    db.commit()



def heartbeat(db,error=None):
    state=db.get(Worker,'analysis')
    if not state:
        db.add(Worker(id='analysis'))
        try: db.commit()
        except IntegrityError: db.rollback()
    db.execute(update(Worker).where(Worker.id=='analysis').values(heartbeat_at=datetime.utcnow(),last_error=error))
    db.commit()



def refresh_artifacts(db,request_id):
    current=calls.call(db,request_id)
    if current.status not in TERMINAL: raise ValueError('Wait for this call to finish before refreshing evidence')
    job=db.get(Job,request_id)
    if not job:
        stage(db,current,{'status':current.status,'assistant_id':current.request_payload.get('assistant_id'),
            'assistant_version':current.request_payload.get('assistant_version'),'result':{'analysis':current.result}})
        db.flush();job=db.get(Job,request_id)
    if not job: raise ValueError('This is not a recruitment call')
    job.status='pending';job.attempts=0;job.last_error=None;job.due_at=datetime.utcnow();job.lease_token=job.lease_until=None
    db.commit();return {'status':'queued','request_id':request_id}


def followup_history(db,campaign_id,task_id):
    get_followup(db,campaign_id,task_id)
    rows=db.scalars(select(Audit).where(Audit.entity=='follow_up',Audit.entity_id==task_id)
        .order_by(Audit.created_at,Audit.id)).all()
    return {'items':[{'actor':r.actor,'reason':r.reason,'created_at':iso(r.created_at),
                      'before':r.before,'after':r.after} for r in rows]}

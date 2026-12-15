"""Operator-only recruitment demo API and a separately signed provider webhook."""

import base64
import hashlib
import hmac
import json
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.integrations.teleexpert_client import TeleExpertClient, TeleExpertError, TeleExpertHTTPError
from app.models.recruitment import RecruitmentCampaign, RecruitmentEvent
from app.schemas.recruitment import (RecruitmentConfig, RecruitmentDialInput, RecruitmentLeadInput,
                                     RecruitmentImportInput, RecruitmentUpdate, assistant_payload)
from app.services import recruitment_service as service
from app.services import recruitment_import
from app.services import recruitment_review
from fastapi.responses import Response
from fastapi import Query
from app.schemas.scheduling import ScheduleInput, ScheduleAction
from app.services import recruitment_scheduling as scheduling
from app.core.company_access import workspace_access
from app.models.employer import Employer


operator_access = workspace_access


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def private(request: Request):
            response = await handler(request)
            response.headers["Cache-Control"] = "no-store"
            return response

        return private


router = APIRouter(prefix="/recruitment", tags=["recruitment demo"], dependencies=[Depends(operator_access)], route_class=PrivateRoute)
webhook_router = APIRouter(prefix="/recruitment", tags=["recruitment webhook"])


def provider_client():
    client = TeleExpertClient()
    try:
        yield client
    finally:
        client.http_client.close()


def operation(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except service.RecruitmentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TeleExpertError as exc:
        # Provider exception bodies may contain transcripts, URLs or credentials.
        raise HTTPException(status_code=502, detail="TeleExpert request failed. Check connection, tenant scopes and provider setup.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/defaults")
def defaults(request: Request, db: Session = Depends(get_db)):
    config = RecruitmentConfig()
    company_id = request.path_params.get('company_id')
    if company_id:
        company = db.get(Employer, company_id)
        if company.name.lower() != 'besingularity':
            config = RecruitmentConfig(name=company.name + ' calls', company_name=company.name,
                purpose='questionnaire', questions=['What would you like our team to help you with?'],
                prompt='Call {{recipient_name}} on behalf of the configured company. Explain the actual contact source: {{contact_source}}. Follow the configured questions, one at a time. Use only company-provided facts. If an answer is unclear, clarify once. Stop on request and do not invent answers or promises.',
                greeting='Hello {{recipient_name}}, I am an AI telephone assistant calling for ' + company.name + '. Is now a good time to speak?',
                contact_source='Replace with the actual source and permission to contact this person')
    return {"config": config.model_dump(mode="json"), "sample_settings": True,
            "assistant_payload": assistant_payload(config),
            "company_name": config.company_name,
            "connection_configured": bool(settings.teleexpert_base_url and settings.teleexpert_api_key),
            "webhook_configured": bool(settings.recruitment_webhook_url and settings.teleexpert_webhook_secret)}


@router.get("/campaigns")
def list_campaigns(request: Request, include_archived: bool = False, db: Session = Depends(get_db)):
    query = select(RecruitmentCampaign).order_by(RecruitmentCampaign.created_at.desc())
    if not include_archived:
        query = query.where(RecruitmentCampaign.archived.is_(False))
    if request.path_params.get('company_id'):
        query = query.where(RecruitmentCampaign.company_id == request.path_params['company_id'])
    values = db.scalars(query).all()
    return {"campaigns": [service.campaign_view(value) for value in values]}


@router.get("/connection")
def connection(request: Request, gateway_group_id: str = "", client=Depends(provider_client)):
    return operation(service.connection_status, client, request.path_params.get('company_id'), gateway_group_id)


@router.get("/active-calls")
def active_calls(request: Request, db: Session = Depends(get_db)):
    return operation(service.active_calls, db, request.path_params.get('company_id'))


@router.get('/schedule-runs')
def scheduled_runs(request: Request, offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    return operation(scheduling.list_runs, db, request.path_params.get('company_id'), offset, limit)


@router.post('/campaigns/{campaign_id}/schedule-runs/preview')
def preview_schedule(campaign_id: str, data: ScheduleInput, db: Session = Depends(get_db), client=Depends(provider_client)):
    return operation(scheduling.preview, db, campaign_id, data, client)


@router.post('/campaigns/{campaign_id}/schedule-runs', status_code=201)
def create_schedule(campaign_id: str, data: ScheduleInput, db: Session = Depends(get_db), client=Depends(provider_client)):
    return operation(scheduling.create_run, db, campaign_id, data, client)


@router.get('/schedule-runs/{run_id}/jobs')
def scheduled_contacts(run_id: str, request: Request, offset: int = Query(0, ge=0),
                       limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    run = operation(scheduling.get_run, db, run_id, request.path_params.get('company_id'))
    return operation(scheduling.jobs_view, db, run, offset, limit)


@router.post('/schedule-runs/{run_id}/action')
def schedule_action(run_id: str, request: Request, data: ScheduleAction,
                    db: Session = Depends(get_db), client=Depends(provider_client)):
    run = operation(scheduling.get_run, db, run_id, request.path_params.get('company_id'))
    return operation(scheduling.change_run, db, run, data.action, data.expected_revision, client)


@router.put('/schedule-runs/{run_id}')
def edit_schedule(run_id: str, request: Request, data: ScheduleInput, expected_revision: int = Query(ge=1),
                   db: Session = Depends(get_db), client=Depends(provider_client)):
    run = operation(scheduling.get_run, db, run_id, request.path_params.get('company_id'))
    return operation(scheduling.reschedule, db, run, data, expected_revision, client)


@router.post("/campaigns", status_code=201)
def create_campaign(data: RecruitmentConfig, request: Request, db: Session = Depends(get_db)):
    return service.campaign_view(operation(service.save_campaign, db, data, company_id=request.path_params.get('company_id')))


@router.put("/campaigns/{campaign_id}")
def update_campaign(campaign_id: str, data: RecruitmentUpdate, db: Session = Depends(get_db)):
    config = RecruitmentConfig.model_validate(data.model_dump(exclude={"expected_revision"}))
    return service.campaign_view(operation(service.save_campaign, db, config, campaign_id, data.expected_revision))


@router.get("/campaigns/{campaign_id}")
def get_workspace(campaign_id: str, db: Session = Depends(get_db)):
    return operation(service.workspace, db, campaign_id)


@router.get("/campaigns/{campaign_id}/assistant-payload")
def assistant_definition(campaign_id: str, db: Session = Depends(get_db)):
    current = operation(service.campaign, db, campaign_id)
    return assistant_payload(RecruitmentConfig.model_validate(current.config))


@router.post("/campaigns/{campaign_id}/prepare")
def prepare_campaign(campaign_id: str, db: Session = Depends(get_db), client=Depends(provider_client)):
    return service.campaign_view(operation(service.prepare_assistant, db, campaign_id, client))


@router.post("/campaigns/{campaign_id}/leads", status_code=201)
def add_contact(campaign_id: str, data: RecruitmentLeadInput, db: Session = Depends(get_db)):
    value = operation(service.add_lead, db, campaign_id, data)
    return {"lead_id": value.lead_id}


@router.put("/campaigns/{campaign_id}/leads/{lead_id}")
def update_contact(campaign_id: str, lead_id: str, data: RecruitmentLeadInput, db: Session = Depends(get_db)):
    from app.models.recruitment import RecruitmentLead, RecruitmentCall
    operation(service.campaign, db, campaign_id)
    lead = db.get(RecruitmentLead, lead_id)
    if lead is None or lead.campaign_id != campaign_id:
        raise HTTPException(status_code=404, detail="Contact not found")
    if data.phone_number != lead.phone_number:
        raise HTTPException(status_code=400, detail="Add a separate contact to use a different phone number")
    if db.scalar(select(RecruitmentCall.request_id).where(RecruitmentCall.lead_id == lead_id,
                                                       RecruitmentCall.active_lead_id.is_not(None))):
        raise HTTPException(status_code=409, detail="Wait until this contact's outstanding call is resolved")
    lead.name = data.name
    lead.contact_source = data.contact_source
    lead.contact_permission = data.contact_permission
    # A new permission attestation never clears a permanent opt-out.
    db.commit()
    return {"lead_id": lead.lead_id}


@router.post("/campaigns/{campaign_id}/leads/import/preview")
async def preview_contacts(campaign_id: str, request: Request, db: Session = Depends(get_db)):
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > recruitment_import.MAX_BYTES:
            raise HTTPException(status_code=413, detail="Excel file must be 2 MB or smaller")
        content.extend(chunk)
    return operation(recruitment_import.preview_excel, db, campaign_id, bytes(content))


@router.post("/campaigns/{campaign_id}/leads/import", status_code=201)
def import_contacts(campaign_id: str, data: RecruitmentImportInput, db: Session = Depends(get_db)):
    return operation(recruitment_import.import_contacts, db, campaign_id, data)


@router.post("/campaigns/{campaign_id}/leads/{lead_id}/call", status_code=202)
def dial(campaign_id: str, lead_id: str, data: RecruitmentDialInput,
         db: Session = Depends(get_db), client=Depends(provider_client)):
    return service.call_view(operation(service.new_call, db, campaign_id, lead_id, str(data.request_id), client,
                                       data.gateway_id, data.gateway_group_id))


@router.post("/calls/{request_id}/resume")
def resume(request_id: str, data: RecruitmentDialInput, db: Session = Depends(get_db), client=Depends(provider_client)):
    if data.gateway_id or data.gateway_group_id:
        raise HTTPException(status_code=400, detail="Resume uses the original saved caller device and pool")
    if str(data.request_id) != request_id:
        raise HTTPException(status_code=400, detail="Request ID must match the existing submission")
    return service.call_view(operation(service.resume_submission, db, request_id, client))


@router.post("/calls/{request_id}/sync")
def sync(request_id: str, db: Session = Depends(get_db), client=Depends(provider_client)):
    return service.call_view(operation(service.sync_call, db, request_id, client))


@router.post("/calls/{request_id}/cancel")
def cancel(request_id: str, db: Session = Depends(get_db), client=Depends(provider_client)):
    return service.call_view(operation(service.cancel_call, db, request_id, client))


@router.post("/calls/{request_id}/analysis/retry")
def retry_analysis(request_id: str, db: Session = Depends(get_db), client=Depends(provider_client)):
    return service.call_view(operation(service.retry_call_analysis, db, request_id, client))


@router.get("/calls/{request_id}/review")
def call_review(request_id: str, db: Session = Depends(get_db), client=Depends(provider_client)):
    return operation(recruitment_review.review, db, request_id, client)


@router.post('/calls/{request_id}/reconcile-dial')
def reconcile_dial(request_id: str, payload: dict, db: Session = Depends(get_db), client=Depends(provider_client)):
    if set(payload)!={'observed_gateway_idle','acknowledge_unknown_outcome'} or any(v is not True for v in payload.values()):
        raise HTTPException(status_code=400,detail='Confirm the phone was checked idle; the original call outcome remains unknown')
    return service.call_view(operation(service.reconcile_call_dial,db,request_id,client))


@router.get("/calls/{request_id}/transcript")
def call_transcript(request_id: str, format: str = "json", db: Session = Depends(get_db), client=Depends(provider_client)):
    if format not in {"json", "txt"}:
        raise HTTPException(status_code=400, detail="Choose json or txt transcript format")
    current = operation(recruitment_review.artifact_call, db, request_id, client)
    value = operation(recruitment_review.transcript, current, client)
    if value["state"] == "unavailable":
        raise HTTPException(status_code=404, detail=value["message"])
    header = f"Caller transcript source: {value.get('source', 'unknown')}\n" + " ".join(filter(None, [value.get("warning", ""), value.get("review_note", "")])) + "\n\n"
    body = (json.dumps(value, ensure_ascii=False, indent=2) if format == "json" else
            header + "\n\n".join(f"[{t['offset_seconds'] if t['offset_seconds'] is not None else '?'}s] {t['role'].title()}\n{t['text']}" for t in value["turns"]))
    return Response(body, media_type="application/json" if format == "json" else "text/plain",
                    headers={"Content-Disposition": f'attachment; filename="transcript-{current.request_id}.{format}"'})


@router.get("/calls/{request_id}/audio")
def call_audio(request_id: str, request: Request, download: bool = False,
               db: Session = Depends(get_db), client=Depends(provider_client)):
    current = operation(recruitment_review.artifact_call, db, request_id, client)
    if not current.provider_call_id:
        raise HTTPException(status_code=404, detail="No audio is available for this call")
    try:
        body = client.get_audio(current.provider_call_id)
    except TeleExpertHTTPError as error:
        if error.status_code in {404, 409, 410}:
            raise HTTPException(status_code=404, detail="Saved audio is unavailable or has expired") from None
        raise HTTPException(status_code=502, detail="The audio provider is unavailable. Try again later.") from None
    except TeleExpertError:
        raise HTTPException(status_code=502, detail="The audio provider is unreachable. Try again later.") from None
    if not body:
        raise HTTPException(status_code=404, detail="Saved audio is empty")
    headers = {"Accept-Ranges": "bytes", "Content-Disposition": f'{"attachment" if download else "inline"}; filename="conversation-{current.request_id}.wav"'}
    range_header = request.headers.get("range")
    if range_header:
        import re
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
        if len(range_header) > 100 or not match or not any(match.groups()):
            return Response(status_code=416, headers={"Content-Range": f"bytes */{len(body)}"})
        left, right = match.groups()
        start = int(left) if left else max(0, len(body) - int(right))
        end = min(int(right), len(body)-1) if left and right else len(body)-1
        if start > end or start >= len(body):
            return Response(status_code=416, headers={"Content-Range": f"bytes */{len(body)}"})
        headers["Content-Range"] = f"bytes {start}-{end}/{len(body)}"
        return Response(body[start:end+1], status_code=206, media_type="audio/wav", headers=headers)
    return Response(body, media_type="audio/wav", headers=headers)


@router.get("/campaigns/{campaign_id}/export")
def export_campaign(campaign_id: str, db: Session = Depends(get_db)):
    return Response("\ufeff" + operation(recruitment_review.export_csv, db, campaign_id), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="recruitment-results.csv"'})


@webhook_router.post("/webhook")
async def webhook(request: Request, db: Session = Depends(get_db)):
    if len(settings.teleexpert_webhook_secret) < 32:
        raise HTTPException(status_code=503, detail="Recruitment webhook secret is not configured")
    event_id = request.headers.get("Webhook-Id", "")
    timestamp = request.headers.get("Webhook-Timestamp", "")
    signature = request.headers.get("Webhook-Signature", "")
    try:
        fresh = abs(int(time.time()) - int(timestamp)) <= 300
    except ValueError:
        fresh = False
    if not event_id or len(event_id) > 100 or not fresh:
        raise HTTPException(status_code=401, detail="Invalid webhook headers")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 256 * 1024:
            raise HTTPException(status_code=413, detail="Webhook exceeds the request limit")
        raw.extend(chunk)
    signed = event_id.encode() + b"." + timestamp.encode() + b"." + raw
    expected = "v1," + base64.b64encode(hmac.new(settings.teleexpert_webhook_secret.encode(), signed, hashlib.sha256).digest()).decode()
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    try:
        data = json.loads(raw)
        payload = data["data"]["call"]
        provider_id = payload["id"]
        status = payload["status"]
        if (data["id"] != event_id or data["type"] != f"call.{status}" or
                status not in {"completed", "failed", "cancelled"} or
                not isinstance(provider_id, str) or not service.PROVIDER_ID.fullmatch(provider_id)):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid terminal call event")
    payload_hash = hashlib.sha256(raw).hexdigest()
    existing = db.get(RecruitmentEvent, event_id)
    if existing is None:
        # Store only status/analysis needed for reconciliation, not raw audio,
        # phone details, transcript copies or arbitrary provider metadata.
        result = payload.get("result")
        safe = {key: payload.get(key) for key in ("id", "status", "assistant_id", "assistant_version", "updated_at")}
        safe["result"] = {"analysis": result.get("analysis")} if isinstance(result, dict) else {}
        db.add(RecruitmentEvent(event_id=event_id, provider_call_id=provider_id, payload=safe, payload_hash=payload_hash))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
        existing = db.get(RecruitmentEvent, event_id)
    if existing.payload_hash != payload_hash:
        raise HTTPException(status_code=409, detail="Webhook ID reused with different content")
    # Received events remain recoverable if the process stops between the inbox
    # commit and processing, including events arriving before POST acceptance.
    operation(service.drain_events, db)
    return {"status": "accepted", "event_id": event_id}


# All intelligence endpoints inherit company ownership, CSRF and no-store rules.
from datetime import datetime
from app.services import recruitment_intelligence as intelligence
from app.schemas.recruitment_intelligence import ReviewInput, FollowUpUpdate, CallbackScheduleInput, CandidateLinkInput
from app.core.company_access import is_admin, session_user


def intelligence_actor(request, db):
    return 'administrator' if is_admin(request.headers.get('authorization')) else session_user(request,db).username


@router.get('/campaigns/{campaign_id}/intelligence/overview')
def intelligence_overview(campaign_id: str, start: datetime | None=None, end: datetime | None=None,
                          source: str='', device: str='', db: Session=Depends(get_db)):
    return operation(intelligence.overview,db,campaign_id,start=start,end=end,source=source,device=device)


@router.get('/campaigns/{campaign_id}/intelligence/candidates')
def intelligence_candidates(campaign_id: str, offset: int=Query(0,ge=0),limit: int=Query(50,ge=1,le=200),
    search: str=Query('',max_length=255),outcome: str='',needs_review: bool=False,funnel: str='',
    start: datetime | None=None,end: datetime | None=None,source: str='',device: str='',db: Session=Depends(get_db)):
    return operation(intelligence.candidates,db,campaign_id,offset,limit,search,outcome,needs_review,funnel=funnel,start=start,end=end,source=source,device=device)


@router.post('/campaigns/{campaign_id}/intelligence/candidates/{lead_id}/link')
def intelligence_link(campaign_id: str,lead_id: str,data: CandidateLinkInput,request: Request,db: Session=Depends(get_db)):
    return operation(intelligence.link_candidate,db,campaign_id,lead_id,data,intelligence_actor(request,db))


@router.get('/campaigns/{campaign_id}/intelligence/review-queue')
def intelligence_review_queue(campaign_id: str,offset: int=Query(0,ge=0),limit: int=Query(50,ge=1,le=200),db: Session=Depends(get_db)):
    return operation(intelligence.review_queue,db,campaign_id,offset,limit)


@router.get('/calls/{request_id}/intelligence')
def intelligence_call(request_id: str,db: Session=Depends(get_db)):
    return operation(intelligence.review_view,db,request_id)


@router.post('/calls/{request_id}/intelligence/review')
def intelligence_review(request_id: str,data: ReviewInput,request: Request,db: Session=Depends(get_db)):
    return operation(intelligence.review,db,request_id,data,intelligence_actor(request,db))


@router.get('/campaigns/{campaign_id}/intelligence/follow-ups')
def intelligence_followups(campaign_id: str,offset: int=Query(0,ge=0),limit: int=Query(50,ge=1,le=200),
    status: str='',owner: str='',db: Session=Depends(get_db)):
    return operation(intelligence.followups,db,campaign_id,offset,limit,status,owner)


@router.put('/campaigns/{campaign_id}/intelligence/follow-ups/{task_id}')
def intelligence_followup_update(campaign_id: str,task_id: str,data: FollowUpUpdate,request: Request,db: Session=Depends(get_db)):
    return operation(intelligence.update_followup,db,campaign_id,task_id,data,intelligence_actor(request,db))


@router.post('/campaigns/{campaign_id}/intelligence/follow-ups/{task_id}/schedule-draft',status_code=201)
def intelligence_callback_draft(campaign_id: str,task_id: str,data: CallbackScheduleInput,request: Request,
    db: Session=Depends(get_db),client=Depends(provider_client)):
    return operation(intelligence.callback_draft,db,campaign_id,task_id,data,intelligence_actor(request,db),client)


@router.get('/campaigns/{campaign_id}/intelligence/summary')
def intelligence_summary(campaign_id: str,start: datetime | None=None,end: datetime | None=None,
                         source: str='',device: str='',db: Session=Depends(get_db)):
    report=operation(intelligence.overview,db,campaign_id,start=start,end=end,source=source,device=device)
    text='\n\n'.join(report['report_summary'])+'\n\nUpdated: '+report['generated_at']+'\n'
    return Response(text,media_type='text/plain',headers={'Content-Disposition':'attachment; filename="campaign-summary.txt"'})


@router.get('/campaigns/{campaign_id}/intelligence/export')
def intelligence_export(campaign_id: str,start: datetime | None=None,end: datetime | None=None,
                        source: str='',device: str='',db: Session=Depends(get_db)):
    import csv
    import io
    output=io.StringIO();writer=csv.writer(output)
    fields=['name','phone_number','contact_source','identity_status','interest','invitation_status','outcome','callback_request','do_not_contact','invitation_delivery','review_count','last_attempt_status','summary']
    writer.writerow(fields)
    profiles,_,_,_=operation(intelligence.cohort,db,campaign_id,start=start,end=end,source=source,device=device)
    for p in profiles:
        row={**p,**p['findings'],'summary':p['summary'],
             'last_attempt_status':(p['last_attempt'] or {}).get('status','')}
        writer.writerow([recruitment_review.safe_cell(row.get(f,'')) for f in fields])
    return Response('\ufeff'+output.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="recruitment-intelligence.csv"'})


@router.post('/calls/{request_id}/intelligence/refresh')
def intelligence_refresh_artifacts(request_id: str,db: Session=Depends(get_db)):
    return operation(intelligence.refresh_artifacts,db,request_id)


@router.get('/campaigns/{campaign_id}/intelligence/follow-ups/{task_id}/history')
def intelligence_followup_history(campaign_id: str,task_id: str,db: Session=Depends(get_db)):
    return operation(intelligence.followup_history,db,campaign_id,task_id)

# Training intelligence inherits workspace ownership, session/CSRF and no-store.
from datetime import datetime, timezone
from typing import Literal
from app.services import training_intelligence as training_reports


def training_filters(start: datetime|None=None,end: datetime|None=None,outcome:str='',device:str='',source:str='',processing:str='',needs_review:bool=False,
        identity:Literal['','confirmed','wrong_person','unknown']='',permission:Literal['','granted','declined','unknown']='',orientation:Literal['','yes','no','unknown']='',invitation:Literal['','completed','partial','not_offered','unknown']='',assistant_version:int|None=Query(None,ge=1),prompt_version:str='',
        duration_min:float|None=Query(None,ge=0,le=86400),duration_max:float|None=Query(None,ge=0,le=86400),transcript_status:Literal['','available','partial','unavailable','unknown']='',
        question_topic:str='',has_callback:bool|None=None,critical_violation:bool=False,min_quality:float|None=Query(None,ge=0,le=100),connection:Literal['','connected','unanswered','unknown']='',stage:Literal['','attempts','connected','identity_confirmed','permission_granted','orientation_attended','eligible_for_invitation','invitation_started','invitation_completed']='',count_unit:str=Query('attempts',pattern='^(attempts|recipients)$')):
    def naive(value):
        if value is None:return None
        if value.tzinfo is None:raise HTTPException(422,'Dates require an explicit time zone')
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    start,end=naive(start),naive(end)
    if start and end and start>=end:raise HTTPException(422,'End date must follow start date')
    if duration_min is not None and duration_max is not None and duration_min>duration_max:raise HTTPException(422,'Duration range is invalid')
    if question_topic and question_topic not in training_reports.TOPICS:raise HTTPException(422,'Unknown question topic')
    return dict(start=start,end=end,outcome=outcome,device=device,source=source,processing=processing,needs_review=needs_review,
        identity=identity,permission=permission,orientation=orientation,invitation=invitation,assistant_version=assistant_version,prompt_version=prompt_version,
        duration_min=duration_min,duration_max=duration_max,transcript_status=transcript_status,question_topic=question_topic,has_callback=has_callback,
        critical_violation=critical_violation,min_quality=min_quality,connection=connection,count_unit=count_unit,stage=stage)


@router.get('/campaigns/{campaign_id}/training/overview')
def training_overview(campaign_id:str,filters:dict=Depends(training_filters),db:Session=Depends(get_db)):
    return operation(training_reports.overview,db,campaign_id,**filters)


@router.get('/campaigns/{campaign_id}/training/calls')
def training_calls(campaign_id:str,offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=100),filters:dict=Depends(training_filters),db:Session=Depends(get_db)):
    return operation(training_reports.calls_page,db,campaign_id,offset,limit,**filters)


@router.get('/campaigns/{campaign_id}/training/calls/{request_id}')
def training_detail(campaign_id:str,request_id:str,db:Session=Depends(get_db)):
    return operation(training_reports.detail,db,campaign_id,request_id)


@router.post('/campaigns/{campaign_id}/training/calls/{request_id}/ai-report')
def training_ai_report(campaign_id:str,request_id:str,db:Session=Depends(get_db),client:TeleExpertClient=Depends(provider_client)):
    return operation(training_reports.ensure_ai_report,db,campaign_id,request_id,client)


@router.post('/campaigns/{campaign_id}/training/calls/{request_id}/reprocess')
def training_reprocess(campaign_id:str,request_id:str,regenerate:bool=False,retranscribe:bool=False,db:Session=Depends(get_db),client:TeleExpertClient=Depends(provider_client)):
    return operation(training_reports.reprocess,db,campaign_id,request_id,client,regenerate,retranscribe)


@router.get('/campaigns/{campaign_id}/training/summary')
def training_summary(campaign_id:str,filters:dict=Depends(training_filters),db:Session=Depends(get_db)):
    return operation(training_reports.summary,db,campaign_id,**filters)


@router.post('/campaigns/{campaign_id}/training/summary')
def training_summary_refresh(campaign_id:str,filters:dict=Depends(training_filters),db:Session=Depends(get_db)):
    return operation(training_reports.summary,db,campaign_id,refresh=True,**filters)


@router.get('/campaigns/{campaign_id}/training/export')
def training_export(campaign_id:str,format:str=Query('csv',pattern='^(csv|xlsx)$'),filters:dict=Depends(training_filters),db:Session=Depends(get_db)):
    import csv,io
    rows=operation(training_reports.cohort,db,campaign_id,**filters)
    headers=['Request ID','Recipient ID','Recipient','Created at UTC','Call status','Outcome','Identity','Orientation','Invitation','Availability','Summary','Processing','Revision','Critical violations']
    keys=['request_id','recipient_id','recipient','created_at','status','outcome','identity','orientation','invitation','availability','summary','processing','revision','critical_violations']
    # Spreadsheet formula injection protection, including untrusted recipient names.
    def safe(v):
        if isinstance(v,str)and v.lstrip().startswith(('=','+','-','@')):return "'"+v
        return v if v is not None else ''
    values=[[safe(training_reports.row_view(*r).get(k))for k in keys]for r in rows]
    if format=='xlsx':
        from openpyxl import Workbook
        stream=io.BytesIO();book=Workbook();sheet=book.active;sheet.title='Training calls';sheet.append(headers)
        for row in values:sheet.append(row)
        sheet.freeze_panes='A2';sheet.auto_filter.ref=sheet.dimensions;book.save(stream)
        body=stream.getvalue();media='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    else:
        stream=io.StringIO();writer=csv.writer(stream);writer.writerow(headers);writer.writerows(values)
        body=stream.getvalue().encode('utf-8-sig');media='text/csv'
    return Response(body,media_type=media,headers={'Content-Disposition':f'attachment; filename="training-analysis.{format}"','Cache-Control':'no-store'})

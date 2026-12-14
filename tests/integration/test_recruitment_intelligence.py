"""Pitch contracts, durable evidence and controlled follow-up workflows (no real calls)."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4
import pytest
from sqlalchemy import select, func
from app.models.recruitment import RecruitmentCall, RecruitmentLead, ScheduledRun, ScheduledContact
from app.models.recruitment_intelligence import RecruitmentAnalysisHead as Head, RecruitmentAnalysisRevision as Revision, RecruitmentFollowUp as FollowUp, RecruitmentReviewDecision as Decision, RecruitmentMembership as Membership
from app.schemas.recruitment_intelligence import PitchFindings, ReviewInput, FollowUpUpdate, CallbackScheduleInput
from app.services import recruitment_intelligence as intelligence
from tests.integration.test_recruitment_demo import setup, campaign_and_lead, dial, BASE, AUTH

pytestmark=pytest.mark.integration


def findings(**changes):
    return {**PitchFindings().model_dump(), 'outcome':'interested', 'identity_status':'confirmed','interest':'yes','invitation_status':'offered',
        'summary':'Identity confirmed; interested; invited to orientation.', 'recognition_uncertainties':[],
        'evidence':[{'field':'identity_status','quote':'Yes, I am the intended person.','turn_index':1},
                    {'field':'interest','quote':'Yes, I want to work in sales.','turn_index':3},
                    {'field':'invitation_status','quote':'Please come to orientation at our office tomorrow.','turn_index':4}], **changes}


def transcript(**changes):
    turns=[('assistant','Am I speaking to the intended person?'),('caller','Yes, I am the intended person.'),
           ('assistant','Are you interested in working in sales?'),('caller','Yes, I want to work in sales.'),
           ('assistant','Please come to orientation at our office tomorrow.'),('assistant','Do you have any questions?'),('caller','No more questions, thanks.')]
    return {'recruitment_runtime':{'active':True,'required_parts':['location','date'],'invitation_parts':['location','date']},'caller_transcript_source':'gemini_transcribe_postcall','turns':[{'role':role,'text':text,'offset_seconds':i*2} for i,(role,text) in enumerate(turns)],**changes}


def completed(setup,db,raw=None,cid=None,lead=None):
    client,provider,remote=setup
    if cid is None: cid,lead=campaign_and_lead(client)
    response,rid=dial(client,cid,lead);assert response.status_code==202,response.text
    provider.transcript=transcript()
    provider.complete(rid,raw if raw is not None else findings())
    response=client.post(BASE+f'/calls/{rid}/sync',headers=AUTH);assert response.status_code==200,response.text
    assert intelligence.process_jobs(db,remote)==1
    return cid,lead,rid


def test_future_schema_records_only_pitch_fields(setup):
    client,provider,_=setup;campaign_and_lead(client)
    schema=provider.definition['analysis_schema']
    assert set(schema['properties'])==set(PitchFindings.model_fields)|{'outcome','evidence','recognition_uncertainties'}
    assert not {'attendance_intent','work_preference','preferred_session','sentiment','age'} & set(schema['properties'])
    assert 'Wait for a new caller reply' in provider.definition['instructions']


def test_validated_evidence_profile_metrics_and_source(setup,db):
    cid,lead,rid=completed(setup,db)
    head=db.get(Head,rid);assert head.state=='validated'
    profile=intelligence.candidates(db,cid)['items'][0]
    assert profile['outcome']=='interested';assert profile['field_sources']['interest']==rid
    report=intelligence.overview(db,cid)
    assert report['funnel']=={'identity_confirmed':1,'interested':1,'invitation_delivered':1}
    assert report['answered']==0 and report['answer_rate']['unknown']==1
    assert report['mean_connected_seconds'] is None
    assert db.get(Membership,lead)
    client,_,_=setup
    export=client.get(BASE+f'/campaigns/{cid}/intelligence/export',headers=AUTH)
    assert export.status_code==200 and 'attendance_intent' not in export.text


@pytest.mark.parametrize('source',['conversation_fallback','mixed','unknown','unavailable'])
def test_recognition_source_requires_review(setup,db,source):
    client,provider,remote=setup;cid,lead=campaign_and_lead(client)
    _,rid=dial(client,cid,lead);provider.transcript=transcript(caller_transcript_source=source);provider.complete(rid,findings())
    client.post(BASE+f'/calls/{rid}/sync',headers=AUTH);intelligence.process_jobs(db,remote)
    assert db.get(Head,rid).state=='needs_review'
    assert intelligence.candidates(db,cid)['items'][0]['findings']['interest']=='unknown'


def test_missing_or_assistant_evidence_not_accepted():
    raw=findings(evidence=[{'field':'interest','quote':'Are you interested in working in sales?','turn_index':2}])
    snap=transcript();snap['source']=snap.pop('caller_transcript_source');snap['turns']=[{**t,'index':i} for i,t in enumerate(snap['turns'])]
    _,accepted,evidence,issues=intelligence.validate_findings(raw,snap)
    assert accepted['interest']=='unknown' and not evidence and issues


def test_amharic_identity_yes_is_not_interest():
    raw=findings(evidence=[{'field':'interest','quote':'አዎ','turn_index':1}])
    snap={'source':'gemini_transcribe_postcall','turns':[{'index':0,'role':'assistant','text':'ኤፍሬም ነህ?'},{'index':1,'role':'caller','text':'አዎ'}]}
    assert intelligence.validate_findings(raw,snap)[1]['interest']=='unknown'
    raw=findings(identity_status='confirmed',evidence=[{'field':'identity_status','quote':'አዎ','turn_index':1},{'field':'interest','quote':'አዎ','turn_index':3}])
    snap['turns'] += [{'index':2,'role':'assistant','text':'ሽይጭ ላይ የመስራት ፍላጎት አለህ?'},{'index':3,'role':'caller','text':'አዎ'}]
    assert intelligence.validate_findings(raw,snap)[1]['interest']=='yes'


def test_latest_unanswered_call_does_not_erase_interest(setup,db):
    cid,lead,rid=completed(setup,db)
    client,provider,remote=setup
    _,second=dial(client,cid,lead);value=provider.complete(second,None);value.update(status='failed',disposition='no_answer')
    client.post(BASE+f'/calls/{second}/sync',headers=AUTH);intelligence.process_jobs(db,remote)
    p=intelligence.candidates(db,cid)['items'][0]
    assert p['outcome']=='interested' and p['last_attempt']['request_id']==second and p['field_sources']['interest']==rid
    assert intelligence.overview(db,cid)['call_requests']==2


def test_review_version_audit_and_reanalysis_preserve_human(setup,db):
    cid,lead,rid=completed(setup,db,findings(recognition_uncertainties=['Unclear recognition']))
    data=ReviewInput(expected_version=1,findings=PitchFindings(identity_status='confirmed',interest='no'),reason='Listened to recording; caller declined.',recording_reviewed=True)
    result=intelligence.review(db,rid,data,'reviewer-one');assert result['effective']['interest']=='no' and result['human_override']
    with pytest.raises(Exception,match='Findings changed'): intelligence.review(db,rid,data,'reviewer-two')
    client,provider,remote=setup
    raw=findings(summary='New provider reanalysis')
    provider.complete(rid,raw);client.post(BASE+f'/calls/{rid}/sync',headers=AUTH);intelligence.process_jobs(db,remote)
    assert db.get(Head,rid).effective['interest']=='no' and db.get(Head,rid).state=='needs_review'
    assert db.scalar(select(func.count()).select_from(Decision))==1
    assert db.scalar(select(func.count()).select_from(Revision))==2


def test_duplicate_events_create_no_extra_revisions_or_tasks(setup,db):
    raw=findings(outcome='callback_requested',callback_request='Please call tomorrow afternoon.',evidence=findings()['evidence']+[{'field':'callback_request','quote':'Please call tomorrow afternoon.','turn_index':7}])
    client,provider,remote=setup;cid,lead=campaign_and_lead(client);_,rid=dial(client,cid,lead)
    provider.transcript=transcript();provider.transcript['turns'].append({'role':'caller','text':raw['callback_request']})
    provider.complete(rid,raw)
    for _ in range(3): client.post(BASE+f'/calls/{rid}/sync',headers=AUTH);intelligence.process_jobs(db,remote)
    assert db.scalar(select(func.count()).select_from(Revision))==1
    assert db.scalar(select(func.count()).select_from(FollowUp))==1
    task=db.scalar(select(FollowUp));assert task.kind=='callback'
    intelligence.update_followup(db,cid,task.id,FollowUpUpdate(expected_version=task.version,status='completed',reason='Completed callback handling.'),'reviewer')
    head=db.get(Head,rid)
    intelligence.review(db,rid,ReviewInput(expected_version=head.version,findings=PitchFindings.model_validate(head.effective),reason='Verified original callback wording.',recording_reviewed=True),'reviewer')
    assert db.scalar(select(func.count()).select_from(FollowUp))==1


def test_callback_draft_single_atomic_link_no_calls(setup,db):
    cid,lead,rid=completed(setup,db)
    head=db.get(Head,rid)
    value=PitchFindings.model_validate({**head.effective,'callback_request':'Tomorrow morning please'})
    intelligence.review(db,rid,ReviewInput(expected_version=head.version,findings=value,reason='Caller explicitly requested another call.',recording_reviewed=True),'operator')
    task=db.scalar(select(FollowUp).where(FollowUp.kind=='callback'))
    now=datetime.now(UTC)+timedelta(minutes=10)
    data=CallbackScheduleInput(expected_version=task.version,schedule={'start_at':now,'expires_at':now+timedelta(days=2),
        'timezone':'Africa/Addis_Ababa','window_start':'00:00','window_end':'23:59','weekdays':list(range(7)),
        'lead_ids':[lead],'gateway_id':'phone-a','gateway_group_id':'pool-a'})
    _,provider,remote=setup;before=provider.submissions
    first=intelligence.callback_draft(db,cid,task.id,data,'operator',remote)
    second=intelligence.callback_draft(db,cid,task.id,data,'operator',remote)
    assert first['id']==second['id'] and first['status']=='draft'
    assert first['options']['gateway_id']=='phone-a' and provider.submissions==before
    assert db.scalar(select(func.count()).select_from(ScheduledRun))==1
    # A later verified opt-out cancels the unsubmitted callback draft.
    head=db.get(Head,rid)
    intelligence.review(db,rid,ReviewInput(expected_version=head.version,findings=PitchFindings(do_not_contact=True),reason='Caller explicitly requested permanent opt-out.',recording_reviewed=True),'operator')
    assert db.get(RecruitmentLead,lead).do_not_contact
    assert db.get(ScheduledRun,first['id']).status=='cancelled'
    assert db.scalar(select(ScheduledContact)).status=='cancelled'


def test_wrong_person_interest_not_assigned():
    snap={'source':'gemini_transcribe_postcall','turns':[{'index':0,'role':'caller','text':'Wrong number, but I am interested in sales.'}]}
    raw=findings(identity_status='wrong_person',outcome='wrong_person',evidence=[{'field':'identity_status','quote':'Wrong number','turn_index':0},{'field':'interest','quote':'I am interested in sales.','turn_index':0}])
    _,accepted,_,issues=intelligence.validate_findings(raw,snap)
    assert accepted['identity_status']=='wrong_person' and accepted['interest']=='unknown' and issues


def test_failed_call_can_preserve_clear_findings(setup,db):
    client,provider,remote=setup;cid,lead=campaign_and_lead(client);_,rid=dial(client,cid,lead)
    provider.transcript=transcript();value=provider.complete(rid,findings());value['status']='failed'
    client.post(BASE+f'/calls/{rid}/sync',headers=AUTH);intelligence.process_jobs(db,remote)
    assert db.get(Head,rid).effective['interest']=='yes'
    assert intelligence.overview(db,cid)['quality']['technical_failures']==1


def test_company_scope_blocks_intelligence_and_reviews(setup,db):
    from app.models.employer import Employer
    client,_,_=setup;cid,lead,rid=completed(setup,db)
    other=Employer(company_id='other-company',name='Other company');db.add(other);db.commit()
    for path in [f'/campaigns/{cid}/intelligence/overview',f'/calls/{rid}/intelligence']:
        response=client.get('/api/workspaces/other-company/recruitment'+path,headers=AUTH)
        assert response.status_code==404
    response=client.put('/api/workspaces/other-company/recruitment/campaigns/'+cid+'/intelligence/follow-ups/nope',headers=AUTH,json={})
    assert response.status_code==404


def test_pagination_bulk_cohort_1500_and_no_automatic_phone_merge(setup,db):
    from app.models.recruitment import RecruitmentCampaign
    cid,lead=campaign_and_lead(setup[0])
    for i in range(1499):
        db.add(RecruitmentLead(lead_id='bulk_'+str(i),campaign_id=cid,name='Candidate '+str(i),phone_number='+2519'+str(i).zfill(8),contact_source='Pilot list',contact_permission=True))
    db.commit();intelligence.backfill(db)
    report=intelligence.overview(db,cid);assert report['candidate_count']==1500 and report['call_requests']==0
    page=intelligence.candidates(db,cid,offset=1450,limit=50);assert len(page['items'])==50 and page['total']==1500
    assert len({p['candidate_id'] for p in intelligence.candidates(db,cid,limit=2000)['items']})==1500


def test_missing_contract_cannot_be_marked_validated():
    claims,accepted,evidence,issues=intelligence.validate_findings({}, {'source':'gemini_transcribe_postcall','turns':[]})
    assert issues and accepted['interest']=='unknown'


@pytest.mark.parametrize('interest,expected,answer', [('yes','interested','አዎ ፍላጎት አለኝ'),('no','not_interested','አይ የመስራት ፍላጎት የለኝም')])
def test_amharic_interest_paths(interest,expected,answer):
    raw=findings(interest=interest,outcome=expected,invitation_status='unknown',evidence=[
        {'field':'identity_status','quote':'አዎ ነኝ','turn_index':1}, {'field':'interest','quote':answer,'turn_index':3}])
    snap={'source':'gemini_transcribe_postcall','turns':[{'index':0,'role':'assistant','text':'ኤፍሬም ነዎት?'},
        {'index':1,'role':'caller','text':'አዎ ነኝ'},{'index':2,'role':'assistant','text':'ሽይጭ ላይ የመስራት ፍላጎት አለዎት?'},{'index':3,'role':'caller','text':answer}]}
    _,accepted,_,issues=intelligence.validate_findings(raw,snap)
    assert not issues and intelligence.pitch_outcome(accepted)==expected


def test_recovery_after_expired_claim_and_repeated_backfill(setup,db):
    from app.models.recruitment_intelligence import RecruitmentAnalysisJob as Job
    client,provider,remote=setup;cid,lead=campaign_and_lead(client);_,rid=dial(client,cid,lead)
    provider.transcript=transcript();provider.complete(rid,findings())
    client.post(BASE+f'/calls/{rid}/sync',headers=AUTH)
    job=db.get(Job,rid);job.status='processing';job.lease_token='dead-process';job.lease_until=datetime.utcnow()-timedelta(seconds=5);db.commit()
    assert intelligence.process_jobs(db,remote)==1
    intelligence.backfill(db);intelligence.backfill(db)
    assert db.scalar(select(func.count()).select_from(Revision))==1
    assert db.scalar(select(func.count()).select_from(Membership))==1


def test_unavailable_artifact_retries_without_dialling(setup,db):
    from app.models.recruitment_intelligence import RecruitmentAnalysisJob as Job
    client,provider,remote=setup;cid,lead=campaign_and_lead(client);_,rid=dial(client,cid,lead)
    provider.complete(rid,findings());client.post(BASE+f'/calls/{rid}/sync',headers=AUTH);provider.artifact_status=404
    before=provider.submissions;intelligence.process_jobs(db,remote)
    assert db.get(Job,rid).status=='pending' and db.get(Head,rid).state=='needs_review'
    provider.artifact_status=200;provider.transcript=transcript();job=db.get(Job,rid);job.due_at=datetime.utcnow()-timedelta(seconds=1);db.commit()
    intelligence.process_jobs(db,remote)
    assert db.get(Head,rid).state=='validated' and provider.submissions==before


def test_artifact_exception_recovery_is_bounded_and_manual_refresh_is_possible(setup,db,monkeypatch):
    from app.models.recruitment_intelligence import RecruitmentAnalysisJob as Job
    cid,lead,rid=completed(setup,db)
    _,provider,remote=setup
    before=provider.submissions
    job=db.get(Job,rid);job.status='pending';job.attempts=7
    job.due_at=datetime.utcnow()-timedelta(seconds=1);db.commit()
    def fail(*_):raise RuntimeError('private provider diagnostic')
    from app.services import recruitment_review
    monkeypatch.setattr(recruitment_review,'transcript',fail)
    intelligence.process_jobs(db,remote)
    job=db.get(Job,rid);db.refresh(job)
    assert job.status=='failed' and job.attempts==8
    assert 'private provider' not in job.last_error
    assert intelligence.process_jobs(db,remote)==0 and provider.submissions==before
    intelligence.refresh_artifacts(db,rid)
    db.refresh(job)
    assert job.status=='pending' and job.attempts==0 and job.last_error is None


def test_filters_funnel_and_measured_execution_reconcile(setup,db):
    cid,lead,rid=completed(setup,db);client,provider,remote=setup
    value=provider.complete(rid,findings());value.update(duration_seconds=60.25,duration_measurement='measured')
    client.post(BASE+f'/calls/{rid}/sync',headers=AUTH)
    report=intelligence.overview(db,cid,device='phone-a')
    assert report['answered']==report['dialled']==1 and report['mean_connected_seconds']==60.25
    assert intelligence.candidates(db,cid,funnel='invitation_delivered')['total']==report['funnel']['invitation_delivered']
    assert intelligence.overview(db,cid,device='phone-other')['candidate_count']==0
    with pytest.raises(ValueError,match='offset'): intelligence.overview(db,cid,start=datetime(2020,1,1))


def test_different_company_shared_phone_not_merged_or_suppressed(setup,db):
    from app.models.employer import Employer
    from app.models.recruitment import RecruitmentCampaign
    cid,lead,rid=completed(setup,db)
    db.add(Employer(company_id='other',name='Other'));db.flush()
    other=RecruitmentCampaign(campaign_id='other-campaign',company_id='other',config={});db.add(other);db.flush()
    value=db.get(RecruitmentLead,lead)
    other_lead=RecruitmentLead(lead_id='other-lead',campaign_id=other.campaign_id,name='Shared number',phone_number=value.phone_number,contact_source='other list',contact_permission=True)
    db.add(other_lead);db.flush();intelligence.ensure_member(db,other_lead);db.commit()
    head=db.get(Head,rid);intelligence.review(db,rid,ReviewInput(expected_version=head.version,findings=PitchFindings(do_not_contact=True),reason='Verified explicit future opt-out request.',recording_reviewed=True),'reviewer')
    assert not db.get(RecruitmentLead,'other-lead').do_not_contact
    assert not intelligence.candidates(db,cid)['items'][0]['possible_duplicates']


def test_completed_schedule_updates_followup_and_keeps_audit(setup,db):
    from app.schemas.scheduling import ScheduleInput
    from app.services import recruitment_scheduling as scheduling
    cid,lead,rid=completed(setup,db);head=db.get(Head,rid)
    intelligence.review(db,rid,ReviewInput(expected_version=head.version,findings=PitchFindings(identity_status='confirmed',callback_request='Call tomorrow'),reason='Verified explicit callback in saved audio.',recording_reviewed=True),'reviewer')
    task=db.scalar(select(FollowUp).where(FollowUp.kind=='callback'))
    now=datetime.now(UTC)+timedelta(minutes=10)
    plan=ScheduleInput(start_at=now,expires_at=now+timedelta(days=2),lead_ids=[lead],window_start='00:00',window_end='23:59',weekdays=list(range(7)))
    result=intelligence.callback_draft(db,cid,task.id,CallbackScheduleInput(expected_version=task.version,schedule=plan),'reviewer',setup[2])
    run=db.get(ScheduledRun,result['id']);run.status='completed';db.scalar(select(ScheduledContact)).status='completed';db.commit()
    intelligence.reconcile_followups(db);db.refresh(task)
    assert task.status=='completed' and task.open_key is None


def test_future_call_result_does_not_store_legacy_default_fields(setup,db):
    cid,lead,rid=completed(setup,db)
    result=db.get(RecruitmentCall,rid).result
    assert set(result)==set(PitchFindings.model_fields)|{'outcome','evidence','recognition_uncertainties'}


def test_inconsistent_new_outcome_requires_review(setup,db):
    cid,lead,rid=completed(setup,db,findings(identity_status='unknown',outcome='interested'))
    assert db.get(Head,rid).state=='needs_review'
    assert db.get(Head,rid).effective['interest']=='unknown'


def test_wrong_person_path_and_uncited_absence_do_not_fabricate_invitation():
    raw=findings(identity_status='wrong_person',interest='unknown',outcome='wrong_person',invitation_status='not_offered',
        evidence=[{'field':'identity_status','quote':'አይ አይደለሁም','turn_index':1}])
    snap={'source':'gemini_transcribe_postcall','turns':[{'index':0,'role':'assistant','text':'ኤፍሬም ነዎት?'},{'index':1,'role':'caller','text':'አይ አይደለሁም'},
        {'index':2,'role':'assistant','text':'እሺ፣ የምደውለው ከ BeSingularity ነበር። ሌላ ጥያቄ አለዎት?'}]}
    _,accepted,_,issues=intelligence.validate_findings(raw,snap)
    assert accepted['identity_status']=='wrong_person' and accepted['invitation_status']=='unknown' and not issues


def test_refresh_evidence_is_read_only_and_replay_safe(setup,db):
    cid,lead,rid=completed(setup,db);client,provider,remote=setup
    before=provider.submissions
    result=client.post(BASE+f'/calls/{rid}/intelligence/refresh',headers=AUTH,json={})
    assert result.status_code==200
    intelligence.process_jobs(db,remote)
    assert db.scalar(select(func.count()).select_from(Revision))==1 and provider.submissions==before


def test_candidate_export_honors_same_cohort_filters(setup,db):
    cid,lead,rid=completed(setup,db);client,_,_=setup
    path=BASE+f'/campaigns/{cid}/intelligence/export'
    export=client.get(path+'?device=phone-other',headers=AUTH)
    assert export.status_code==200 and len(export.text.strip().splitlines())==1
    assert client.get(path+'?start=2026-12-11T00:00:00Z&end=2026-12-10T00:00:00Z',headers=AUTH).status_code==400


def test_upgrading_future_assistant_keeps_existing_call_snapshot(setup,db):
    from app.services import recruitment_service as service
    cid,lead,rid=completed(setup,db);old=dict(db.get(RecruitmentCall,rid).request_payload)
    campaign=service.campaign(db,cid);version=campaign.revision
    service.prepare_assistant(db,cid,setup[2],refresh_contract=True)
    assert service.campaign(db,cid).revision==version+1
    assert db.get(RecruitmentCall,rid).request_payload==old


def test_closed_callback_not_counted_as_outstanding_profile_action(setup,db):
    cid,lead,rid=completed(setup,db);head=db.get(Head,rid)
    value=PitchFindings.model_validate({**head.effective,'callback_request':'Tomorrow morning'})
    intelligence.review(db,rid,ReviewInput(expected_version=head.version,findings=value,reason='Explicit caller callback request reviewed.',recording_reviewed=True),'reviewer')
    task=db.scalar(select(FollowUp).where(FollowUp.kind=='callback'))
    assert intelligence.candidates(db,cid)['items'][0]['outcome']=='callback_requested'
    intelligence.update_followup(db,cid,task.id,FollowUpUpdate(expected_version=task.version,status='completed',reason='Callback handled and resolved.'),'reviewer')
    profile=intelligence.candidates(db,cid)['items'][0]
    assert profile['outcome']=='interested' and not profile['outstanding_actions']
    history=intelligence.followup_history(db,cid,task.id)['items']
    assert history[0]['after']['status']=='open' and history[-1]['after']['status']=='completed'
    assert history[-1]['actor']=='reviewer'
    from app.services import recruitment_service as service
    assert dict(service.workspace(db,cid)['intelligence_stats'])['Need review / follow-up']==0


def test_artifact_refresh_with_missing_speech_does_not_erase_earlier_accepted_findings(setup,db):
    cid,lead,rid=completed(setup,db);client,provider,remote=setup
    first=db.get(Head,rid).latest_revision_id
    intelligence.refresh_artifacts(db,rid);provider.artifact_status=404;intelligence.process_jobs(db,remote)
    head=db.get(Head,rid)
    assert head.state=='needs_review' and head.effective['interest']=='yes' and head.field_sources['interest']==first
    assert intelligence.candidates(db,cid)['items'][0]['outcome']=='interested'

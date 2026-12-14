"""Focused findings, trustworthy single/multi-call reports; simulated provider only."""
from copy import deepcopy
import pytest
from sqlalchemy import select
from app.schemas.recruitment import assistant_payload, RecruitmentConfig
from app.schemas.recruitment_intelligence import PitchResult
from app.services import recruitment_intelligence as service
from app.models.recruitment_intelligence import RecruitmentAnalysisHead as Head, RecruitmentFollowUp as FollowUp
from tests.integration.test_recruitment_demo import setup, campaign_and_lead, dial, AUTH, BASE
from tests.integration.test_recruitment_intelligence import completed, findings, transcript

pytestmark=pytest.mark.integration


def test_schema_excludes_removed_fields_and_preserves_distinct_exit_states():
    schema=assistant_payload(RecruitmentConfig())['definition']['analysis_schema']
    assert not {'unresolved_questions','work_preference','attendance_intent','preferred_session'} & schema['properties'].keys()
    assert set(schema['properties']['conversation_status']['enum'])=={'busy','permission_declined','stop_requested','unknown'}


@pytest.mark.parametrize('ending,quote',[('busy','I cannot talk now; I am busy.'),('permission_declined','No, do not explain the work.'),('stop_requested','Please end this call.')])
def test_current_exit_is_evidenced_and_does_not_set_permanent_suppression(ending,quote):
    raw={**PitchResult(outcome='incomplete').model_dump(),'outcome':ending,'conversation_status':ending,
         'evidence':[dict(field='conversation_status',quote=quote,turn_index=0)]}
    snap={'source':'gemini_transcribe_postcall','turns':[dict(index=0,role='caller',text=quote)]}
    claims,accepted,_,issues=service.validate_findings(raw,snap)
    assert not issues and accepted['conversation_status']==ending
    assert not accepted['do_not_contact']
    raw['evidence']=[]
    assert service.validate_findings(raw,snap)[3]


@pytest.mark.parametrize('runtime,expected',[
    ({},'unknown'),({'active':True,'required_parts':['location','date'],'invitation_parts':['location']},'partial'),
    ({'active':True,'required_parts':['location','date'],'invitation_parts':['location','date']},'complete'),
    ({'active':True,'required_parts':['location'],'invitation_parts':[]},'not_delivered')])
def test_delivery_uses_transport_and_keeps_independent_interest(runtime,expected):
    snap=transcript(recruitment_runtime=runtime)
    snap['source']=snap.pop('caller_transcript_source');snap['turns']=[{**t,'index':i} for i,t in enumerate(snap['turns'])]
    _,accepted,_,issues=service.validate_findings(findings(),snap)
    assert not issues and accepted['interest']=='yes'
    assert service.invitation_delivery(snap)==expected


def test_repeat_call_summary_does_not_double_count_candidates_or_erase_known_interest(setup,db):
    cid,lead,rid=completed(setup,db)
    client,provider,remote=setup
    _,second=dial(client,cid,lead)
    response=provider.complete(second,None);response.update(status='failed',disposition='no_answer')
    client.post(BASE+f'/calls/{second}/sync',headers=AUTH);service.process_jobs(db,remote)
    data=service.overview(db,cid)
    assert data['summary_counts']['attempted_contacts']==1
    assert data['summary_counts']['attempts']==2
    assert data['summary_counts']['interested']==1
    assert '2 call attempt(s)' in data['report_summary'][0]
    assert data['quality']['needs_review']>=1
    profile=service.candidates(db,cid)['items'][0]
    assert '2 call attempt(s)' in profile['summary'] and 'interested' in profile['summary']
    export=client.get(BASE+f'/campaigns/{cid}/intelligence/summary',headers=AUTH)
    assert export.status_code==200 and '2 call attempt(s)' in export.text
    assert client.get(BASE+f'/campaigns/{cid}/intelligence/summary').status_code==401


def test_historical_question_tasks_are_retired_without_losing_audit_or_dialling(setup,db):
    cid,lead,rid=completed(setup,db)
    task=FollowUp(id='old-question-task',campaign_id=cid,lead_id=lead,source_call_id=rid,
        kind='answer_question',description='Historical question',open_key='historical-question',status='open')
    db.add(task);db.commit();before=setup[1].executions
    assert not service.followups(db,cid)['items']
    service.backfill(db);db.refresh(task)
    assert task.status=='cancelled' and task.open_key is None
    assert setup[1].executions==before
    assert db.get(FollowUp,task.id).description=='Historical question'


def test_export_and_review_hide_removed_historical_fields(setup,db):
    cid,lead,rid=completed(setup,db)
    head=db.get(Head,rid)
    head.effective={**head.effective,'unresolved_questions':['Historical question'],'preferred_session':'second'}
    db.commit()
    view=service.review_view(db,rid)
    assert 'unresolved_questions' not in view['effective'] and 'preferred_session' not in view['effective']
    text=setup[0].get(BASE+f'/campaigns/{cid}/intelligence/export',headers=AUTH).text
    assert 'unresolved_questions' not in text and 'preferred_session' not in text


def test_empty_cohort_summary_makes_no_success_claims(setup,db):
    cid,_=campaign_and_lead(setup[0])
    report=service.overview(db,cid)
    assert report['summary_counts']['attempts']==0
    assert 'No call attempts' in report['report_summary'][0]
    assert report['funnel']['invitation_delivered']==0


def test_1500_contact_summary_uses_bounded_queries_without_dialling(setup,db):
    from sqlalchemy import event
    from app.models.recruitment import RecruitmentLead
    cid,_=campaign_and_lead(setup[0])
    db.add_all([RecruitmentLead(lead_id='bulk-'+str(i),campaign_id=cid,name='Synthetic '+str(i),
        phone_number='+251900'+str(100000+i),contact_source='Synthetic pilot list',contact_permission=True)
        for i in range(1499)])
    db.commit()
    queries=[]
    def record(*args): queries.append(1)
    event.listen(db.bind,'before_cursor_execute',record)
    try: data=service.overview(db,cid)
    finally: event.remove(db.bind,'before_cursor_execute',record)
    assert data['summary_counts']['contacts']==1500
    assert data['summary_counts']['attempts']==0
    assert len(queries)<20
    assert setup[1].executions==0

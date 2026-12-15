"""Cross-call acceptance scenarios. Synthetic records only; no outbound requests."""
from copy import deepcopy
from datetime import datetime
import pytest
from sqlalchemy import select
from app.models.training_intelligence import TrainingAnalysisRevision as Revision, TrainingAnalysisHead as Head, TrainingAnalyticsSnapshot as Snapshot
from app.services import training_intelligence as reports
from tests.integration.test_training_intelligence import ready, make_call, queue, data
from tests.integration.test_recruitment_demo import setup, AUTH, BASE

pytestmark = pytest.mark.integration


def edit(db, call, **changes):
    revision = db.get(Revision, db.get(Head, call.request_id).revision_id)
    a = deepcopy(revision.analysis)
    report = deepcopy(revision.report)
    for key, value in changes.items():
        if key == 'report': report.update(value)
        else: a[key] = value
    revision.analysis, revision.report = a, report
    db.commit()
    return revision


def test_wrong_person_is_connected_but_not_recipient_reach_or_component_failure(setup, db, data):
    a = ready(setup, db, data)
    b = ready(setup, db, data)
    edit(db, b, identity_status='wrong_person', outcome='wrong_person', report={'invitation_status':'not_offered'})
    report = reports.overview(db, a.campaign_id)
    assert report['metrics']['connected'] == 2
    assert report['metrics']['unique_recipients_reached'] == 1
    assert report['metrics']['eligible_invitation_opportunities'] == 1
    assert report['components']['room']['eligible'] == 1
    assert report['components']['room']['correct'] == 1
    assert list(report['funnel'].values()) == [2, 2, 1, 1, 1, 1, 1]
    stage = reports.overview(db, a.campaign_id, stage='identity_confirmed')
    assert stage['metrics']['attempts'] == 1
    assert reports.calls_page(db, a.campaign_id, stage='identity_confirmed')['total'] == 1


def test_ever_reached_recipient_survives_later_wrong_person_attempt(setup, db, data):
    call = ready(setup, db, data)
    later = ready(setup, db, data)
    edit(db, later, identity_status='wrong_person', outcome='wrong_person', report={'invitation_status':'not_offered'})
    report = reports.overview(db, call.campaign_id)
    assert report['metrics']['attempts'] == 2
    assert report['metrics']['unique_recipients'] == report['metrics']['unique_recipients_reached'] == 1
    assert report['metrics']['recipient_reach_rate']['value'] == 1
    assert report['metrics']['unique_complete_invitations'] == 1


def test_semantic_location_rollup_deduplicates_segments_and_counts_people(setup, db, data):
    call = ready(setup, db, data)
    revision = db.get(Revision, db.get(Head, call.request_id).revision_id)
    a = deepcopy(revision.analysis)
    def question(topic, index):
        return {'id':f'q{index}', 'topic':topic,'turn_index':index,'quote':'ቦታው የት ነው?', 'english_meaning':'Where is the training venue?', 'status':'information_unavailable','repeat_reason':'unknown'}
    a['intelligence']['questions'] = [question('location',0),question('location',0),question('building_room',1)]
    revision.analysis = a; db.commit()
    report = reports.overview(db, call.campaign_id)
    topic = report['topics'][0]
    assert topic['topic']=='location' and topic['questions']==2
    assert topic['calls']==topic['unique_recipients']==topic['unresolved_calls']==1
    assert topic['unresolved']==2
    assert topic['resolution_rate']['value']==0
    assert reports.calls_page(db,call.campaign_id,question_topic='location')['total']==1


def test_zero_denominators_and_low_coverage_do_not_invent_failures(setup, db, data):
    _, _, remote = setup
    call = make_call(db, remote, data, status='failed')
    report = reports.overview(db,call.campaign_id)
    assert report['metrics']['attempts']==1 and report['metrics']['analyzed']==0
    assert report['metrics']['invitation_completion_rate']['value'] is None
    assert report['metrics']['unique_recipients_reached']==0
    assert report['conversation_outcomes']=={}
    assert report['telephony_outcomes']=={'connection_failure':1}
    assert reports.summary(db,call.campaign_id,refresh=True)['state']=='not_generated'


def test_reporting_day_is_addis_ababa_and_filters_use_same_scope(setup, db, data):
    call = ready(setup,db,data)
    call.created_at=datetime(2026,12,15,22,0);db.commit()
    report=reports.overview(db,call.campaign_id,start=datetime(2026,12,15,21),end=datetime(2026,12,16,21))
    assert report['trends'][0]['date']=='2026-12-16'
    assert report['trends'][0]['connected']==1
    assert reports.overview(db,call.campaign_id,end=datetime(2026,12,15,21))['metrics']['attempts']==0


def test_rare_privacy_and_component_issues_reach_model_with_validated_refs(setup,db,data):
    call=ready(setup,db,data)
    revision=edit(db,call)
    r=deepcopy(revision.report)
    r['quality']['critical_violations']=[{'kind':'privacy','quote':'synthetic','turn_index':0}]
    r['components'][0]['status']='missing';r['components'][0]['content_status']='missing';r['invitation_status']='partial'
    revision.report=r;db.commit()
    snap=reports.summary(db,call.campaign_id,refresh=True)
    payload=db.get(Snapshot,snap['id']).payload
    assert any(e['kind']=='critical' for e in payload['examples'] if 'kind' in e)
    assert payload['metric_catalog']['critical.privacy']==1
    assert payload['metric_catalog']['component.training_type.affected_calls']==1
    assert all('request_id' not in e and 'quote' not in e for e in payload['examples'])
    assert all('call_ids' not in t and 'trends' not in t for t in payload['topics'])
    assert 'Synthetic recipient' not in str(payload['examples'])


class ConciseAI:
    name='synthetic'
    model='test'
    def complete_json(self, **kwargs):
        return {'executive_summary':'The analyzed conversations contain validated training invitations. No recurring concern is supported by this limited evidence.', 'findings':[], 'recommendations':[]}


def test_stale_summary_preserved_same_scope_and_refresh_deduplicated(setup,db,data):
    call=ready(setup,db,data)
    old=reports.summary(db,call.campaign_id,refresh=True)
    assert reports.process_summaries(db,ConciseAI())==1
    ready(setup,db,data)
    fresh=reports.summary(db,call.campaign_id)
    assert fresh['stale'] and fresh['narrative']
    assert fresh['summary_metrics']['attempts']==1 and fresh['metrics']['attempts']==2
    assert fresh['state']=='not_generated'  # no model call for every new call
    assert reports.summary(db,call.campaign_id,outcome='wrong_person')['narrative'] is None
    for _ in range(2): reports.summary(db,call.campaign_id,refresh=True)
    assert reports.process_summaries(db,ConciseAI())==1
    assert reports.summary(db,call.campaign_id)['stale'] is False
    assert reports.summary(db,call.campaign_id)['state']=='ready'
    assert reports.process_summaries(db,ConciseAI())==0


def test_strict_narrative_rejects_missing_call_evidence_and_excessive_summary(setup,db,data):
    call=ready(setup,db,data)
    snap=reports.summary(db,call.campaign_id)
    payload=db.get(Snapshot,snap['id']).payload
    report=ConciseAI().complete_json()
    report['findings']=[{'topic':'Invented','observation':'Unsupported.', 'metric_refs':['attempts'],'evidence_refs':[]}]
    with pytest.raises(ValueError): reports.validate_narrative(report,payload)
    report=ConciseAI().complete_json();report['executive_summary']='Word '*121
    with pytest.raises(ValueError): reports.validate_narrative(report,payload)


def test_analysis_correction_queues_new_snapshot_once_and_failures_keep_previous(setup, db, data):
    from datetime import timedelta
    call=ready(setup,db,data)
    reports.summary(db,call.campaign_id,refresh=True)
    reports.process_summaries(db,ConciseAI())
    head=db.get(Head,call.request_id);old=db.get(Revision,head.revision_id)
    corrected=Revision(id='corrected-source',request_id=call.request_id,fingerprint='corrected-fingerprint',transcript=old.transcript,analysis=old.analysis,report=old.report,provenance=old.provenance)
    db.add(corrected);db.flush();head.revision_id=corrected.id;db.commit()
    assert reports.summary(db,call.campaign_id)['state']=='pending'
    class Unavailable:
        def complete_json(self,**kwargs):raise RuntimeError('synthetic provider unavailable')
    for n in range(3):reports.process_summaries(db,Unavailable(),now=reports.utcnow()+timedelta(minutes=n*10))
    failed=reports.summary(db,call.campaign_id)
    assert failed['state']=='failed' and failed['stale'] and failed['narrative']
    assert reports.summary(db,call.campaign_id)['state']=='failed' # no endless auto retry


def test_meaningful_batch_refresh_does_not_repeat_for_ready_snapshot(setup,db,data):
    call=ready(setup,db,data);reports.summary(db,call.campaign_id,refresh=True);reports.process_summaries(db,ConciseAI())
    for _ in range(10):ready(setup,db,data)
    assert reports.summary(db,call.campaign_id)['state']=='pending'
    assert reports.process_summaries(db,ConciseAI())==1
    for _ in range(2):assert reports.summary(db,call.campaign_id)['state']=='ready'
    assert reports.process_summaries(db,ConciseAI())==0


def test_critical_incident_refreshes_even_below_batch_threshold(setup,db,data):
    call=ready(setup,db,data);reports.summary(db,call.campaign_id,refresh=True);reports.process_summaries(db,ConciseAI())
    other=ready(setup,db,data);revision=edit(db,other)
    report=deepcopy(revision.report);report['quality']['critical_violations']=[{'kind':'privacy','quote':'synthetic','turn_index':0}];revision.report=report;db.commit()
    assert reports.summary(db,call.campaign_id)['state']=='pending'


def test_evidence_cannot_be_supported_by_unrelated_metric(setup,db,data):
    call=ready(setup,db,data);revision=edit(db,call)
    report=deepcopy(revision.report);report['quality']['critical_violations']=[{'kind':'privacy','quote':'synthetic','turn_index':0}];revision.report=report;db.commit()
    result=reports.summary(db,call.campaign_id);payload=db.get(Snapshot,result['id']).payload
    narrative=ConciseAI().complete_json();narrative['findings']=[{'topic':'Privacy','observation':'Review the validated incident.','metric_refs':['attempts'],'evidence_refs':['critical:privacy:0']}]
    with pytest.raises(ValueError,match='matching'):reports.validate_narrative(narrative,payload)


def test_real_synthetic_component_omissions_are_distinct_from_delivery_uncertainty(setup,db):
    import json
    from pathlib import Path
    fixture=next(row for row in json.loads(Path('tests/fixtures/training_business_generated_v2.json').read_text()) if row['name']=='partial_invitation')
    call=ready(setup,db,fixture);report=reports.overview(db,call.campaign_id)
    assert set(report['component_calls'])=={'start_time','room'}
    assert report['metrics']['eligible_invitation_opportunities']==1
    payload=db.get(Snapshot,reports.summary(db,call.campaign_id)['id']).payload
    assert payload['metric_catalog']['component.room.affected_calls']==1
    assert any(e.get('content_status')=='missing' for e in payload['examples'])


def test_pilot_sized_cohort_keeps_model_input_bounded_and_deduplicates(setup,db,data):
    """Fifteen hundred synthetic attempts, one recipient, no model/network call."""
    import json
    from time import perf_counter
    from sqlalchemy import insert
    from app.models.recruitment import RecruitmentCall as Call
    seed=ready(setup,db,data)
    source=db.get(Revision,db.get(Head,seed.request_id).revision_id)
    values={column.name:getattr(seed,column.name) for column in Call.__table__.columns}
    revisions=[];calls=[];heads=[]
    for index in range(1499):
        request_id='pilot-'+str(index)
        calls.append({**values,'request_id':request_id,'provider_call_id':request_id})
        revisions.append({'id':request_id,'request_id':request_id,'fingerprint':request_id,'transcript':source.transcript,'analysis':source.analysis,'report':source.report,'provenance':source.provenance})
        heads.append({'request_id':request_id,'revision_id':request_id})
    db.execute(insert(Call),calls);db.execute(insert(Revision),revisions);db.execute(insert(Head),heads);db.commit()
    start=perf_counter();report=reports.overview(db,seed.campaign_id);elapsed=perf_counter()-start
    assert report['metrics']['attempts']==1500
    assert report['metrics']['unique_recipients_reached']==1
    assert report['metrics']['unique_complete_invitations']==1
    snapshot=reports.summary(db,seed.campaign_id)
    payload=db.get(Snapshot,snapshot['id']).payload
    encoded=json.dumps({k:payload[k] for k in ('metrics','metric_catalog','topics','concerns','critical_violations','components','quality','examples','limitations')})
    assert len(encoded.encode())<64000
    assert len(payload['source_revisions'])==1500
    assert 'transcript' not in encoded and 'Synthetic recipient' not in encoded
    print(f'PILOT_EVIDENCE attempts=1500 aggregate_seconds={elapsed:.3f} model_context_bytes={len(encoded.encode())}')


def test_wrong_person_outcome_does_not_authorize_privacy_finding(setup,db,data):
    call=ready(setup,db,data);edit(db,call,identity_status='wrong_person',outcome='wrong_person',report={'invitation_status':'not_offered'})
    payload=db.get(Snapshot,reports.summary(db,call.campaign_id)['id']).payload
    narrative=ConciseAI().complete_json();narrative['executive_summary']='Training details were disclosed after identity denial, creating a privacy incident.'
    with pytest.raises(ValueError,match='Privacy claims'):reports.validate_narrative(narrative,payload)


def test_critical_incident_cannot_be_hidden_by_positive_summary(setup,db,data):
    call=ready(setup,db,data);revision=edit(db,call)
    report=deepcopy(revision.report);report['quality']['critical_violations']=[{'kind':'wrong_person_invitation','quote':'synthetic','turn_index':0}];revision.report=report;db.commit()
    payload=db.get(Snapshot,reports.summary(db,call.campaign_id)['id']).payload
    with pytest.raises(ValueError,match='Material critical'):reports.validate_narrative(ConciseAI().complete_json(),payload)


def test_unanswered_telephony_is_separate_and_filterable_without_analysis(setup,db,data):
    call=make_call(db,setup[2],data,status='no_answer')
    report=reports.overview(db,call.campaign_id)
    assert report['telephony_outcomes']=={'no_answer':1}
    assert report['conversation_outcomes']=={}
    assert report['metrics']['unanswered']==1
    assert reports.calls_page(db,call.campaign_id,connection='unanswered')['total']==1



def test_default_filters_have_canonical_snapshot_scope(setup,db,data):
    call=ready(setup,db,data)
    a=reports.summary(db,call.campaign_id)
    b=reports.summary(db,call.campaign_id,start=None,end=None,outcome='',processing='',needs_review=False,critical_violation=False,count_unit='attempts',stage='',has_callback=None)
    assert a['id']==b['id']
    c=reports.summary(db,call.campaign_id,has_callback=False)
    assert a['id']!=c['id']



def test_summary_does_not_infer_intent_from_a_privacy_incident():
    payload={'metrics':{},'examples':[]}
    value=ConciseAI().complete_json();value['executive_summary']='Training information was inadvertently disclosed.'
    with pytest.raises(ValueError,match='infer intent'):reports.validate_narrative(value,payload)

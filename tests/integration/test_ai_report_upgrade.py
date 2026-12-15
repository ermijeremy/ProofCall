"""One selected call can request an AI report without dialing or batch work."""
import pytest
from app.services import training_intelligence as reports
from app.models.training_intelligence import TrainingAnalysisJob as Job
from tests.integration.test_training_intelligence import ready,setup,data,AUTH,BASE  # noqa: F401
pytestmark=pytest.mark.integration


def test_selected_call_upgrade_is_deduplicated_and_preserves_prior_revision(setup,db,data):
    call=ready(setup,db,data)
    previous=reports.detail(db,call.campaign_id,call.request_id)['revision']
    first=reports.ensure_ai_report(db,call.campaign_id,call.request_id,setup[2])
    assert first['queued'] and first['telephone_calls_created']==0
    job=db.get(Job,call.request_id);generation=job.generation
    second=reports.ensure_ai_report(db,call.campaign_id,call.request_id,setup[2])
    assert not second['queued'] and second['status']=='pending'
    assert db.get(Job,call.request_id).generation==generation
    assert reports.detail(db,call.campaign_id,call.request_id)['revision']==previous
    assert setup[1].executions==setup[1].submissions==0


def test_failed_upgrade_does_not_retry_on_every_view(setup,db,data):
    call=ready(setup,db,data)
    reports.ensure_ai_report(db,call.campaign_id,call.request_id,setup[2])
    job=db.get(Job,call.request_id);job.status='failed';db.commit()
    assert reports.ensure_ai_report(db,call.campaign_id,call.request_id,setup[2])['status']=='failed'


def test_upgrade_endpoint_requires_existing_operator_authorization(setup,db,data):
    call=ready(setup,db,data)
    root=BASE+'/campaigns/'+call.campaign_id+'/training/calls/'+call.request_id+'/ai-report'
    assert setup[0].post(root,json={}).status_code==401
    assert setup[0].post(root,headers=AUTH,json={}).status_code==200

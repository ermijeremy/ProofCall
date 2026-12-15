"""Bounded recovery of transient post-call analysis, never outbound calls."""
from copy import deepcopy
from datetime import timedelta
import pytest
from app.services import training_intelligence as reports
from app.models.training_intelligence import TrainingAnalysisJob as Job, TrainingAnalysisHead as Head
from tests.integration.test_training_intelligence import make_call, attach, queue, data
from tests.integration.test_recruitment_demo import setup, AUTH, BASE

pytestmark=pytest.mark.integration


def failed_call(setup,db,data,category='transient_provider',attempts=1):
    _,provider,remote=setup
    call=make_call(db,remote,data)
    attach(provider,call,data)
    provider.calls[call.provider_call_id].update(result={'analysis_error':'analysis provider temporarily unavailable'},analysis_processing={'state':'failed','recoverable':True,'failure_category':category,'attempts':attempts})
    queue(db,call,{**data,'analysis':None})
    return call


def test_transient_recovery_reuses_retained_call_once_without_dialing(setup,db,data,monkeypatch):
    call=failed_call(setup,db,data);_,provider,remote=setup;attempts=[]
    def recover(call_id):
        attempts.append(call_id)
        provider.calls[call_id].update(result={'analysis':deepcopy(data['analysis'])},analysis_processing={'state':'completed','attempts':2})
        return provider.calls[call_id]
    monkeypatch.setattr(remote,'retry_analysis',recover)
    assert reports.process_jobs(db,remote)==1
    assert attempts==[call.provider_call_id]
    assert db.get(Head,call.request_id)
    assert db.get(Job,call.request_id).status=='done'
    assert reports.process_jobs(db,remote)==0
    assert provider.executions==provider.submissions==0


@pytest.mark.parametrize('category,attempts',[('invalid_output',1),('credential_rejected',1),('transient_provider',3),('insufficient_evidence',1)])
def test_nontransient_or_exhausted_failures_are_not_automatically_reprocessed(setup,db,data,monkeypatch,category,attempts):
    call=failed_call(setup,db,data,category,attempts)
    def forbidden(_):raise AssertionError('Must not retry this category')
    monkeypatch.setattr(setup[2],'retry_analysis',forbidden)
    assert reports.process_jobs(db,setup[2])==0
    assert db.get(Job,call.request_id).status=='failed'
    assert not db.get(Head,call.request_id)
    assert setup[1].executions==setup[1].submissions==0


def test_transient_recovery_waits_for_durable_backoff_then_can_succeed(setup,db,data,monkeypatch):
    call=failed_call(setup,db,data);_,provider,remote=setup;count=0
    def recover(call_id):
        nonlocal count;count+=1
        if count==1:provider.calls[call_id]['analysis_processing']['attempts']=2
        else:provider.calls[call_id].update(result={'analysis':deepcopy(data['analysis'])},analysis_processing={'state':'completed','attempts':3})
        return provider.calls[call_id]
    monkeypatch.setattr(remote,'retry_analysis',recover)
    now=reports.utcnow()
    assert reports.process_jobs(db,remote,now=now)==0
    assert db.get(Job,call.request_id).status=='pending'
    assert reports.process_jobs(db,remote,now=now)==0
    assert count==1
    assert reports.process_jobs(db,remote,now=now+timedelta(seconds=61))==1
    assert count==2
    assert provider.executions==provider.submissions==0


def test_recovery_cannot_replace_evidence_with_another_calls_result(setup,db,data,monkeypatch):
    call=failed_call(setup,db,data)
    monkeypatch.setattr(setup[2],'retry_analysis',lambda _: {'id':'another-call','result':{'analysis':data['analysis']}})
    assert reports.process_jobs(db,setup[2])==0
    assert not db.get(Head,call.request_id)
    assert 'another call' in db.get(Job,call.request_id).last_error

"""Durable campaign execution uses simulated carrier/provider calls only."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.recruitment import RecruitmentCampaign, RecruitmentCall, ScheduledRun, ScheduledContact, ScheduledAttempt
from app.schemas.scheduling import ScheduleInput
from app.services import recruitment_scheduling as schedules
from tests.integration.test_recruitment_demo import setup, AUTH, BASE, campaign_and_lead, analysis

pytestmark = pytest.mark.integration


def plan(now, ids, **changes):
    return ScheduleInput(start_at=now, expires_at=now+timedelta(days=7), timezone='UTC',
        window_start='00:00', window_end='23:59', weekdays=list(range(7)),
        lead_ids=ids, **changes)


def create(setup, db, monkeypatch, contacts=2, concurrent=1):
    client, provider, remote = setup
    monkeypatch.setattr(settings, 'recruitment_scheduled_calls_enabled', True)
    cid, lead = campaign_and_lead(client)
    campaign = db.get(RecruitmentCampaign, cid)
    campaign.config = {**campaign.config, 'training_date': '2099-12-15', 'training_calendar': 'gregorian'}
    db.commit()
    ids = [lead]
    for index in range(1, contacts):
        ids.append(client.post(BASE + f'/campaigns/{cid}/leads', headers=AUTH, json={
            'name': f'Contact {index}', 'phone_number': f'+251900{index+10:06}',
            'contact_permission': True, 'contact_source': 'Permitted pilot list'}).json()['lead_id'])
    provider.gateways += [{'id': 'phone-b', 'name': 'Phone B', 'status': 'idle', 'group_id': 'pool-a'}]
    now = (schedules.utcnow()+timedelta(minutes=1)).replace(microsecond=0)
    if now.hour == 23 and now.minute == 59:
        now = (now+timedelta(minutes=1)).replace(second=0)
    run_data = schedules.create_run(db, cid, plan(now, ids, max_concurrent=concurrent), remote, now)
    run = db.get(ScheduledRun, run_data['id'])
    schedules.change_run(db, run, 'activate', run.revision, remote, now)
    return client, provider, remote, run, now, ids


def test_sequential_calls_survive_tick_and_reuse_next_slot(setup, db, monkeypatch):
    client, provider, remote, run, now, ids = create(setup, db, monkeypatch)
    assert [job['lead_id'] for job in schedules.jobs_view(db,run)['jobs']]==ids
    assert schedules.tick(db, remote, now) == 1
    assert db.scalar(select(RecruitmentCall)).lead_id==ids[0]
    assert schedules.tick(db, remote, now+timedelta(seconds=5)) == 0
    first = next(iter(provider.calls))
    provider.complete(first.removeprefix('proofcall-recruitment:'), analysis())
    assert schedules.tick(db, remote, now+timedelta(seconds=10)) == 1
    assert provider.executions == 2
    assert len(list(db.scalars(select(ScheduledAttempt)))) == 2


def test_two_devices_dispatch_in_parallel_and_third_waits(setup, db, monkeypatch):
    client, provider, remote, run, now, ids = create(setup, db, monkeypatch, contacts=3, concurrent=3)
    assert schedules.tick(db, remote, now) == 2
    assert {b['gateway_id'] for b in provider.bodies.values()} == {'phone-a', 'phone-b'}
    assert schedules.tick(db, remote, now+timedelta(seconds=5)) == 0
    assert provider.executions == 2


def test_before_start_pause_and_cancel_never_dispatch(setup, db, monkeypatch):
    client, provider, remote, run, now, ids = create(setup, db, monkeypatch)
    assert schedules.tick(db, remote, now-timedelta(seconds=1)) == 0
    schedules.change_run(db, run, 'pause', run.revision, remote, now)
    assert schedules.tick(db, remote, now) == 0
    schedules.change_run(db, run, 'cancel', run.revision, remote, now)
    assert schedules.tick(db, remote, now+timedelta(seconds=5)) == 0
    assert provider.executions == 0
    assert set(schedules.run_view(db, run)['counts']) == {'cancelled'}


def test_provider_lost_acceptance_recovers_original_request_without_redial(setup, db, monkeypatch):
    client, provider, remote, run, now, ids = create(setup, db, monkeypatch, contacts=1)
    provider.lose_response = True
    assert schedules.tick(db, remote, now) == 1
    assert provider.executions == 1
    job = db.scalar(select(ScheduledContact))
    call = db.get(RecruitmentCall, job.current_request_id)
    # Expire the job lease; direct recovery accepts a submission_unknown intention.
    assert schedules.tick(db, remote, now+timedelta(minutes=3)) == 0
    assert provider.executions == 1 and provider.submissions == 2
    assert job.current_request_id == call.request_id
    assert job.status == 'accepted'


def test_disabled_activation_and_wrong_owner_are_rejected(setup, db, monkeypatch):
    client, provider, remote = setup
    cid, lead = campaign_and_lead(client)
    now = schedules.utcnow()+timedelta(minutes=10)
    payload = plan(now, [lead]).model_dump(mode='json')
    draft = client.post(BASE+f'/campaigns/{cid}/schedule-runs', headers=AUTH, json=payload)
    assert draft.status_code == 201, draft.text
    rid = draft.json()['id']
    monkeypatch.setattr(settings, 'recruitment_scheduled_calls_enabled', False)
    r = client.post(BASE+f'/schedule-runs/{rid}/action', headers=AUTH,
        json={'action':'activate','expected_revision':1,'confirmed':True})
    assert r.status_code == 409
    company = client.post('/api/company-workspaces',headers=AUTH,
        json={'name':'Other','username':'other.schedule'}).json()['company_id']
    other = '/api/workspaces/'+company+'/recruitment'
    assert client.get(other+f'/schedule-runs/{rid}/jobs',headers=AUTH).status_code == 404
    assert client.get(other+'/schedule-runs',headers=AUTH).json()['runs'] == []
    assert provider.executions == 0


def test_timezone_dst_rejection_and_normalization():
    assert schedules.to_utc(datetime(2027,1,2,9), 'Africa/Addis_Ababa') == datetime(2027,1,2,6)
    with pytest.raises(ValueError, match='ambiguous|nonexistent'):
        schedules.to_utc(datetime(2027,11,7,1,30), 'America/New_York')
    with pytest.raises(ValueError):
        schedules.to_utc(datetime(2027,3,14,2,30), 'America/New_York')


def test_offline_device_waits_then_recovers(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch, contacts=1)
    for device in provider.gateways: device['status'] = 'offline'
    assert schedules.tick(db, remote, now) == 0
    assert db.scalar(select(ScheduledContact)).status == 'pending'
    provider.gateways[0]['status'] = 'idle'
    assert schedules.tick(db, remote, now+timedelta(seconds=5)) == 1


def test_opt_out_after_approval_suppresses_before_dial(setup, db, monkeypatch):
    from app.models.recruitment import RecruitmentLead
    _, provider, remote, run, now, ids = create(setup, db, monkeypatch, contacts=1)
    db.get(RecruitmentLead, ids[0]).do_not_contact = True; db.commit()
    assert schedules.tick(db, remote, now) == 0
    assert schedules.run_view(db, run)['counts'] == {'suppressed': 1}
    assert provider.executions == 0


def test_expired_contacts_never_dial(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch)
    assert schedules.tick(db, remote, now+timedelta(days=8)) == 0
    assert schedules.run_view(db, run)['counts'] == {'expired': 2}


def test_disabled_worker_still_reconciles_accepted_calls(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch)
    schedules.tick(db, remote, now)
    rid = db.scalar(select(ScheduledContact).where(ScheduledContact.current_request_id.is_not(None))).current_request_id
    provider.complete(rid, analysis())
    monkeypatch.setattr(settings, 'recruitment_scheduled_calls_enabled', False)
    assert schedules.tick(db, remote, now+timedelta(seconds=5)) == 0
    assert schedules.run_view(db, run)['counts'] == {'completed': 1, 'pending': 1}
    assert provider.executions == 1


def test_global_worker_lease_prevents_another_dispatcher(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch)
    owner = schedules.acquire_worker(db, now)
    assert owner and schedules.acquire_worker(db, now) is None
    assert schedules.tick(db, remote, now+timedelta(seconds=5)) == 0
    assert provider.executions == 0
    assert schedules.tick(db, remote, now+timedelta(seconds=100)) == 1
    assert not schedules.renew_worker(db, owner, now+timedelta(seconds=101))


def test_busy_retry_waits_and_uses_a_new_attempt_only_after_known_failure(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch, contacts=1)
    run.options = {**run.options, 'max_attempts': 2, 'retry_minutes': 30}; db.commit()
    schedules.tick(db, remote, now)
    first = next(iter(provider.calls.values())); first.update(status='failed', error='busy')
    assert schedules.tick(db, remote, now+timedelta(seconds=5)) == 0
    assert db.scalar(select(ScheduledContact)).status == 'retry_wait'
    assert schedules.tick(db, remote, now+timedelta(minutes=29)) == 0
    assert schedules.tick(db, remote, now+timedelta(minutes=31)) == 1
    assert provider.executions == 2
    assert len(list(db.scalars(select(ScheduledAttempt)))) == 2


def test_connected_failure_is_never_retried(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch, contacts=1)
    run.options = {**run.options, 'max_attempts': 3}; db.commit()
    schedules.tick(db, remote, now)
    value = next(iter(provider.calls.values())); value.update(status='in_progress')
    schedules.tick(db, remote, now+timedelta(seconds=5))
    value.update(status='failed', error='busy')
    schedules.tick(db, remote, now+timedelta(seconds=10))
    assert schedules.run_view(db, run)['counts'] == {'failed': 1}
    assert provider.executions == 1


def test_status_error_does_not_block_other_phone(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch, contacts=3, concurrent=2)
    schedules.tick(db, remote, now)
    first, second = list(provider.calls.values())
    provider.status_failures.add(first['id'])
    second.update(status='completed', result={'analysis':analysis()})
    assert schedules.tick(db, remote, now+timedelta(seconds=5)) == 1
    assert provider.executions == 3


def test_three_technical_failures_pause_remaining_contacts(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch, contacts=4)
    schedules.tick(db, remote, now)
    for index in range(3):
        next(reversed(provider.calls.values())).update(status='failed', error='gateway_disconnected')
        schedules.tick(db, remote, now+timedelta(seconds=5*(index+1)))
    assert run.status == 'paused' and provider.executions == 3
    assert schedules.run_view(db, run)['counts'] == {'failed':3, 'pending':1}


def test_start_rate_is_shared_between_runs(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch, contacts=3, concurrent=2)
    monkeypatch.setattr(settings, 'recruitment_schedule_starts_per_minute', 1)
    assert schedules.tick(db, remote, now) == 1
    assert schedules.tick(db, remote, now+timedelta(seconds=30)) == 0
    assert schedules.tick(db, remote, now+timedelta(seconds=61)) == 1


def test_duplicate_selection_and_revision_are_guarded(setup, db, monkeypatch):
    client, provider, remote, run, now, ids = create(setup, db, monkeypatch)
    with pytest.raises(ValueError, match='No eligible'):
        schedules.create_run(db, run.campaign_id, plan(now, ids), remote, now)
    from app.services.recruitment_service import RecruitmentConflict
    with pytest.raises(RecruitmentConflict):
        schedules.change_run(db, run, 'pause', run.revision-1, remote, now)
    response = client.get(BASE+'/schedule-runs?offset=0&limit=1',headers=AUTH)
    assert response.json()['total'] == 1
    assert client.get(BASE+'/schedule-runs?offset=1&limit=1',headers=AUTH).json()['runs'] == []


def test_no_permitted_window_is_rejected():
    options = {'timezone':'UTC','window_start':'09:00','window_end':'17:00','weekdays':[0]}
    with pytest.raises(ValueError, match='No permitted'):
        schedules.first_window(datetime(2027,1,5,12),datetime(2027,1,6,12),options)
    assert schedules.first_window(datetime(2027,1,5,12),datetime(2027,1,12,12),options) == datetime(2027,1,11,9)


def test_lost_submission_expiry_stays_blocked_without_new_call(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch, contacts=1)
    provider.lose_response=True; schedules.tick(db, remote, now)
    job=db.scalar(select(ScheduledContact)); call=db.get(RecruitmentCall,job.current_request_id)
    call.replay_until=now+timedelta(seconds=1);db.commit()
    schedules.tick(db,remote,now+timedelta(minutes=3))
    assert job.status == 'needs_review' and job.open_contact_key
    assert call.active_lead_id and provider.executions == 1 and provider.submissions == 1


def test_pilot_1500_contacts_with_20_simulated_devices(setup, db, monkeypatch):
    """Exercise persisted bulk queue, paced waves, completion and no duplicate calls."""
    from app.models.recruitment import RecruitmentLead
    _, provider, remote, run, now, ids = create(setup, db, monkeypatch, contacts=1, concurrent=20)
    schedules.change_run(db, run, "cancel", run.revision, remote, now)
    # Insert a large imported list, then exercise the actual preview/create path.
    for index in range(1499):
        lead=RecruitmentLead(lead_id='pilot_'+str(index),campaign_id=run.campaign_id,name='Pilot '+str(index),
            phone_number=f'+25191{index:07}',contact_source='Permitted pilot',contact_permission=True)
        db.add(lead)

    db.commit()
    created=schedules.create_run(db,run.campaign_id,plan(now,[],all_eligible=True,max_concurrent=20),remote,now)
    run=db.get(ScheduledRun,created['id'])
    assert created['total']==1500
    schedules.change_run(db,run,'activate',run.revision,remote,now)
    provider.gateways=[{'id':'phone-'+str(i),'name':'Pilot '+str(i),'status':'idle','group_id':'pool-a'} for i in range(20)]
    monkeypatch.setattr(settings,'recruitment_schedule_starts_per_minute',20)
    for wave in range(76):
        for request_id, value in list(provider.calls.items()):
            if value['status']=='queued': provider.complete(request_id.removeprefix('proofcall-recruitment:'),analysis())
        wave_time=now+timedelta(minutes=wave)
        if wave_time.hour==23 and wave_time.minute==59: wave_time+=timedelta(minutes=1)
        count=schedules.tick(db,remote,wave_time)
        assert 0 <= count <= 20
    assert provider.executions == 1500
    assert len(provider.bodies) == 1500
    assert schedules.run_view(db,run)['counts'] == {'completed':1500}
    assert run.status == 'completed'


def test_connected_timestamp_blocks_retry_when_poll_missed_answer(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch, contacts=1)
    run.options={**run.options,'max_attempts':3};db.commit()
    schedules.tick(db,remote,now)
    next(iter(provider.calls.values())).update(status='failed',error='busy',connected_at=now.isoformat()+'Z')
    schedules.tick(db,remote,now+timedelta(seconds=5))
    assert schedules.run_view(db,run)['counts']=={'failed':1}
    assert provider.executions==1


def test_cancel_during_preparation_releases_unsent_contact(setup, db, monkeypatch):
    from app.services import recruitment_service as service
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch, contacts=1)
    prepare=service.new_call
    def cancel_after_prepare(*args,**kwargs):
        prepared=prepare(*args,**kwargs)
        schedules.change_run(db,run,'cancel',run.revision,remote,now)
        return prepared
    monkeypatch.setattr(service,'new_call',cancel_after_prepare)
    assert schedules.tick(db,remote,now)==0
    job=db.scalar(select(ScheduledContact))
    assert job.status=='cancelled' and job.open_contact_key is None
    assert provider.executions==0


def test_provider_context_change_pauses_without_dispatch(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch, contacts=1)
    run.provider_context='changed';db.commit()
    assert schedules.tick(db,remote,now)==0
    assert run.status=='paused' and provider.executions==0


def test_crash_after_call_persistence_recovers_without_new_intention(setup, db, monkeypatch):
    from app.services import recruitment_service as service
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch, contacts=1)
    prepare=service.new_call
    def crash_after_commit(*args,**kwargs):
        prepare(*args,**kwargs)
        raise RuntimeError('Simulated process crash after durable intention')
    monkeypatch.setattr(service,'new_call',crash_after_commit)
    with pytest.raises(RuntimeError): schedules.tick(db,remote,now)
    job=db.scalar(select(ScheduledContact)); original=job.current_request_id
    assert db.get(RecruitmentCall,original) and provider.executions==0
    assert db.get(ScheduledAttempt,original) is None
    monkeypatch.setattr(service,'new_call',prepare)
    db.get(RecruitmentCall,original).updated_at=schedules.utcnow()-timedelta(minutes=3);db.commit()
    schedules.tick(db,remote,now+timedelta(minutes=3))
    assert provider.executions==1 and job.current_request_id==original
    assert db.get(ScheduledAttempt,original) and job.attempt_count==1


def test_worker_restarts_with_fresh_database_session(setup, db, monkeypatch, engine):
    from sqlalchemy.orm import Session
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch)
    with Session(engine) as first:
        assert schedules.tick(first,remote,now)==1
    request=next(iter(provider.calls)).removeprefix('proofcall-recruitment:')
    provider.complete(request,analysis())
    with Session(engine) as restarted:
        assert schedules.tick(restarted,remote,now+timedelta(seconds=5))==1
    assert provider.executions==2


def test_scheduling_schema_upgrade_is_additive(engine, monkeypatch):
    from app.db import session
    from sqlalchemy import text
    with engine.begin() as connection:
        connection.execute(text('DROP TABLE recruitment_scheduled_contacts'))
        connection.execute(text('CREATE TABLE recruitment_scheduled_contacts (id VARCHAR(80) PRIMARY KEY)'))
        connection.execute(text("INSERT INTO recruitment_scheduled_contacts(id) VALUES ('saved-job')"))
    monkeypatch.setattr(session,'engine',engine)
    session._upgrade_legacy_sqlite_schema();session._upgrade_legacy_sqlite_schema()
    with engine.connect() as connection:
        assert connection.execute(text('SELECT position FROM recruitment_scheduled_contacts WHERE id=\'saved-job\'')).scalar_one()==0


def test_first_window_covers_repeated_and_skipped_dst_minutes():
    options={'timezone':'America/New_York','window_start':'01:00','window_end':'01:30','weekdays':[6]}
    # First 01:45 has passed the window, but the repeated 01:00 is still ahead.
    assert schedules.first_window(datetime(2027,11,7,5,45),datetime(2027,11,7,8),options)==datetime(2027,11,7,6)
    options.update(window_start='02:30',window_end='04:00')
    # 02:30 does not exist; the permitted part of the window begins at 03:00.
    assert schedules.first_window(datetime(2027,3,14,5),datetime(2027,3,14,9),options)==datetime(2027,3,14,7)


def test_provider_rejections_pause_run_without_draining_contact_list(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch, contacts=4)
    provider.reject=True
    schedules.tick(db,remote,now)
    for second in [5,10,15]: schedules.tick(db,remote,now+timedelta(seconds=second))
    assert provider.submissions==3 and provider.executions==0
    assert run.status=='paused'
    assert schedules.run_view(db,run)['counts']=={'needs_review':3,'pending':1}


def test_pre_submission_setup_failure_keeps_contacts_and_pauses(setup, db, monkeypatch):
    from app.services import recruitment_service as service
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch)
    def bad_setup(*args,**kwargs): raise ValueError('Invalid setup')
    monkeypatch.setattr(service,'new_call',bad_setup)
    assert schedules.tick(db,remote,now)==0
    assert run.status=='paused' and schedules.run_view(db,run)['counts']=={'pending':2}
    assert db.scalar(select(ScheduledContact).where(ScheduledContact.current_request_id.is_not(None))) is None
    assert provider.executions==0


def test_stale_scheduled_instructions_pause_without_dialling(setup, db, monkeypatch):
    _, provider, remote, run, now, _ = create(setup, db, monkeypatch, contacts=1)
    provider.definition['metadata']['agent_content']['sha256'] = '0' * 64
    assert schedules.tick(db, remote, now) == 0
    db.refresh(run)
    assert run.status == 'paused'
    assert 'instructions are outdated' in run.last_error
    assert provider.submissions == 0
    assert db.scalar(select(RecruitmentCall)) is None

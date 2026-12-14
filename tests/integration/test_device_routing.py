"""Device routing and simultaneous call contracts; all telephone traffic is mocked."""
from uuid import uuid4

import pytest
from sqlalchemy import inspect, select, text

from app.core.config import settings
from app.models.recruitment import RecruitmentCall
from app.services import recruitment_service as service
from tests.integration.test_recruitment_demo import setup, AUTH, BASE, campaign_and_lead, dial

pytestmark = pytest.mark.integration


def phones(provider):
    provider.groups = [{"id": "pool-a", "name": "Default", "default": True},
                       {"id": "pool-b", "name": "Other company"}]
    provider.gateways = [
        {"id": "phone-a", "name": "Samsung", "group_id": "pool-a", "status": "idle"},
        {"id": "phone-b", "name": "Samsung", "group_id": "pool-a", "status": "idle"},
        {"id": "phone-c", "name": "Other", "group_id": "pool-b", "status": "idle"},
    ]


def place(client, cid, lead, device="phone-a", pool="pool-a", rid=None):
    return client.post(BASE + f"/campaigns/{cid}/leads/{lead}/call", headers=AUTH, json={
        "request_id": rid or str(uuid4()), "confirmed": True,
        "gateway_id": device, "gateway_group_id": pool})


def test_default_readiness_does_not_count_other_pools(setup):
    client, provider, _ = setup
    phones(provider)
    provider.gateways[0]["status"] = "offline"
    provider.gateways[1]["status"] = "busy"
    r = client.get(BASE + "/connection", headers=AUTH).json()
    assert r["status"] == "busy" and r["idle_gateway_count"] == 0
    assert {d["id"] for d in r["devices"]} == {"phone-a", "phone-b"}
    assert len({d["label"] for d in r["devices"]}) == 2
    assert "te_gateway_" not in str(r)


def test_company_inventory_is_limited_to_server_assigned_pool(setup, monkeypatch):
    client, provider, _ = setup
    phones(provider)
    company = client.post('/api/company-workspaces', headers=AUTH,
                          json={'name': 'Routing company', 'username': 'router'}).json()['company_id']
    monkeypatch.setattr(settings, 'recruitment_company_gateway_groups', {company: ['pool-b']})
    base = '/api/workspaces/' + company + '/recruitment'
    r = client.get(base + '/connection', headers=AUTH)
    assert r.status_code == 200, r.text
    assert [d['id'] for d in r.json()['devices']] == ['phone-c']
    assert client.get(base + '/connection?gateway_group_id=pool-a', headers=AUTH).status_code == 400
    other = client.post('/api/company-workspaces', headers=AUTH,
                        json={'name': 'Unassigned', 'username': 'unassigned'}).json()['company_id']
    assert client.get('/api/workspaces/' + other + '/recruitment/connection', headers=AUTH).status_code == 400


@pytest.mark.parametrize('status', ['busy', 'offline', 'unknown'])
def test_specific_unavailable_phone_never_dispatches(setup, status):
    client, provider, _ = setup
    phones(provider)
    cid, lead = campaign_and_lead(client)
    provider.gateways[0]['status'] = status
    r = place(client, cid, lead)
    assert r.status_code == 409
    assert provider.submissions == 0


def test_other_pool_device_cannot_be_selected(setup):
    client, provider, _ = setup
    phones(provider)
    cid, lead = campaign_and_lead(client)
    assert place(client, cid, lead, 'phone-c').status_code == 400
    assert provider.submissions == 0


def test_two_calls_keep_separate_devices_and_cancel_only_one(setup, db):
    client, provider, _ = setup
    phones(provider)
    cid, lead = campaign_and_lead(client)
    first = place(client, cid, lead).json()
    lead2 = client.post(BASE + f'/campaigns/{cid}/leads', headers=AUTH, json={
        'name': 'Second contact', 'phone_number': '+251900000002',
        'contact_source': 'Permitted list', 'contact_permission': True}).json()['lead_id']
    provider.gateways[0]['status'] = 'busy'
    second = place(client, cid, lead2, 'phone-b')
    assert second.status_code == 202, second.text
    second = second.json()
    assert first['assigned_gateway_id'] == 'phone-a'
    assert second['assigned_gateway_id'] == 'phone-b'
    assert first['requested_gateway_label'] != second['requested_gateway_label']
    active = client.get(BASE + '/active-calls', headers=AUTH).json()['calls']
    assert {c['request_id'] for c in active} == {first['request_id'], second['request_id']}
    assert client.post(BASE + '/calls/' + first['request_id'] + '/cancel', headers=AUTH).status_code == 200
    active = client.get(BASE + '/active-calls', headers=AUTH).json()['calls']
    assert [c['request_id'] for c in active] == [second['request_id']]
    assert provider.executions == 2
    saved = db.get(RecruitmentCall, second['request_id'])
    assert saved.request_payload['gateway_id'] == 'phone-b'
    assert saved.request_payload['gateway_group_id'] == 'pool-a'


def test_same_request_cannot_change_caller_even_when_response_was_lost(setup):
    client, provider, _ = setup
    phones(provider)
    cid, lead = campaign_and_lead(client)
    rid = str(uuid4())
    provider.lose_response = True
    assert place(client, cid, lead, rid=rid).json()['status'] == 'submission_unknown'
    assert place(client, cid, lead, device='phone-b', rid=rid).status_code == 409
    assert provider.executions == 1
    # Resume with routing fields is refused; the original payload owns routing.
    assert client.post(BASE + '/calls/' + rid + '/resume', headers=AUTH, json={
        'request_id': rid, 'confirmed': True, 'gateway_id': 'phone-b'}).status_code == 400
    r = client.post(BASE + '/calls/' + rid + '/resume', headers=AUTH,
                    json={'request_id': rid, 'confirmed': True})
    assert r.status_code == 200 and r.json()['assigned_gateway_id'] == 'phone-a'
    assert provider.executions == 1


def test_automatic_route_pins_pool_and_records_actual_assignment(setup):
    client, provider, _ = setup
    phones(provider)
    cid, lead = campaign_and_lead(client)
    response, _ = dial(client, cid, lead)
    assert response.status_code == 202
    call = response.json()
    assert call['selection_mode'] == 'automatic'
    assert call['gateway_group_id'] == 'pool-a'
    assert call['requested_gateway_id'] == ''
    assert call['assigned_gateway_id'] == 'phone-a'


def test_mismatched_assignment_does_not_overwrite_saved_caller(setup, db):
    client, provider, remote = setup
    phones(provider)
    cid, lead = campaign_and_lead(client)
    call = place(client, cid, lead).json()
    current = db.get(RecruitmentCall, call['request_id'])
    with pytest.raises(ValueError, match='different caller'):
        service.apply_status(db, current, {'id': current.provider_call_id,
            'status': 'dialing', 'gateway_id': 'phone-b'})
    assert current.assigned_gateway_id == 'phone-a'


def test_device_schema_upgrade_preserves_historical_calls(engine, monkeypatch):
    import app.db.session as session
    with engine.begin() as connection:
        connection.execute(text('ALTER TABLE recruitment_calls DROP COLUMN assigned_gateway_id'))
        connection.execute(text('ALTER TABLE recruitment_calls DROP COLUMN requested_gateway_label'))
    monkeypatch.setattr(session, 'engine', engine)
    session._upgrade_legacy_sqlite_schema()
    session._upgrade_legacy_sqlite_schema()
    columns = {c['name'] for c in inspect(engine).get_columns('recruitment_calls')}
    assert {'assigned_gateway_id', 'requested_gateway_label'} <= columns


def test_company_active_calls_do_not_expose_another_company(setup, db):
    from app.models.recruitment import RecruitmentCampaign
    client, provider, _ = setup
    phones(provider)
    companies = [client.post('/api/company-workspaces', headers=AUTH, json={
        'name': name, 'username': name.lower()}).json()['company_id'] for name in ['One', 'Two']]
    cid, lead = campaign_and_lead(client)
    db.get(RecruitmentCampaign, cid).company_id = companies[0]
    db.commit()
    call = place(client, cid, lead).json()
    def active(company):
        return client.get('/api/workspaces/' + company + '/recruitment/active-calls', headers=AUTH)
    assert active(companies[0]).json()['calls'][0]['request_id'] == call['request_id']
    assert active(companies[1]).json()['calls'] == []
    assert client.get(BASE + '/active-calls').status_code == 401


def test_failed_status_lookup_does_not_modify_another_call(setup):
    client, provider, _ = setup
    phones(provider)
    cid, first_lead = campaign_and_lead(client)
    cid2, second_lead = campaign_and_lead(client, phone='+251900000002')
    first = place(client, cid, first_lead).json()
    second = place(client, cid2, second_lead, 'phone-b').json()
    provider.status_failures.add(first['provider_call_id'])
    provider.calls['proofcall-recruitment:' + second['request_id']]['status'] = 'in_progress'
    assert client.post(BASE + '/calls/' + first['request_id'] + '/sync', headers=AUTH).status_code == 200
    r = client.post(BASE + '/calls/' + second['request_id'] + '/sync', headers=AUTH)
    assert r.json()['status'] == 'in_progress'
    assert len(client.get(BASE + '/active-calls', headers=AUTH).json()['calls']) == 2

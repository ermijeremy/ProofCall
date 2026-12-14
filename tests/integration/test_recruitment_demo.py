"""Recruitment UI/API → real HTTP client → fake Vapi-parity wire contract.

No models, devices or remote accounts are contacted. Contract fields come from
TeleExpert feat/vapi-parity-control-plane's api.py, assistants.py and OpenAPI.
"""
from app.agent_content_loader import content_identity
from app.recruitment_conversation import RUNTIME_REVISION


import base64
import hashlib
import hmac
import json
import time
from io import BytesIO
from datetime import datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from openpyxl import Workbook

from app.api.routes import pages, recruitment
from app.api.routes import workspaces, company_auth
from app.core.config import settings
from app.db.session import get_db
from app.integrations.teleexpert_client import TeleExpertClient
from app.models.recruitment import RecruitmentCall, RecruitmentEvent, RecruitmentLead
from app.services import recruitment_service as service

pytestmark = pytest.mark.integration
TOKEN = "FAKE_OPERATOR_" + "x" * 32
SECRET = "FAKE_WEBHOOK_" + "y" * 32
ASSISTANT = "asst_" + "a" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}
BASE = "/api/recruitment"


def analysis(outcome="interested", **changes):
    return {
        "outcome": outcome, "interest": "yes", "work_preference": "part_time",
        "attendance_intent": "yes", "preferred_session": "second", "callback_request": "",
        "do_not_contact": False, "unresolved_questions": [], "summary": "Plans to attend the second session.",
        **changes,
    }


class Provider:
    def __init__(self):
        self.calls = {}
        self.bodies = {}
        self.submissions = 0
        self.executions = 0
        self.analysis_retries = 0
        self.definition = None
        self.runtime_policies = ["besingularity-recruitment-v1"]
        self.transcript = {"turns": [{"role": "assistant", "text": "Interested?", "offset_seconds": 0}, {"role": "caller", "text": "Yes, I am interested.", "offset_seconds": 2}]}
        self.audio = b"RIFFsynthetic-WAVE-audio"
        self.artifact_status = 200
        self.status_failures = set()
        self.artifacts = {}
        self.lose_response = False
        self.reject = False
        self.ttl = 86400
        self.gateways = [{"id": "phone-a", "name": "Recruitment A", "status": "idle", "group_id": "pool-a"}]
        self.groups = [{"id": "pool-a", "name": "Default", "default": True}]

    def handle(self, request):
        path = request.url.path
        assert request.headers["Authorization"] == "Bearer FAKE_PROVIDER"
        if path == "/v1/gateways":
            return httpx.Response(200, json={"gateways": self.gateways})
        if path == "/v1/gateway-groups":
            return httpx.Response(200, json={"gateway_groups": self.groups})
        if path == "/v1/provider-capabilities":
            return httpx.Response(200, json={"providers": [{"id": "gemini_live", "voices": ["Kore", "Puck"], "default_voice": "Kore", "supported_runtime_policies":self.runtime_policies, "runtime_policy_revisions":{p:RUNTIME_REVISION for p in self.runtime_policies}}], "call_submission": {"idempotency_ttl_seconds": self.ttl}})
        if path.endswith("/transcript"):
            return httpx.Response(self.artifact_status, json=self.artifacts.get(path.split('/')[-2], {}).get('transcript', self.transcript))
        if path.endswith("/audio"):
            return httpx.Response(self.artifact_status, content=self.artifacts.get(path.split('/')[-2], {}).get('audio', self.audio))
        body = json.loads(request.content) if request.content else {}
        if path == "/v1/assistants":
            assert set(body) == {"name", "definition"}
            self.definition = body["definition"]
            assert len(self.definition["analysis_instructions"]) <= 4000
            # This assistant uses the platform's inline analysis schema, so it
            # requires no second local extractor or reusable-output resource.
            assert self.definition["analysis_schema"]["additionalProperties"] is False
            return httpx.Response(201, json={"id": ASSISTANT, "version": 1, "definition": self.definition})
        if path == f"/v1/assistants/{ASSISTANT}/preview":
            assert set(body) == {"version", "variables"}
            assert body["version"] == 1
            assert set(body["variables"]) == set(self.definition["variable_schema"]["required"])
            return httpx.Response(200, json={"assistant_id": ASSISTANT, "assistant_version": 1, "agent_content": self.definition.get("metadata",{}).get("agent_content"), "backend_agent_content": content_identity(), "profile": {"runtime_policy":self.definition.get('metadata',{}).get('teleexpert_runtime_policy','') if self.runtime_policies else '', "recruitment_opening_mode":self.definition.get("metadata",{}).get("recruitment_opening_mode","legacy"), "recruitment_source_permission_required":self.definition.get("metadata",{}).get("recruitment_runtime_revision",0)>=5, "recruitment_schedule":self.definition.get("metadata",{}).get("recruitment_facts",{}).get("schedule",{})}})
        if path == "/v1/calls" and request.method == "POST":
            self.submissions += 1
            if self.reject:
                return httpx.Response(403, text="synthetic private provider error FAKE_SECRET")
            assert "prompt" not in body
            assert body["assistant_id"] == ASSISTANT
            assert body["assistant_version"] == 1
            assert body["retries"] == 0
            assert body["response_format"] == "both"
            assert body["webhook"]["secret"] == SECRET
            assert body["consent_evidence"]["method"] == "operator_attestation"
            key = request.headers["Idempotency-Key"]
            assert key.startswith("proofcall-recruitment:")
            if key in self.bodies:
                assert self.bodies[key] == body, "Replays must use the original immutable request"
                return httpx.Response(202, json=self.calls[key])
            self.executions += 1
            provider_id = f"{self.executions:032x}"
            self.bodies[key] = body
            self.calls[key] = {"id": provider_id, "status": "queued", "result": {},
                               "gateway_id": body.get("gateway_id", "phone-a"),
                               "assistant_id": ASSISTANT, "assistant_version": 1}
            if self.lose_response:
                self.lose_response = False
                raise httpx.ReadError("accepted then disconnected", request=request)
            return httpx.Response(202, json=self.calls[key])
        if path.endswith("/analysis/retry") and request.method == "POST":
            self.analysis_retries += 1
            value = next(v for v in self.calls.values() if v["id"] == path.split('/')[-3])
            value['result'] = {'analysis': analysis()}
            return httpx.Response(200, json=value)
        if path.startswith("/v1/calls/"):
            if request.method == "GET" and path.rsplit("/", 1)[1] in self.status_failures:
                return httpx.Response(503, text="Synthetic status lookup failure")
            value = next(item for item in self.calls.values() if item["id"] == path.rsplit("/", 1)[1])
            if request.method == "DELETE":
                value.update(status="cancelled", result={})
            return httpx.Response(200, json=value)
        raise AssertionError(f"Unexpected provider request: {request.method} {path}")

    def complete(self, request_id, value):
        result = self.calls["proofcall-recruitment:" + request_id]
        result.update(status="completed", result={"analysis": value})
        return result


@pytest.fixture
def setup(db, monkeypatch):
    monkeypatch.setattr(settings, "recruitment_operator_token", TOKEN)
    monkeypatch.setattr(settings, "recruitment_webhook_url", "https://proofcall.test/api/recruitment/webhook")
    monkeypatch.setattr(settings, "teleexpert_webhook_secret", SECRET)
    provider = Provider()
    remote = TeleExpertClient(base_url="https://teleexpert.test", api_key="FAKE_PROVIDER",
                              http_client=httpx.Client(transport=httpx.MockTransport(provider.handle),
                                                       headers={"Authorization": "Bearer FAKE_PROVIDER"}))
    app = FastAPI()
    app.include_router(recruitment.router, prefix="/api")
    app.include_router(recruitment.webhook_router, prefix="/api")
    app.include_router(workspaces.router, prefix="/api")
    app.include_router(workspaces.scoped_router, prefix="/api")
    app.include_router(company_auth.router, prefix="/api")
    app.include_router(pages.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[recruitment.provider_client] = lambda: remote
    with TestClient(app) as client:
        yield client, provider, remote
    remote.http_client.close()


def campaign_and_lead(client, *, phone="+251900000001"):
    response = client.post(BASE + "/campaigns", headers=AUTH, json={})
    assert response.status_code == 201, response.text
    campaign = response.json()
    cid = campaign["campaign_id"]
    response = client.post(BASE + f"/campaigns/{cid}/prepare", headers=AUTH)
    assert response.status_code == 200, response.text
    lead = client.post(BASE + f"/campaigns/{cid}/leads", headers=AUTH, json={
        "name": "Demo contact", "phone_number": phone, "contact_source": "Consented test list",
        "contact_permission": True,
    }).json()["lead_id"]
    return cid, lead


def dial(client, cid, lead, request_id=None):
    request_id = request_id or str(uuid4())
    response = client.post(BASE + f"/campaigns/{cid}/leads/{lead}/call", headers=AUTH,
                           json={"request_id": request_id, "confirmed": True})
    return response, request_id


def signed_event(client, call, event_id="evt-recruitment", **changes):
    payload = {"id": event_id, "type": f"call.{call['status']}", "data": {"call": call}, **changes}
    raw = json.dumps(payload, ensure_ascii=False).encode()
    timestamp = str(int(time.time()))
    signed = event_id.encode() + b"." + timestamp.encode() + b"." + raw
    signature = "v1," + base64.b64encode(hmac.new(SECRET.encode(), signed, hashlib.sha256).digest()).decode()
    return client.post(BASE + "/webhook", content=raw, headers={"Webhook-Id": event_id,
        "Webhook-Timestamp": timestamp, "Webhook-Signature": signature, "Content-Type": "application/json"})


def test_public_page_has_no_private_bootstrap_and_api_requires_operator(setup, monkeypatch):
    client, _, _ = setup
    response = client.get("/recruitment")
    assert response.status_code == 200
    assert "Call history & analysis" in response.text
    assert "Conversation prompt" not in response.text
    assert "questionnaire-editor" not in response.text
    assert TOKEN not in response.text and SECRET not in response.text
    assert client.get(BASE + "/campaigns").status_code == 401
    assert client.get(BASE + "/campaigns", headers={"Authorization": "Bearer wrong"}).status_code == 401
    monkeypatch.setattr(settings, "recruitment_operator_token", "")
    assert client.get(BASE + "/defaults", headers=AUTH).status_code == 503


@pytest.mark.parametrize("outcome,changes", [
    ("interested", {}),
    ("not_interested", {"interest": "no", "attendance_intent": "no", "preferred_session": "unspecified"}),
    ("callback_requested", {"interest": "unknown", "attendance_intent": "unknown", "preferred_session": "unspecified",
                            "callback_request": "ነገ ከሰዓት በኋላ"}),
    ("stop_requested", {"interest": "unknown", "attendance_intent": "unknown", "do_not_contact": True}),
    ("wrong_person", {"interest": "unknown", "attendance_intent": "unknown", "preferred_session": "unspecified"}),
])
def test_end_to_end_recruitment_outcomes_do_not_use_worker_kpis(setup, db, outcome, changes):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    response, request_id = dial(client, cid, lead)
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "queued"
    complete = provider.complete(request_id, analysis(outcome, **changes))
    assert signed_event(client, complete).status_code == 200
    state = client.get(BASE + f"/campaigns/{cid}", headers=AUTH).json()
    result = state["calls"][0]
    assert result["status"] == "completed" and result["result_state"] == "ready"
    assert result["result"]["outcome"] == outcome
    assert result["outstanding"] is False
    assert "good_job" not in json.dumps(state)
    assert provider.executions == 1
    saved = db.get(RecruitmentCall, request_id)
    assert SECRET not in json.dumps(saved.request_payload)
    assert db.scalar(select(RecruitmentEvent)).payload == {}
    assert state["leads"][0]["do_not_contact"] == changes.get("do_not_contact", False)


def test_lost_acceptance_and_early_webhook_reconcile_one_intended_call(setup, db):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    provider.lose_response = True
    first, request_id = dial(client, cid, lead)
    assert first.json()["status"] == "submission_unknown"
    assert provider.submissions == 1  # Transport does not retry a POST silently.
    complete = provider.complete(request_id, analysis())
    assert signed_event(client, complete, "early-event").status_code == 200
    event = db.get(RecruitmentEvent, "early-event")
    assert event.processed is False
    # Another intention cannot bypass the active-contact claim.
    assert dial(client, cid, lead)[0].status_code == 409
    resumed = client.post(BASE + f"/calls/{request_id}/resume", headers=AUTH,
                          json={"request_id": request_id, "confirmed": True})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["result_state"] == "ready"
    assert provider.executions == 1 and provider.submissions == 2
    db.refresh(event)
    assert event.processed is True and event.payload == {}
    assert signed_event(client, complete, "early-event").status_code == 200


def test_polling_processing_then_completed_and_late_events_do_not_rewind(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client, cid, lead)
    provider.calls["proofcall-recruitment:" + request_id]["status"] = "processing"
    value = client.post(BASE + f"/calls/{request_id}/sync", headers=AUTH).json()
    assert value["status"] == "processing" and value["result_state"] == "pending"
    complete = provider.complete(request_id, analysis())
    assert client.post(BASE + f"/calls/{request_id}/sync", headers=AUTH).json()["result_state"] == "ready"
    late = {**complete, "status": "cancelled", "result": {}}
    assert signed_event(client, late, "late-cancel").status_code == 200
    state = client.get(BASE + f"/campaigns/{cid}", headers=AUTH).json()
    assert state["calls"][0]["status"] == "completed"
    assert state["calls"][0]["result_state"] == "ready"


@pytest.mark.parametrize("disconnected", [None, "invalid", "2026-01-01T10:00:00", "2999-01-01T10:00:00+00:00", "2026-01-01T10:00:00+00:00"])
def test_processing_releases_contact_only_after_confirmed_hangup(setup, db, disconnected):
    client, provider, remote = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client, cid, lead)
    state = provider.calls["proofcall-recruitment:" + request_id]
    state.update(status="processing", disconnected_at=disconnected)
    current = db.get(RecruitmentCall, request_id)
    service.apply_status(db, current, state, authoritative=False)
    assert current.active_lead_id is not None
    value = client.post(BASE + f"/calls/{request_id}/sync", headers=AUTH).json()
    confirmed = disconnected == "2026-01-01T10:00:00+00:00"
    assert value["outstanding"] is (not confirmed)
    assert value["status"] == "processing" and value["result_state"] == "pending"
    if confirmed:
        response, second_id = dial(client, cid, lead)
        assert response.status_code == 202
        assert second_id != request_id
        provider.complete(request_id, analysis())
        service.reconcile(db, remote)
        db.expire_all()
        assert db.get(RecruitmentCall, request_id).result_state == "ready"
        history = client.get(BASE + f"/campaigns/{cid}", headers=AUTH).json()["calls"]
        assert {c["request_id"] for c in history} == {request_id, second_id}


def test_cancellation_is_terminal_and_never_schedules_a_retry(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client, cid, lead)
    response = client.post(BASE + f"/calls/{request_id}/cancel", headers=AUTH)
    assert response.json()["status"] == "cancelled"
    assert response.json()["outstanding"] is False
    assert client.post(BASE + f"/calls/{request_id}/cancel", headers=AUTH).status_code == 200
    assert provider.executions == 1


def test_provider_failure_is_not_an_interview_refusal(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client, cid, lead)
    value = provider.calls["proofcall-recruitment:" + request_id]
    value.update(status="failed", error="gateway disconnected")
    assert signed_event(client, value).status_code == 200
    call = client.get(BASE + f"/campaigns/{cid}", headers=AUTH).json()["calls"][0]
    assert call["status"] == "failed" and call["result_state"] == "not_available"
    assert call["result"] is None and call["outstanding"] is False


@pytest.mark.parametrize("invalid", [None, {}, analysis(do_not_contact="false"), analysis(interest="probably")])
def test_authoritative_completed_call_releases_contact_but_keeps_analysis_for_review(setup, invalid):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client, cid, lead)
    provider.complete(request_id, invalid)
    response = client.post(BASE + f"/calls/{request_id}/sync", headers=AUTH).json()
    assert response["status"] == "completed"
    assert response["result_state"] == "needs_review" and response["result"] is None
    assert response["outstanding"] is False
    assert provider.executions == 1  # Synchronizing never redials automatically.
    second, new_id = dial(client, cid, lead)
    assert second.status_code == 202 and new_id != request_id
    assert provider.executions == 2
    # A later authoritative corrected result can complete local processing.
    provider.complete(request_id, analysis())
    assert client.post(BASE + f"/calls/{request_id}/sync", headers=AUTH).json()["result_state"] == "ready"


def test_terminal_webhook_without_analysis_is_recovered_by_background_poll(setup, db):
    client, provider, remote = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client, cid, lead)
    complete = provider.complete(request_id, analysis())
    assert signed_event(client, {**complete, "result": {}}).status_code == 200
    assert db.get(RecruitmentCall, request_id).result_state == "pending"
    assert db.get(RecruitmentCall, request_id).active_lead_id is not None
    assert dial(client, cid, lead)[0].status_code == 409
    service.reconcile(db, remote)
    assert db.get(RecruitmentCall, request_id).result_state == "ready"
    assert provider.executions == 1


def test_preparation_and_campaign_edits_pin_call_snapshots(setup, db):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    provider.lose_response = True
    _, request_id = dial(client, cid, lead)
    original = db.get(RecruitmentCall, request_id).request_payload
    config = client.get(BASE + f"/campaigns/{cid}", headers=AUTH).json()["campaign"]["config"]
    config.update(training_location="Different demo venue", prompt=config["prompt"] + "\nSpeak slowly.")
    updated = client.put(BASE + f"/campaigns/{cid}", headers=AUTH, json={**config, "expected_revision": 1})
    assert updated.json()["revision"] == 2 and updated.json()["assistant_id"] is None
    assert client.put(BASE + f"/campaigns/{cid}", headers=AUTH, json={**config, "expected_revision": 1}).status_code == 409
    resumed = client.post(BASE + f"/calls/{request_id}/resume", headers=AUTH,
                          json={"request_id": request_id, "confirmed": True})
    assert resumed.status_code == 200
    assert provider.bodies["proofcall-recruitment:" + request_id] | {} == {
        **original, "webhook": {**original["webhook"], "secret": SECRET}}
    assert resumed.json()["campaign_revision"] == 1


def test_stop_request_suppresses_same_number_across_campaigns(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client, cid, lead)
    complete = provider.complete(request_id, analysis("stop_requested", do_not_contact=True))
    assert signed_event(client, complete).status_code == 200
    other_campaign, other_lead = campaign_and_lead(client)
    assert dial(client, other_campaign, other_lead)[0].status_code == 409
    assert provider.executions == 1


def test_replay_expiry_and_changed_credentials_cannot_start_a_fresh_call(setup, db):
    client, provider, remote = setup
    cid, lead = campaign_and_lead(client)
    provider.ttl = 60
    provider.lose_response = True
    _, request_id = dial(client, cid, lead)
    value = db.get(RecruitmentCall, request_id)
    assert value.replay_until - value.created_at < timedelta(seconds=31)
    remote.api_key = "CHANGED_TENANT"
    assert client.post(BASE + f"/calls/{request_id}/resume", headers=AUTH,
                       json={"request_id": request_id, "confirmed": True}).status_code == 409
    remote.api_key = "FAKE_PROVIDER"
    value.replay_until = datetime.utcnow() - timedelta(seconds=1)
    db.commit()
    assert client.post(BASE + f"/calls/{request_id}/resume", headers=AUTH,
                       json={"request_id": request_id, "confirmed": True}).status_code == 409
    assert provider.executions == 1 and provider.submissions == 1


def test_repeated_intention_does_not_submit_again_and_wrong_lead_conflicts(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client, cid, lead)
    assert dial(client, cid, lead, request_id)[0].status_code == 202
    assert provider.submissions == 1
    cid2, lead2 = campaign_and_lead(client, phone="+251900000002")
    assert dial(client, cid2, lead2, request_id)[0].status_code == 409


def test_shortened_provider_retention_blocks_old_replay(setup, db):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    provider.lose_response = True
    _, request_id = dial(client, cid, lead)
    value = db.get(RecruitmentCall, request_id)
    value.created_at = datetime.utcnow() - timedelta(minutes=2)
    db.commit()
    provider.ttl = 60
    response = client.post(BASE + f"/calls/{request_id}/resume", headers=AUTH,
                           json={"request_id": request_id, "confirmed": True})
    assert response.status_code == 409
    assert provider.submissions == 1


def test_analysis_from_another_assistant_version_is_not_accepted(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client, cid, lead)
    complete = provider.complete(request_id, analysis())
    complete["assistant_version"] = 2
    response = client.post(BASE + f"/calls/{request_id}/sync", headers=AUTH).json()
    assert response["result_state"] == "needs_review" and response["result"] is None


def test_rejected_provider_request_does_not_expose_error_body(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    provider.reject = True
    response, _ = dial(client, cid, lead)
    assert response.json()["status"] == "rejected"
    assert response.json()["outstanding"] is False
    assert "FAKE_SECRET" not in response.text


def test_stale_poll_from_another_session_cannot_rewind_processing(setup, db):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client, cid, lead)
    old_payload = dict(provider.calls["proofcall-recruitment:" + request_id])
    with Session(db.get_bind()) as first, Session(db.get_bind()) as stale:
        newer = first.get(RecruitmentCall, request_id)
        older = stale.get(RecruitmentCall, request_id)
        service.apply_status(first, newer, {**old_payload, "status": "processing"})
        service.apply_status(stale, older, old_payload)
    db.expire_all()
    assert db.get(RecruitmentCall, request_id).status == "processing"


def test_provider_timestamp_rejects_older_updates(setup, db):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client, cid, lead)
    current = db.get(RecruitmentCall, request_id)
    base = provider.calls["proofcall-recruitment:" + request_id]
    service.apply_status(db, current, {**base, "status": "processing", "updated_at": "2026-11-20T10:05:00+00:00"})
    service.apply_status(db, current, {**base, "status": "failed", "updated_at": "2026-11-20T10:04:00+00:00"})
    assert current.status == "processing"


@pytest.mark.parametrize("confirmed", [False, "true", 1])
def test_call_requires_literal_operator_confirmation(setup, confirmed):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    response = client.post(BASE + f"/campaigns/{cid}/leads/{lead}/call", headers=AUTH,
                           json={"request_id": str(uuid4()), "confirmed": confirmed})
    assert response.status_code == 422 and provider.executions == 0


def test_webhook_signature_and_event_identity_are_enforced(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client, cid, lead)
    complete = provider.complete(request_id, analysis())
    assert client.post(BASE + "/webhook", content=b"{}").status_code == 401
    assert signed_event(client, complete).status_code == 200
    changed = {**complete, "result": {"analysis": analysis(interest="no")}}
    assert signed_event(client, changed).status_code == 409
    assert signed_event(client, complete, "different-header", id="different-body").status_code == 400


def test_unknown_prompt_variables_and_nonconsenting_contact_are_rejected(setup):
    client, _, _ = setup
    response = client.post(BASE + "/campaigns", headers=AUTH,
                           json={"prompt": "Hello {{not_a_real_variable}} " + "test " * 20})
    assert response.status_code == 422
    cid, _ = campaign_and_lead(client)
    response = client.post(BASE + f"/campaigns/{cid}/leads", headers=AUTH, json={
        "phone_number": "+251900000003", "contact_source": "test", "contact_permission": "false"})
    assert response.status_code == 422
    response = client.post(BASE + f"/campaigns/{cid}/leads", headers=AUTH, json={
        "phone_number": "+251900000003", "contact_source": "test", "contact_permission": False})
    assert response.status_code == 400

@pytest.mark.parametrize('gateways, expected, online', [
    ([{'status': 'idle'}], 'ready', 1),
    ([{'status': 'busy'}], 'busy', 1),
    ([{'status': 'offline'}], 'offline', 0),
    ([], 'offline', 0),
])
def test_connection_checks_actual_tenant_phone_status(setup, gateways, expected, online):
    client, provider, _ = setup
    provider.gateways = [{"id": f"phone-{i}", "group_id": "pool-a", **g} for i, g in enumerate(gateways)]
    response = client.get(BASE + '/connection', headers=AUTH)
    assert response.status_code == 200
    assert response.json()['status'] == expected
    assert response.json()['gateway_count'] == online
    assert response.json()['voices'] == ['Kore', 'Puck']
    assert response.json()['default_voice'] == 'Kore'
    assert client.get(BASE + '/connection').status_code == 401


def test_canonical_opening_overrides_old_saved_greeting_and_preserves_language(setup):
    client, provider, _ = setup
    config = client.get(BASE + '/defaults', headers=AUTH).json()['config']
    config.update(greeting='Greet Henok, offer a language choice, and wait.', language='Amharic', voice='Puck')
    current = client.post(BASE + '/campaigns', json=config, headers=AUTH).json()
    response = client.post(BASE + '/campaigns/' + current['campaign_id'] + '/prepare', headers=AUTH)
    assert response.status_code == 200
    from app.recruitment_conversation import GREETING
    assert provider.definition['greeting'] == GREETING
    assert config['greeting'] != GREETING
    assert provider.definition['language'] == 'Amharic'
    assert provider.definition['voice'] == 'Puck'
    assert provider.executions == 0


def test_dashboard_agent_name_and_single_orientation_are_snapshotted_before_dial(setup, db):
    client, provider, _ = setup
    config = client.get(BASE + '/defaults', headers=AUTH).json()['config']
    config.update(agent_name='ሰላም', training_location='Operator supplied venue',
                  training_date='2019-03-23', session_one='ከጠዋቱ 4:00', session_two='')
    saved = client.post(BASE + '/campaigns', json=config, headers=AUTH)
    assert saved.status_code == 201, saved.text
    cid = saved.json()['campaign_id']
    prepared = client.post(BASE + f'/campaigns/{cid}/prepare', headers=AUTH)
    assert prepared.status_code == 200, prepared.text
    assert provider.definition['metadata']['recruitment_facts']['agent_name'] == 'ሰላም'
    assert provider.definition['metadata']['recruitment_facts']['callback_pronunciation']['number'] == config['callback_number']
    assert provider.definition['metadata']['recruitment_facts']['companions'] == {'invited':True, 'age_under':35}
    assert 'ከ35 ዓመት በታች' not in provider.definition['instructions']
    assert provider.executions == 0
    added = client.post(BASE + f'/campaigns/{cid}/leads', headers=AUTH, json={
        'name': 'ሀና', 'phone_number': '+251900000001',
        'contact_source': 'Actual operator source', 'contact_permission': True,
    })
    response, request_id = dial(client, cid, added.json()['lead_id'])
    assert response.status_code == 202, response.text
    sent = provider.bodies['proofcall-recruitment:' + request_id]['variables']
    assert sent['recipient_name'] == 'ሀና'
    assert sent['contact_source'] == 'Actual operator source'
    assert sent['training_location'] == 'Operator supplied venue'
    assert sent['session_two'] == ''
    assert db.get(RecruitmentCall, request_id).campaign_snapshot['agent_name'] == 'ሰላም'


@pytest.mark.parametrize('name', ['{{name}}', '_____', 'bad\nname'])
def test_dashboard_rejects_placeholder_agent_names(setup, name):
    client, provider, _ = setup
    response = client.post(BASE + '/campaigns', headers=AUTH, json={'agent_name': name})
    assert response.status_code == 422
    assert provider.executions == 0

def test_analysis_retry_recovers_saved_completed_call_without_dialing(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client,cid,lead)
    provider.complete(request_id,None)
    client.post(BASE+f'/calls/{request_id}/sync',headers=AUTH)
    response = client.post(BASE+f'/calls/{request_id}/analysis/retry',headers=AUTH)
    assert response.status_code==200
    assert response.json()['result_state']=='ready'
    assert provider.executions==1 and provider.analysis_retries==1
    assert client.post(BASE+f'/calls/{request_id}/analysis/retry',headers=AUTH).status_code==200
    assert provider.analysis_retries==1


def test_analysis_retry_cannot_reprocess_an_active_call(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, request_id = dial(client,cid,lead)
    response=client.post(BASE+f'/calls/{request_id}/analysis/retry',headers=AUTH)
    assert response.status_code==409
    assert provider.executions==1 and provider.analysis_retries==0


def excel_bytes(rows):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    output = BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()


def test_excel_preview_normalizes_and_import_persists_without_dialing(setup, db):
    client, provider, _ = setup
    cid, _ = campaign_and_lead(client)
    data = excel_bytes([
        ['Name', 'Phone number'], ['ቤዛዊት', '0911 222 333'],
        ['Duplicate', '+251911222333'], ['Already saved', '+251900000001'],
        ['Numeric local', 712345678], ['Bad', 'not a number'],
        ['Formula', '=123456789'],
    ])
    path = BASE + f'/campaigns/{cid}/leads/import'
    response = client.post(path + '/preview', headers=AUTH, content=data)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview['valid'] == 2
    assert [r['status'] for r in preview['rows']] == ['valid', 'duplicate', 'duplicate', 'valid', 'invalid', 'invalid']
    assert preview['rows'][0]['phone_number'] == '+251911222333'
    assert preview['rows'][3]['phone_number'] == '+251712345678'
    assert len(db.scalars(select(RecruitmentLead)).all()) == 1  # Preview is read-only.
    payload = {'contacts': [{k: row[k] for k in ('name', 'phone_number')}
                            for row in preview['rows'] if row['status'] == 'valid'],
               'contact_source': 'Consented demo spreadsheet', 'contact_permission': False}
    assert client.post(path, headers=AUTH, json=payload).status_code == 400
    payload['contact_permission'] = True
    assert client.post(path, headers=AUTH, json=payload).json() == {'imported': 2, 'skipped': 0}
    assert client.post(path, headers=AUTH, json=payload).json() == {'imported': 0, 'skipped': 2}
    db.expire_all()
    leads = client.get(BASE + f'/campaigns/{cid}', headers=AUTH).json()['leads']
    assert len(leads) == 3 and any(row['name'] == 'ቤዛዊት' for row in leads)
    assert provider.submissions == 0
    assert client.post(path + '/preview', content=data).status_code == 401


def test_excel_import_rechecks_do_not_contact_after_preview(setup, db):
    client, provider, _ = setup
    cid, _ = campaign_and_lead(client)
    other_cid, other_lead = campaign_and_lead(client, phone='+251911222333')
    assert other_cid != cid
    path = BASE + f'/campaigns/{cid}/leads/import'
    sheet = excel_bytes([['name', 'phone_number'], ['Other', '0911222333']])
    assert client.post(path + '/preview', headers=AUTH, content=sheet).json()['valid'] == 1
    db.get(RecruitmentLead, other_lead).do_not_contact = True
    db.commit()
    result = client.post(path, headers=AUTH, json={
        'contacts': [{'name': 'Other', 'phone_number': '+251911222333'}],
        'contact_source': 'Test list', 'contact_permission': True,
    })
    assert result.json() == {'imported': 0, 'skipped': 1}
    assert client.post(path + '/preview', headers=AUTH, content=sheet).json()['rows'][0]['status'] == 'blocked'
    assert provider.submissions == 0


@pytest.mark.parametrize('rows', [
    [['Wrong', 'Headers'], ['Someone', '0911222333']],
    [['Name', 'Phone number']],
    [['Name', 'Phone', 'Phone number'], ['Someone', '0911222333', '0911222333']],
    [['Name', 'Phone number']] + [['Person', '0911222333']] * 2001,
])
def test_excel_rejects_bad_headers_empty_and_excess_rows(setup, rows):
    client, _, _ = setup
    cid = client.post(BASE + '/campaigns', headers=AUTH, json={}).json()['campaign_id']
    response = client.post(BASE + f'/campaigns/{cid}/leads/import/preview', headers=AUTH, content=excel_bytes(rows))
    assert response.status_code == 400, response.text


def test_excel_rejects_non_excel_and_oversized_upload(setup):
    client, _, _ = setup
    cid = client.post(BASE + '/campaigns', headers=AUTH, json={}).json()['campaign_id']
    path = BASE + f'/campaigns/{cid}/leads/import/preview'
    assert client.post(path, headers=AUTH, content=b'not an Excel file').status_code == 400
    assert client.post(path, headers=AUTH, content=b'x' * (2 * 1024 * 1024 + 1)).status_code == 413


def test_archived_campaigns_hide_without_deleting_history_and_cannot_dial(setup, db):
    from app.models.recruitment import RecruitmentCampaign
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    campaign = db.get(RecruitmentCampaign, cid)
    campaign.archived = True
    db.commit()
    assert client.get(BASE + '/campaigns', headers=AUTH).json()['campaigns'] == []
    saved = client.get(BASE + '/campaigns?include_archived=true', headers=AUTH).json()['campaigns']
    assert len(saved) == 1 and saved[0]['archived'] is True
    assert len(client.get(BASE + f'/campaigns/{cid}', headers=AUTH).json()['leads']) == 1
    response, _ = dial(client, cid, lead)
    assert response.status_code == 409
    assert provider.submissions == 0


def test_standard_prompt_uses_all_campaign_parameters(setup):
    import re
    from pathlib import Path
    from app.schemas.recruitment import VARIABLES
    client, provider, _ = setup
    prompt = Path('demo/besingularity/standard-prompt.md').read_text()
    assert set(re.findall(r'{{(\w+)}}', prompt)) == VARIABLES
    assert all(name not in prompt for name in ('Henok', 'ሄኖክ', 'Bezawit', 'ቤዛዊት'))
    campaign = client.post(BASE + '/campaigns', headers=AUTH, json={
        'name': 'Standard recruitment', 'prompt': prompt,
        'greeting': 'ሰላም {{recipient_name}}፣ ጤና ይስጥልኝ።',
    }).json()
    cid = campaign['campaign_id']
    assert client.post(BASE + f'/campaigns/{cid}/prepare', headers=AUTH).status_code == 200
    lead = client.post(BASE + f'/campaigns/{cid}/leads', headers=AUTH, json={
        'name': 'New recipient', 'phone_number': '+251900000002',
        'contact_source': 'Permitted spreadsheet', 'contact_permission': True,
    }).json()['lead_id']
    response, request_id = dial(client, cid, lead)
    assert response.status_code == 202
    sent = provider.bodies['proofcall-recruitment:' + request_id]
    assert sent['variables']['recipient_name'] == 'New recipient'
    assert sent['variables']['contact_source'] == 'Permitted spreadsheet'
    from app.recruitment_conversation import GREETING
    assert provider.definition['greeting'] == GREETING
    assert "Say exactly 'ሄሎ ሰላም ጤና ይስጥልኝ!'" in provider.definition['greeting']
    assert '{{recipient_name}} ነዎት?' not in provider.definition['greeting']


def test_campaign_archive_schema_upgrade_preserves_existing_rows(engine, monkeypatch):
    from sqlalchemy import text
    from app.db import session
    with engine.begin() as connection:
        connection.execute(text('ALTER TABLE recruitment_campaigns DROP COLUMN archived'))
        connection.execute(text("INSERT INTO recruitment_campaigns (campaign_id, revision, config, created_at) VALUES ('legacy', 1, '{}', '2026-11-25')"))
    monkeypatch.setattr(session, 'engine', engine)
    session._upgrade_legacy_sqlite_schema()
    session._upgrade_legacy_sqlite_schema()
    with engine.connect() as connection:
        assert connection.execute(text("SELECT archived FROM recruitment_campaigns WHERE campaign_id='legacy'")).scalar_one() == 0


def test_review_verifies_caller_evidence_and_rejects_unsupported_quotes(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    provider.complete(rid, analysis(evidence=[
        {'field': 'interest', 'quote': 'I am interested', 'turn_index': 1},
        {'field': 'identity_status', 'quote': 'Interested?', 'turn_index': 0},
        {'field': 'attendance_intent', 'quote': 'Invented quote', 'turn_index': 1},
    ]))
    client.post(BASE + f'/calls/{rid}/sync', headers=AUTH)
    response = client.get(BASE + f'/calls/{rid}/review', headers=AUTH)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['transcript']['caller_turns'] == 1
    assert [e['verified'] for e in result['evidence']] == [True, False, False]
    assert result['evidence'][0]['offset_seconds'] == 2
    assert result['evidence'][1]['quote'] == ''
    assert result['evidence'][2]['turn_index'] is None
    assert provider.executions == 1
    assert response.headers['cache-control'] == 'no-store'


def test_review_explains_missing_caller_transcription_without_assuming_silence(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    provider.transcript['turns'] = provider.transcript['turns'][:1]
    data = client.get(BASE + f'/calls/{rid}/review', headers=AUTH).json()
    assert data['transcript']['state'] == 'insufficient'
    assert 'does not establish silence' in data['analysis_notice']
    assert provider.executions == 1


@pytest.mark.parametrize('suffix', ['review', 'transcript', 'audio'])
def test_artifacts_require_authentication(setup, suffix):
    client, _, _ = setup
    assert client.get(BASE + '/calls/fake/' + suffix).status_code == 401


def test_audio_range_download_and_transcript_exports(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    root = BASE + f'/calls/{rid}'
    full = client.get(root + '/audio?download=true', headers=AUTH)
    assert full.content == provider.audio
    assert full.headers['content-disposition'].startswith('attachment;')
    response = client.get(root + '/audio', headers={**AUTH, 'Range': 'bytes=4-8'})
    assert response.status_code == 206 and response.content == provider.audio[4:9]
    assert response.headers['content-range'] == f'bytes 4-8/{len(provider.audio)}'
    response = client.get(root + '/audio', headers={**AUTH, 'Range': 'bytes=-4'})
    assert response.content == provider.audio[-4:]
    for bad in ('bytes=99999-', 'bytes=9-2', 'bytes=-0', 'bytes=0-1,3-4', 'bytes='+'9'*101+'-'):
        assert client.get(root + '/audio', headers={**AUTH, 'Range': bad}).status_code == 416
    text = client.get(root + '/transcript?format=txt', headers=AUTH)
    assert 'Caller' in text.text and 'Yes, I am interested.' in text.text
    assert client.get(root + '/transcript', headers=AUTH).json()['turns'][1]['role'] == 'caller'
    assert client.get(root + '/transcript?format=html', headers=AUTH).status_code == 400


def test_missing_artifacts_and_provider_errors_are_distinct(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    root = BASE + f'/calls/{rid}'
    provider.artifact_status = 404
    assert client.get(root + '/review', headers=AUTH).json()['transcript']['state'] == 'unavailable'
    assert client.get(root + '/audio', headers=AUTH).status_code == 404
    provider.artifact_status = 503
    assert client.get(root + '/review', headers=AUTH).json()['transcript']['state'] == 'error'
    assert client.get(root + '/audio', headers=AUTH).status_code == 502


def test_export_safely_encodes_spreadsheet_formulas(setup, db):
    import csv
    import io
    client, _, _ = setup
    cid, lead = campaign_and_lead(client)
    row = db.get(RecruitmentLead, lead)
    row.name = '=HYPERLINK("https://untrusted.test")'
    db.commit()
    dial(client, cid, lead)
    response = client.get(BASE + f'/campaigns/{cid}/export', headers=AUTH)
    rows = list(csv.reader(io.StringIO(response.text.lstrip('\ufeff'))))
    assert rows[1][0].startswith("'=") and rows[1][1].startswith("'+")
    assert response.headers['cache-control'] == 'no-store'


def test_artifacts_cannot_be_read_through_another_company_scope(setup, db):
    from app.models.employer import Employer
    client, _, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    db.add(Employer(company_id='co_other', name='Other'))
    db.commit()
    for suffix in ('review', 'audio', 'transcript'):
        assert client.get(f'/api/workspaces/co_other/recruitment/calls/{rid}/{suffix}', headers=AUTH).status_code == 404
    assert client.get(f'/api/workspaces/co_other/recruitment/campaigns/{cid}/export', headers=AUTH).status_code == 404


def test_new_analysis_schema_is_inline_and_legacy_results_remain_valid(setup):
    from app.schemas.recruitment import RecruitmentConfig, RecruitmentOutcome, assistant_payload
    schema = assistant_payload(RecruitmentConfig())['definition']['analysis_schema']
    assert '$ref' not in json.dumps(schema) and '$defs' not in schema
    assert schema['properties']['evidence']['items']['properties']['turn_index']['type'] == 'integer'
    assert RecruitmentOutcome.model_validate(analysis()).evidence == []


def test_legacy_prepared_campaign_keeps_original_variable_contract(setup, db):
    from app.models.recruitment import RecruitmentCampaign
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    campaign = db.get(RecruitmentCampaign, cid)
    campaign.config = {k:v for k,v in campaign.config.items() if k != 'callback_number'}
    db.commit()
    response, rid = dial(client, cid, lead)
    assert response.status_code == 202
    assert 'callback_number' not in provider.bodies['proofcall-recruitment:'+rid]['variables']


def test_contact_edits_preserve_past_call_context_and_opt_out(setup, db):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    provider.complete(rid, analysis(do_not_contact=True, outcome='stop_requested'))
    client.post(BASE + f'/calls/{rid}/sync', headers=AUTH)
    original = db.get(RecruitmentLead, lead)
    payload = {'name': 'Corrected name', 'phone_number': original.phone_number,
               'contact_source': 'Corrected actual source', 'contact_permission': True}
    response = client.put(BASE + f'/campaigns/{cid}/leads/{lead}', headers=AUTH, json=payload)
    assert response.status_code == 200
    db.refresh(original)
    assert original.name == 'Corrected name' and original.do_not_contact
    view = client.get(BASE + f'/campaigns/{cid}', headers=AUTH).json()['calls'][0]
    assert view['contact_name'] == 'Demo contact' and view['contact_source'] == 'Consented test list'
    assert client.put(BASE + f'/campaigns/{cid}/leads/{lead}', headers=AUTH,
                      json={**payload, 'phone_number': '+251900000099'}).status_code == 400
    assert dial(client, cid, lead)[0].status_code == 409


def test_contact_cannot_be_edited_while_submission_is_outstanding(setup):
    client, _, _ = setup
    cid, lead = campaign_and_lead(client)
    dial(client, cid, lead)
    response = client.put(BASE + f'/campaigns/{cid}/leads/{lead}', headers=AUTH, json={
        'name':'Changed', 'phone_number':'+251900000001', 'contact_source':'Actual source', 'contact_permission':True})
    assert response.status_code == 409


def test_preparation_uses_evidence_based_analysis_contract(setup):
    from app.schemas.recruitment import PITCH_ANALYSIS_INSTRUCTIONS
    client, provider, _ = setup
    campaign_and_lead(client)
    assert provider.definition['analysis_instructions'] == PITCH_ANALYSIS_INSTRUCTIONS
    assert provider.definition['metadata']['analysis_contract'] == 'recruitment-analysis-v6-focused'
    assert len(provider.definition['analysis_instructions']) <= 4000
    assert provider.executions == 0


def test_fallback_recognition_warning_survives_review_and_exports(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    provider.transcript['caller_transcript_source'] = 'conversation_fallback'
    root = BASE + '/calls/' + rid
    review = client.get(root + '/review', headers=AUTH).json()
    assert review['transcript']['source'] == 'conversation_fallback'
    assert 'incorrect words or languages' in review['analysis_notice']
    assert review['transcript']['warning'] in client.get(root + '/transcript?format=txt', headers=AUTH).text
    provider.transcript['caller_transcript_source'] = 'gemini_transcribe_postcall'
    assert client.get(root + '/review', headers=AUTH).json()['transcript']['warning'] == ''
    provider.transcript['reprocessed_from_saved_audio'] = True
    reviewed = client.get(root + '/review', headers=AUTH).json()
    assert 'reprocessed' in reviewed['analysis_notice']
    assert reviewed['transcript']['review_note'] in client.get(root + '/transcript?format=txt', headers=AUTH).text


def test_prepared_schedule_has_deterministic_ethiopian_wording_and_both_sessions(setup):
    from app.schemas.recruitment import RecruitmentConfig, assistant_payload
    config = RecruitmentConfig(training_date='2026-12-15', session_one='08:30 morning', session_two='13:30 afternoon', clock_convention='24h')
    definition = assistant_payload(config)['definition']
    spoken = definition['metadata']['recruitment_facts']['schedule']['spoken']
    assert 'ታኅሣሥ 6፣ 2019 ዓ.ም.' in str(spoken)
    assert 'ከጠዋቱ ሁለት ሰዓት ከሰላሳ ደቂቃ' in str(spoken) and 'ከቀኑ ሰባት ሰዓት ከሰላሳ ደቂቃ' in str(spoken)
    assert 'Do not ask for a session choice, work preference, attendance confirmation or registration' in definition['instructions']
    assert 'Give BOTH configured sessions as alternatives' in definition['instructions']
    assert "Wait for a new caller reply" in definition['instructions']
    assert "Do not say goodbye or end_call in this question turn" in definition['instructions']
    assert "A clear no-more-questions reply" in definition['instructions']
    assert "Follow the system VOICE AND LANGUAGE policy" in definition['instructions']
    from app.agent_content_loader import agent_text
    assert "warm, unhurried telephone manner" in agent_text("system", "instructions")
    assert "immediately call end_call" not in definition['instructions']


def test_review_repairs_only_unique_exact_caller_quote_references(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    provider.complete(rid, analysis(evidence=[{'field': 'interest', 'quote': 'I am interested', 'turn_index': 0}]))
    client.post(BASE + f'/calls/{rid}/sync', headers=AUTH)
    root = BASE + f'/calls/{rid}/review'
    entry = client.get(root, headers=AUTH).json()['evidence'][0]
    assert entry['verified'] and entry['anchor_repaired'] and entry['turn_index'] == 1
    provider.transcript['turns'].append({'role': 'caller', 'text': 'I am interested', 'offset_seconds': 5})
    entry = client.get(root, headers=AUTH).json()['evidence'][0]
    assert not entry['verified'] and not entry['anchor_repaired']


def test_fallback_recognition_analysis_requires_review_without_losing_findings(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    provider.complete(rid, analysis())
    call = provider.calls['proofcall-recruitment:' + rid]
    call['result']['transcript'] = {'caller_transcript_source': 'conversation_fallback', 'turns': provider.transcript['turns']}
    response = client.post(BASE + f'/calls/{rid}/sync', headers=AUTH)
    assert response.status_code == 200
    value = response.json()
    assert value['result_state'] == 'needs_review' and value['result']['interest'] == 'yes'
    assert not value['outstanding']


def test_real_provider_quality_metadata_requires_review_without_inline_transcript(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    provider.complete(rid, analysis())
    call = provider.calls['proofcall-recruitment:' + rid]
    call['result']['transcript_quality'] = {'caller_transcript_source': 'conversation_fallback'}
    response = client.post(BASE + f'/calls/{rid}/sync', headers=AUTH)
    assert response.status_code == 200
    value = response.json()
    assert value['result_state'] == 'needs_review' and value['result']['interest'] == 'yes'
    assert not value['outstanding']


def test_call_schedule_converts_without_changing_the_canonical_campaign_date(setup):
    from app.schemas.recruitment import RecruitmentConfig
    from app.services.recruitment_service import variables
    config = RecruitmentConfig(training_date='2026-12-15', session_one='08:30 morning', session_two='13:30 afternoon', clock_convention='24h')
    first = variables(config)
    assert first['training_date'] == 'ታኅሣሥ 6፣ 2019 ዓ.ም.'
    assert first['clock_convention'] == 'ethiopian'
    assert 'ሁለት' in first['session_one'] and 'ሰባት' in first['session_two']
    assert config.training_date == '2026-12-15'
    local = config.model_copy(update={k: first[k] for k in ('clock_convention','session_one','session_two')})
    assert variables(local) == first


def test_repeat_calls_keep_independent_history_results_and_artifacts(setup, db):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    saved = []
    for index in range(2):
        response, rid = dial(client, cid, lead)
        assert response.status_code == 202
        provider_id = response.json()['provider_call_id']
        caption = f'Caller response in call {index + 1}'
        audio = f'RIFF-separate-call-{index + 1}'.encode()
        provider.artifacts[provider_id] = {
            'transcript': {'turns': [{'role': 'caller', 'text': caption, 'offset_seconds': 0}]},
            'audio': audio,
        }
        provider.complete(rid, analysis(summary=f'Summary for call {index + 1}'))
        assert client.post(BASE + f'/calls/{rid}/sync', headers=AUTH).status_code == 200
        saved.append((rid, provider_id, caption, audio))

    calls = client.get(BASE + f'/campaigns/{cid}', headers=AUTH).json()['calls']
    assert len(calls) == 2
    assert len({c['request_id'] for c in calls}) == 2
    assert len({c['provider_call_id'] for c in calls}) == 2
    assert len({c['phone_number'] for c in calls}) == 1
    assert all(not c['outstanding'] for c in calls)
    for index, (rid, provider_id, caption, audio) in enumerate(saved):
        root = BASE + f'/calls/{rid}'
        review = client.get(root + '/review', headers=AUTH).json()
        assert review['call']['provider_call_id'] == provider_id
        assert review['call']['result']['summary'] == f'Summary for call {index + 1}'
        assert review['transcript']['turns'][0]['text'] == caption
        download = client.get(root + '/audio?download=true', headers=AUTH)
        assert download.content == audio
        assert f'conversation-{rid}.wav' in download.headers['content-disposition']
        for format in ('json', 'txt'):
            download = client.get(root + '/transcript?format=' + format, headers=AUTH)
            assert caption in download.text
            assert f'transcript-{rid}.{format}' in download.headers['content-disposition']
    # Retrying a previous submission is idempotent, never a replacement or third call.
    replay, _ = dial(client, cid, lead, saved[0][0])
    assert replay.json()['provider_call_id'] == saved[0][1]
    assert provider.executions == 2
    assert len(client.get(BASE + f'/campaigns/{cid}', headers=AUTH).json()['calls']) == 2


def test_native_ethiopian_schedule_persists_and_reaches_provider_without_hour_conversion(setup, db):
    client, provider, _ = setup
    config = client.get(BASE + '/defaults', headers=AUTH).json()['config']
    assert config['training_calendar'] == 'ethiopian'
    config.update(training_date='2019-13-06', session_one='ከጠዋቱ 2:30', session_two='ከቀኑ 7:30')
    response = client.post(BASE + '/campaigns', headers=AUTH, json=config)
    assert response.status_code == 201, response.text
    cid = response.json()['campaign_id']
    assert response.json()['config']['training_date'] == '2019-13-06'
    assert client.post(BASE + f'/campaigns/{cid}/prepare', headers=AUTH).status_code == 200
    assert 'ጳጉሜን 6፣ 2019 ዓ.ም.' in str(provider.definition['metadata']['recruitment_facts']['schedule']['spoken'])
    contact = client.post(BASE + f'/campaigns/{cid}/leads', headers=AUTH, json={
        'name':'Recipient', 'phone_number':'+251900000001', 'contact_source':'Actual source', 'contact_permission':True})
    response, rid = dial(client, cid, contact.json()['lead_id'])
    assert response.status_code == 202
    sent = provider.bodies['proofcall-recruitment:' + rid]['variables']
    assert sent['training_date'] == 'ጳጉሜን 6፣ 2019 ዓ.ም.'
    assert sent['session_one'] == 'ከጠዋቱ 2:30'
    assert sent['session_two'] == 'ከቀኑ 7:30'
    assert db.get(RecruitmentCall, rid).campaign_snapshot['training_calendar'] == 'ethiopian'


def test_recognition_uncertainty_is_visible_and_never_marked_ready(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    provider.complete(rid, analysis('incomplete', interest='unknown', recognition_uncertainties=['The caller wording is unclear.']))
    call = client.post(BASE + f'/calls/{rid}/sync', headers=AUTH).json()
    assert call['result_state'] == 'needs_review'
    assert call['result']['interest'] == 'unknown'
    assert call['result']['recognition_uncertainties']
    assert 'uncertain' in call['error']


def test_review_does_not_mislabel_legacy_lifecycle_duration_as_connected_duration(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    state=provider.calls['proofcall-recruitment:' + rid]
    state['duration_seconds']=83.5
    root=BASE+f'/calls/{rid}/review'
    assert client.get(root, headers=AUTH).json()['timing']['connected_seconds'] is None
    state.update(duration_seconds=60.3,duration_measurement='measured',request_lifecycle_seconds=83.5,processing_seconds=9.2)
    timing=client.get(root, headers=AUTH).json()['timing']
    assert timing == {'connected_seconds':60.3,'request_lifecycle_seconds':83.5,'processing_seconds':9.2}


def test_callback_speech_preserves_pairs_zeros_and_international_digits():
    from app.schemas.recruitment import callback_pronunciation
    result = callback_pronunciation('0901591903')
    assert result['groups'] == ['09', '01', '59', '19', '03']
    assert result['amharic'] == 'ዜሮ ዘጠኝ፣ ዜሮ አንድ፣ ሃምሳ ዘጠኝ፣ አሥራ ዘጠኝ፣ ዜሮ ሦስት'
    for number in ('0010206099007', '+251901591903', '0901591903'):
        spoken = callback_pronunciation(number)
        assert ''.join(spoken['groups']) == number.removeprefix('+')
        assert all(len(group) == 2 for group in spoken['groups'][:-1])
        assert bool(spoken['amharic'].startswith('ፕላስ')) == number.startswith('+')


def test_voice_transport_failure_cannot_appear_as_confirmed_task_completion(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    provider.complete(rid, analysis())
    provider.calls['proofcall-recruitment:' + rid]['result']['transcript_quality'] = {
        'caller_transcript_source': 'gemini_transcribe_postcall',
        'call_failure_reason': 'audio_transport_failed',
    }
    result = client.post(BASE + f'/calls/{rid}/sync', headers=AUTH).json()
    assert result['result_state'] == 'needs_review'
    assert 'transport failure' in result['error']


def test_new_contract_contradictory_outcome_cannot_become_ready(setup):
    client, provider, _ = setup
    cid, lead = campaign_and_lead(client)
    _, rid = dial(client, cid, lead)
    provider.complete(rid, analysis('not_interested', interest='yes', identity_status='confirmed',
                                  invitation_status='offered', recognition_uncertainties=[]))
    result = client.post(BASE + f'/calls/{rid}/sync', headers=AUTH).json()
    assert result['result_state'] == 'needs_review'
    assert result['result'] is None

"""Durable worker/API/analytics integration using synthetic training evidence only."""

from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4
import json
import pytest
from sqlalchemy import select
from app.models.recruitment import (
    RecruitmentCall as Call,
    RecruitmentLead as Lead,
    RecruitmentCampaign as Campaign,
)
from app.models.training_intelligence import (
    TrainingAnalysisJob as Job,
    TrainingAnalysisRevision as Revision,
    TrainingAnalysisHead as Head,
    TrainingAnalyticsSnapshot as Snapshot,
)
from app.services import training_intelligence as reports, recruitment_service as calls
from tests.integration.test_recruitment_demo import setup, AUTH, BASE  # noqa: F401

# Pytest discovers the imported setup fixture; tests request it by name.
# ruff: noqa: F811
from tests.integration.test_post_orientation_training import training

pytestmark = pytest.mark.integration


@pytest.fixture
def data():
    return json.loads(
        (
            Path(__file__).parents[1] / "fixtures/training_intelligence_success.json"
        ).read_text()
    )


def make_call(
    db,
    remote,
    data,
    cid="training-test",
    lead="recipient-a",
    status="completed",
    stamp=None,
):
    if not db.get(Campaign, cid):
        db.add(Campaign(campaign_id=cid, config=training().model_dump(mode="json")))
        db.flush()
    if not db.get(Lead, lead):
        db.add(
            Lead(
                lead_id=lead,
                campaign_id=cid,
                name="Synthetic recipient",
                phone_number="+251900000001",
                contact_source="Synthetic test list",
            )
        )
        db.flush()
    rid = str(uuid4())
    current = Call(
        request_id=rid,
        provider_call_id=rid,
        campaign_id=cid,
        lead_id=lead,
        status=status,
        request_payload={},
        context_hash=calls.context_hash(remote),
        replay_until=datetime.utcnow() + timedelta(days=1),
        campaign_snapshot={"purpose": reports.PURPOSE},
        result=deepcopy(data["analysis"]),
        created_at=stamp or datetime.utcnow(),
    )
    db.add(current)
    db.commit()
    return current


def queue(db, current, data):
    reports.stage(
        db,
        current,
        {
            "status": current.status,
            "connected_at": "2026-01-01T09:00:00Z",
            "duration_seconds": 30.0,
            "duration_measurement": "measured",
            "result": {"analysis": data["analysis"]},
        },
    )
    db.commit()


def attach(provider, current, data):
    t = deepcopy(data["transcript"])
    t["call_id"] = current.provider_call_id
    t["training_report"]["call_id"] = current.provider_call_id
    provider.artifacts[current.provider_call_id] = {"transcript": t}
    provider.calls[current.provider_call_id] = {
        "id": current.provider_call_id,
        "status": current.status,
        "connected_at": "2026-01-01T09:00:00Z",
        "duration_seconds": 30.0,
        "duration_measurement": "measured",
        "assistant_id": current.request_payload.get(
            "assistant_id", "synthetic-assistant"
        ),
        "assistant_version": current.request_payload.get("assistant_version", 1),
        "result": {"analysis": data["analysis"]},
    }


def ready(setup, db, data, **kwargs):
    client, provider, remote = setup
    current = make_call(db, remote, data, **kwargs)
    attach(provider, current, data)
    queue(db, current, data)
    assert reports.process_jobs(db, remote) == 1
    return current


def test_worker_is_idempotent_and_never_dials(setup, db, data):
    current = ready(setup, db, data)
    client, provider, remote = setup
    assert reports.process_jobs(db, remote) == 0
    queue(db, current, data)
    assert reports.process_jobs(db, remote) == 0
    assert len(db.scalars(select(Revision)).all()) == 1
    assert provider.executions == provider.submissions == 0
    assert reports.detail(db, current.campaign_id, current.request_id)["revision"]


def test_attempts_unique_recipients_funnel_and_rates(setup, db, data):
    a = ready(setup, db, data)
    ready(setup, db, data)
    client, provider, remote = setup
    c = make_call(db, remote, data, lead="recipient-b", status="failed")
    queue(db, c, {**data, "analysis": None})
    report = reports.overview(db, a.campaign_id)
    assert report["metrics"]["attempts"] == 3
    assert report["metrics"]["unique_recipients"] == 2
    assert report["metrics"]["analyzed"] == 2
    assert report["funnel"]["invitation_completed"] == 2
    assert report["unique_recipients_by_stage"]["invitation_completed"] == 1
    assert report["metrics"]["analysis_coverage"] == {
        "numerator": 2,
        "denominator": 3,
        "value": 2 / 3,
    }
    assert report["metrics"]["average_measured_duration_seconds"] == 30
    assert sum(report["outcomes"].values()) == 3
    assert sum(d["attempts"] for d in report["trends"]) == 3


def test_empty_denominators_are_unknown(setup, db):
    db.add(Campaign(campaign_id="empty", config=training().model_dump(mode="json")))
    db.commit()
    report = reports.overview(db, "empty")
    assert report["metrics"]["invitation_completion_rate"]["value"] is None
    assert report["metrics"]["average_measured_duration_seconds"] is None


@pytest.mark.parametrize(
    "mutation", ["fabricated", "speaker", "index", "version", "call", "missing_report"]
)
def test_invalid_evidence_or_artifact_cannot_publish(setup, db, data, mutation):
    client, provider, remote = setup
    current = make_call(db, remote, data)
    attach(provider, current, data)
    t = provider.artifacts[current.request_id]["transcript"]
    if mutation == "fabricated":
        data["analysis"]["intelligence"]["components"][0]["quote"] = "not spoken"
    elif mutation == "speaker":
        t["turns"][1]["role"] = "caller"
    elif mutation == "index":
        data["analysis"]["intelligence"]["components"][0]["turn_index"] = 999
    elif mutation == "version":
        t["training_report"]["transcript_version"] = "wrong"
    elif mutation == "call":
        t["call_id"] = "another-call"
    elif mutation == "missing_report":
        t.pop("training_report")
    queue(db, current, data)
    assert reports.process_jobs(db, remote) == 0
    assert not db.get(Head, current.request_id)
    assert db.get(Job, current.request_id).attempts == 1
    assert provider.executions == 0


def test_bounded_retries_and_manual_refresh(setup, db, data):
    client, provider, remote = setup
    current = make_call(db, remote, data)
    queue(db, current, data)
    provider.artifact_status = 503
    now = datetime.utcnow()
    for n in range(3):
        reports.process_jobs(db, remote, now=now + timedelta(hours=n + 1))
    assert db.get(Job, current.request_id).status == "failed"
    provider.artifact_status = 200
    attach(provider, current, data)
    result = reports.reprocess(db, current.campaign_id, current.request_id)
    assert result["telephone_calls_created"] == 0
    assert reports.process_jobs(db, remote) == 1
    assert provider.executions == 0


def test_missing_failed_upstream_analysis_is_actionable_and_not_retried_as_none(setup,db,data):
    client,provider,remote=setup
    current=make_call(db,remote,data);attach(provider,current,data);queue(db,current,data)
    provider.calls[current.provider_call_id]['result']={'analysis_error':'training_missing_evidence'}
    job=db.get(Job,current.request_id);job.payload={**job.payload,'analysis':None};db.commit()
    assert reports.process_jobs(db,remote)==0
    job=db.get(Job,current.request_id)
    assert job.status=='failed'
    assert job.attempts==1
    assert 'Regenerate analysis' in job.last_error
    assert 'NoneType' not in job.last_error
    assert not db.get(Head,current.request_id)
    assert provider.executions==0


def test_late_job_cannot_overwrite_new_generation(setup, db, data, monkeypatch):
    client, provider, remote = setup
    current = make_call(db, remote, data)
    attach(provider, current, data)
    queue(db, current, data)
    original = remote.get_transcript

    def racing(call_id):
        result = original(call_id)
        job = db.get(Job, current.request_id)
        job.generation += 1
        job.status = "pending"
        job.lease_token = None
        job.lease_until = None
        db.commit()
        return result

    monkeypatch.setattr(remote, "get_transcript", racing)
    assert reports.process_jobs(db, remote) == 0
    assert db.get(Head, current.request_id) is None


def test_changed_analysis_creates_revision_and_replaces_head(setup, db, data):
    current = ready(setup, db, data)
    client, provider, remote = setup
    first = db.get(Head, current.request_id).revision_id
    data["analysis"]["intelligence"]["short_summary"] = (
        "A revised evidence-based summary."
    )
    queue(db, current, data)
    assert reports.process_jobs(db, remote) == 1
    assert db.get(Head, current.request_id).revision_id != first
    assert len(db.scalars(select(Revision)).all()) == 2
    assert reports.overview(db, current.campaign_id)["metrics"]["analyzed"] == 1


def test_old_campaign_excluded(setup, db, data):
    client, provider, remote = setup
    current = make_call(db, remote, data)
    current.campaign_snapshot = {"purpose": "recruitment"}
    db.commit()
    queue(db, current, data)
    assert db.get(Job, current.request_id) is None
    assert reports.overview(db, current.campaign_id)["metrics"]["attempts"] == 0


def test_filters_pagination_export_are_consistent(setup, db, data):
    current = ready(setup, db, data)
    ready(setup, db, data, lead="recipient-b")
    client, provider, remote = setup
    base = BASE + f"/campaigns/{current.campaign_id}/training"
    page = client.get(base + "/calls?limit=1", headers=AUTH)
    assert page.status_code == 200, page.text
    assert page.json()["total"] == 2 and len(page.json()["items"]) == 1
    nxt = client.get(base + "/calls?limit=1&offset=1", headers=AUTH).json()
    assert nxt["items"][0]["request_id"] != page.json()["items"][0]["request_id"]
    filtered = client.get(base + "/overview?outcome=wrong_person", headers=AUTH).json()
    assert filtered["metrics"]["attempts"] == 0
    export = client.get(base + "/export?format=csv&outcome=wrong_person", headers=AUTH)
    assert len(export.text.splitlines()) == 1
    excel = client.get(base + "/export?format=xlsx", headers=AUTH)
    assert excel.content.startswith(b"PK")
    assert page.headers["cache-control"] == "no-store"
    assert client.get(base + "/calls?limit=101", headers=AUTH).status_code == 422
    assert (
        client.get(
            base + "/overview?start=2026-01-01T00:00:00", headers=AUTH
        ).status_code
        == 422
    )


def test_endpoint_auth_and_cross_campaign_scope(setup, db, data):
    current = ready(setup, db, data)
    client, _, _ = setup
    assert (
        client.get(
            BASE + f"/campaigns/{current.campaign_id}/training/overview"
        ).status_code
        == 401
    )
    db.add(Campaign(campaign_id="other", config=training().model_dump(mode="json")))
    db.commit()
    assert (
        client.get(
            BASE + f"/campaigns/other/training/calls/{current.request_id}", headers=AUTH
        ).status_code
        == 404
    )


def test_summary_cached_for_exact_scope_and_data(setup, db, data):
    current = ready(setup, db, data)
    a = reports.summary(db, current.campaign_id)
    b = reports.summary(db, current.campaign_id)
    assert a["id"] == b["id"] and a["state"] == "not_generated"
    reports.summary(db, current.campaign_id, refresh=True)

    class Fake:
        name = "synthetic-only"
        calls = 0

        def complete_json(self, **kwargs):
            self.calls += 1
            assert "Synthetic recipient" not in kwargs["user"]
            assert "turns" not in kwargs["user"]
            return {
                "executive_summary": "Validated invitations are present in this cohort.",
                "findings": [
                    {
                        "topic": "Invitation delivery",
                        "observation": "Transport-confirmed invitations were recorded.",
                        "metric_refs": ["analyzed"],
                        "evidence_refs": [],
                    }
                ],
                "recommendations": [],
            }

    provider = Fake()
    assert reports.process_summaries(db, provider) == 1
    assert reports.process_summaries(db, provider) == 0
    assert provider.calls == 1
    assert reports.summary(db, current.campaign_id)["state"] == "ready"
    ready(setup, db, data)
    assert reports.summary(db, current.campaign_id)["id"] != a["id"]


def test_narrative_unknown_references_and_numeric_claims_rejected(data):
    payload = {"metrics": {"attempts": 3}, "examples": [{"id": "fees:0"}]}
    base = {
        "executive_summary": "Evidence is limited.",
        "findings": [],
        "recommendations": [],
    }
    assert reports.validate_narrative(base, payload) == base
    for change in (
        {**base, "executive_summary": "There were 10 calls."},
        {
            **base,
            "findings": [
                {
                    "topic": "Fee",
                    "observation": "Review fees.",
                    "metric_refs": ["fabricated"],
                    "evidence_refs": [],
                }
            ],
        },
    ):
        with pytest.raises(ValueError):
            reports.validate_narrative(change, payload)


def test_deletion_invalidates_derived_caches_only_on_explicit_flow(setup, db, data):
    current = ready(setup, db, data)
    reports.summary(db, current.campaign_id)
    reports.invalidate_derived(db, current.request_id)
    assert db.get(Head, current.request_id) is None
    assert db.scalars(select(Snapshot)).all() == []
    assert db.get(Call, current.request_id) is not None


def test_expired_derived_evidence_cannot_be_restaged(setup, db, data):
    current = ready(setup, db, data)
    reports.invalidate_derived(db, current.request_id)
    queue(db, current, data)
    assert db.get(Job, current.request_id) is None
    assert current.result is None
    with pytest.raises(ValueError):
        reports.reprocess(db, current.campaign_id, current.request_id)


def test_extended_filters_and_unique_population_share_one_cohort(setup, db, data):
    current = ready(setup, db, data)
    ready(setup, db, data)
    client, provider, remote = setup
    base = BASE + f"/campaigns/{current.campaign_id}/training"
    query = "identity=confirmed&permission=granted&orientation=yes&invitation=completed&duration_min=20&duration_max=40&connection=connected&count_unit=recipients"
    assert client.get(base + "/calls?" + query, headers=AUTH).json()["total"] == 1
    assert (
        client.get(base + "/overview?" + query, headers=AUTH).json()["metrics"][
            "attempts"
        ]
        == 1
    )
    assert (
        len(client.get(base + "/export?" + query, headers=AUTH).text.splitlines()) == 2
    )
    assert (
        client.get(
            base + "/overview?duration_min=50&duration_max=10", headers=AUTH
        ).status_code
        == 422
    )
    assert (
        client.get(base + "/overview?identity=garbage", headers=AUTH).status_code == 422
    )
    assert (
        client.get(
            base + "/overview?question_topic=fabricated", headers=AUTH
        ).status_code
        == 422
    )


def test_retention_checker_uses_authoritative_gone_only(setup, db, data):
    current = ready(setup, db, data)
    client, provider, remote = setup
    head = db.get(Head, current.request_id)
    head.verified_at = datetime.utcnow() - timedelta(days=2)
    db.commit()
    provider.artifact_status = 404
    reports.check_retention(db, remote)
    assert db.get(Head, current.request_id) is not None
    head.verified_at = datetime.utcnow() - timedelta(days=2)
    db.commit()
    provider.artifact_status = 410
    reports.check_retention(db, remote)
    assert db.get(Head, current.request_id) is None and current.result is None


def test_regeneration_is_durable_and_does_not_call_provider_in_request(
    setup, db, data, monkeypatch
):
    current = ready(setup, db, data)
    client, provider, remote = setup
    invocations = []

    def regenerate(call_id, **kwargs):
        invocations.append((call_id, kwargs))
        value = deepcopy(data["analysis"])
        value["intelligence"]["short_summary"] = "Refreshed evidence-based summary."
        return {"id": call_id, "status": "completed", "result": {"analysis": value}}

    monkeypatch.setattr(remote, "reprocess_training_analysis", regenerate)
    result = reports.reprocess(
        db, current.campaign_id, current.request_id, regenerate=True
    )
    assert result["mode"] == "regenerate_analysis" and not invocations
    assert reports.process_jobs(db, remote) == 1 and len(invocations) == 1
    assert (
        db.get(Call, current.request_id).result["intelligence"]["short_summary"]
        == "Refreshed evidence-based summary."
    )
    assert provider.executions == provider.submissions == 0


def test_aggregate_reports_do_not_read_full_transcripts(setup, db, data):
    from sqlalchemy import event

    current = ready(setup, db, data)
    cid = current.campaign_id
    db.expunge_all()
    statements = []

    def observe(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(db.bind, "before_cursor_execute", observe)
    try:
        result = reports.overview(db, cid)
    finally:
        event.remove(db.bind, "before_cursor_execute", observe)
    assert result["metrics"]["analyzed"] == 1
    assert not any(
        "training_analysis_revisions.transcript" in statement
        for statement in statements
    )


def test_company_sessions_cannot_read_or_reprocess_other_company_training(
    setup, db, data
):
    from tests.integration.test_company_workspaces import provision, activate

    current = ready(setup, db, data)
    client, provider, remote = setup
    a = provision(client, "Training Company A", "training.owner.a")
    headers = activate(client, a)
    b = provision(client, "Training Company B", "training.owner.b")
    campaign = db.get(Campaign, current.campaign_id)
    campaign.company_id = a["company_id"]
    db.commit()
    own = (
        "/api/workspaces/"
        + a["company_id"]
        + "/recruitment/campaigns/"
        + current.campaign_id
        + "/training"
    )
    wrong = (
        "/api/workspaces/"
        + b["company_id"]
        + "/recruitment/campaigns/"
        + current.campaign_id
        + "/training"
    )
    assert client.get(own + "/overview", headers=headers).status_code == 200
    assert client.get(wrong + "/overview", headers=headers).status_code in {403, 404}
    assert client.post(
        wrong + "/calls/" + current.request_id + "/reprocess", headers=headers
    ).status_code in {403, 404}
    no_csrf = {"Cookie": headers["Cookie"]}
    assert (
        client.post(
            own + "/calls/" + current.request_id + "/reprocess", headers=no_csrf
        ).status_code
        == 403
    )
    assert provider.executions == 0


def test_concurrent_first_summary_requests_deduplicate_snapshot(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.db.base import Base

    engine = create_engine(
        "sqlite:///" + str(tmp_path / "summary-race.sqlite"),
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Campaign(campaign_id="race", config=training().model_dump(mode="json")))
        db.commit()

    def read_summary(_):
        with Session(engine) as db:
            return reports.summary(db, "race")["id"]

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(read_summary, range(8)))
        assert len(set(ids)) == 1
        with Session(engine) as db:
            assert len(db.scalars(select(Snapshot)).all()) == 1
    finally:
        engine.dispose()


def test_reprocessing_preserves_measured_connection_and_duration(setup, db, data):
    current = ready(setup, db, data)
    client, provider, remote = setup
    before = reports.overview(db, current.campaign_id)["metrics"]
    reports.reprocess(db, current.campaign_id, current.request_id)
    assert reports.process_jobs(db, remote) == 1
    after = reports.overview(db, current.campaign_id)["metrics"]
    for field in (
        "connected",
        "meaningful_conversations",
        "average_measured_duration_seconds",
        "total_measured_duration_seconds",
    ):
        assert before[field] == after[field]
    assert after["connected"] == 1 and after["average_measured_duration_seconds"] == 30


def test_minimal_webhook_recovers_operational_facts_from_owned_status(
    setup, db, data, monkeypatch
):
    client, provider, remote = setup
    current = make_call(db, remote, data)
    attach(provider, current, data)
    reports.stage(
        db, current, {"status": "completed", "result": {"analysis": data["analysis"]}}
    )
    db.commit()
    monkeypatch.setattr(
        remote,
        "get_call",
        lambda call_id: {
            "id": call_id,
            "status": "completed",
            "connected_at": "2026-01-01T09:00:00Z",
            "duration_seconds": 42.0,
            "duration_measurement": "measured",
            "result": {"analysis": data["analysis"]},
        },
    )
    assert reports.process_jobs(db, remote) == 1
    metrics = reports.overview(db, current.campaign_id)["metrics"]
    assert (
        metrics["connected"] == 1 and metrics["average_measured_duration_seconds"] == 42
    )


def agent_led_data(data):
    value=deepcopy(data)
    runtime=value['transcript']['recruitment_runtime']
    runtime.update(execution_mode='agent_led',analysis_contract_version=2)
    runtime['audio_delivery_events']=[{'event_id':e['event_id'],'response_id':e['response_id'],'method':'backend_transmission_plus_estimated_device_tail'} for e in runtime.pop('delivery_events')]
    value['transcript']['transcript_version']='agent-led-synthetic-version'
    value['transcript']['training_report']['transcript_version']='agent-led-synthetic-version'
    return value


def test_agent_led_passive_delivery_contract_reaches_dashboard_without_dialing(setup,db,data):
    candidate=agent_led_data(data)
    current=ready(setup,db,candidate)
    head=db.get(Head,current.request_id)
    assert head is not None
    revision=db.get(Revision,head.revision_id)
    assert revision.provenance['execution_mode']=='agent_led'
    assert revision.analysis['training_invitation_status']=='completed'
    assert revision.provenance['analysis_contract_version']==2


def test_agent_led_report_cannot_claim_delivery_without_passive_transport(data):
    candidate=agent_led_data(data)
    candidate['transcript']['recruitment_runtime']['audio_delivery_events']=[]
    with pytest.raises(ValueError,match='matching passive audio evidence'):
        reports.report_for(candidate['analysis'],candidate['transcript'])


def test_agent_led_unknown_contract_fails_closed(data):
    candidate=agent_led_data(data)
    candidate['transcript']['recruitment_runtime']['analysis_contract_version']=999
    with pytest.raises(ValueError,match='Unsupported agent-led'):
        reports.report_for(candidate['analysis'],candidate['transcript'])

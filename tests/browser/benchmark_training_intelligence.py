from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app import models
from app.db.base import Base
from app.models.recruitment import (
    RecruitmentCall as Call,
    RecruitmentLead as Lead,
    RecruitmentCampaign as Campaign,
)
from app.models.training_intelligence import (
    TrainingAnalysisRevision as Revision,
    TrainingAnalysisHead as Head,
)
from app.services.training_intelligence import overview, calls_page
from tests.integration.test_post_orientation_training import training
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter
import json

engine = create_engine("sqlite://")
Base.metadata.create_all(engine)
data = json.loads(Path("tests/fixtures/training_intelligence_success.json").read_text())
with Session(engine) as db:
    db.add(
        Campaign(
            campaign_id="synthetic-pilot", config=training().model_dump(mode="json")
        )
    )
    db.flush()
    for i in range(1500):
        rid = f"synthetic-{i}"
        lid = f"recipient-{i}"
        db.add(
            Lead(
                lead_id=lid,
                campaign_id="synthetic-pilot",
                name="Synthetic recipient",
                phone_number="+251900000001",
                contact_source="Synthetic fixture",
            )
        )
        db.add(
            Call(
                request_id=rid,
                campaign_id="synthetic-pilot",
                lead_id=lid,
                provider_call_id=rid,
                status="completed",
                request_payload={},
                campaign_snapshot={"purpose": "post_orientation_sales_training"},
                context_hash="synthetic",
                replay_until=datetime.utcnow() + timedelta(days=1),
            )
        )
        db.add(
            Revision(
                id=rid,
                request_id=rid,
                fingerprint=rid,
                transcript=data["transcript"],
                analysis=data["analysis"],
                report=data["transcript"]["training_report"],
                provenance={
                    "operational": {
                        "connected_at": "2026-01-01T10:00:00Z",
                        "timing": {
                            "duration_seconds": 30,
                            "duration_measurement": "measured",
                        },
                    },
                    "meaningful_caller": True,
                },
            )
        )
        db.add(Head(request_id=rid, revision_id=rid))
    db.commit()
    db.expunge_all()
    start = perf_counter()
    report = overview(db, "synthetic-pilot")
    overview_seconds = perf_counter() - start
    start = perf_counter()
    page = calls_page(db, "synthetic-pilot", offset=1475, limit=25)
    page_seconds = perf_counter() - start
    assert (
        report["metrics"]["attempts"] == 1500
        and report["metrics"]["unique_recipients"] == 1500
        and report["metrics"]["analyzed"] == 1500
        and len(page["items"]) == 25
    )
    print(
        json.dumps(
            {
                "synthetic_attempts": 1500,
                "synthetic_recipients": 1500,
                "overview_seconds": round(overview_seconds, 3),
                "last_page_seconds": round(page_seconds, 3),
                "page_items": len(page["items"]),
                "full_transcripts_loaded_for_reports": False,
                "provider_calls": 0,
                "limitations": "Single-process warm SQLite in-memory benchmark; not a production latency guarantee.",
            },
            indent=2,
        )
    )

"""Only temporary databases: additive upgrades never rewrite business records."""

import json
from sqlalchemy import create_engine, text, inspect
from app.db.training_migrations import upgrade_training_sqlite_schema


def test_training_upgrade_preserves_snapshots_and_recovers_expired_development_lease(
    tmp_path,
):
    engine = create_engine("sqlite:///" + str(tmp_path / "legacy-training.sqlite"))
    with engine.begin() as db:
        db.execute(
            text(
                "CREATE TABLE training_analysis_heads (request_id VARCHAR PRIMARY KEY,revision_id VARCHAR)"
            )
        )
        db.execute(
            text(
                "CREATE TABLE training_analytics_snapshots (id VARCHAR PRIMARY KEY,payload JSON)"
            )
        )
        db.execute(
            text("CREATE TABLE business_records (id INTEGER PRIMARY KEY,value TEXT)")
        )
        db.execute(
            text("INSERT INTO business_records VALUES (1,'keep this business record')")
        )
        for state in ("ready", "pending", "processing"):
            db.execute(
                text("INSERT INTO training_analytics_snapshots VALUES (:id,:payload)"),
                {
                    "id": state,
                    "payload": json.dumps(
                        {
                            "state": state,
                            "narrative": {
                                "executive_summary": "Retain approved evidence."
                            },
                            "token": "old-lease",
                        }
                    ),
                },
            )
    upgrade_training_sqlite_schema(engine)
    upgrade_training_sqlite_schema(engine)
    columns = {
        c["name"] for c in inspect(engine).get_columns("training_analytics_snapshots")
    }
    assert {"state", "due_at", "lease_token", "lease_until"} <= columns
    with engine.connect() as db:
        rows = db.execute(
            text("SELECT id,state,payload FROM training_analytics_snapshots")
        ).all()
        assert len(rows) == 3
        for identifier, state, payload in rows:
            assert state == ("pending" if identifier == "processing" else identifier)
            assert (
                json.loads(payload)["narrative"]["executive_summary"]
                == "Retain approved evidence."
            )
        assert (
            db.execute(text("SELECT value FROM business_records")).scalar_one()
            == "keep this business record"
        )
    engine.dispose()

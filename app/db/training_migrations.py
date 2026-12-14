"""Additive SQLite upgrades for pre-release training intelligence tables.

Never alters call/campaign/contact rows, drops tables or removes evidence.
"""

import json
from datetime import datetime, timezone
from sqlalchemy import inspect, text


def upgrade_training_sqlite_schema(engine):
    if engine.dialect.name != "sqlite":
        return
    tables = set(inspect(engine).get_table_names())
    additions = {
        "training_analysis_heads": {
            "verified_at": "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'"
        },
        "training_analytics_snapshots": {
            "state": "VARCHAR(32) NOT NULL DEFAULT 'not_generated'",
            "due_at": "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'",
            "lease_token": "VARCHAR(64)",
            "lease_until": "DATETIME",
        },
    }
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as connection:
        upgraded_state = False
        for table, columns in additions.items():
            if table not in tables:
                continue
            existing = {
                column["name"] for column in inspect(connection).get_columns(table)
            }
            for name, definition in columns.items():
                if name not in existing:
                    connection.execute(
                        text(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {definition}')
                    )
                    upgraded_state = upgraded_state or (
                        table == "training_analytics_snapshots"
                    )
        if upgraded_state:
            # Only earlier development snapshots need state/lease recovery.
            for identifier, payload in connection.execute(
                text("SELECT id,payload FROM training_analytics_snapshots")
            ).fetchall():
                try:
                    value = (
                        json.loads(payload)
                        if isinstance(payload, str)
                        else dict(payload)
                    )
                except (ValueError, TypeError):
                    value = {
                        "state": "failed",
                        "error": "Legacy snapshot metadata requires explicit refresh.",
                    }
                state = value.get("state", "not_generated")
                if state not in {
                    "not_generated",
                    "pending",
                    "processing",
                    "ready",
                    "failed",
                }:
                    state = "failed"
                try:
                    due = datetime.fromisoformat(
                        str(value.get("due_at")).replace("Z", "+00:00")
                    )
                    if due.tzinfo:
                        due = due.astimezone(timezone.utc).replace(tzinfo=None)
                except ValueError:
                    due = now
                if state == "processing":
                    state = "pending"
                    due = now
                    value.pop("token", None)
                value["state"] = state
                connection.execute(
                    text(
                        "UPDATE training_analytics_snapshots SET state=:state,due_at=:due,payload=:payload WHERE id=:id"
                    ),
                    {
                        "id": identifier,
                        "state": state,
                        "due": due,
                        "payload": json.dumps(value, ensure_ascii=False),
                    },
                )
        for table, column in (
            ("training_analysis_heads", "verified_at"),
            ("training_analytics_snapshots", "state"),
            ("training_analytics_snapshots", "due_at"),
        ):
            if table in tables:
                connection.execute(
                    text(
                        f'CREATE INDEX IF NOT EXISTS "ix_{table}_{column}" ON "{table}" ("{column}")'
                    )
                )

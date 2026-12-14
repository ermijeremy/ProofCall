"""Additive tables restricted to the post-orientation training campaign."""

from datetime import datetime, timezone
from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TrainingAnalysisJob(Base):
    __tablename__ = "training_analysis_jobs"
    request_id: Mapped[str] = mapped_column(
        ForeignKey("recruitment_calls.request_id"), primary_key=True
    )
    fingerprint: Mapped[str] = mapped_column(String(64))
    generation: Mapped[int] = mapped_column(Integer, default=1)
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    due_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    lease_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)


class TrainingAnalysisRevision(Base):
    __tablename__ = "training_analysis_revisions"
    __table_args__ = (UniqueConstraint("request_id", "fingerprint"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    request_id: Mapped[str] = mapped_column(
        ForeignKey("recruitment_calls.request_id"), index=True
    )
    fingerprint: Mapped[str] = mapped_column(String(64))
    transcript: Mapped[dict] = mapped_column(JSON)
    analysis: Mapped[dict] = mapped_column(JSON)
    report: Mapped[dict] = mapped_column(JSON)
    provenance: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TrainingAnalysisHead(Base):
    __tablename__ = "training_analysis_heads"
    request_id: Mapped[str] = mapped_column(
        ForeignKey("recruitment_calls.request_id"), primary_key=True
    )
    revision_id: Mapped[str] = mapped_column(
        ForeignKey("training_analysis_revisions.id")
    )
    verified_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class TrainingAnalyticsSnapshot(Base):
    __tablename__ = "training_analytics_snapshots"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    campaign_id: Mapped[str] = mapped_column(
        ForeignKey("recruitment_campaigns.campaign_id"), index=True
    )
    scope_hash: Mapped[str] = mapped_column(String(64), index=True)
    data_version: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(32), default="not_generated", index=True)
    due_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    lease_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TrainingArtifactTombstone(Base):
    __tablename__ = "training_artifact_tombstones"
    request_id: Mapped[str] = mapped_column(
        ForeignKey("recruitment_calls.request_id"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    reason: Mapped[str] = mapped_column(
        String(100), default="authoritative_artifact_expiry"
    )

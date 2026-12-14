"""Evidence revisions, company-owned candidates and audited recruitment work."""
from datetime import datetime
from typing import Any
from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base


class RecruitmentCandidate(Base):
    __tablename__ = 'recruitment_candidates'
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    company_id: Mapped[str | None] = mapped_column(ForeignKey('employers.company_id'), index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class RecruitmentMembership(Base):
    __tablename__ = 'recruitment_candidate_memberships'
    __table_args__ = (UniqueConstraint('candidate_id', 'campaign_id'),)
    lead_id: Mapped[str] = mapped_column(ForeignKey('recruitment_leads.lead_id'), primary_key=True)
    candidate_id: Mapped[str] = mapped_column(ForeignKey('recruitment_candidates.id'), index=True)
    campaign_id: Mapped[str] = mapped_column(ForeignKey('recruitment_campaigns.campaign_id'), index=True)


class RecruitmentCallFacts(Base):
    __tablename__ = 'recruitment_call_facts'
    request_id: Mapped[str] = mapped_column(ForeignKey('recruitment_calls.request_id'), primary_key=True)
    dialled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    answered: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    connected_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    technical_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class RecruitmentAnalysisJob(Base):
    __tablename__ = 'recruitment_analysis_jobs'
    request_id: Mapped[str] = mapped_column(ForeignKey('recruitment_calls.request_id'), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24), default='pending', index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    due_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    lease_token: Mapped[str | None] = mapped_column(String(36), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class RecruitmentAnalysisRevision(Base):
    __tablename__ = 'recruitment_analysis_revisions'
    __table_args__ = (UniqueConstraint('request_id', 'fingerprint'),)
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey('recruitment_calls.request_id'), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    raw_analysis: Mapped[Any] = mapped_column(JSON, nullable=True)
    transcript: Mapped[dict[str, Any]] = mapped_column(JSON)
    claims: Mapped[dict[str, Any]] = mapped_column(JSON)
    accepted: Mapped[dict[str, Any]] = mapped_column(JSON)
    evidence: Mapped[list] = mapped_column(JSON)
    issues: Mapped[list] = mapped_column(JSON)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class RecruitmentAnalysisHead(Base):
    __tablename__ = 'recruitment_analysis_heads'
    request_id: Mapped[str] = mapped_column(ForeignKey('recruitment_calls.request_id'), primary_key=True)
    latest_revision_id: Mapped[str] = mapped_column(ForeignKey('recruitment_analysis_revisions.id'))
    version: Mapped[int] = mapped_column(Integer, default=1)
    state: Mapped[str] = mapped_column(String(30), index=True)
    effective: Mapped[dict[str, Any]] = mapped_column(JSON)
    field_sources: Mapped[dict[str, Any]] = mapped_column(JSON)
    human_override: Mapped[bool] = mapped_column(Boolean, default=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class RecruitmentReviewDecision(Base):
    __tablename__ = 'recruitment_review_decisions'
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey('recruitment_calls.request_id'), index=True)
    analysis_revision_id: Mapped[str] = mapped_column(ForeignKey('recruitment_analysis_revisions.id'))
    actor: Mapped[str] = mapped_column(String(100))
    findings: Mapped[dict[str, Any]] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class RecruitmentFollowUp(Base):
    __tablename__ = 'recruitment_follow_ups'
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    campaign_id: Mapped[str] = mapped_column(ForeignKey('recruitment_campaigns.campaign_id'), index=True)
    lead_id: Mapped[str] = mapped_column(ForeignKey('recruitment_leads.lead_id'), index=True)
    source_call_id: Mapped[str] = mapped_column(ForeignKey('recruitment_calls.request_id'), index=True)
    open_key: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    kind: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), default='open', index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    owner: Mapped[str] = mapped_column(String(100), default='')
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    schedule_run_id: Mapped[str | None] = mapped_column(ForeignKey('recruitment_scheduled_runs.id'), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class RecruitmentAudit(Base):
    __tablename__ = 'recruitment_intelligence_audit'
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    company_id: Mapped[str | None] = mapped_column(ForeignKey('employers.company_id'), nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(100))
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(100), index=True)
    before: Mapped[dict[str, Any]] = mapped_column(JSON)
    after: Mapped[dict[str, Any]] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class RecruitmentAnalysisWorker(Base):
    __tablename__ = 'recruitment_analysis_worker'
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

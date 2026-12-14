"""Isolated browser fixture: in-memory data, fake provider, no real calls."""

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import tempfile
from app import models  # noqa: F401 - register all fixture tables
from app.db.base import Base
from app.db.session import get_db
from app.api.routes import recruitment, pages, workspaces, company_auth
from app.core.config import settings
from app.integrations.teleexpert_client import TeleExpertClient
from tests.integration.test_recruitment_demo import Provider, TOKEN
from tests.integration.test_training_intelligence import make_call, queue, attach
from app.services import training_intelligence as reports
from pathlib import Path
import httpx
import json
import uvicorn

settings.recruitment_operator_token = TOKEN
settings.teleexpert_base_url = "https://teleexpert.test"
settings.teleexpert_api_key = "FAKE_PROVIDER"
scratch = tempfile.TemporaryDirectory(prefix="training-browser-fixture-")
engine = create_engine(
    "sqlite:///" + str(Path(scratch.name) / "fixture.sqlite"),
    connect_args={"check_same_thread": False},
)
Base.metadata.create_all(engine)
factory = sessionmaker(engine)
provider = Provider()
remote = TeleExpertClient(
    base_url="https://teleexpert.test",
    api_key="FAKE_PROVIDER",
    http_client=httpx.Client(
        transport=httpx.MockTransport(provider.handle),
        headers={"Authorization": "Bearer FAKE_PROVIDER"},
    ),
)
data = json.loads(Path("tests/fixtures/training_intelligence_success.json").read_text())
with factory() as db:
    for i in range(27):
        c = make_call(db, remote, data, lead=f"recipient-{i}")
        attach(provider, c, data)
        queue(db, c, data)
    from app.models.recruitment import RecruitmentCall
    from sqlalchemy import select

    for call in db.scalars(select(RecruitmentCall)):
        call.request_payload = {
            "assistant_id": "synthetic-assistant",
            "assistant_version": 1,
            "variables": {"recipient_name": "Synthetic recipient"},
        }
        call.campaign_snapshot = {**call.campaign_snapshot, "revision": 1}
    db.commit()
    reports.process_jobs(db, remote, limit=100)
app = FastAPI()
app.mount("/static", StaticFiles(directory="app/dashboard/static"), name="static")
for router in (
    recruitment.router,
    workspaces.router,
    workspaces.scoped_router,
    company_auth.router,
):
    app.include_router(router, prefix="/api")
app.include_router(pages.router)


def database():
    with factory() as db:
        yield db


app.dependency_overrides[get_db] = database
app.dependency_overrides[recruitment.provider_client] = lambda: remote
try:
    uvicorn.run(app, host="127.0.0.1", port=8879, log_level="warning")
finally:
    remote.http_client.close()
    engine.dispose()
    scratch.cleanup()

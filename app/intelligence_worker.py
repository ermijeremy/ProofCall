"""Durable post-call artifact processing. Never dials or approves schedules."""
import logging
import signal
from threading import Event
from app.db.session import init_db, SessionLocal
from app.integrations.teleexpert_client import TeleExpertClient
from app.services.recruitment_intelligence import backfill, process_jobs, reconcile_followups, heartbeat


def main():
    logging.basicConfig(level=logging.INFO)
    init_db()
    with SessionLocal() as db: backfill(db)
    stopped=Event()
    for sig in (signal.SIGTERM,signal.SIGINT): signal.signal(sig,lambda *_:stopped.set())
    while not stopped.is_set():
        try:
            with SessionLocal() as db:
                heartbeat(db)
                client=TeleExpertClient()
                try:
                    # Refresh late analyses for bounded pending records using
                    # provider GET only; a telephone call is never resubmitted.
                    from sqlalchemy import select
                    from app.models.recruitment_intelligence import RecruitmentAnalysisJob as Job
                    from app.services import recruitment_service as calls
                    from datetime import datetime
                    pending=db.scalars(select(Job).where(Job.status.in_(['pending','waiting_for_analysis']),Job.due_at<=datetime.utcnow()).limit(5)).all()
                    for job in pending:
                        heartbeat(db)
                        current=calls.call(db,job.request_id)
                        if current.provider_call_id:
                            try: calls.sync_call(db,current.request_id,client)
                            except Exception: db.rollback()
                    count=process_jobs(db,client)
                    reconcile_followups(db)
                    if count: logging.info('Processed %s recruitment analysis job(s)',count)
                finally: client.http_client.close()
        except Exception:
            logging.exception('Analysis poll failed; durable work retained')
            try:
                with SessionLocal() as db: heartbeat(db,'Analysis poll failed. Check the worker service; durable jobs are retained.')
            except Exception: logging.exception('Unable to record analysis worker heartbeat')
        stopped.wait(5)


if __name__=='__main__': main()

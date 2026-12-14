"""Run with: python -m app.scheduled_worker. No web server or browser required."""
import logging
import signal
from threading import Event

from app.db.session import init_db, SessionLocal
from app.integrations.teleexpert_client import TeleExpertClient
from app.services.recruitment_scheduling import tick


def main():
    logging.basicConfig(level=logging.INFO)
    init_db()
    stopped = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopped.set())
    while not stopped.is_set():
        try:
            with SessionLocal() as db:
                client = TeleExpertClient()
                try:
                    count = tick(db, client)
                    if count: logging.info('Submitted %s scheduled call(s)', count)
                finally:
                    client.http_client.close()
        except Exception:
            logging.exception('Scheduled calling poll failed; durable work retained')
        stopped.wait(5)


if __name__ == '__main__':
    main()

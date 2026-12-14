"""Install the portable user service for this checkout; never enable automatic calling."""
from pathlib import Path
import argparse
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start', action='store_true', help='Enable/start the worker with the existing .env settings')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    target = Path.home()/'.config/systemd/user/proofcall-scheduled-worker.service'
    target.parent.mkdir(parents=True, exist_ok=True)
    def quote(value):
        return '"'+str(value).replace('\\','\\\\').replace('"','\\"').replace('%','%%')+'"'
    target.write_text(f'''[Unit]
Description=BeSingularity durable scheduled calling worker
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory={str(root).replace('%', '%%')}
ExecStart={quote(sys.executable)} -m app.scheduled_worker
Environment=PYTHONUNBUFFERED=1
Environment=CALLPROOF_SCHEDULER_ENABLED=false
Restart=on-failure
RestartSec=5
TimeoutStopSec=45

[Install]
WantedBy=default.target
''')
    subprocess.run(['systemctl','--user','daemon-reload'],check=True)
    if args.start:
        subprocess.run(['systemctl','--user','enable','--now',target.name],check=True)
    print('Installed '+str(target))
    print('Automatic calling remains controlled by PROOFCALL_SCHEDULED_CALLS_ENABLED in .env.')


if __name__ == '__main__':
    main()

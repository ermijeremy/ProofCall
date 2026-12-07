"""Real Chrome walkthrough against an isolated DB and fake telephone provider.

Run: .venv/bin/python tests/browser/recruitment_console.py [output-directory]
No real calls, credentials, saved demo records or remote models are used.
"""
import base64
import io
import json
import os
import re
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import urlopen
import wave

ROOT = Path(__file__).resolve().parents[2]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from websockets.sync.client import connect
from app import models
from app.api.routes import recruitment, pages, company_auth, workspaces
from app.core.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.integrations.teleexpert_client import TeleExpertClient
from app.schemas.recruitment import RecruitmentConfig, RecruitmentLeadInput
from app.services import recruitment_service as service
from tests.integration.test_recruitment_demo import Provider, TOKEN, SECRET, analysis
from uuid import uuid4


def port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class Browser:
    def __init__(self, ws):
        self.ws = ws
        self.seq = 0
        self.errors = []
        self.failures = []

    def call(self, method, **params):
        self.seq += 1
        self.ws.send(json.dumps({'id': self.seq, 'method': method, 'params': params}))
        while True:
            value = json.loads(self.ws.recv(timeout=15))
            if value.get('method') == 'Network.loadingFailed':
                self.failures.append(value['params'])
            if value.get('method') == 'Runtime.exceptionThrown':
                self.errors.append(value['params']['exceptionDetails'])
            if value.get('id') == self.seq:
                if 'error' in value:
                    raise AssertionError(value['error'])
                return value.get('result', {})

    def js(self, expression):
        value = self.call('Runtime.evaluate', expression=expression, returnByValue=True, awaitPromise=True)
        if 'exceptionDetails' in value:
            raise AssertionError(value['exceptionDetails'])
        return value.get('result', {}).get('value')

    def wait(self, expression):
        for _ in range(100):
            if self.js(expression):
                return
            time.sleep(.1)
        raise AssertionError(('Timed out: '+expression, self.js('({url:location.href,title:document.title,body:document.body?.innerText.slice(0,1000)})'),self.errors))

    def click(self, selector):
        self.js(f'document.querySelector({json.dumps(selector)}).click()')

    def fill(self, selector, value):
        self.js(f'{{const el=document.querySelector({json.dumps(selector)});el.value={json.dumps(value)};el.dispatchEvent(new Event("input",{{bubbles:true}}));}}')

    def screenshot(self, output):
        image = self.call('Page.captureScreenshot', format='png', captureBeyondViewport=False)
        output.write_bytes(base64.b64decode(image['data']))


def main():
    output = Path(sys.argv[1] if len(sys.argv) > 1 else '/tmp/recruitment-console-browser')
    output.mkdir(parents=True, exist_ok=True)
    database_files = tempfile.TemporaryDirectory(prefix='recruitment-browser-db-')
    # Browser polling and explicit refresh can overlap on different HTTP
    # threads. Use independent SQLite connections as the real service does.
    engine = create_engine('sqlite:///' + str(Path(database_files.name)/'test.db'), connect_args={'check_same_thread': False})
    Base.metadata.create_all(engine)
    settings.recruitment_operator_token = TOKEN
    settings.recruitment_webhook_url = 'https://proofcall.test/api/recruitment/webhook'
    settings.teleexpert_webhook_secret = SECRET
    provider = Provider()
    provider.transcript["caller_transcript_source"] = "conversation_fallback"
    wav = io.BytesIO()
    with wave.open(wav, 'wb') as audio:
        audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(16000)
        audio.writeframes(b'\0\0' * 160000)
    provider.audio = wav.getvalue()
    remote = TeleExpertClient(base_url='https://teleexpert.test', api_key='FAKE_PROVIDER',
        http_client=httpx.Client(transport=httpx.MockTransport(provider.handle), headers={'Authorization':'Bearer FAKE_PROVIDER'}))
    with Session(engine) as db:
        campaign = service.save_campaign(db, RecruitmentConfig(name='BeSingularity · December orientation',
            training_date='2099-12-15', training_location='Bole office, Addis Ababa', contact_source='Consented recruitment applications'))
        campaign = service.prepare_assistant(db, campaign.campaign_id, remote)
        for index, outcome in enumerate(('interested', 'wrong_person', 'not_interested')):
            lead = service.add_lead(db, campaign.campaign_id, RecruitmentLeadInput(name=('Demo applicant', 'Wrong-person example', 'Not-interested example')[index], phone_number=f'+25190000000{index+1}', contact_source='Consented recruitment applications', contact_permission=True))
            rid = str(uuid4())
            service.new_call(db, campaign.campaign_id, lead.lead_id, rid, remote)
            provider.complete(rid, analysis(outcome, interest='yes' if outcome=='interested' else 'unknown',
                evidence=[{'field':'interest','quote':'I am interested','turn_index':1}] if outcome=='interested' else []))
            service.sync_call(db, rid, remote)
        repeat_campaign_id = campaign.campaign_id
    # A second attempt to the same contact must remain independently selectable.
    with Session(engine) as db:
        first = service.workspace(db, repeat_campaign_id)['calls'][-1]
        repeat_id = str(uuid4())
        service.new_call(db, repeat_campaign_id, first['lead_id'], repeat_id, remote)
        provider.complete(repeat_id, analysis(evidence=[{'field':'interest','quote':'I am interested','turn_index':1}]))
        service.sync_call(db, repeat_id, remote)
    app = FastAPI()
    app.include_router(recruitment.router, prefix='/api')
    app.include_router(pages.router)
    app.include_router(company_auth.router, prefix='/api')
    app.include_router(workspaces.router, prefix='/api')
    app.include_router(workspaces.scoped_router, prefix='/api')
    app.mount('/static', StaticFiles(directory='app/dashboard/static'))
    def database():
        with Session(engine) as db:
            yield db
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[recruitment.provider_client] = lambda: remote
    http_port, debug_port = port(), port()
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=http_port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True); thread.start()
    for _ in range(100):
        if server.started: break
        time.sleep(.1)
    assert server.started, 'Synthetic server did not start'
    chrome = None
    try:
        with tempfile.TemporaryDirectory(prefix='recruitment-browser-', ignore_cleanup_errors=True) as profile:
            chrome = subprocess.Popen(['/usr/bin/google-chrome', '--headless', '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage', '--no-proxy-server', '--no-first-run', '--remote-allow-origins=*', f'--remote-debugging-port={debug_port}', '--user-data-dir='+profile, '--window-size=1480,1100', f'http://127.0.0.1:{http_port}/recruitment'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(100):
                try:
                    tabs = json.load(urlopen(f'http://127.0.0.1:{debug_port}/json', timeout=1))
                    tabs = [tab for tab in tabs if tab.get('type') == 'page']
                    if tabs: break
                except Exception: time.sleep(.1)
            with connect(tabs[0]['webSocketDebuggerUrl'], max_size=20_000_000) as ws:
                b = Browser(ws); b.call('Runtime.enable'); b.call('Page.enable'); b.call('Network.enable')
                response=urlopen(f'http://127.0.0.1:{http_port}/recruitment',timeout=5)
                assert response.status==200 and 'text/html' in response.headers.get('content-type',''), dict(response.headers)
                b.wait('!!document.getElementById("demo-token")')
                b.fill('#demo-token', TOKEN); b.js('document.getElementById("demo-access").requestSubmit()')
                b.wait('document.querySelectorAll("#demo-leads tr").length === 3')
                assert b.js('document.querySelector("#view-desk").hidden') is False
                assert b.js('!!document.querySelector("[name=prompt]")') is False
                assert b.js('document.documentElement.scrollWidth <= window.innerWidth')
                b.screenshot(output/'desktop-call-desk.png')
                b.js('[...document.querySelectorAll("#demo-leads button")].find(n=>n.textContent === "2 saved calls").click()')
                b.wait('document.querySelectorAll(".history-item").length === 2')
                ids = b.js('[...document.querySelectorAll(".history-item")].map(n=>n.dataset.callId)')
                assert len(set(ids)) == 2
                for rid in ids:
                    b.click('[data-call-id="' + rid + '"]')
                    b.wait('document.getElementById("review-heading").textContent.includes(' + json.dumps(rid) + ')')
                assert b.js('document.getElementById("history-count").textContent') == '4 saved calls · 2 shown'
                b.fill('#history-search', '')
                b.wait('document.querySelectorAll(".history-item").length === 4')
                b.click('[data-view=desk]')
                b.click('[data-view=settings]')
                assert not b.js('!!document.getElementById("script-preview")')
                assert not b.js('!!document.querySelector(".preview-panel")')
                initial_date = b.js('document.querySelector("[name=training_date]").value')
                ethiopian_date = b.js('document.getElementById("ethiopian-date").value')
                b.fill('#ethiopian-date', '2018-13-06')
                assert not b.js('document.getElementById("ethiopian-date").validity.valid')
                assert b.js('document.querySelector("[name=training_date]").value') == '2018-13-06'
                b.fill('#ethiopian-date', ethiopian_date)
                assert b.js('document.getElementById("ethiopian-date").validity.valid')
                assert b.js('document.querySelector("[name=training_date]").value') == initial_date
                b.screenshot(output/'desktop-settings.png')
                assert b.js('document.querySelector("[name=voice] option[value=Puck]").textContent') == 'Puck · Male · Upbeat'
                b.fill('#ethiopian-date', '2091-13-06')
                b.fill('[name=session_one]', 'ከጠዋቱ 2:30')
                b.fill('[name=session_two]', 'ከቀኑ 7:30')
                b.fill('[name=voice]', 'Puck')
                b.fill('[name=agent_name]', 'Demo assistant')
                b.js('document.getElementById("demo-config").requestSubmit()')
                b.wait('!document.getElementById("save-prepare").disabled && document.getElementById("demo-assistant").textContent === "Campaign prepared"')
                assert provider.definition['voice'] == 'Puck', 'Selected voice must reach the prepared assistant'
                with Session(engine) as db:
                    stored = service.workspace(db, repeat_campaign_id)['campaign']['config']
                    assert stored['training_calendar'] == 'ethiopian'
                    assert stored['training_date'] == '2091-13-06'
                    assert stored['session_one'] == 'ከጠዋቱ 2:30'
                    assert stored['session_two'] == 'ከቀኑ 7:30'
                assert 'ጳጉሜን 6፣ 2091 ዓ.ም.' in provider.definition['instructions']
                assert provider.executions == 4, 'Preparing must not dial'
                b.click('[data-view=desk]'); b.click('#open-import')
                from openpyxl import Workbook
                book=Workbook(); sheet=book.active
                sheet.append(['Name','Phone number']); sheet.append(['Imported demo','0900000005']); sheet.append(['Invalid row','not-a-number'])
                spreadsheet=output/'synthetic-contacts.xlsx'; book.save(spreadsheet)
                root_node=b.call('DOM.getDocument')['root']['nodeId']
                input_node=b.call('DOM.querySelector', nodeId=root_node, selector='#demo-import-file')['nodeId']
                b.call('DOM.setFileInputFiles', files=[str(spreadsheet.resolve())], nodeId=input_node)
                b.js('document.getElementById("demo-import").requestSubmit()')
                b.wait('document.getElementById("demo-import-results").textContent.includes("1 contacts ready")')
                assert b.js('document.getElementById("demo-import-confirm").disabled')
                b.js('document.getElementById("demo-import-permission").checked=true;document.getElementById("demo-import-permission").dispatchEvent(new Event("change"))')
                b.click('#demo-import-confirm')
                b.wait('!document.getElementById("import-dialog").open && document.querySelectorAll("#demo-leads tr").length === 4')
                assert provider.executions == 4, 'Importing contacts must not dial'
                b.click('#open-add')
                b.fill('#demo-lead [name=name]', 'New demo recipient')
                b.fill('#demo-lead [name=phone_number]', '0900000004')
                b.js('document.querySelector("#demo-lead [name=contact_permission]").checked=true;document.getElementById("demo-lead").requestSubmit()')
                b.wait('!document.getElementById("add-dialog").open && document.querySelectorAll("#demo-leads tr").length === 5')
                b.click('#selected-contact button')
                b.wait('document.getElementById("add-dialog").open')
                assert b.js('document.querySelector("#demo-lead [name=phone_number]").readOnly')
                b.fill('#demo-lead [name=contact_source]', 'Updated consented applications')
                b.js('document.getElementById("demo-lead").requestSubmit()')
                b.wait('!document.getElementById("add-dialog").open && document.getElementById("call-details").textContent.includes("Updated consented applications")')
                b.wait('!document.getElementById("demo-call").disabled')
                b.click('#demo-call'); b.wait('document.getElementById("call-dialog").open')
                b.click('#call-dialog [data-close]')
                assert provider.executions == 4, 'Cancelling confirmation must not dial'
                b.click('[data-view=history]')
                b.js('[...document.querySelectorAll(".history-item")].find(n=>n.textContent.includes("Demo applicant")).click()')
                b.wait('!document.getElementById("review-content").hidden')
                assert 'I am interested' in b.js('document.getElementById("review-analysis").textContent')
                assert 'incorrect words or languages' in b.js('document.getElementById("review-analysis").textContent')
                b.click('.evidence-link'); b.wait('document.querySelector(".transcript-turn.highlight") !== null')
                b.wait('document.getElementById("review-audio").readyState > 0')
                src = b.js('document.getElementById("review-audio").src')
                b.js('document.getElementById("review-audio").currentTime=2')
                time.sleep(5.3)
                assert b.js('document.getElementById("review-audio").src') == src
                assert b.js('document.getElementById("review-audio").currentTime') >= 1.9
                downloads = (output/'downloads').resolve()
                downloads.mkdir(exist_ok=True)
                previous_downloads = set(downloads.iterdir())
                b.call('Browser.setDownloadBehavior', behavior='allow', downloadPath=str(downloads))
                b.click('#download-audio')
                for _ in range(100):
                    saved = [p for p in downloads.glob('conversation-*.wav') if p not in previous_downloads]
                    if saved: break
                    time.sleep(.1)
                assert len(saved) == 1 and saved[0].read_bytes() == provider.audio, 'Downloaded WAV must match the full saved recording'
                provider.artifact_status = 404
                b.click('#download-audio')
                b.wait('document.getElementById("demo-notice").textContent.includes("Saved audio is unavailable")')
                assert len(set(downloads.iterdir()) - previous_downloads) == 1, 'An unavailable recording must not download a JSON error'
                provider.artifact_status = 200
                reviewed_id = re.search(r'Call ID: ([a-f0-9-]+)', b.js('document.getElementById("review-heading").textContent')).group(1)
                provider.calls['proofcall-recruitment:' + reviewed_id]['result']['transcript_quality'] = {'caller_transcript_source': 'conversation_fallback'}
                refresh = '[...document.querySelectorAll("#review-analysis button")].find(n=>n.textContent==="Refresh result").click()'
                b.js(refresh)
                b.wait('document.getElementById("review-analysis").textContent.includes("Provisional findings")')
                b.wait('!document.getElementById("demo-call").disabled')
                assert b.js('document.querySelector("#review-analysis .finding-grid") !== null'), 'Uncertain findings must remain visible with a review warning'
                provider.artifact_status = 404
                b.js(refresh)
                b.wait('document.getElementById("transcript-turns").textContent.includes("not available")')
                b.wait('!document.getElementById("demo-call").disabled')
                assert b.js('document.querySelector("#review-analysis .finding-grid") === null'), 'Unavailable transcript must not appear to support confirmed findings'
                provider.artifact_status = 200
                provider.calls['proofcall-recruitment:' + reviewed_id]['result']['transcript_quality'] = {}
                b.js(refresh)
                b.wait('document.querySelector("#review-analysis .finding-grid") !== null')
                b.click('[data-review-tab=analysis]'); b.screenshot(output/'desktop-call-review.png')
                b.call('Emulation.setDeviceMetricsOverride', width=390, height=844, deviceScaleFactor=1, mobile=False)
                b.click('[data-view=desk]')
                assert b.js('document.documentElement.scrollWidth <= window.innerWidth'), 'Mobile must not overflow'
                b.screenshot(output/'mobile-call-desk.png')
                b.click('[data-view=settings]')
                assert b.js('document.documentElement.scrollWidth <= window.innerWidth'), 'Mobile settings must not overflow'
                assert b.js('document.querySelectorAll(".settings-section").length') == 3
                b.screenshot(output/'mobile-settings.png')
                b.click('[data-view=desk]')
                b.click('#demo-call'); b.wait('document.getElementById("call-dialog").open')
                b.click('#confirm-call')
                b.wait('document.querySelectorAll(".history-item").length === 5')
                assert provider.executions == 5, 'Explicit confirmation must create exactly one fake call'
                assert not b.errors, b.errors
                print(json.dumps({'browser':'Chrome','checks':'passed','screenshots':str(output),'fake_calls_only':True,'uncaught_js_errors':len(b.errors)}))
                # Account switching uses only synthetic accounts in this isolated DB.
                credentials=[]
                for company, username in [('Company Alpha','alpha.browser'),('Company Beta','beta.browser')]:
                    response=httpx.post(f'http://127.0.0.1:{http_port}/api/company-workspaces',headers={'Authorization':'Bearer '+TOKEN},json={'name':company,'username':username})
                    assert response.status_code==201
                    credentials.append(response.json())
                for index, credential in enumerate(credentials):
                    b.call('Page.navigate',url=f'http://127.0.0.1:{http_port}/login')
                    b.wait('!!document.getElementById("company-login")')
                    if index:
                        b.wait('!document.getElementById("existing-session").hidden')
                        assert b.js('location.pathname')=='/login', 'Existing session must not redirect'
                        assert not b.js('document.getElementById("company-login").hidden')
                    b.fill('#company-login [name=username]',credential['username'])
                    b.fill('#company-login [name=password]',credential['temporary_password'])
                    b.js('document.getElementById("company-login").requestSubmit()')
                    b.wait('!document.getElementById("company-password").hidden')
                    assert b.js('document.getElementById("current-password-label").textContent') == 'Temporary password'
                    assert b.js('document.querySelector("#company-password [name=current_password]").value') == credential['temporary_password']
                    b.fill('#company-password [name=new_password]','Browser test password 2026!')
                    b.fill('#company-password [name=confirm_password]','Browser test password 2026!')
                    b.js('document.getElementById("company-password").requestSubmit()')
                    b.wait('location.pathname === '+json.dumps('/companies/'+credential['company_id']))
                b.call('Page.navigate',url=f'http://127.0.0.1:{http_port}/companies/'+credentials[0]['company_id'])
                b.wait('location.pathname === "/login" && location.search.includes("switch") && !!document.getElementById("existing-session") && !document.getElementById("existing-session").hidden')
                b.click('#continue-workspace')
                b.wait('location.pathname === '+json.dumps('/companies/'+credentials[1]['company_id']))
                b.call('Page.navigate',url=f'http://127.0.0.1:{http_port}/login?change=1')
                b.wait('!!document.getElementById("company-password") && !document.getElementById("company-password").hidden')
                b.call('Page.navigate',url=f'http://127.0.0.1:{http_port}/login')
                b.wait('!!document.getElementById("existing-session") && !document.getElementById("existing-session").hidden')
                b.screenshot(output/'company-account-switch.png')
                b.click('#sign-out-account')
                b.wait('document.getElementById("existing-session").hidden && document.getElementById("auth-notice").textContent.includes("Signed out")')
                assert not b.js('document.getElementById("company-login").hidden')
                assert not b.errors, b.errors
                print('Company switching, forced first-login password change, explicit password change and sign-out: PASSED')
                ws.send(json.dumps({'id': 999999, 'method':'Browser.close'}))
            chrome.wait(timeout=10); chrome=None
    finally:
        if chrome is not None:
            chrome.terminate(); chrome.wait(timeout=5)
        server.should_exit=True; thread.join(timeout=5)
        remote.http_client.close(); engine.dispose()
        database_files.cleanup()


if __name__ == '__main__':
    main()

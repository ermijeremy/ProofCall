import asyncio
import aiohttp
import json
import base64
import os


async def main():
    async with aiohttp.ClientSession() as http:
        async with http.get("http://127.0.0.1:9229/json") as response:
            targets = await response.json()
        target = next(t for t in targets if t.get("type") == "page")
        async with http.ws_connect(target["webSocketDebuggerUrl"]) as ws:
            number = 0
            errors = []
            api_errors = []

            async def command(method, params={}):
                nonlocal number
                number += 1
                identifier = number
                await ws.send_json(
                    {"id": identifier, "method": method, "params": params}
                )
                while True:
                    msg = await ws.receive_json()
                    if msg.get("method") == "Network.responseReceived":
                        response = msg["params"]["response"]
                        if "/api/" in response["url"] and response["status"] >= 400:
                            api_errors.append(
                                {"url": response["url"], "status": response["status"]}
                            )
                    if msg.get("method") == "Runtime.exceptionThrown":
                        errors.append(msg["params"])
                    if msg.get("id") == identifier:
                        if "error" in msg:
                            raise RuntimeError(msg["error"])
                        return msg.get("result", {})

            async def js(expression):
                result = await command(
                    "Runtime.evaluate",
                    {
                        "expression": expression,
                        "awaitPromise": True,
                        "returnByValue": True,
                    },
                )
                if result.get("exceptionDetails"):
                    raise RuntimeError(result["exceptionDetails"])
                return result.get("result", {}).get("value")

            await command("Runtime.enable")
            await command("Network.enable")
            await command("Network.setCacheDisabled", {"cacheDisabled":True})
            await command("Page.enable")
            await command(
                "Emulation.setDeviceMetricsOverride",
                {
                    "width": 1440,
                    "height": 1100,
                    "deviceScaleFactor": 1,
                    "mobile": False,
                },
            )
            await command("Page.navigate", {"url": "http://127.0.0.1:8879/recruitment"})
            for _ in range(20):
                await asyncio.sleep(0.3)
                if await js("Boolean(document.getElementById('demo-token'))"):
                    break
            await js(
                "document.getElementById('demo-token').value='FAKE_OPERATOR_'+'x'.repeat(32);document.getElementById('demo-access').requestSubmit()"
            )
            for _ in range(25):
                await asyncio.sleep(0.2)
                if await js(
                    "!document.querySelector('[data-view=\"training-intelligence\"]').hidden"
                ):
                    break
            await js(
                "document.querySelector('[data-view=\"training-intelligence\"]').click()"
            )
            for _ in range(25):
                await asyncio.sleep(0.2)
                if await js(
                    "document.getElementById('training-report-state').textContent.includes('analyzed (')"
                ):
                    break
            state = await js(
                "document.getElementById('training-report-state').textContent"
            )
            print(
                json.dumps(
                    {
                        "state": state,
                        "rows": await js(
                            "document.querySelectorAll('#training-report-calls tbody tr').length"
                        ),
                        "visible": await js(
                            "!document.getElementById('view-training-intelligence').hidden"
                        ),
                        "errors": errors,
                    }
                )
            )
            assert "27 attempts" in state, state
            assert (
                await js(
                    "document.querySelectorAll('#training-report-calls tbody tr').length"
                )
                == 25
            )
            assert await js(
                "['components','topics','concerns','quality','violations','definitions'].every(id=>!document.getElementById('training-report-'+id))"
            ), "Removed analysis sections must not be rendered"
            assert await js(
                "['metrics','funnel','outcomes','trends','summary','calls','pagination'].every(id=>document.getElementById('training-report-'+id))"
            ), "Core reports and pagination must remain available"
            assert await js(
                "document.querySelector('[name=outcome] option[value=training_invitation_delivered]').textContent==='Invitation delivered'"
            ), "Friendly labels must preserve API filter values"
            assert await js(
                "document.querySelectorAll('#training-export-menu button').length===3 && !document.querySelector('.training-advanced').open"
            )
            assert await js("document.querySelectorAll('#training-report-metrics article').length===6"), "Six primary campaign metrics"
            assert await js("document.querySelector('#training-report-advanced').parentElement.open===false"), "Advanced analytics starts collapsed"
            assert await js("document.querySelectorAll('#training-report-funnel button').length===7"), "Every nested funnel stage is accessible"
            await js("document.querySelectorAll('#training-report-funnel button')[2].click()")
            for _ in range(40):
                await asyncio.sleep(.2)
                if await js("document.getElementById('training-report-state').textContent.includes('Stage:')"):break
            assert await js("document.querySelector('[name=stage]').value==='identity_confirmed'"), "Stage drill-down applies server-side"
            await js("document.getElementById('training-filters-reset').click()")
            for _ in range(40):
                await asyncio.sleep(.2)
                if await js("document.querySelectorAll('#training-report-calls tbody tr').length===25"):break
            if os.getenv("TRAINING_BROWSER_BUSINESS"):
                assert await js("!document.getElementById('training-question-panel').hidden"), "Actual caller questions are discoverable"
                assert await js("!document.getElementById('training-material-panel').hidden"), "Rare privacy incidents stay visible"
                await js("document.querySelector('#training-report-questions details').open=true")
                assert await js("Boolean(document.querySelector('#training-report-questions blockquote[lang=am]'))"), "Original Amharic preserved"
            await js(
                "[...document.querySelectorAll('#training-report-pagination button')].find(b=>b.textContent==='Next').click()"
            )
            for _ in range(40):
                await asyncio.sleep(0.2)
                if (
                    await js(
                        "document.querySelectorAll('#training-report-calls tbody tr').length"
                    )
                    == 2
                ):
                    break
            assert (
                await js(
                    "document.querySelectorAll('#training-report-calls tbody tr').length"
                )
                == 2
            )
            await js("document.querySelector('#training-report-calls button').click()")
            for _ in range(40):
                await asyncio.sleep(0.2)
                if await js("document.getElementById('intelligence-dialog').open"):
                    break
            assert await js("document.getElementById('intelligence-dialog').open")
            assert await js("!document.querySelector('#intelligence-dialog details, #intelligence-dialog pre, #intelligence-dialog select')"), "Analysis contains no advanced or maintenance controls"
            assert await js("JSON.stringify([...document.querySelectorAll('#intelligence-dialog button')].map(b=>b.textContent))===JSON.stringify(['Close','Transcript and recording'])"), "Only the close and bottom transcript buttons are present"
            assert await js("!document.querySelector('#intelligence-dialog audio')"), "Audio must not load before expansion"
            assert await js("![...document.querySelectorAll('#intelligence-dialog details')].some(d=>d.open)"), "Evidence and controls start collapsed"
            assert await js("[...document.querySelectorAll('#intelligence-dialog>h3')].every(h=>h.textContent==='Summary')"), "No fixed detailed summary sections"
            assert await js("!document.querySelector('#intelligence-dialog>section .contact-table')"), "No component or quality tables in primary business view"
            shot = await command("Page.captureScreenshot", {"format":"png", "captureBeyondViewport":False})
            open("/tmp/training-individual-desktop.png","wb").write(base64.b64decode(shot["data"]))
            await command("Emulation.setDeviceMetricsOverride", {"width":390,"height":844,"deviceScaleFactor":1,"mobile":True})
            assert await js("document.getElementById('intelligence-dialog').scrollWidth<=document.getElementById('intelligence-dialog').clientWidth"), "Call analysis must fit mobile"
            shot = await command("Page.captureScreenshot", {"format":"png", "captureBeyondViewport":False})
            open("/tmp/training-individual-mobile.png","wb").write(base64.b64decode(shot["data"]))
            await js("document.querySelector('#intelligence-dialog footer>button').click()")
            for _ in range(40):
                await asyncio.sleep(0.1)
                if await js("Boolean(document.querySelector('#intelligence-dialog audio')?.src)"):break
            assert await js("document.querySelector('#intelligence-dialog audio').paused && !document.querySelector('#intelligence-dialog audio').autoplay && document.querySelector('#intelligence-dialog audio').controls"), "Recording controls must never autoplay"
            assert await js("document.querySelector('#intelligence-dialog footer>button').getAttribute('aria-expanded')==='true'"), "Transcript expansion is accessible"
            await js("document.querySelector('#intelligence-dialog footer>button').click()")
            assert await js("document.getElementById('training-call-conversation').hidden"), "Transcript can be collapsed"
            await command("Emulation.setDeviceMetricsOverride", {"width":1440,"height":1100,"deviceScaleFactor":1,"mobile":False})
            await js(
                "document.getElementById('intelligence-dialog').close();window.scrollTo(0,0)"
            )
            await js(
                "document.querySelector('[name=outcome]').value='wrong_person';document.getElementById('training-report-filters').requestSubmit()"
            )
            expected_attempts = 7 if os.getenv("TRAINING_BROWSER_BUSINESS") else 0
            for _ in range(40):
                await asyncio.sleep(0.2)
                if await js("document.getElementById('training-report-state').textContent.startsWith('"+str(expected_attempts)+" attempts')"):
                    break
            if not expected_attempts:
                assert await js("document.getElementById('training-report-calls').textContent.includes('No calls in this selection')")
            else:
                await js("document.querySelector('#training-report-calls button').click()")
                for _ in range(40):
                    await asyncio.sleep(0.2)
                    if await js("document.getElementById('intelligence-dialog').open"):break
                assert await js("!document.querySelector('#intelligence-dialog>section')"), "Simple wrong-person report must have no optional sections"
                assert await js("Boolean(document.querySelector('#intelligence-dialog .training-call-summary'))"), "One AI business summary must be present"
                await js("document.getElementById('intelligence-dialog').close()")
            await js("document.getElementById('training-filters-reset').click()")
            for _ in range(40):
                await asyncio.sleep(0.2)
                if await js("document.querySelectorAll('#training-report-calls tbody tr').length===25"):
                    break
            assert await js("document.querySelectorAll('#training-report-calls tbody tr').length===25 && document.querySelector('[name=outcome]').value===''")
            assert await js("!document.getElementById('training-report-summary').textContent.includes('Metric references:')")
            await command("Network.setBlockedURLs", {"urls":["*/training/summary*"]})
            await js("document.getElementById('training-report-refresh').click()")
            for _ in range(40):
                await asyncio.sleep(.2)
                if await js("document.getElementById('training-report-summary').textContent.includes('Summary could not be generated')"):break
            assert await js("document.querySelectorAll('#training-report-metrics article').length===6 && document.querySelectorAll('#training-report-calls tbody tr').length===25"), "Summary outage must preserve statistics and calls"
            assert await js("document.getElementById('training-report-summary').textContent.includes('Summary could not be generated')"), "Summary failure is explicit"
            await command("Network.setBlockedURLs", {"urls":[]})
            await js("document.getElementById('training-report-refresh').click()")
            await asyncio.sleep(1)
            screenshot = await command(
                "Page.captureScreenshot",
                {"format": "png", "captureBeyondViewport": False},
            )
            open("/tmp/training-intelligence-desktop.png", "wb").write(
                base64.b64decode(screenshot["data"])
            )
            await command(
                "Emulation.setDeviceMetricsOverride",
                {"width": 390, "height": 844, "deviceScaleFactor": 1, "mobile": True},
            )
            await asyncio.sleep(0.3)
            overflow = await js(
                "document.documentElement.scrollWidth>window.innerWidth"
            )
            assert not overflow, "The mobile layout must fit the viewport"
            screenshot = await command("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
            open("/tmp/training-intelligence-mobile.png", "wb").write(base64.b64decode(screenshot["data"]))
            print(
                json.dumps(
                    {
                        "pagination_next_rows": 2,
                        "detail_opened": True,
                        "mobile_horizontal_overflow": overflow,
                        "runtime_errors": len(errors),
                    }
                )
            )
            if os.getenv("TRAINING_BROWSER_BUSINESS"):
                await js("document.querySelectorAll('#training-report-calls button')[7].click()")
                for _ in range(40):
                    await asyncio.sleep(0.1)
                    if await js("document.getElementById('intelligence-dialog').open"):break
                assert await js("!document.querySelector('#intelligence-dialog .training-question, #intelligence-dialog blockquote')"), "The analysis is findings, not Q&A or quoted dialogue"
                assert await js("document.getElementById('intelligence-dialog').textContent.toLowerCase().includes('employment')"), "Relevant unresolved information remains in the analysis"
                await js("document.querySelector('#intelligence-dialog footer>button').click()")
                assert await js("document.getElementById('training-call-conversation').textContent.includes('ከስልጠናው በኋላ ስራ ይኖራል?')"), "Original Amharic dialogue is available inside the transcript"
                shot=await command("Page.captureScreenshot", {"format":"png", "captureBeyondViewport":False})
                open("/tmp/training-individual-question-mobile.png","wb").write(base64.b64decode(shot["data"]))
                await js("document.getElementById('intelligence-dialog').close()")
            assert not api_errors, api_errors
            assert not errors, errors


asyncio.run(main())

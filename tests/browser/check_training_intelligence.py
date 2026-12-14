import asyncio
import aiohttp
import json
import base64


async def main():
    async with aiohttp.ClientSession() as http:
        async with http.get("http://127.0.0.1:9229/json") as response:
            targets = await response.json()
        async with http.ws_connect(targets[0]["webSocketDebuggerUrl"]) as ws:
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
                    "document.getElementById('training-report-state').textContent.includes('validated analyses')"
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
            assert await js(
                "document.getElementById('intelligence-dialog').textContent.includes('Invitation evidence')"
            )
            await js(
                "document.getElementById('intelligence-dialog').close();window.scrollTo(0,0)"
            )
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
            assert not api_errors, api_errors
            assert not errors, errors


asyncio.run(main())

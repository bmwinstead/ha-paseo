"""End-to-end check: a real Home Assistant signs in to a real, temporary Paseo daemon.

Run from the repository root with the Python that has requirements_test.txt:

    python scripts/e2e.py

It needs the paseo CLI, and node with the Paseo client (set PASEO_CLIENT to
its node/index.js if it is not in /opt/paseo). It starts both programs on
loopback ports with temporary homes, and stops only the processes it started.
"""

import asyncio
import html
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

import aiohttp
import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parent.parent
PASEO_PORT = int(os.environ.get("E2E_PASEO_PORT", "47613"))
HA_PORT = int(os.environ.get("E2E_HA_PORT", "47614"))
PASEO = f"http://127.0.0.1:{PASEO_PORT}"
HA = f"http://127.0.0.1:{HA_PORT}"
PERMISSIONS = ["workspace.read", "workspace.write", "workspace.manage"]
WORK = Path(tempfile.mkdtemp(prefix="ha-paseo-e2e-"))
# A clean environment, so no PASEO_* variable of the host reaches the daemon.
ENV = {"PATH": os.environ["PATH"], "HOME": str(WORK / "home")}
if "PASEO_CLIENT" in os.environ:
    ENV["PASEO_CLIENT"] = os.environ["PASEO_CLIENT"]


def start(name: str, args: list[str], env: dict[str, str]) -> subprocess.Popen:
    log = (WORK / f"{name}.log").open("w")
    return subprocess.Popen(
        args,
        env=env,
        cwd=WORK,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )


def stop(proc: subprocess.Popen) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
            proc.wait(timeout=30)
            return
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            continue


def owner(*args: str) -> dict:
    output = subprocess.check_output(
        [
            "node",
            str(ROOT / "scripts/e2e_paseo_owner.mjs"),
            f"127.0.0.1:{PASEO_PORT}",
            *args,
        ],
        env=ENV,
        cwd=WORK,
        text=True,
    )
    return json.loads(output)


async def wait_for(session: aiohttp.ClientSession, url: str) -> None:
    for _ in range(180):
        try:
            async with session.get(url) as response:
                if response.status < 500:
                    return
        except aiohttp.ClientError:
            pass
        await asyncio.sleep(1)
    raise TimeoutError(url)


async def approve_in_browser(session: aiohttp.ClientSession, authorize_url: str) -> str:
    """Do what the user does in the browser. Return the Home Assistant callback URL."""
    async with session.get(authorize_url) as response:
        page = await response.text()
    code_page = html.unescape(
        re.search(r'href="([^"]*/oauth/authorize/code\?[^"]+)"', page)[1]
    )
    async with session.get(PASEO + code_page) as response:
        page = await response.text()
    form = html.unescape(re.search(r'<form method="post" action="([^"]+)"', page)[1])
    code = owner("approval-code", *PERMISSIONS)["code"]
    print(f"  approval code minted for {', '.join(PERMISSIONS)}")
    async with session.post(
        PASEO + form, data={"code": code}, allow_redirects=False
    ) as response:
        assert response.status == 303, await response.text()
        return response.headers["Location"]


async def sign_in(
    ha: aiohttp.ClientSession, browser: aiohttp.ClientSession, flow: dict
) -> dict:
    assert flow["type"] == "external", flow
    print(f"  external step opens {flow['url'].split('?')[0]}")
    callback = await approve_in_browser(browser, flow["url"])
    assert callback.startswith(f"{HA}/auth/external/callback?"), callback
    async with browser.get(callback) as response:
        assert response.status == 200
    async with ha.get(
        f"{HA}/api/config/config_entries/flow/{flow['flow_id']}"
    ) as response:
        return await response.json()


async def list_agents(entry: dict) -> str:
    token = entry["data"]["token"]["access_token"]
    async with (
        httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http,
        streamable_http_client(f"{PASEO}/mcp", http_client=http) as streams,
        ClientSession(*streams) as session,
    ):
        await session.initialize()
        result = await session.call_tool("list_agents", {})
    return " ".join(block.text for block in result.content).replace("\n", " ")


async def flows_in_progress(ha: aiohttp.ClientSession, access_token: str) -> list[dict]:
    async with ha.ws_connect(f"{HA}/api/websocket") as ws:
        await ws.receive_json()
        await ws.send_json({"type": "auth", "access_token": access_token})
        await ws.receive_json()
        await ws.send_json({"id": 1, "type": "config_entries/flow/progress"})
        return (await ws.receive_json())["result"]


async def entry_state(ha: aiohttp.ClientSession) -> str:
    async with ha.get(f"{HA}/api/config/config_entries/entry?domain=paseo") as response:
        entries = await response.json()
    return entries[0]["state"] if entries else "none"


async def run() -> None:
    paseo_home = WORK / "paseo"
    paseo_home.mkdir(parents=True)
    Path(ENV["HOME"]).mkdir()
    (WORK / "run").mkdir(mode=0o700)
    (paseo_home / "config.json").write_text(
        json.dumps(
            {
                "version": 1,
                "daemon": {
                    "listen": f"127.0.0.1:{PASEO_PORT}",
                    "mcp": {"injectIntoAgents": False},
                    "relay": {"enabled": False},
                    "mcpServer": {
                        "enabled": True,
                        "auth": {"oauth": True, "bearerTokens": False},
                    },
                },
            }
        )
    )
    ha_config = WORK / "ha"
    (ha_config / "custom_components").mkdir(parents=True)
    (ha_config / "custom_components/paseo").symlink_to(ROOT / "custom_components/paseo")
    (ha_config / "configuration.yaml").write_text(
        f"http:\n  server_host: 127.0.0.1\n  server_port: {HA_PORT}\n"
        "config:\nonboarding:\nlogger:\n  default: warning\n"
    )

    paseo_env = {
        **ENV,
        "PASEO_HOME": str(paseo_home),
        "XDG_RUNTIME_DIR": str(WORK / "run"),
    }
    procs = [
        start(
            "paseo", ["paseo", "daemon", "run", "--home", str(paseo_home)], paseo_env
        ),
        start(
            "hass", [sys.executable, "-m", "homeassistant", "-c", str(ha_config)], ENV
        ),
    ]
    try:
        async with aiohttp.ClientSession() as browser:
            await wait_for(browser, f"{PASEO}/.well-known/oauth-authorization-server")
            await wait_for(browser, f"{HA}/api/onboarding")
            print(f"Paseo {PASEO} and Home Assistant {HA} are up")

            client_id = f"{HA}/"
            async with browser.post(
                f"{HA}/api/onboarding/users",
                json={
                    "client_id": client_id,
                    "name": "e2e",
                    "username": "e2e",
                    "password": "e2e-password",
                    "language": "en",
                },
            ) as response:
                auth_code = (await response.json())["auth_code"]
            async with browser.post(
                f"{HA}/auth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": auth_code,
                    "client_id": client_id,
                },
            ) as response:
                access_token = (await response.json())["access_token"]

            headers = {
                "Authorization": f"Bearer {access_token}",
                "HA-Frontend-Base": HA,
            }
            async with aiohttp.ClientSession(headers=headers) as ha:
                print("1. Config flow")
                async with ha.post(
                    f"{HA}/api/config/config_entries/flow", json={"handler": "paseo"}
                ) as r:
                    flow = await r.json()
                async with ha.post(
                    f"{HA}/api/config/config_entries/flow/{flow['flow_id']}",
                    json={"url": PASEO},
                ) as r:
                    flow = await r.json()
                result = await sign_in(ha, browser, flow)
                assert result["type"] == "create_entry", result
                await asyncio.sleep(2)
                state = await entry_state(ha)
                print(
                    f"  result: {result['type']}, title {result['title']}, entry state {state}"
                )
                assert state == "loaded"

                stored = json.loads(
                    (ha_config / ".storage/core.config_entries").read_text()
                )
                [entry] = [
                    e for e in stored["data"]["entries"] if e["domain"] == "paseo"
                ]
                print(f"  token keys: {sorted(entry['data']['token'])}")
                print(
                    f"  list_agents with the stored token: {await list_agents(entry)}"
                )

                print("2. Revoke the token in Paseo, then reload the entry")
                print(f"  {owner('revoke', 'Home Assistant')}")
                async with ha.post(
                    f"{HA}/api/config/config_entries/entry/{entry['entry_id']}/reload"
                ) as r:
                    assert r.status == 200
                await asyncio.sleep(2)
                state = await entry_state(ha)
                [reauth] = [
                    f
                    for f in await flows_in_progress(ha, access_token)
                    if f["handler"] == "paseo"
                ]
                print(
                    f"  entry state {state}, flow in progress: {reauth['context']['source']}"
                )
                assert (
                    state == "setup_error" and reauth["context"]["source"] == "reauth"
                )

                print("3. Reauth flow")
                async with ha.post(
                    f"{HA}/api/config/config_entries/flow/{reauth['flow_id']}", json={}
                ) as r:
                    flow = await r.json()
                result = await sign_in(ha, browser, flow)
                await asyncio.sleep(2)
                state = await entry_state(ha)
                print(
                    f"  result: {result['type']} {result.get('reason')}, entry state {state}"
                )
                assert result.get("reason") == "reauth_successful" and state == "loaded"

                print("4. Remove the entry")
                async with ha.delete(
                    f"{HA}/api/config/config_entries/entry/{entry['entry_id']}"
                ) as r:
                    assert r.status == 200
                state = await entry_state(ha)
                print(f"  entries left: {state}")
                assert state == "none"
    finally:
        for proc in procs:
            stop(proc)

    log = (WORK / "hass.log").read_text()
    problems = [
        line
        for line in log.splitlines()
        if "Detected blocking call" in line
        or ("ERROR" in line and "custom_components.paseo" in line)
    ]
    print(f"Paseo errors and blocking calls in the Home Assistant log: {len(problems)}")
    for line in problems:
        print(f"  {line}")
    assert not problems
    print("PASS")


if __name__ == "__main__":
    try:
        asyncio.run(run())
    finally:
        if "--keep" not in sys.argv:
            shutil.rmtree(WORK, ignore_errors=True)
        else:
            print(f"Logs kept in {WORK}")

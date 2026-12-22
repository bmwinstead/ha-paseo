"""A fake Paseo daemon: OAuth endpoints over aiohttp, the MCP endpoint over httpx2."""

import json
from collections.abc import Generator
from dataclasses import dataclass, field
from typing import Any

import httpx2
import pytest
import respx
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

PASEO_URL = "https://paseo.test"
TOKEN_URL = f"{PASEO_URL}/oauth/token"
REGISTER_URL = f"{PASEO_URL}/oauth/register"
REDIRECT_URI = "https://example.com/auth/external/callback"
CLIENT_ID = "signed-client-id"
GOOD_TOKEN = "good-token"


def mock_oauth(
    aioclient_mock: AiohttpClientMocker,
    *,
    discovery_status: int = 200,
    register: tuple[int, dict[str, Any]] = (201, {"client_id": CLIENT_ID}),
) -> None:
    """Answer discovery, registration and token requests like Paseo 0.22.3."""
    aioclient_mock.get(
        f"{PASEO_URL}/.well-known/oauth-authorization-server",
        status=discovery_status,
        json={
            "issuer": PASEO_URL,
            "authorization_endpoint": f"{PASEO_URL}/oauth/authorize",
            "token_endpoint": TOKEN_URL,
            "registration_endpoint": REGISTER_URL,
            "grant_types_supported": ["authorization_code"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
        }
        if discovery_status == 200
        else {"error": "not_found"},
    )
    aioclient_mock.post(REGISTER_URL, status=register[0], json=register[1])
    aioclient_mock.post(
        TOKEN_URL, json={"access_token": GOOD_TOKEN, "token_type": "Bearer"}
    )


@dataclass
class FakeMcp:
    """Paseo's /mcp endpoint. It accepts one token and answers JSON-RPC."""

    token: str = GOOD_TOKEN
    tool_error: dict[str, Any] | None = None
    tool_calls: list[str] = field(default_factory=list)

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return httpx2.Response(401, json={"error": "invalid_token"})
        message = json.loads(request.content)
        if "id" not in message:
            return httpx2.Response(202)
        reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message["id"]}
        match message["method"]:
            case "initialize":
                reply["result"] = {
                    "protocolVersion": message["params"]["protocolVersion"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "paseo", "version": "0.22.3"},
                }
            case "tools/list":
                reply["result"] = {
                    "tools": [
                        {"name": "list_agents", "inputSchema": {"type": "object"}}
                    ]
                }
            case "tools/call":
                self.tool_calls.append(message["params"]["name"])
                if self.tool_error:
                    reply["error"] = self.tool_error
                else:
                    reply["result"] = {
                        "content": [{"type": "text", "text": "agents_count=0"}]
                    }
        return httpx2.Response(200, json=reply)


@pytest.fixture
def mcp() -> Generator[FakeMcp]:
    """Serve the fake MCP endpoint for the test."""
    fake = FakeMcp()
    with respx.mock(assert_all_called=False) as router:
        router.post(f"{PASEO_URL}/mcp").mock(side_effect=fake)
        yield fake

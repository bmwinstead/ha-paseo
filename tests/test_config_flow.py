"""Tests for the Paseo config flow."""

import json
from pathlib import Path

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult, FlowResultType
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant.typing import ClientSessionGenerator
from yarl import URL

from custom_components.paseo.api import PaseoError
from custom_components.paseo.const import DOMAIN

from .conftest import (
    CLIENT_ID,
    GOOD_TOKEN,
    PASEO_URL,
    REDIRECT_URI,
    REGISTER_URL,
    TOKEN_URL,
    FakeMcp,
    mock_oauth,
)

pytestmark = pytest.mark.usefixtures("current_request_with_host")


async def start_flow(hass: HomeAssistant) -> FlowResult:
    """Enter the Paseo URL in the user step."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_URL: f"{PASEO_URL}/"}
    )


async def approve(
    hass: HomeAssistant, client: ClientSessionGenerator, result: FlowResult
) -> FlowResult:
    """Come back from the Paseo sign-in page with an authorization code."""
    assert result["type"] is FlowResultType.EXTERNAL_STEP
    state = URL(result["url"]).query["state"]
    response = await (await client()).get(
        f"/auth/external/callback?code=auth-code&state={state}"
    )
    assert response.status == 200
    return await hass.config_entries.flow.async_configure(result["flow_id"])


def requests_to(aioclient_mock: AiohttpClientMocker, url: str) -> list:
    return [call for call in aioclient_mock.mock_calls if str(call[1]) == url]


async def test_sign_in_creates_entry(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    aioclient_mock: AiohttpClientMocker,
    mcp: FakeMcp,
) -> None:
    """A user signs in, the token passes list_agents, and the entry loads."""
    mock_oauth(aioclient_mock)

    result = await start_flow(hass)

    query = URL(result["url"]).query
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"] == REDIRECT_URI
    assert query["code_challenge_method"] == "S256"
    [registration] = requests_to(aioclient_mock, REGISTER_URL)
    assert registration[2]["redirect_uris"] == [REDIRECT_URI]

    result = await approve(hass, hass_client_no_auth, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "paseo.test"
    assert result["data"][CONF_URL] == PASEO_URL
    assert result["data"]["token"]["access_token"] == GOOD_TOKEN
    [token_request] = requests_to(aioclient_mock, TOKEN_URL)
    assert token_request[2]["client_id"] == CLIENT_ID
    assert token_request[2]["code_verifier"]
    assert "client_secret" not in token_request[2]
    assert result["result"].state is ConfigEntryState.LOADED
    assert mcp.tool_calls == ["list_agents", "list_agents"]


async def test_redirect_uri_rejected(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Paseo refuses a plain-http LAN redirect URI; the form names the URI."""
    mock_oauth(
        aioclient_mock,
        register=(
            400,
            {
                "error": "invalid_redirect_uri",
                "error_description": "Redirect URIs must be https.",
            },
        ),
    )

    result = await start_flow(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "redirect_uri_rejected"}
    assert result["description_placeholders"]["error"] == REDIRECT_URI


@pytest.mark.parametrize(
    ("discovery_status", "register"),
    [
        (404, (201, {"client_id": CLIENT_ID})),
        (200, (500, {"error": "server_error"})),
    ],
    ids=["sign-in-off", "registration-error"],
)
async def test_discovery_or_registration_fails(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    discovery_status: int,
    register: tuple[int, dict],
) -> None:
    """The user stays on the form with a cannot_connect error."""
    mock_oauth(aioclient_mock, discovery_status=discovery_status, register=register)

    result = await start_flow(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


@pytest.mark.parametrize(
    ("token", "tool_error", "reason"),
    [
        (
            GOOD_TOKEN,
            {"code": -32602, "message": "Tool list_agents not found"},
            "list_agents_failed",
        ),
        ("other-token", None, "invalid_auth"),
    ],
    ids=["no-read-permission", "token-rejected"],
)
async def test_connection_test_fails(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    aioclient_mock: AiohttpClientMocker,
    mcp: FakeMcp,
    token: str,
    tool_error: dict | None,
    reason: str,
) -> None:
    """The flow aborts and creates no entry when list_agents fails."""
    mock_oauth(aioclient_mock)
    mcp.token = token
    mcp.tool_error = tool_error

    result = await approve(hass, hass_client_no_auth, await start_flow(hass))

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_reauth_after_revoked_token(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    aioclient_mock: AiohttpClientMocker,
    mcp: FakeMcp,
) -> None:
    """A rejected token starts reauth, and a new sign-in reloads the entry."""
    mock_oauth(aioclient_mock)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=PASEO_URL,
        data={
            CONF_URL: PASEO_URL,
            "auth_implementation": DOMAIN,
            "token": {"access_token": "revoked-token", "token_type": "Bearer"},
        },
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_ERROR
    [flow] = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["source"] == "reauth"

    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    result = await approve(hass, hass_client_no_auth, result)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["token"]["access_token"] == GOOD_TOKEN
    assert entry.state is ConfigEntryState.LOADED


def test_every_error_reason_has_text() -> None:
    """Each PaseoError reason appears as a form error and as an abort reason."""
    strings = json.loads(
        Path("custom_components/paseo/translations/en.json").read_text()
    )["config"]
    reasons = {cls.reason for cls in [PaseoError, *PaseoError.__subclasses__()]}
    assert reasons <= strings["error"].keys()
    assert reasons - {"redirect_uri_rejected"} <= strings["abort"].keys()

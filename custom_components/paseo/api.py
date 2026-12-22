"""Calls to a Paseo daemon: OAuth discovery, client registration, MCP probe."""

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx2

# mcp imports jsonschema lazily to check tool results, and that import reads
# files. Importing it here moves the read to Home Assistant's import executor.
import jsonschema  # noqa: F401
from aiohttp import ClientError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util.ssl import SSL_ALPN_HTTP11, SSLCipherList, client_context
from mcp import MCPError
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

TIMEOUT = 30
CLIENT_NAME = "Home Assistant"


class PaseoError(HomeAssistantError):
    """A Paseo call failed. `reason` is the config flow error key."""

    reason = "cannot_connect"


class CannotConnect(PaseoError):
    """Paseo did not answer, or answered with an unexpected response."""


class InvalidAuth(PaseoError):
    """Paseo rejected the access token."""

    reason = "invalid_auth"


class RedirectUriRejected(PaseoError):
    """Paseo does not accept the redirect URI. The message is that URI."""

    reason = "redirect_uri_rejected"


class ListAgentsFailed(PaseoError):
    """The token works, but the list_agents tool call failed."""

    reason = "list_agents_failed"


@dataclass(frozen=True)
class AuthorizationServer:
    """The OAuth endpoints that Paseo publishes."""

    authorize_url: str
    token_url: str
    registration_url: str


async def _async_request_json(
    hass: HomeAssistant, method: str, url: str, **kwargs: Any
) -> tuple[int, dict[str, Any]]:
    session = async_get_clientsession(hass)
    try:
        async with (
            asyncio.timeout(TIMEOUT),
            session.request(method, url, **kwargs) as response,
        ):
            body = await response.json(content_type=None)
    except (ClientError, TimeoutError, ValueError) as err:
        raise CannotConnect(f"{url}: {err or type(err).__name__}") from err
    if not isinstance(body, dict):
        raise CannotConnect(f"{url}: HTTP {response.status}")
    return response.status, body


async def async_discover(hass: HomeAssistant, url: str) -> AuthorizationServer:
    """Read the OAuth authorization server metadata of a Paseo daemon."""
    status, body = await _async_request_json(
        hass, "GET", f"{url}/.well-known/oauth-authorization-server"
    )
    try:
        return AuthorizationServer(
            body["authorization_endpoint"],
            body["token_endpoint"],
            body["registration_endpoint"],
        )
    except KeyError as err:
        raise CannotConnect(
            body.get("error_description") or f"OAuth discovery: HTTP {status}"
        ) from err


async def async_register_client(
    hass: HomeAssistant, server: AuthorizationServer, redirect_uri: str
) -> str:
    """Register Home Assistant as a public OAuth client and return its client ID."""
    status, body = await _async_request_json(
        hass,
        "POST",
        server.registration_url,
        json={"client_name": CLIENT_NAME, "redirect_uris": [redirect_uri]},
    )
    if body.get("error") == "invalid_redirect_uri":
        raise RedirectUriRejected(redirect_uri)
    if "client_id" not in body:
        raise CannotConnect(
            body.get("error_description") or f"Client registration: HTTP {status}"
        )
    return body["client_id"]


async def _raise_on_post_error(response: httpx2.Response) -> None:
    # The MCP transport turns an HTTP error into a generic error and loses the
    # status, so raise here to tell a rejected token from other failures.
    if response.request.method == "POST":
        response.raise_for_status()


def _first_leaf(err: BaseException) -> BaseException:
    while isinstance(err, BaseExceptionGroup):
        err = err.exceptions[0]
    return err


async def async_list_agents(url: str, access_token: str) -> None:
    """Call the list_agents MCP tool of Paseo. Raise PaseoError on failure."""
    try:
        async with (
            asyncio.timeout(TIMEOUT),
            httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {access_token}"},
                verify=client_context(SSLCipherList.PYTHON_DEFAULT, SSL_ALPN_HTTP11),
                event_hooks={"response": [_raise_on_post_error]},
            ) as http_client,
            streamable_http_client(f"{url}/mcp", http_client=http_client) as streams,
            ClientSession(*streams) as session,
        ):
            await session.initialize()
            result = await session.call_tool("list_agents", {})
    except (ExceptionGroup, httpx2.HTTPError, MCPError, TimeoutError) as group:
        err = _first_leaf(group)
        if isinstance(err, httpx2.HTTPStatusError) and err.response.status_code == 401:
            raise InvalidAuth(str(err)) from group
        if isinstance(err, MCPError):
            raise ListAgentsFailed(str(err)) from group
        raise CannotConnect(str(err) or type(err).__name__) from group
    if result.is_error:
        raise ListAgentsFailed(
            " ".join(getattr(block, "text", "") for block in result.content)
        )

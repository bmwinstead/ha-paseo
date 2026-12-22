"""Config flow for Paseo: sign in to the Paseo MCP server with OAuth."""

import logging
from collections.abc import Mapping
from typing import Any, override

import probatio
from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlowResult
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_TOKEN, CONF_URL
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.config_entry_oauth2_flow import (
    AbstractOAuth2FlowHandler,
    LocalOAuth2ImplementationWithPkce,
    async_get_redirect_uri,
)
from yarl import URL

from .api import (
    PaseoError,
    async_discover,
    async_list_agents,
    async_register_client,
)
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

# Paseo tokens do not expire and have no expires_in, which the OAuth2 flow needs.
TOKEN_LIFETIME = 10 * 365 * 24 * 60 * 60

USER_SCHEMA = probatio.Schema({probatio.Required(CONF_URL): str})


class PaseoImplementation(LocalOAuth2ImplementationWithPkce):
    """PKCE public client that Home Assistant registered with Paseo."""

    @override
    async def async_resolve_external_data(self, external_data: Any) -> dict:
        token = await super().async_resolve_external_data(external_data)
        token.setdefault("expires_in", TOKEN_LIFETIME)
        return token


class PaseoConfigFlow(AbstractOAuth2FlowHandler, domain=DOMAIN):
    """Ask for the Paseo URL, then sign in."""

    DOMAIN = DOMAIN
    VERSION = 1

    url: str

    @property
    @override
    def logger(self) -> logging.Logger:
        return _LOGGER

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"example_url": "https://paseo.example.com"}
        if user_input is not None:
            url = user_input[CONF_URL].strip().rstrip("/")
            try:
                cv.url(url)
            except probatio.Invalid:
                errors[CONF_URL] = "invalid_url"
            else:
                await self.async_set_unique_id(url)
                self._abort_if_unique_id_configured()
                try:
                    return await self._async_sign_in(url)
                except PaseoError as err:
                    errors["base"] = err.reason
                    placeholders["error"] = str(err)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start a new sign-in when Paseo rejects the token."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask the user to sign in again."""
        errors: dict[str, str] = {}
        placeholders = {"url": self._get_reauth_entry().data[CONF_URL]}
        if user_input is not None:
            try:
                return await self._async_sign_in(placeholders["url"])
            except PaseoError as err:
                errors["base"] = err.reason
                placeholders["error"] = str(err)
        return self.async_show_form(
            step_id="reauth_confirm",
            errors=errors,
            description_placeholders=placeholders,
        )

    async def _async_sign_in(self, url: str) -> ConfigFlowResult:
        """Register a new client with Paseo and send the user to its sign-in page."""
        server = await async_discover(self.hass, url)
        client_id = await async_register_client(
            self.hass, server, async_get_redirect_uri(self.hass)
        )
        self.url = url
        self.flow_impl = PaseoImplementation(
            self.hass, DOMAIN, client_id, server.authorize_url, server.token_url
        )
        return await self.async_step_auth()

    @override
    async def async_oauth_create_entry(self, data: dict) -> ConfigFlowResult:
        """Test the new token with list_agents, then save it."""
        try:
            await async_list_agents(self.url, data[CONF_TOKEN][CONF_ACCESS_TOKEN])
        except PaseoError as err:
            return self.async_abort(
                reason=err.reason, description_placeholders={"error": str(err)}
            )
        data[CONF_URL] = self.url
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data=data
            )
        return self.async_create_entry(title=URL(self.url).host or self.url, data=data)

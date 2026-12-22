"""Tests for setup, unload, reload and removal of a Paseo entry."""

import httpx2
import respx
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_URL
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.paseo.const import DOMAIN

from .conftest import GOOD_TOKEN, PASEO_URL, FakeMcp


def add_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=PASEO_URL,
        data={
            CONF_URL: PASEO_URL,
            "auth_implementation": DOMAIN,
            "token": {"access_token": GOOD_TOKEN, "token_type": "Bearer"},
        },
    )
    entry.add_to_hass(hass)
    return entry


async def test_unload_reload_remove(hass: HomeAssistant, mcp: FakeMcp) -> None:
    """The entry loads, unloads, reloads, and leaves nothing after removal."""
    entry = add_entry(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED

    await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED

    await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    assert mcp.tool_calls == ["list_agents", "list_agents"]

    await hass.config_entries.async_remove(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert not hass.config_entries.async_entries(DOMAIN)


@respx.mock
async def test_paseo_offline_retries_setup(hass: HomeAssistant) -> None:
    """A connection error makes Home Assistant retry setup, not ask for reauth."""
    respx.post(f"{PASEO_URL}/mcp").mock(side_effect=httpx2.ConnectError("offline"))
    entry = add_entry(hass)

    await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)

"""The Paseo integration."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .api import InvalidAuth, PaseoError, async_list_agents


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Check that the stored token still works."""
    try:
        await async_list_agents(
            entry.data[CONF_URL], entry.data[CONF_TOKEN][CONF_ACCESS_TOKEN]
        )
    except InvalidAuth as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except PaseoError as err:
        raise ConfigEntryNotReady(str(err)) from err


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Unload a config entry."""

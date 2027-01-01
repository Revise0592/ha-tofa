"""Config flow for the tofa integration."""

from collections.abc import Mapping
from typing import Any

import probatio

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_API_KEY, CONF_URL, CONF_VERIFY_SSL
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    TofaAuthError,
    TofaClient,
    TofaError,
    TofaForbiddenError,
    normalize_url,
)
from .const import DOMAIN, LOGGER

API_KEY_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

USER_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_URL): str,
        probatio.Required(CONF_API_KEY): API_KEY_SELECTOR,
        probatio.Required(CONF_VERIFY_SSL, default=True): bool,
    }
)
REAUTH_SCHEMA = probatio.Schema({probatio.Required(CONF_API_KEY): API_KEY_SELECTOR})


class TofaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for tofa."""

    async def _validate(self, data: dict[str, Any]) -> tuple[dict[str, str], str]:
        """Check the input. Returns errors, and the name of the server.

        Normalizes the URL in `data` and sets the unique id.
        """
        try:
            data[CONF_URL] = normalize_url(data[CONF_URL])
        except ValueError:
            return {CONF_URL: "invalid_url"}, ""
        client = TofaClient(
            async_get_clientsession(self.hass, verify_ssl=data[CONF_VERIFY_SSL]),
            data[CONF_URL],
            data[CONF_API_KEY].strip(),
        )
        data[CONF_API_KEY] = data[CONF_API_KEY].strip()
        try:
            status = await client.auth_status()
            if not (server_id := status.get("server_id")):
                return {"base": "not_claimed"}, ""
            info = await client.system_info()
            # Only an admin's key can read these, and everything here needs them.
            await client.sessions()
            await client.metrics()
        except TofaAuthError:
            return {CONF_API_KEY: "invalid_auth"}, ""
        except TofaForbiddenError:
            return {CONF_API_KEY: "not_admin"}, ""
        except TofaError as err:
            LOGGER.debug("Could not connect: %s", err)
            return {"base": "cannot_connect"}, ""
        except AttributeError, KeyError, TypeError:
            LOGGER.exception("Unexpected answer from %s", data[CONF_URL])
            return {"base": "unknown"}, ""
        await self.async_set_unique_id(server_id)
        return {}, info.get("display_name") or "tofa"

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the address and key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = dict(user_input)
            errors, name = await self._validate(data)
            if not errors:
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=name, data=data)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address or key of the same server."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = dict(user_input)
            errors, _ = await self._validate(data)
            if not errors:
                self._abort_if_unique_id_mismatch(reason="wrong_server")
                return self.async_update_reload_and_abort(entry, data=data)
        suggested = user_input or {
            key: value for key, value in entry.data.items() if key != CONF_API_KEY
        }
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, suggested),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle a key that stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new key."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, **user_input}
            errors, _ = await self._validate(data)
            if not errors:
                self._abort_if_unique_id_mismatch(reason="wrong_server")
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=REAUTH_SCHEMA, errors=errors
        )

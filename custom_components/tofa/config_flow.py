"""Config flow for the tofa integration."""

import asyncio
from collections.abc import Mapping
from typing import Any

import probatio

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_API_KEY, CONF_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    TofaAuthError,
    TofaClient,
    TofaConnectionError,
    TofaError,
    TofaForbiddenError,
    normalize_url,
)
from .auth import DeviceCode, TofaConnect, stored_token
from .const import DOMAIN, LOGGER

SERVER_FIELDS = {
    probatio.Required(CONF_URL): str,
    probatio.Required(CONF_VERIFY_SSL, default=True): bool,
}
ACCOUNT_SCHEMA = probatio.Schema(SERVER_FIELDS)
API_KEY_SCHEMA = probatio.Schema(
    {
        **SERVER_FIELDS,
        probatio.Required(CONF_API_KEY): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)
METHODS = ["account", "api_key"]


class TofaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for tofa.

    Setup, reconfiguration and re-authentication all offer the same two ways to sign
    in, so that a user can also switch between them.
    """

    def __init__(self) -> None:
        """Initialize."""
        self._data: dict[str, Any] = {}
        self._connect: TofaConnect | None = None
        self._code: DeviceCode | None = None
        self._approval: asyncio.Task[dict[str, Any]] | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose how to sign in."""
        return self.async_show_menu(step_id="user", menu_options=METHODS)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address, or how to sign in."""
        return self.async_show_menu(step_id="reconfigure", menu_options=METHODS)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle a key or sign-in that stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose how to sign in again."""
        return self.async_show_menu(step_id="reauth_confirm", menu_options=METHODS)

    def _suggested(self, user_input: dict[str, Any] | None) -> dict[str, Any]:
        """Return what to fill in: the last input, or the existing entry."""
        if user_input is not None:
            return user_input
        if self.source == SOURCE_REAUTH:
            data = self._get_reauth_entry().data
        elif self.source == SOURCE_RECONFIGURE:
            data = self._get_reconfigure_entry().data
        else:
            return {}
        return {key: data[key] for key in (CONF_URL, CONF_VERIFY_SSL)}

    def _client(self) -> TofaClient:
        """Return a client for the data entered so far."""

        async def token() -> str:
            return stored_token(self._data)

        return TofaClient(
            async_get_clientsession(self.hass, verify_ssl=self._data[CONF_VERIFY_SSL]),
            self._data[CONF_URL],
            token,
        )

    async def _identify(self) -> tuple[str | None, str]:
        """Find the server. Returns an error, or None and its sign-in service."""
        try:
            self._data[CONF_URL] = normalize_url(self._data[CONF_URL])
        except ValueError:
            return "invalid_url", ""
        try:
            status = await self._client().auth_status()
            if not (server_id := status.get("server_id")):
                return "not_claimed", ""
            connect_url = status["connect_url"]
        except TofaError as err:
            LOGGER.debug("Could not connect: %s", err)
            return "cannot_connect", ""
        except AttributeError, KeyError, TypeError:
            LOGGER.exception("Unexpected answer from %s", self._data[CONF_URL])
            return "unknown", ""
        # An abandoned attempt must not block a new one.
        await self.async_set_unique_id(server_id, raise_on_progress=False)
        return None, connect_url

    def _check_server(self) -> None:
        """Abort when this is the wrong server, or one that is already set up."""
        if self.source in (SOURCE_REAUTH, SOURCE_RECONFIGURE):
            self._abort_if_unique_id_mismatch(reason="wrong_server")
        else:
            self._abort_if_unique_id_configured()

    async def _check_access(self) -> tuple[str | None, str]:
        """Try the key or token. Returns an error, or None and the server's name."""
        client = self._client()
        try:
            info = await client.system_info()
            # Only an admin can read these, and everything here needs them.
            await client.sessions()
            await client.metrics()
        except TofaAuthError:
            return "invalid_auth", ""
        except TofaForbiddenError:
            return "not_admin", ""
        except TofaError as err:
            LOGGER.debug("Could not connect: %s", err)
            return "cannot_connect", ""
        except AttributeError, KeyError, TypeError:
            LOGGER.exception("Unexpected answer from %s", self._data[CONF_URL])
            return "unknown", ""
        return None, info.get("display_name") or "tofa"

    def _finish(self, name: str) -> ConfigFlowResult:
        """Save the result."""
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data=self._data
            )
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(), data=self._data
            )
        return self.async_create_entry(title=name, data=self._data)

    async def async_step_api_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Sign in with an API key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._data = {
                **user_input,
                CONF_API_KEY: user_input[CONF_API_KEY].strip(),
            }
            error, _ = await self._identify()
            if error is None:
                self._check_server()
                error, name = await self._check_access()
                if error is None:
                    return self._finish(name)
            fields = {
                "invalid_url": CONF_URL,
                "invalid_auth": CONF_API_KEY,
                "not_admin": CONF_API_KEY,
            }
            errors[fields.get(error, "base")] = error
        return self.async_show_form(
            step_id="api_key",
            data_schema=self.add_suggested_values_to_schema(
                API_KEY_SCHEMA, self._suggested(user_input)
            ),
            errors=errors,
        )

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the server to sign in to."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._data = dict(user_input)
            error, connect_url = await self._identify()
            if error is None:
                self._check_server()
                assert self.unique_id is not None
                try:
                    self._connect = TofaConnect(
                        async_get_clientsession(self.hass), connect_url, self.unique_id
                    )
                    self._code = await self._connect.request_code()
                except (TofaError, KeyError) as err:
                    LOGGER.debug("Could not start signing in: %r", err)
                    error = "sign_in_unavailable"
                else:
                    return await self.async_step_approve()
            errors[CONF_URL if error == "invalid_url" else "base"] = error
        return self.async_show_form(
            step_id="account",
            data_schema=self.add_suggested_values_to_schema(
                ACCOUNT_SCHEMA, self._suggested(user_input)
            ),
            errors=errors,
        )

    async def async_step_approve(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the code until the user approves it on tofa's site."""
        assert self._connect is not None
        assert self._code is not None
        if self._approval is None:
            self._approval = self.hass.async_create_task(
                self._connect.wait_for_approval(self._code)
            )
        if self._approval.done():
            return self.async_show_progress_done(next_step_id="approved")
        return self.async_show_progress(
            step_id="approve",
            progress_action="wait_for_approval",
            description_placeholders={
                "url": self._code.url,
                "code": self._code.user_code,
            },
            progress_task=self._approval,
        )

    async def async_step_approved(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Use the token."""
        assert self._approval is not None
        try:
            self._data[CONF_TOKEN] = self._approval.result()
        except TofaAuthError as err:
            reason = "code_expired" if err.code == "expired_token" else "sign_in_denied"
            return self.async_abort(reason=reason)
        except (TofaConnectionError, KeyError) as err:
            LOGGER.debug("Could not sign in: %r", err)
            return self.async_abort(reason="cannot_connect")
        error, name = await self._check_access()
        if error is not None:
            return self.async_abort(reason=error)
        return self._finish(name)

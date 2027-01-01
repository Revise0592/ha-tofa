"""Fixtures for the tofa tests."""

import time

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tofa.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState

from .fake_server import ACCESS, KEY, REFRESH, SERVER_ID, FakeTofa


@pytest.fixture(autouse=True)
def _integration(enable_custom_integrations, socket_enabled):
    """Load this integration, and allow connections to the fake server."""


@pytest.fixture
async def tofa(hass, _integration):
    """Run a fake server."""
    fake = FakeTofa()
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", fake.handle)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    fake.url = str(server.make_url("")).rstrip("/")
    yield fake
    # Hang up first: the server waits for open sockets when it closes.
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            await hass.config_entries.async_unload(entry.entry_id)
    await server.close()


@pytest.fixture(autouse=True)
def _http_sign_in(monkeypatch):
    """Let the fake sign-in service use plain HTTP."""
    monkeypatch.setattr("custom_components.tofa.auth.CONNECT_SCHEMES", ("http",))


def _add(hass, tofa, **auth):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Home",
        unique_id=SERVER_ID,
        data={"url": tofa.url, "verify_ssl": True, **auth},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def entry(hass, tofa):
    """Return a config entry that is signed in with an account."""
    token = {
        "access_token": ACCESS,
        "refresh_token": REFRESH,
        "expires_at": time.time() + 30 * 24 * 3600,
        "connect_url": f"{tofa.url}/connect",
    }
    return _add(hass, tofa, token=token)


@pytest.fixture
def key_entry(hass, tofa):
    """Return a config entry with an API key."""
    return _add(hass, tofa, api_key=KEY)

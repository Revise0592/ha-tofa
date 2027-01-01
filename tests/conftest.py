"""Fixtures for the tofa tests."""

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tofa.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState

from .fake_server import KEY, SERVER_ID, FakeTofa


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


@pytest.fixture
def entry(hass, tofa):
    """Return a config entry for the fake server."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Home",
        unique_id=SERVER_ID,
        data={"url": tofa.url, "api_key": KEY, "verify_ssl": True},
    )
    entry.add_to_hass(hass)
    return entry

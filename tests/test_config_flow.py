"""Tests for the config flow and the URL it accepts."""

import pytest

from custom_components.tofa.api import normalize_url
from custom_components.tofa.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from .fake_server import KEY, SERVER_ID


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("192.168.1.50", "http://192.168.1.50:33333"),
        ("tofa.local:8080", "http://tofa.local:8080"),
        ("http://192.168.1.50:33333/", "http://192.168.1.50:33333"),
        ("https://tofa.example.com/web/home", "https://tofa.example.com"),
    ],
)
def test_normalize_url(value, expected) -> None:
    assert normalize_url(value) == expected


@pytest.mark.parametrize("value", ["", "ftp://host", "http://", "host:port"])
def test_normalize_url_invalid(value) -> None:
    with pytest.raises(ValueError):
        normalize_url(value)


async def submit(hass, url, key=KEY):
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"url": url, "api_key": key, "verify_ssl": True}
    )


async def test_user(hass, tofa) -> None:
    result = await submit(hass, tofa.url + "/", f" {KEY} ")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Home"
    assert result["data"] == {"url": tofa.url, "api_key": KEY, "verify_ssl": True}
    assert result["result"].unique_id == SERVER_ID
    await hass.async_block_till_done()


async def test_errors(hass, tofa) -> None:
    assert (await submit(hass, "ftp://x"))["errors"] == {"url": "invalid_url"}
    assert (await submit(hass, tofa.url, "bad"))["errors"] == {
        "api_key": "invalid_auth"
    }
    assert (await submit(hass, "http://127.0.0.1:1"))["errors"] == {
        "base": "cannot_connect"
    }
    tofa.forbidden = {"system/metrics"}
    assert (await submit(hass, tofa.url))["errors"] == {"api_key": "not_admin"}
    tofa.server_id = None
    assert (await submit(hass, tofa.url))["errors"] == {"base": "not_claimed"}


async def test_already_configured(hass, tofa, entry) -> None:
    assert (await submit(hass, tofa.url))["reason"] == "already_configured"


async def test_reauth(hass, tofa, entry) -> None:
    tofa.key = "tofa_new"
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"api_key": "tofa_new"}
    )
    assert result["reason"] == "reauth_successful"
    assert entry.data["api_key"] == "tofa_new"
    await hass.async_block_till_done()


async def test_reconfigure_other_server(hass, tofa, entry) -> None:
    flow = await entry.start_reconfigure_flow(hass)
    tofa.server_id = "another"
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"url": tofa.url, "api_key": KEY, "verify_ssl": True}
    )
    assert result["reason"] == "wrong_server"

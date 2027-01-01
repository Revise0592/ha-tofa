"""Tests for the config flow and the URL it accepts."""

import asyncio
import time

import pytest

from custom_components.tofa.api import normalize_url
from custom_components.tofa.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from .fake_server import ACCESS, KEY, REFRESH, SERVER_ID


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


async def choose(hass, flow, method, url, **extra):
    """Pick a way to sign in from the menu, and fill in its form."""
    assert flow["type"] is FlowResultType.MENU
    await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"next_step_id": method}
    )
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"url": url, "verify_ssl": True, **extra}
    )


async def submit(hass, url, key=KEY):
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    return await choose(hass, flow, "api_key", url, api_key=key)


async def approve(hass, result):
    """Wait until the flow is past the code, and return its outcome."""
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["description_placeholders"] == {
        "url": "https://app.tofa.tv/link?code=A",
        "code": "ABCD-EFGH",
    }
    async with asyncio.timeout(5):
        while result["type"] in (
            FlowResultType.SHOW_PROGRESS,
            FlowResultType.SHOW_PROGRESS_DONE,
        ):
            await asyncio.sleep(0.02)
            result = await hass.config_entries.flow.async_configure(result["flow_id"])
    return result


async def test_api_key(hass, tofa) -> None:
    result = await submit(hass, tofa.url + "/", f" {KEY} ")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Home"
    assert result["data"] == {"url": tofa.url, "api_key": KEY, "verify_ssl": True}
    assert result["result"].unique_id == SERVER_ID
    await hass.async_block_till_done()


async def test_account(hass, tofa) -> None:
    tofa.approval = ["authorization_pending", "authorization_pending"]
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await approve(hass, await choose(hass, flow, "account", tofa.url))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert data["url"] == tofa.url
    assert data["token"]["access_token"] == ACCESS
    assert data["token"]["refresh_token"] == REFRESH
    assert data["token"]["expires_at"] > time.time() + 29 * 24 * 3600
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("answer", "forbidden", "reason"),
    [
        (["access_denied"], set(), "sign_in_denied"),
        (["expired_token"], set(), "code_expired"),
        ([], {"system/metrics"}, "not_admin"),
    ],
)
async def test_account_refused(hass, tofa, answer, forbidden, reason) -> None:
    tofa.approval = answer
    tofa.forbidden = forbidden
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await approve(hass, await choose(hass, flow, "account", tofa.url))
    assert result["reason"] == reason


async def test_sign_in_needs_https(hass, tofa, monkeypatch) -> None:
    monkeypatch.setattr("custom_components.tofa.auth.CONNECT_SCHEMES", ("https",))
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await choose(hass, flow, "account", tofa.url)
    assert result["errors"] == {"base": "sign_in_unavailable"}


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


async def test_already_configured(hass, tofa, key_entry) -> None:
    assert (await submit(hass, tofa.url))["reason"] == "already_configured"


async def test_reauth(hass, tofa, key_entry) -> None:
    tofa.key = "tofa_new"
    await hass.config_entries.async_setup(key_entry.entry_id)
    await hass.async_block_till_done()
    (progress,) = hass.config_entries.flow.async_progress()
    assert progress["step_id"] == "reauth_confirm"
    flow = await hass.config_entries.flow.async_configure(progress["flow_id"])
    result = await choose(hass, flow, "api_key", tofa.url, api_key="tofa_new")
    assert result["reason"] == "reauth_successful"
    assert key_entry.data["api_key"] == "tofa_new"
    await hass.async_block_till_done()


async def test_switch_from_key_to_account(hass, tofa, key_entry) -> None:
    flow = await key_entry.start_reconfigure_flow(hass)
    result = await approve(hass, await choose(hass, flow, "account", tofa.url))
    assert result["reason"] == "reconfigure_successful"
    assert "api_key" not in key_entry.data
    assert key_entry.data["token"]["access_token"] == ACCESS
    await hass.async_block_till_done()


async def test_reconfigure_other_server(hass, tofa, key_entry) -> None:
    flow = await key_entry.start_reconfigure_flow(hass)
    tofa.server_id = "another"
    result = await choose(hass, flow, "api_key", tofa.url, api_key=KEY)
    assert result["reason"] == "wrong_server"

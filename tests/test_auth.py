"""Tests for keeping an account signed in."""

import asyncio
import time

import pytest

from custom_components.tofa.api import TofaAuthError, TofaConnectionError
from custom_components.tofa.auth import EntryToken

from .fake_server import ACCESS, REFRESH

DAY = 24 * 3600


def expire(hass, entry, seconds) -> None:
    """Make the access token run out in this many seconds."""
    token = {**entry.data["token"], "expires_at": time.time() + seconds}
    hass.config_entries.async_update_entry(entry, data={**entry.data, "token": token})


async def test_fresh_token_is_left_alone(hass, tofa, entry) -> None:
    assert await EntryToken(hass, entry)() == ACCESS
    assert tofa.refreshes == 0


async def test_refreshes_once_and_stores_both(hass, tofa, entry) -> None:
    expire(hass, entry, DAY)
    token = EntryToken(hass, entry)
    assert await asyncio.gather(*(token() for _ in range(5))) == ["access-2"] * 5
    assert tofa.refreshes == 1
    assert entry.data["token"]["refresh_token"] == "refresh-2"
    assert entry.data["token"]["expires_at"] > time.time() + 29 * DAY


async def test_cancelled_request_still_stores_the_new_token(hass, tofa, entry) -> None:
    """Losing the answer would leave us with a refresh token that is used up."""
    expire(hass, entry, DAY)
    tofa.refresh_gate = asyncio.Event()
    request = asyncio.ensure_future(EntryToken(hass, entry)())
    async with asyncio.timeout(5):
        while not tofa.refreshes:
            await asyncio.sleep(0.01)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    tofa.refresh_gate.set()
    await hass.async_block_till_done()
    assert entry.data["token"]["refresh_token"] == "refresh-2"


async def test_outage_is_harmless_while_token_is_valid(hass, tofa, entry) -> None:
    expire(hass, entry, DAY)
    tofa.refresh_status = 503
    token = EntryToken(hass, entry)
    assert await token() == ACCESS
    assert await token() == ACCESS
    assert tofa.refreshes == 1, "a failed refresh must not be repeated right away"
    assert entry.data["token"]["refresh_token"] == REFRESH


@pytest.mark.parametrize(
    ("status", "error"), [(401, TofaAuthError), (503, TofaConnectionError)]
)
async def test_expired_token(hass, tofa, entry, status, error) -> None:
    expire(hass, entry, -1)
    tofa.refresh_status = status
    with pytest.raises(error):
        await EntryToken(hass, entry)()

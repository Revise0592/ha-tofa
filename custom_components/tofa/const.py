"""Constants for the tofa integration."""

from datetime import timedelta
import logging

DOMAIN = "tofa"
LOGGER = logging.getLogger(__package__)

MANUFACTURER = "tofa"
DEFAULT_PORT = 33333

# Playback arrives over the WebSocket. The slow interval is a safety net; the fast
# one is used while the socket is down or the key may not subscribe to remote devices.
PLAYBACK_INTERVAL_PUSH = timedelta(minutes=5)
PLAYBACK_INTERVAL_POLL = timedelta(seconds=15)
METRICS_INTERVAL = timedelta(minutes=1)
LIBRARY_INTERVAL = timedelta(minutes=15)

RECONNECT_MIN = 1
RECONNECT_MAX = 30
HEALTHY_AFTER = 60

# tofa "ticks" are 100-nanosecond units.
TICKS_PER_SECOND = 10_000_000

# Access tokens last 30 days. Refresh well ahead, so that an outage of the sign-in
# service goes unnoticed, and wait a while after a failure.
TOKEN_REFRESH_BEFORE = 7 * 24 * 3600
TOKEN_RETRY_AFTER = 15 * 60

CONF_CONNECT_URL = "connect_url"
CONF_EXPIRES_AT = "expires_at"
CONF_REFRESH_TOKEN = "refresh_token"

ATTR_MESSAGE = "message"
SERVICE_STOP_STREAM = "stop_stream"

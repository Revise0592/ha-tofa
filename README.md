# tofa for Home Assistant

Connects Home Assistant to your [tofa](https://tofa.tv) media server. Updates arrive
over tofa's live events socket, so players change state right away.

This is an early version. It has been tested against a simulated server built from
the tofa 0.16.0 API reference, and monitoring has been tested on a real 0.16.0 server.

## What you get

- **A media player for each device** that streams from your server, for every user.
  Stop works on all of them. Pause, seek, volume, next and previous episode, and
  play media appear only when the tofa app on that device supports them.
- **Sensors** for active streams, transcodes, CPU, memory, GPU, the fullest disk, and
  the number of items and size of each library.
- **A scan button** for each library.
- **An update entity** that shows new server versions. It cannot install them.
- **The `tofa.stop_stream` action**, which ends a stream with a note for the viewer.

## Install

You need Home Assistant 2026.10 or later.

1. In the Marketplace (HACS before Home Assistant 2026.11), add
   `https://github.com/Revise0592/ha-tofa` as a custom repository of type
   **Integration**.
2. Install **tofa** and restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration** and choose **tofa**.
4. Choose how to sign in, and enter the server's direct address, such as
   `http://192.168.1.50:33333`.

### Ways to sign in

| Sign in with | Works |
|---|---|
| API key, read only | Sensors, update entity, player state |
| API key, read only, can stop streams | The above, and stop, pause and resume of streams |
| API key, full access | The above, and library scans |
| tofa account | Everything, including remote control |

tofa servers do not accept remote control from API keys, whatever their access. Remote
control covers seek, volume, next and previous episode, and starting a title.

For an account, Home Assistant shows a code that you approve on tofa's site. Use an
account that is an admin of the server. Home Assistant then has the same rights on the
server as that account. A full-access key has the rights of the admin who made it.

Create API keys in tofa under **Admin > Settings > API**. To switch to another way
later, choose **Reconfigure** in the integration's menu.

## Examples

Stop a stream with a message:

```yaml
action: tofa.stop_stream
target:
  entity_id: media_player.living_room_tv
data:
  message: Bedtime
```

Play a title by its tofa id. For an episode, give the show's id and add
`extra: { episode_id: ... }` under `data`.

```yaml
action: media_player.play_media
target:
  entity_id: media_player.office_browser
data:
  media:
    media_content_type: movie
    media_content_id: 7d2b0000-0000-4000-8000-000000000001
```

## Develop

```bash
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r requirements_test.txt
.venv/bin/ruff check .
.venv/bin/python -m pytest -n auto
```

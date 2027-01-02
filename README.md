<p align="center">
  <img src="custom_components/tofa/brand/icon.png" alt="tofa logo" width="128">
</p>

<h1 align="center">tofa for Home Assistant</h1>

<p align="center">
  See, control and browse your <a href="https://tofa.tv">tofa</a> media server from Home Assistant.
</p>

<p align="center">
  <a href="https://github.com/Revise0592/ha-tofa/releases"><img src="https://img.shields.io/github/v/release/Revise0592/ha-tofa" alt="Latest release"></a>
  <a href="https://github.com/Revise0592/ha-tofa/actions/workflows/ci.yml"><img src="https://github.com/Revise0592/ha-tofa/actions/workflows/ci.yml/badge.svg?branch=main" alt="Checks"></a>
</p>

> [!IMPORTANT]
> **This is an unofficial community project.** It is not made, endorsed or supported by
> tofa, and its author is not affiliated with tofa.
>
> Please report problems with this integration
> [here on GitHub](https://github.com/Revise0592/ha-tofa/issues), **not to tofa**.

## Features

- **A media player for each device** that streams from your server, for every user, with
  the title, poster and position. Stop works on all of them. Pause, seek, volume, next
  and previous episode appear when the tofa app on that device supports them.
- **Media browsing and search** of your libraries, with pictures. Pick a film or episode
  and it plays on that device. A show or season plays its next episode, and **Continue
  watching** picks up where you stopped.
- **Audio track and subtitle choices** for each app that lets Home Assistant control
  them. You can use them while something with tracks to choose from is playing.
- **Server sensors** for active streams, transcodes, CPU, memory, GPU, the fullest disk,
  and the number of items and size of each library. The GPU sensor shows the busiest part
  of the busiest card, such as its video encoder, averaged over the last minute. Its
  attributes list each card with the load of its parts, memory and temperature.
- **A scan button** for each library.
- **An update entity** that shows new tofa server versions. It cannot install them.
- **The `tofa.stop_stream` action**, which ends a stream with a note for the viewer.

Changes arrive over tofa's live events, so players update right away.

## Requirements

- Home Assistant 2026.10 or later
- A tofa server that Home Assistant can reach directly, such as on your home network
- A tofa account that is an admin of the server, or an API key from an admin

This is an early version. It was built for tofa 0.16.0, and has been used with that
version and tofa's web player. Other apps, such as those on TVs, are less tested.

## Install

1. In the Marketplace (HACS before Home Assistant 2026.11), add
   `https://github.com/Revise0592/ha-tofa` as a custom repository of type
   **Integration**.
2. Install **tofa** and restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration** and choose **tofa**.
4. Choose how to sign in, and enter the server's direct address, such as
   `http://192.168.1.50:33333`.

## Ways to sign in

| Sign in with | Works |
|---|---|
| API key, read only | Sensors, update entity, player state |
| API key, read only, can stop streams | The above, and stop, pause and resume of streams |
| API key, full access | The above, and library scans |
| tofa account | Everything, including remote control |

tofa servers do not accept remote control from API keys, whatever their access. Remote
control covers seek, volume, next and previous episode, audio and subtitle tracks, and
starting a title.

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

Play a title by its tofa id. Use `movie` for a film, or `tvshow` for the next episode of
a show. For one episode, use `episode` and the id `<show id>/<episode id>`. The media
picker in the automation editor fills these in for you.

```yaml
action: media_player.play_media
target:
  entity_id: media_player.office_browser
data:
  media:
    media_content_type: movie
    media_content_id: 7d2b0000-0000-4000-8000-000000000001
```

Turn subtitles off. To turn them on, use the name of the track as `option`:

```yaml
action: select.select_option
target:
  entity_id: select.office_browser_subtitles
data:
  option: "off"
```

## Limits and troubleshooting

**A browser shows as off.** tofa's web player can only be controlled while its tab is
visible. Behind another tab it shows as off, unless it is streaming, and then you can
only stop it. If it stays off while you can see it, reload the page.

**A title opens but does not play.** Browsers may block playback until you have clicked
on the page. Click it once, then press play again. When an app refuses a command, Home
Assistant shows the reason.

**Continue watching is not mine.** It belongs to the account you signed in with, whoever
uses the player. The same goes for the libraries you see.

**A title is missing from a library.** The list stops at 2000 titles. Search finds the
others.

**An episode shows the poster of its show.** Your server has no picture for it.

## Get help

[Open an issue](https://github.com/Revise0592/ha-tofa/issues) for bugs, questions and
ideas about this integration. Include your Home Assistant, tofa and integration
versions, and what you expected to happen.

For a bug, attach the diagnostics: open the integration in Home Assistant and choose
**Download diagnostics** from its menu. They leave out your sign-in, API key, server
address and usernames, but contain titles, device names and library names. Read the file
before you post it, because issues are public.

Please do not contact tofa about this integration. They did not make it and cannot help
with it. If something also goes wrong in tofa's own apps, without Home Assistant, then
it is one for tofa.

## Disclaimer

This is an independent project. It is not affiliated with, endorsed by, sponsored by or
supported by tofa. The tofa name and logo belong to their owner. The logo is used with
permission, which does not mean that tofa endorses this project.

The integration is provided as is, without warranty of any kind. You use it at your own
risk. It can stop streams and start library scans, and it stores a sign-in or API key
for your server in Home Assistant.

## Licence

The code is available under the [MIT licence](LICENSE). The licence does not cover the
tofa name and logo, or tofa's API reference in `docs`, which belong to their owner.

## Development

```bash
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r requirements_test.txt
.venv/bin/ruff check .
.venv/bin/python -m pytest -n auto
```

### Release

Raise `version` in `custom_components/tofa/manifest.json` and push to `main`. When the
checks pass, GitHub publishes a release with that version, and the Marketplace offers it
as an update. Pushes that leave the version alone release nothing.

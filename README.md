# undertext

[![Latest release](https://img.shields.io/github/v/release/SvenGustav/undertext)](https://github.com/SvenGustav/undertext/releases/latest)
[![Tests](https://github.com/SvenGustav/undertext/actions/workflows/tests.yml/badge.svg)](https://github.com/SvenGustav/undertext/actions/workflows/tests.yml)
[![Downloads](https://img.shields.io/github/downloads/SvenGustav/undertext/total)](https://github.com/SvenGustav/undertext/releases)
[![Licence: MIT](https://img.shields.io/github/license/SvenGustav/undertext)](LICENSE)
![Windows | Linux | macOS](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-informational)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![Runs locally](https://img.shields.io/badge/translation-100%25%20local-success)

**English subtitles for Swedish TV.** Watch SVT Play in any browser at home with English subtitles on every
programme, made on your own computer.

I made this so my girlfriend can watch more Swedish TV with me. SVT Play has Swedish subtitles for almost
everything and English for almost nothing, so undertext adds an English track to all of it.

![The start page](docs/screenshots/home.jpg)

## How it finds the English

For each programme it takes the best it can get:

1. **Real English subtitles** from OpenSubtitles, SubDL or SubSource when one matches the episode,
   synced automatically to SVT's timing.
2. **SVT's own Swedish subtitles, translated** on your computer: opus-mt has English within seconds, then
   Hy-MT3 replaces it with better English while you watch.
3. **Whisper** for the rest: it listens to the Swedish audio and translates it as you watch, staying ahead
   of you. Live channels get English this way too.

Nothing is sent to a translation service, and the English is usually there before you press play.

![A film with English subtitles](docs/screenshots/player.jpg)

## What you get

- SVT Play in a Netflix-like app: a big banner, rows to scroll, series with seasons, categories, A–Ö,
  search as you type, My list and Continue watching. Its menus are in Swedish, like SVT Play's.
- Live SVT channels, with English as they are broadcast.
- Works in any browser on your home network, plus an app for older LG TVs (webOS 3).
- Plays IPTV lists too (M3U or Xtream), if you have one.

<p>
  <img src="docs/screenshots/title.jpg" alt="A series page" width="66%">
  <img src="docs/screenshots/phone.jpg" alt="On a phone" width="30%">
</p>

## Install

You need a computer on the home network that is on while you watch; everything else just opens a page on it.
An NVIDIA graphics card (4 GB or more) makes Whisper fast. Without one everything still works, but
Whisper is slow, so programmes without subtitles take longer to get English.

**Windows 10 or 11:** download and run **`undertext-setup.exe`** from the
[latest release](https://github.com/SvenGustav/undertext/releases/latest). Windows may say the publisher is
unknown (the setup isn't signed): choose *More info*, then *Run anyway*. Everything it needs is included.

**Linux or macOS:** install Python 3.11+ and ffmpeg (`sudo apt install python3 python3-venv ffmpeg` or
`brew install python@3.13 ffmpeg`), then:

```sh
curl -fsSL https://raw.githubusercontent.com/SvenGustav/undertext/main/install.sh | bash
```

Setup asks for the free keys of the subtitle sites (optional, but they find real English subtitles for
many films and series) and ends with the address to open in any browser on your home network, like
`http://192.168.1.20:8000/`. Change the keys later with **undertext settings** in the Start menu (Linux and
macOS: `.venv/bin/python tools/settings.py`). To update, run the newest setup (or the same command) again; your keys and downloads are kept.

For an older LG TV (webOS 3), install `undertext-lg-tv.ipk` from the
[latest release](https://github.com/SvenGustav/undertext/releases/latest) with webOS Dev Manager
(Developer Mode). It asks for the address once.

## More

The [guide](docs/guide.md) has the details: how the subtitles are picked and timed, live channels, the
settings, IPTV, the LG TV remote, how the code fits together, and how releases are made.

## Licence

MIT, see [LICENSE](LICENSE). The bundled players in `static/tv/lib/` keep their own licences (hls.js and
Shaka Player: Apache 2.0; core-js: MIT), and so do the models it downloads and the Python and FFmpeg (GPL)
in the Windows setup.

undertext is an unofficial hobby project, not made by or connected to SVT. It plays only what you can
already watch on SVT Play (most of it only from Sweden), never works around DRM, and is for personal use.

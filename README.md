# undertext

**English subtitles for Swedish TV.** Watch SVT Play on your TV, Xbox or phone with English subtitles on
every programme, made on your own computer.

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
- Works in any browser on the home network: the TV, an Xbox (Edge), computers, phones and tablets, plus a
  remote-control app for older LG TVs (webOS 3).
- Plays IPTV lists too (M3U or Xtream), if you have one.

<p>
  <img src="docs/screenshots/title.jpg" alt="A series page" width="66%">
  <img src="docs/screenshots/phone.jpg" alt="On a phone" width="30%">
</p>

## Install

You need a computer on the home network that is on while you watch; the TV only opens a page on it.
An NVIDIA graphics card (4 GB or more) makes Whisper fast. Without one everything still works, but
Whisper is slow, so programmes without subtitles take longer to get English.

**Windows 10 or 11:** paste this into PowerShell:

```powershell
irm https://raw.githubusercontent.com/SvenGustav/undertext/main/install.ps1 | iex
```

or download `undertext-windows.zip` from the [latest release](https://github.com/SvenGustav/undertext/releases/latest),
unpack it and double-click `install.cmd`.

**Linux or macOS:** install Python 3.11+ and ffmpeg (`sudo apt install python3 python3-venv ffmpeg` or
`brew install python@3.13 ffmpeg`), then:

```sh
curl -fsSL https://raw.githubusercontent.com/SvenGustav/undertext/main/install.sh | bash
```

The installer sets up everything else (Python and ffmpeg too on Windows), asks before the bigger
downloads, can start undertext with your computer, and ends with the address to open on the TV, like
`http://192.168.1.20:8000/`. Run it again to update; your settings and downloads are kept.

**Optional, all free:** keys for the subtitle sites (`scripts\setup-subtitles.ps1`,
`scripts\setup-subsource.ps1`) find real subtitles more often, and a TMDB key (`scripts\setup-tmdb.ps1`)
adds ratings and themed rows. On Linux and macOS, put them in `.env` (see `.env.example`).

### On the TV

- **Xbox:** open the address in Edge and pin it to Home.
- **Older LG TV (webOS 3):** install `undertext-lg-tv.ipk` from the
  [latest release](https://github.com/SvenGustav/undertext/releases/latest) with webOS Dev Manager
  (Developer Mode). It asks for the address once.
- **Anything else:** open the address in its browser.

## More

The [guide](docs/guide.md) has the details: how the subtitles are picked and timed, live channels, the
settings, IPTV, the LG TV remote, how the code fits together, and how releases are made.

## Licence

MIT, see [LICENSE](LICENSE). The bundled players in `static/tv/lib/` keep their own licences (hls.js and
Shaka Player: Apache 2.0; core-js: MIT), and so do the models it downloads.

undertext is an unofficial hobby project, not made by or connected to SVT. It plays only what you can
already watch on SVT Play (most of it only from Sweden), never works around DRM, and is for personal use.

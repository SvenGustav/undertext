# undertext guide

For what undertext is and how to install it, see the [README](../README.md).

## How the English is picked

For each programme undertext uses the first of these that works:

1. **Real English subtitles** from OpenSubtitles, SubDL or SubSource. With a TMDB key it searches by the
   programme's IMDb id, so *Vår tid är nu* is found as *The Restaurant*; otherwise by title. A file is only
   used if it's really English and says what is said in the programme, and it is lined up with SVT's
   Swedish subtitles (delay, speed and cuts). Where there are none, Whisper listens to check and place it.
2. **SVT's Swedish subtitles, translated** when they cover all the speech. opus-mt has English within
   seconds; with an NVIDIA card, Hy-MT3 then replaces it with better English, starting where you are.
3. **Whisper** for everything else. It translates the Swedish audio as you watch, from where you are, and
   stays up to 10 minutes ahead. After a jump the player waits a few seconds for it (press play to skip).

The search and translation start as soon as you open a programme's page or rest the pointer on it, so the
English is usually ready before you press **Spela**.

**Live channels** (Direkt) get Whisper's English as they are broadcast; the picture runs about 20 s behind
live so the English keeps up. If the programme on air is also on SVT Play with subtitles, those are lined
up with the broadcast and used instead.

## Settings

The installer asks for the free keys and checks each one with its site. To change them later, open
**undertext settings** from the Start menu (or run `python tools/settings.py` in the undertext folder on
Linux and macOS); it asks again, checks the keys and restarts undertext.

| Key | Where to get it (all free) | What it adds |
|---|---|---|
| OpenSubtitles | opensubtitles.com/en/consumers ("New consumer"); add your username and password for 20 downloads a day instead of 5 | real English subtitles |
| SubDL | subdl.com/panel/api | real English subtitles |
| SubSource | your account's API page on subsource.net | real English subtitles, many season packs |
| TMDB | themoviedb.org/settings/api | ratings, themed rows, actors and directors, better subtitle searches |

Without any subtitle key, everything uses SVT's subtitles or Whisper.

## Using it

- **Subtitle menu** (the CC button, or C): English, Swedish or off, three sizes, and the English 0.5 s
  earlier or later.
- **Keyboard:** space pause/play, ← → 10 s, F full screen, C subtitles, Esc close, / search.
- **Granska** (`#/granska`, or "Granska texterna" in the subtitle menu) shows SVT's Swedish lines beside
  the English and flags lines that look missing, made up or different.
- If the connection drops or undertext restarts, the player reconnects and goes on where it was.

## IPTV

**Kanaler → Hantera listor** takes an M3U link or file, or an Xtream account, and optionally an XMLTV
guide. Channels get the same live English as SVT's. An Xtream account's films and series appear as rows
on the start page, and in A–Ö and search. A title SVT Play has too is shown from SVT Play. Channels with DRM, and video in a format the browser can't play, won't play.

The start page shows big matches that are on or start soon, read from the channels' own names and the
guide. With nothing set up it goes by the largest leagues and what you watch; **Kanaler → Välj kanaler →
Sport** picks leagues and teams. What was watched is kept in `data/iptv/watched.json` on your computer.
The team lists in `app/iptv_sport.py` are for the 2026–27 season. The photos on the matches come from
Unsplash and Wikimedia Commons, the badges from TheSportsDB and flags from flagcdn.com: only team names are sent, a few a minute, and the
pictures are kept in `data/iptv/teams`.

The bandy photos in `static/web/sport` come from Wikimedia Commons, made smaller, and keep their own licences:
[Bandy game at Zinkensdamms IP](https://commons.wikimedia.org/wiki/File:Bandy_game_at_Zinkensdamms_IP.jpg) (Erik Lindvall, CC BY-SA 4.0),
[Bandy players](https://commons.wikimedia.org/wiki/File:Bandy_players.jpg) (Anemone Nemorosa, CC BY 2.0),
[Zinkensdamms IP corner situation](https://commons.wikimedia.org/wiki/File:Zinkensdamms_IP_corner_situation01.jpg) (Johannes Scherman, CC BY 3.0),
[Arena Vänersborg](https://commons.wikimedia.org/wiki/File:Arena_V%C3%A4nersborg_-_November_2010.jpg) (Ohrerry, CC BY-SA 3.0),
[Bandy corner](https://commons.wikimedia.org/wiki/File:Bandy_corner.jpg) (Suede, public domain),
[Bandyfinal 2010](https://commons.wikimedia.org/wiki/File:Bandyfinal2010_hammarby_celebration.jpg) (Tompen0000, public domain).

## Older LG TVs (webOS 3)

Turn on Developer Mode on the TV, then install `undertext-lg-tv.ipk` from the
[latest release](https://github.com/SvenGustav/undertext/releases/latest) with webOS Dev Manager
(**Apps → Install**). It shows up as **sven play** and asks for the computer's address the first time.
Developer Mode has to be extended about every 1,000 hours, or the TV removes the app.

The app is a small launcher that opens `http://<computer>:8000/lg/`, so updates to undertext reach the TV
without reinstalling. To build one with the address built in:
`python tools/make_lg_ipk.py --server http://192.168.1.20:8000`.

| Key | On pages | In the player |
|---|---|---|
| Arrows | move between tiles and rows | ← → 10 s; ↑ ↓ show the controls |
| OK | open / press | pause / play |
| Back | back a page (twice on Start closes the app) | close the player or menu |
| Red | | subtitle menu |
| Green | | next episode |
| Yellow / Blue | | English 0.5 s earlier / later |
| CH+ / CH− | | next / previous channel |

## Running it

- **Windows:** **undertext** in the Start menu starts it if it isn't running and opens it. Setup can also
  start it in the background when you sign in (the "undertext server" task). It installs in
  `%LOCALAPPDATA%\Programs\undertext`; uninstall it in Settings → Apps.
- **Linux:** the installer can add a systemd user service; otherwise run `scripts/start.sh`.
- **From source** (Windows): `install.ps1` sets up a `.venv` instead, and `scripts\start.ps1` runs the server
  in a window. Stop the background one first: both want the same port.
- **The log** is `data/server.log`.
- **Sleep:** undertext keeps the computer awake while something plays; otherwise your sleep settings
  apply, and nothing can reach a sleeping computer.
- **Firewall:** if other devices can't reach it, allow Python on private networks when Windows asks, or run once
  in an administrator PowerShell:
  `New-NetFirewallRule -DisplayName "undertext" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private`
- **Models** can be fetched later: `python tools/setup_models.py [opus] [hymt] [whisper]` with undertext's
  own Python (`python\python.exe` in the setup's folder).

## For developers

```
app/main.py         the server (FastAPI): pages, player API, subtitle jobs
app/svt.py          SVT Play: streams and subtitles; app/browse.py: the catalogue
app/opensubs.py, subdl.py, subsource.py, match.py, subtitles.py   subtitle sites, matching and syncing
app/translate.py, hymt.py, translators.py                         opus-mt and Hy-MT3
app/whisper_live.py, live_channel.py, live_subs.py                Whisper and live channels
app/iptv.py, iptv_vod.py, iptv_sport.py, sport_pics.py            IPTV
app/tmdb.py, catalog.py, genres.py, trailers.py                   ratings, themed rows, categories
app/lgtv.py         the LG TV version at /lg/
static/web/         the web app (index.html, app.css, app.js); static/lg/ the TV layer; static/tv/ the older LG app
tools/              setup_models.py, make_lg_ipk.py, make_release.py
```

- Tests: `python -m pytest -q` (no keys needed).
- After changing `static/web/app.css` or `app.js`, raise their `?v=` number in `static/web/index.html`.
- A release: push a tag such as `v1.0.1`. GitHub runs the tests, builds the Windows setup
  (`tools/make_setup.py`, Inno Setup) and the other downloads (`tools/make_release.py`), and publishes them.

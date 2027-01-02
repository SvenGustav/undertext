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

**Live channels** (Kanaler → SVT direkt): where the broadcast carries the programme's prepared Swedish subtitles, those are
translated as they come. Where it has none, or only captions typed as it goes, Whisper listens and translates; the picture runs about 20 s behind live so the
English keeps up. If the programme on air is also on SVT Play with subtitles, those are lined up with the
broadcast and used instead.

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
  earlier or later. The language chosen is remembered on that device: with Swedish
  chosen, what has no Swedish from SVT gets the text in the film's own file, a subtitle site's, what Whisper
  hears when Swedish is spoken, or its English translated. English is shown until it is there.
- **Keyboard:** space pause/play, ← → 10 s, F full screen, C subtitles, M sound off, ↑ ↓ volume, Esc close, / search.
- **Phone:** the page offers to be saved on the home screen, where it opens like an app, without the address bar.
  (Android's own install question needs https; without it the page shows where in the browser's menu to do it.)
  The lock screen and a headset's buttons show what is playing and can pause it.
- **From one screen to the next:** pause on one device and go on from the same place on another, under "Fortsätt titta".
  The icon at the top of the phone's page chooses where to watch: the phone itself, or a TV, an Xbox or a computer where
  undertext is open. What is then played in the app on the phone plays on that screen, and the phone has pause, the place in
  the film, the subtitles (language, size, timing) and full screen (a browser wants one press on that screen the first time). "Fortsätt här" takes what a screen plays to the phone, and "Fortsätt på …" in the phone's
  player sends it back. (`app/progress.py`, `app/link.py`, `static/web/link.js`)
- **Granska** (`#/granska`, or "Granska texterna" in the subtitle menu) shows SVT's Swedish lines beside
  the English and flags lines that look missing, made up or different.
- If the connection drops or undertext restarts, the player reconnects and goes on where it was.
- **Fortsätt titta** is shared between your devices: start on the TV, go on at the phone. A device can keep
  its own instead ("Dela inte härifrån" under Min lista).

## IPTV

**Kanaler → Hantera listor** takes an M3U link or file, or an Xtream account, and optionally an XMLTV
guide. Channels get the same live English as SVT's. An Xtream account's films and series appear as rows
on the start page, and in A–Ö and search. A title SVT Play has too is shown from SVT Play. Channels with DRM, and video in a format the browser can't play, won't play.

With more than one list, a channel or title that several have is shown once, and played from another list
when one doesn't answer. A list usually allows one screen at a time: a second screen gets the other list's
copy, or is asked first ("Spela här"), and the screen it took the list from is told so. What a list marks as for adults is hidden and can't be played until a code is
entered on that device (**Hantera listor → Föräldralås**, where the code is chosen; it opens for four hours).
An unlocked device can also set an age limit (7, 11 or 15) for locked ones, by TMDB's age ratings.
A forgotten code: delete `data/lock.json`.

The start page shows big matches that are on or start soon, read from the channels' own names and the
guide. With nothing set up it goes by the largest leagues and what you watch; **Kanaler → Välj kanaler →
Sport** picks leagues and teams. What was watched is kept in `data/iptv/watched.json` on your computer.
**Sport** in the menu lists everything that is on now in every sport and league, from all channels of all lists
(not only the chosen groups): Formula 1, MotoGP, football from the world's leagues, NFL, tennis, golf, cycling and
so on, the same match on several channels as one card. It reads the channels' names and the guide, leaves out repeats
and summaries, and says "Pågår" instead of "Direkt" where the guide doesn't say that it is live. The words for the
sports and leagues are in `app/sport_world.py`; what is on now is put together by `app/sport_live.py`.
A guide lists a repeat like the match itself, so it is checked against two public pages, read every 4 to 6 hours and kept in `data/`:
ESPN's scoreboard (`app/sport_results.py`) and tvmatchen.nu, which also tells the Swedish channel (`app/sport_tv.py`). What neither
knows is marked "Pågår" and not "Direkt".
The team lists in `app/iptv_sport.py` are for the 2026–27 season. The photos on the matches come from
Unsplash, TheSportsDB and Wikimedia Commons (for football the home team's ground when there is a photo of it), the badges from ESPN's
team lists (`app/sport_teams.py`, read every two months) and TheSportsDB, and flags from flagcdn.com: only team and league names are
sent, a few a minute, and the pictures are kept in `data/iptv/teams`.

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
(**Apps → Install**). It shows up as **undertext** and asks for the computer's address the first time.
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
- **Name and logo:** an installation from before the plain undertext look keeps the name and logo sven play. To change,
  write `undertext` or `sven` in `data/brand.txt` and reload the page.
- **Sleep:** undertext keeps the computer awake while something plays; otherwise your sleep settings
  apply, and nothing can reach a sleeping computer.
- **Firewall:** if other devices can't reach it, allow Python on private networks when Windows asks, or run once
  in an administrator PowerShell:
  `New-NetFirewallRule -DisplayName "undertext" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private`
- **A weak computer:** without an NVIDIA card, undertext uses light settings: a small Whisper model on the
  processor (its English is rougher), loaded only when needed, and films from a list converted at 720p. `LIGHT=1`
  or `LIGHT=0` in `.env` decides it by hand; restart the server after.
- **Better English on a weak computer:** `python tools/setup_models.py tinyasr` adds Telegram's TinyASR, which writes
  down Swedish speech for opus-mt to translate. Whisper still takes other languages and what TinyASR leaves out. It
  compiles a small library, so git and [Rust](https://rustup.rs) are needed. `TINYASR=0` in `.env` turns it off.
- **Models** can be fetched later: `python tools/setup_models.py [opus] [hymt] [whisper] [tinyasr]` with undertext's
  own Python (`python\python.exe` in the setup's folder).

## For developers

```
app/main.py         the server (FastAPI): pages, player API, subtitle jobs
app/svt.py          SVT Play: streams and subtitles; app/browse.py: the catalogue
app/opensubs.py, subdl.py, subsource.py, match.py, subtitles.py   subtitle sites, matching and syncing
app/tiny_ear.py                                                  TinyASR, for Swedish speech on a weak computer
app/translate.py, hymt.py, translators.py                         opus-mt and Hy-MT3
app/in_swedish.py                                                 Swedish made from the English
app/whisper_live.py, live_channel.py, live_subs.py                Whisper and live channels
app/live_captions.py                                              SVT's live captions, translated
app/iptv.py, iptv_vod.py, iptv_sport.py, sport_pics.py, sport_teams.py, film_holes.py, lock.py   IPTV and its parental lock
app/sport_world.py, sport_live.py, sport_results.py, sport_tv.py   sports and leagues from all over, and what is on now
app/tmdb.py, catalog.py, genres.py, trailers.py                   ratings, themed rows, categories
app/lgtv.py         the LG TV version at /lg/
static/web/         the web app (index.html, app.css, app.js); static/lg/ the TV layer; static/tv/ the older LG app
tools/              setup_models.py, make_lg_ipk.py, make_release.py
```

- Tests: `python -m pytest -q` (no keys needed). `python tools/browser_check.py` opens every page in headless
  Edge at computer, phone and TV size against the running server, and fails on a script error, a page that
  doesn't fit, or an answer slower than 0.1 s.
- After changing `static/web/app.css` or `app.js`, raise their `?v=` number in `static/web/index.html`.
- A release: push a tag such as `v1.0.1`. GitHub runs the tests, builds the Windows setup
  (`tools/make_setup.py`, Inno Setup) and the other downloads (`tools/make_release.py`), and publishes them.

# undertext: English subtitles for SVT Play and IPTV

> An unofficial hobby project for watching at home. It is not made by, endorsed by or affiliated with SVT
> or any IPTV provider. It plays only what you can already watch, never breaks or works around DRM, and
> makes the English on your own PC (no translation services).

SVT Play for Edge on the Xbox Series X (and any browser on the home network), made for the **mouse and
scrolling**, which is how Edge on the Xbox uses the controller. It looks like SVT Play's website crossed with
Netflix: a large rotating banner, rows of big pictures you scroll sideways, show pages with seasons and
episodes, categories, A–Ö (every programme), search as you type, live channels (SVT1, SVT2, SVT24, SVT Barn,
Kunskapskanalen) with what's on now, and "Fortsätt titta" (remembered in the browser). It adapts to the
screen: the TV and computers get the wide layout; phones and upright tablets get the picture above the text,
a two-row top bar and a smaller player bar, and work by touch.

After changing `app.css` or `app.js`, raise the `?v=` number on their lines in `static/web/index.html` so
browsers that kept the old file (the Xbox too) fetch the new one. An app left open notices the changed
`index.html` within ten minutes (or on the next page change after a minute) and reloads itself, but never
while something is playing.

The earlier remote-control version (the **SVT Sven Gustav** LG TV app,
[SvenGustav/svtplay-lgtv](https://github.com/SvenGustav/svtplay-lgtv)) is still there at `/tv/`.

What this PC adds is an **English subtitle track** ("Engelska") in the player, which is chosen by default:

1. **Real subtitles first.** English subtitles for the programme (title, season, episode) are looked up on
   **OpenSubtitles** and **SubDL** (whichever has a key), downloaded and **auto-synced** to SVT's own Swedish
   subtitle timing. This fixes a fixed delay and the 23.976 ↔ 25 fps
   drift, and files that don't match this version are rejected.
2. **SVT's own Swedish subtitles, translated.** When SVT's "Svenska (allt tal)" track has every line
   spoken (dense enough, from start to end, written in advance rather than captioned live), it is
   translated to English and used instead of Whisper: people wrote it, so it is right and exactly timed.
   Sentences that run over several cues are translated whole and shared out again; sound notes become
   `[cheering]`, sung lines start with ♪. The translator is Helsinki-NLP **opus-mt-sv-en** on this PC
   (a 74 MB model in `data\models`, set up by the installer): about 3 s for
   an hour of TV, nothing leaves the PC. It was compared with opus-mt tc-big (Nordic → English) and
   Meta's NLLB-200 (1.3B) against human English subtitles for 2 800 lines of Vår tid är nu, Leif &
   Billy and Tunna blå linjen: it scored as well or better and was the quickest; NLLB made things up
   ("You had a stroke last night?"), tc-big skipped sentences. A later round (December 2026) tried
   small translation LLMs under llama.cpp on 69 hard lines of old rural Swedish (Raskens): opus-mt got
   8% right, Tencent **Hy-MT3 1.8B** 45%, SalamandraTA 2B 40%, TranslateGemma 4B 50% (but it invents
   fluent wrong meanings: "a non-alcoholic spirit") and Qwen3 4B 36%. On modern programmes they were
   close to opus-mt (chrF 45.4–47.1 vs 48.7). So **Hy-MT3 now translates SVT's text**: opus-mt's
   English shows within seconds, then Hy-MT3's replaces it, starting where you are watching (about a
   minute for an hour of TV; set up by the installer, ~2.7 GB). Like opus-mt it gets whole
   sentences (one split over two subtitles is translated as one, then shared out again), with the
   programme description and the sentences around it. The same goes for SVT's lines for speech in
   other languages, under Whisper too, and on live channels it starts where the broadcast is. Sentences
   it gets nothing usable for, and sound notes, keep opus-mt's; without Hy-MT3 set up, opus-mt alone
   is used. Its server is tied to the app's process, so it can't outlive a restart. opus-mt has a
   light repetition penalty (1.1), which stops its rare loops and scored best (48.7). Each translation is kept in the
   programme's cache folder. In a programme mostly in another language without a full track, the
   "Svenska" lines for the foreign speech are translated the same way.
3. **Whisper otherwise.** `faster-whisper` (large-v3 on the GPU) translates the Swedish audio to English
   **as you watch**. It starts where you are, runs about 8× faster than playback and stays up to 10 minutes
   ahead. It starts early: as soon as the episode is identified, from where the player will start, while
   the subtitle sites are still being searched (and it stops again if they have a file). The first 8
   seconds play without waiting for it, as there is rarely speech in them. After a jump the player waits
   a few seconds ("Översätter till engelska…"), never more than 45 s; pressing play skips the wait. It
   stops when nobody is watching. In a Swedish programme with a scene in another language, SVT's
   translated lines replace Whisper's for that scene.

**English before Spela.** The search and the translation start before anything plays, so the English is
there with the picture:

- Opening a programme's page, resting the pointer on an episode or a "Fortsätt titta" card for half a
  second, the first four in "Fortsätt titta" as the start page shows, and the next episode during its
  countdown: the server looks the programme up, searches the subtitle sites (all at once) and translates
  SVT's lines with opus-mt (`/api/prepare`). Nothing is downloaded until Spela (the sites limit downloads
  per day), and Hy-MT3 starts only then. A search is reused for an hour.
- opus-mt translates the three minutes from where the player starts first, shows them, then does the
  rest. It starts alongside the subtitle-site search, and its English shows as soon as it is ready. A site's
  English replaces it if one matches.
- A new SVT episode opened cold now has English 1–2 s after the picture (it was 10–12 s). One prepared
  while the pointer rested has it with the picture, and anything played before has it at once.

**Live channels** (Direkt) get real subtitles too, when the programme on air is also on SVT Play (films,
and episodes: "Säsong 2 — Avsnitt 2" is looked up on the series page) and it has real or translated
English text there: the channel says what's on, that programme's file is found as above, and the live
Whisper places it on the broadcast clock. Whisper's English shares enough words with the file to show
exactly where the broadcast is (and whether a film runs 4% fast, as 24 fps films do on TV). That takes
from under a minute to a few minutes of talk; until then, and for everything else, Whisper translates as
it is broadcast. Once placed, Whisper stops, which frees the GPU. The lookup starts after 30 s on a
channel with English on, so zapping costs no downloads; when the next programme starts, Whisper takes over
again until that one is placed.

Live Whisper also notices which language is spoken: Swedish is translated as before, and an English (or
other) programme is transcribed in that language and then translated, instead of being treated as Swedish.

Whisper follows the channel's Swedish audio as it is broadcast.
The picture runs about 15–25 s behind live (a little more than usual) so the translation is ready before
the line is spoken on screen. It is timed by the broadcast clock, so it lines up with SVT's own Swedish live
captions; those are still a ▲▼ press away.

Subtitles are shown one line per dark box, at the bottom; the subtitle button in the player picks English,
Swedish or off, three sizes, and nudges the English timing ±0.5 s.

Copy-protected titles play in the player like any other. SVT's HLS versions of them are encrypted with
standard HLS AES-128, and the playlist names the key on SVT's own key server (`license.cdn.svt.se`), which
hands it to any web player, as on svtplay.se; hls.js fetches it from there in the browser. Nothing is
bypassed: should SVT refuse, the player says so, offers to try again and links to the title on svtplay.se.
Their subtitles come from SVT and the subtitle sites as usual; Whisper doesn't listen to them (the PC
doesn't fetch keys).

## Install

You need a PC on the home network that stays on while you watch; the TV, Xbox or phone only opens a page
on it. An NVIDIA graphics card (4 GB or more) makes Whisper fast; without one, Whisper runs on the
processor and is slow, but real subtitles and SVT's own (translated) still work as usual.

**Windows 10/11.** In PowerShell:

```powershell
irm https://raw.githubusercontent.com/SvenGustav/undertext/main/install.ps1 | iex
```

Or download `undertext-windows.zip` from the [latest release](https://github.com/SvenGustav/undertext/releases/latest),
unpack it where you want it, and double-click `install.cmd`. Either way the installer:

1. installs Python 3.13 and ffmpeg with winget if they are missing,
2. sets up the Python packages in `.venv` (with the CUDA libraries when there is an NVIDIA card),
3. creates `.env` from `.env.example`,
4. offers the models: opus-mt (~300 MB, translates SVT's Swedish subtitles), Hy-MT3 (~2.7 GB, the
   better translator, NVIDIA only) and Whisper large-v3 (~3 GB, otherwise fetched at first use),
5. offers to start the server in the background whenever you sign in (a task called "undertext server";
   no window, log in `data\server.log`, restarted within a minute if it stops),
6. offers a firewall rule so the TV can reach the PC (Windows asks for admin rights; your home Wi-Fi
   must be set to *Private*),
7. starts it and shows the address to open on the TV, e.g. `http://192.168.1.20:8000/`. In Edge on the
   Xbox, pin it to Home.

The web install goes to `%USERPROFILE%\undertext` (`-Dir` for another folder). Options: `-Port 8010`,
`-Unattended` (take the defaults), `-NoModels`, `-NoAutostart`, `-NoFirewall`, `-NoStart`.

**Linux / macOS.** Install Python 3.11+ and ffmpeg first (`sudo apt install python3 python3-venv ffmpeg`,
or `brew install python@3.13 ffmpeg`), then:

```sh
curl -fsSL https://raw.githubusercontent.com/SvenGustav/undertext/main/install.sh | bash
```

It does the same in `~/undertext`, and on Linux offers a systemd user service instead of the Windows task.
Hy-MT3 needs llama.cpp's `llama-server` on the PATH there. Start it by hand with `./start.sh`.

**Update** by running the installer again, or in the folder: `.\install.ps1 -Update` (Windows) or
`bash install.sh --update`. Your `.env`, `data` (caches, models, IPTV lists) and `.venv` are kept.

**Remove:** `.\install-autostart.ps1 -Remove` (Linux: `systemctl --user disable --now undertext`), then
delete the folder. Models Whisper downloaded stay in `%USERPROFILE%\.cache\huggingface`.

**Models later:** `.venv\Scripts\python tools\setup_models.py [opus] [hymt] [whisper]`
(`.venv/bin/python` on Linux and macOS).

### Running it by hand

```powershell
.\start.ps1
```

runs the server in that window instead (stop the background task first: both want the same port). While
something is playing, the server keeps the PC from going to sleep; otherwise your normal sleep settings
apply, and the TV can't wake a sleeping PC. The background task starts at sign-in, not at power-on: let
Windows sign you in automatically if the PC should be ready right after it is switched on.

A scheduled task runs at "below normal" priority unless told otherwise, which on Windows also means low
disk priority: loading the 3 GB Whisper model then took 12 minutes instead of 20 seconds. The server
puts itself back at normal priority when it starts (`app/serve.py`).

If the TV can't reach the PC and you skipped the firewall step, allow Python on **private networks**
when Windows asks, or run this once in an **administrator** PowerShell:

```powershell
New-NetFirewallRule -DisplayName "undertext" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private
```

### Subtitle sites (free)

```powershell
.\setup-subtitles.ps1
```

asks for the keys, saves them in `.env`, restarts the server and says whether each one works. All are free;
one is enough, more find more:

- **OpenSubtitles**: sign up at opensubtitles.com, then *New consumer* at
  <https://www.opensubtitles.com/en/consumers> for an API key. Add your username and password too: 20
  downloads a day instead of 5 (an episode uses one or two). The paid "Pro" plans are for apps whose users
  don't log in; they aren't needed here.
- **SubDL**: sign up at subdl.com and copy the key from <https://subdl.com/panel/api>. Downloads send the key
  too; SubDL refuses keyless downloads from apps.
- **SubSource** (third, optional): sign up at subsource.net, copy the key from your account's API page and run
  `.\setup-subsource.ps1`, which checks it and saves it. It has Subscene's old archive: many whole-season packs
  and streaming-service files (*Vår tid är nu*, *Bonusfamiljen*), from which the episode's file is picked by name.
  Free: 60 requests a minute, 7,200 a day; a search uses two or three.

With a TMDB key (see below), the programme's IMDb id is looked up first and the sites are searched by it,
which finds it whatever they call it (*Vår tid är nu* is *The Restaurant* there, *Barnmorskan i East End* is
*Call the Midwife*) and never a different show with the same name (*The Killing*). Without an id, or if the
id finds nothing, the sites are searched by SVT's title and by the English and original titles. Only hits
whose title (or the start of their release name, which usually carries the original Swedish title, e.g.
`Doktor.Glas.2026.SWEDISH…`) is close to one of those are downloaded, so loose hits like *Doctor Zhivago*
don't use up the day's downloads. A file that turns out to be Swedish text (some "SweSub" releases are
labelled English) is skipped. The file is then lined up with SVT's Swedish subtitles: one shift
and speed correction for the whole film, then a small correction per two minutes, for versions with a
different intro or a cut. Episodes that Whisper did before a key was added are looked up again the next
time they're played. Without any key, everything uses Whisper.

Not found: programmes nobody has made English subtitles for (most Swedish entertainment and factual
programmes), and series whose seasons SVT numbers differently (SVT's *Babylon Berlin* season 4 is season 5
elsewhere; the timing check then rejects the file). Those get Whisper, or nothing if they are copy-protected.

### Ratings and themed rows (free, optional)

With a TMDB key, cards and title pages show a rating (★ 8.1), and the start page and Kategorier get themed
rows such as "Nordic noir med högst betyg", "Dolda pärlor" and "Brittiska deckare i toppklass". Get a key at
https://www.themoviedb.org/settings/api (either kind) and run `.\setup-tmdb.ps1`, which checks it and saves it
in `.env`; then restart the server.

Every programme in SVT Play's A–Ö list is looked up once on TMDB (about an hour the first time, in the
background), using SVT's own description ("Svensk-dansk kriminalserie", "Amerikansk långfilm från 1986") to
tell same-named titles apart; a programme that can't be told apart gets no rating rather than a wrong one.
The results are kept in `data/catalog.json`: new programmes are added daily, ratings refreshed weekly.
`/api/catalog/status` shows how far it has got. The start page also gets "Rekommenderat för dig" and
"Eftersom du såg …" rows, from TMDB's recommendations for what was watched last (kept in the browser),
limited to what SVT Play has. With a mouse, resting the pointer on a card opens a panel that plays a muted
preview: SVT's trailer if there is one, else the programme from a little way in (never a live broadcast),
and when that can't play, the title's trailer from TMDB (YouTube). Films and series from an IPTV list
preview their TMDB trailer. The answer is asked for as soon as the pointer lands and is cached on both
sides (trailers in `data\trailers.json` for a week); the panel shows the picture until the video really
plays, follows its card if the page moves by itself, and closes when you scroll. The themes are rules in `app/catalog.py` (`THEMES`), easy to
add to. Ratings need at least 10 votes on TMDB to show.


### Very specific categories

Kategorier (and a few rows on the start page, different each day) has categories such as "Svenska
kriminalserier baserade på böcker", "Danska dramer om familjehemligheter", "Brittiska deckarserier från
2010-talet" or "Dokumentärer om idrott som få har sett", over SVT Play and the IPTV films and series
together. Each is a kind of story (kriminalserier, dramer, julfilmer …) combined with where it is from
(SVT's own word first, else TMDB's country of origin), what it is about (TMDB's keywords, matched as whole
words), a decade or a rating. Combinations with fewer than 8 titles are dropped, and of two that would
show mostly the same titles only the more specific one is kept; about 150–180 remain, grouped by kind of
story, with a search over their names. `app/genres.py`; the TMDB facts it needs (genres, keywords,
countries, year, Swedish poster) are fetched once per title in the background (about 10 minutes the
first time) and kept in `data/genre_facts.json`. Until then the categories use what the catalogue
already knows, with SVT's own pictures.
### Checking the subtitles (Granska)

`#/granska` (or "Granska texterna" in the player's subtitle menu, with a mouse) lists what has been
watched. For each programme it sets SVT's own Swedish subtitles (what was said) beside the same lines
machine-translated, Whisper's English and the downloaded file's English, matched by time, and flags:

- **Saknas**: Swedish speech where Whisper had been and wrote nothing (often singing or shouting);
- **Påhittat?**: an English line where SVT has no speech (Whisper hearing words in music or noise);
- **Skiljer sig**: English that shares few words with SVT's line translated (a hint, not proof).

**Lyssna** on a line has Whisper write down what it hears in Swedish for 30 seconds there, and what it
makes of it in English, so you can tell a mishearing from a mistranslation. That uses the GPU for a few
seconds. It needs SVT's "all speech" Swedish track; without it only the English is shown.

### IPTV channels (Kanaler)

**Kanaler** in the menu plays your own IPTV channels, with the same English subtitles as SVT's live
channels. Add a playlist under **Hantera listor**: an M3U/M3U8 link, an M3U file, or an Xtream Codes
account (server, username, password), and optionally an XMLTV link for the programme guide. A free list
to try: `https://iptv-org.github.io/iptv/countries/se.m3u`.

The feature set follows [iptvnator](https://github.com/4gray/iptvnator) (MIT) for live TV, rebuilt in
this app:

- channels by group, search, ★ favourites and recently watched (kept per device);
- the programme guide: what's on now and next in the list, and a channel's schedule ("Tablå"). It comes
  from the playlist's `url-tvg`, the Xtream account, or the link you give, and is matched by `tvg-id`,
  else by name;
- in the player: channel up/down (the arrow buttons, Page Up/Down, or a remote's channel keys).

**Choosing channels.** A big list (tens of thousands of channels) shows only the groups you choose, by
country, under **Välj kanaler**. To begin with that is every Swedish and Norwegian group and the British
sport groups (names with sport, league, championship or Red Button); the button "Sverige, Norge och
UK-sport" goes back to that. Groups named "Country - Category" are listed under their country. The search
on Kanaler still looks through every channel, and favourites stay in the list whatever is chosen.
Channel names lose their country prefix ("SE: SVT1 HD" shows as "SVT1 HD").

**Copies of a channel.** Big lists carry each channel several times: other qualities ("SVT 1 FHD",
"SVT 1 HD", "SVT 1") and spares ("(T2)", "B", "SkyGo"). Within a group they're shown as one channel,
which plays the best copy first: full HD, then HD, then unmarked, spares after, 4K and "only live during
events" last. In the player, **Ström 1/3** (or the S key, or the list in the subtitle menu) switches to
another copy. When a stream fails, or stands still for 20 seconds (not counting a pause or the wait for
English), the player moves on to the next copy by itself. The copy that played is the one to start with
next time.

From the M3U it reads `tvg-id`, `tvg-name`, `tvg-logo`, `tvg-language`, `group-title`/`#EXTGRP`, the
header's `url-tvg`/`x-tvg-url`, and the user agent and referrer from `#EXTVLCOPT` or `url|User-Agent=…`.
Channels with a DRM licence (`#KODIPROP`) can't be played.

**Subtitles.** "Engelska" is Whisper on the PC, live, the same as SVT's Direkt: the channel's language is
taken from `tvg-language`, else heard from the first speech, and English channels are written down.
If the stream has its own subtitles or captions, they're in the menu as "… (kanalens)". The choice is
remembered. As on Direkt, the picture waits (at most 45 s, or press play) until the English is ready.

**How it plays.** Streams go through this PC (`/iptv/…`): most providers don't let a page on another
address read their streams, Xtream links contain the password, and Whisper needs to know the wall-clock
time of each moment. Playlists are rewritten so every address points back here and every segment carries
a time (`EXT-X-PROGRAM-DATE-TIME`). A segment is named by its place in the stream, not by the
provider's address, because some providers give a segment a new address on every read of the playlist
(which makes hls.js stop with "media sequence mismatch"). Streams that aren't HLS (plain MPEG-TS over HTTP) are repackaged by
ffmpeg (video copied, audio to AAC). Video in a codec the browser can't play (HEVC, MPEG-2) won't show.

### Films and series from an IPTV list

An Xtream account's films and series (its VOD) are read with its channels. The categories you choose
under **Välj kanaler** become rows on the start page, newest first: to begin with the Swedish films,
Swedish series, Swedish children's films and the Christmas calendars. "Visa alla" opens a whole category,
and the search on the start page also finds films and series in the list. A film or series opens its own
page (plot, cast, seasons and episodes, in Swedish from TMDB where it has them, and "Mer som det här");
progress, "Fortsätt titta" and next episode work as for SVT. A category page can be filtered and sorted
(newest, A–Ö, rating, year). Ratings only show between 5 and 9.2: outside that the list's score comes
from a handful of votes.

**Posters.** Every film and series gets one: the list's own, else one found on TMDB (by the list's TMDB id,
else by title and year, without tags such as "(Swedish)"), looked for in the background for the chosen
and Nordic categories and kept in `data\iptv\posters.json`. A poster that doesn't load is asked for again
through `/api/iptv/poster/{id}`; a title nothing can be found for gets a card with its name. A film the
list has twice is shown once, and entries without a name ("?") are left out.

**The banner** on the start page mixes a few of the newest films and series from the chosen rows (with a
TMDB picture and plot) in among SVT's programmes; SVT's single clips (news, magazines) come last. After a
moment on a slide its trailer or clip plays muted behind the text (never news footage), as it does
behind a film's, series' or SVT programme's own page; it stops when scrolled away or the player opens.
YouTube's own captions are turned off; text burned into a trailer stays.

**Subtitles** are found the same way as for SVT Play: OpenSubtitles, SubDL and SubSource by the film's
TMDB id (the list gives it), else Whisper on the PC, in the language of the film's sound track.

**How it plays.** Films are mostly MKV or MP4 with AC-3 sound, which browsers can't play, and a plain
repackaging could only be watched from the start. So, as media servers do, the film is offered as a
playlist of 6-second pieces covering its whole length (`/iptv/v/{id}/index.m3u8`), and ffmpeg makes them
on the graphics card (NVENC, about 10× real time; the CPU if that fails) from wherever the player asks,
running ahead of it. Seeking far away starts ffmpeg again there: the picture is back in about 10 seconds.
One film is made at a time; ffmpeg stops when the player closes (or a minute after it stops asking), and
its pieces are removed after 30 minutes.

**One connection.** The account allows one connection at a time, and a new one cuts off the one before
(so a film or channel playing on another screen stops when something else opens). So:

- Whatever a player is using comes first. Reading ahead (below) waits while anything plays and gives
  way at once when something starts.
- The English transcriber of a film reads the pieces this PC has made, not the list. A channel's
  transcriber and its player share one download of each piece.

**Starting quickly.** The list's server takes 1–2.5 s to answer each new request, and sends the end of a
film slowly (about 1 MB/s; an MP4 film keeps its index there, 3–7 MB). So work starts before Spela is
pressed:

- Opening a film's or series' page makes its first pieces from where Spela would start. Spela then
  starts in about a second.
- Resting the pointer on a film reads it ahead. Resting on a "Fortsätt titta" card or an episode for
  half a second starts making it, and the next episode starts during its countdown.
- Reads of a film go through this PC (`/iptv/raw/`), which keeps its start and its index in
  `%TEMP%\svt-filmindex` (at most 2 GB). After the first time, a start, jump or resume takes about
  2 s instead of 5–15 s. The films in "Fortsätt titta" are read ahead when the start page opens.
- ffmpeg starts on the usual case (first sound track, at most 1080p) and reports the film's tracks as
  it starts. It starts again in the rare case it guessed wrong. The list's own length is used for
  the playlist, so nothing waits for a separate read.
- **Made while idle.** The start page tells the server what is in "Fortsätt titta" (its six latest films
  and episodes; for an episode watched to the end, the next one). When the list's connection has been
  unused for two minutes and the list says no other app on the account has it open, the first 30 s
  from where each would start are made and kept in `%TEMP%\svt-filmindex\ready` (at most 1.5 GB; what
  left "Fortsätt titta" goes first). Spela then shows the picture in about 0.4 s, Whisper starts on
  those pieces at once, and the encoder starts after them with 30 s to catch up. Anything that needs the
  connection (a player, a channel, a read ahead) stops this at once.
- Whisper reads a film's pieces through `audio.m3u8`, which lists them from the stretch the player is in,
  and seeks by the pieces' own clock (piece n starts at n × 6 + 1.4 s). Otherwise a resumed film took
  ~6 s to reach the right piece, and then Whisper heard the wrong place (or nothing).
- Resting the pointer on a channel in Kanaler for a quarter second fetches its playlist and first two
  pieces. Opening a channel fetches its first pieces while the player reads the playlist, and the
  player starts on a piece while it is still arriving.
- Live channels play at once; the English lines join after a few seconds.

Playlists are read again every 12 hours, guides every 6. Everything is kept in `data\iptv`; an Xtream
password is stored only there and never sent to the app.

## When the connection drops

- **The player starts again by itself** when a stream breaks off: a Wi-Fi that drops, SVT's servers not
  answering, or this PC's server restarting. It goes on from where it was, trying after 1, 2, 4, 8 and
  then every 10 s for about two minutes ("Återansluter…"), and at once when the browser says the
  connection is back. Only then does it say it can't play, with a button to try again. A picture that
  stands still for 30 s while it should play is started again the same way. (A channel from the list
  moves to another copy of itself instead, as before.) Tested: a programme whose requests went
  unanswered for two minutes went on from the same place within 5 s, and an IPTV film played through a
  server restart, and its English came back by itself.
- **The English is asked for again** when the server doesn't answer, and again if the server restarted
  and no longer knows the programme.
- **Pages** that couldn't load say whether the server can't be reached, and load again by themselves
  when the connection is back (or every 15 s). A request with no answer is given up after 20 s, and a
  read is tried twice more first.

**Other devices.** Phones, tablets, computers and the Xbox use the same page. Safari (iPhone, iPad, Mac)
plays through hls.js where it can, otherwise its own player, which recovers the same way. The iPhone has
no fullscreen for a page, so the button is hidden there (turning the phone fills the screen). Older TV
browsers that lack `inset` or `aspect-ratio` get the same layout from plain CSS. The old LG TV gets the
same app with remote control at `/lg/` (below); the earlier remote-control version is still at `/tv/`.

## On the old LG TV (webOS 3.5, 2017)

The same app, with the same look and pages, also runs on the old LG TV from
[svtplay-lgtv](https://github.com/SvenGustav/svtplay-lgtv) (LG 43UJ630V, webOS 3.5). The TV needs this PC
on the same home Wi-Fi: it gets the app, catalogue, streams and English from the PC.

**Install (once):** the same way as the old app. Turn on Developer Mode on the TV and add it in
**webOS Dev Manager**, then **Apps → Install** and choose `undertext-lg-tv.ipk` from the
[latest release](https://github.com/SvenGustav/undertext/releases/latest) (it asks for the PC's address
the first time it starts), or one you built yourself, `dist\se.hemma.svengustav_1.0.0_all.ipk`. It shows
up among the TV's apps as **svengustav**. Developer Mode has to be extended about every 1,000 hours, as
before, or the TV removes the app.

To build it with this PC's address built in (or a new one):

```
.\.venv\Scripts\python tools\make_lg_ipk.py --server http://192.168.1.20:8000
```

The installed app is only a small launcher: it finds the PC and opens `http://<pc>:8000/lg/`, so changes
to the web app reach the TV without installing anything. If it can't find the PC it says so, tries again
every 10 s, and has **Ändra adress** for a new address (it is remembered on the TV).
`dist\lg-launcher-preview.html` is that launcher page, to look at in a browser.

**The remote:**

| Key | On pages | In the player |
|---|---|---|
| Arrows | move between tiles, buttons, rows | ← → 10 s back/forward; ↑ ↓ show the controls |
| OK | open / press (in a text box: start typing) | pause / play |
| Back | back a page (press twice on Start to close the app) | close the player, or the open menu |
| ▶ ⏸ ⏪ ⏩ ■ | ▶ plays the tile in focus | as the buttons say |
| Red | | subtitle menu |
| Green | | next episode |
| Yellow / Blue | | English 0.5 s earlier / later |
| CH+ / CH− | | next / previous channel (IPTV) |

**How:** `/lg/` is the web app's own `index.html` and `app.js`, with three files around them for the TV's
Chromium 38 (`static/lg`): `compat.js` fills in what that browser lacks (fetch, AbortController,
IntersectionObserver, `KeyboardEvent.key`, `closest`, `scrollTo` and others), `remote.js` moves a
focus ring with the arrows (and remembers where you were on each page), and `tv.css` sets sizes for a
1920×1080 screen and the focus ring. `app.css` is converted for that browser when it is asked for
(`app/lgtv.py`): CSS variables, `clamp()`/`min()`/`max()`, grid, `gap`, `aspect-ratio`, `inset` and screen
sizes are worked out for 1920×1080. On the TV there are no hover previews or banner trailers (it has one
video decoder, for the player), pictures far down the page load when you get near them, and soft shadows
and fades are off so the remote answers quickly.

Tested in an old-browser imitation (Edge with those features removed and the processor slowed 6×), not
yet on the TV itself: Start, Kategorier, A–Ö, Direkt, Kanaler, Min lista, search, a title page, an SVT
programme with English, an IPTV channel (and zapping), an IPTV film, and the channel picker.

## Controls

On the Xbox, Edge turns the controller into a pointer: left stick moves it, **A** clicks, the right stick
scrolls, **B** goes back (it also closes the player). Rows scroll sideways with the arrows at their ends.
In the player, moving the pointer shows the controls; with nothing moving they fade after 3 seconds.

Keyboard: space (pause/play), ← → (10 s), F (full screen), C (next subtitle track), Esc (close), / (search).

The `/tv/` version is driven like the LG remote instead (D-pad, A = OK, B = back, LB/RB = English timing).

## How it fits together

```
static/web/         the web app: index.html, app.css, app.js (pages, rows, player, English subtitles)
app/browse.py       the catalogue for it: the same SVT Play GraphQL queries and page data the site uses,
                    trimmed to rows of tiles, show pages, categories, A–Ö, search and channels (cached)
static/tv/          the LG app (index.html, style.css, app.js, lib/), copied from svtplay-lgtv @ 7ebbfa5.
                    Changes are marked XBOX in app.js: small hooks for network, subtitle tracks and live
                    channels (hls.js first, a little further behind live, its clock shared with xbox.js).
static/lg/          compat.js, remote.js, tv.css: the web app on the old LG TV (served at /lg/)
app/lgtv.py         /lg/: the web app's page with those files, and app.css converted for Chromium 38
static/xbox/        xbox.js: controller → remote keys, B stays in the app, scaling to the screen,
                    and the "Engelska" track that talks to this server. xbox.css: scaling and messages.
app/main.py         web server: serves the app, a proxy for svtplay.se pages (no CORS there),
                    and the subtitle jobs (subtitle sites → SVT's text translated → Whisper).
app/svt.py          video id / svtplay.se URL → streams, audio track, Swedish subtitles, title/season/episode
app/opensubs.py     OpenSubtitles REST client
app/subdl.py        SubDL client (season packs: picks the episode out of the zip)
app/subtitles.py    SRT/VTT parsing and timing auto-sync (cross-correlation, fps correction)
app/whisper_live.py live Whisper translation that follows the playback position
app/live_channel.py Whisper for live channels: follows the audio playlist, cues in wall-clock time
app/iptv.py         IPTV: playlists (M3U, Xtream), XMLTV guide, streams through this PC with a wall clock
app/iptv_vod.py     IPTV films and series: catalogue, start-page rows, pages, GPU-made 6 s pieces
app/trailers.py     trailers from TMDB (YouTube keys) for hover previews, kept a week in data\trailers.json
app/genres.py       very specific categories from TMDB facts over SVT Play and the IPTV films and series
app/live_subs.py    real subtitles on live channels: what's on → SVT Play → subtitle file → placed by Whisper's words
app/match.py        does a subtitle search hit belong to this programme (title check)
app/translate.py    Swedish → English machine translation of SVT's own subtitles (CTranslate2, on the GPU)
app/hymt.py         the better second pass: Hy-MT3 1.8B under llama.cpp's server, started when needed
tools/              setup_models.py: downloads the models (opus-mt, Hy-MT3, Whisper), on any platform;
                    convert_opus.py: converts opus-mt for CTranslate2 (run by setup_models.py);
                    make_lg_ipk.py: builds the LG TV app (dist/se.hemma.svengustav_1.0.0_all.ipk);
                    make_release.py: builds a GitHub release's downloads (dist/release/)
install.ps1/.cmd    the Windows installer (and updater); install.sh and start.sh for Linux and macOS
.github/workflows/  tests on every push (Windows and Linux); a release for every v* tag
```

Video and images come straight from SVT to the Xbox. The server reads the catalogue for the app (cached
for a few minutes) and handles subtitles.

To pick up a newer version of the LG app: copy its `app/` folder over `static/tv/` and put back the lines
marked `XBOX` in `app.js` (and the two extra `<link>`/`<script>` lines in `index.html`).

Tests (offline, no keys needed): `.\.venv\Scripts\python -m pytest -q`

**Making a release:** push a tag, e.g. `git tag v1.0.0` then `git push origin v1.0.0`. GitHub runs the
tests on Windows and Linux, builds `undertext-windows.zip`, `undertext-linux-macos.tar.gz` and
`undertext-lg-tv.ipk` (`tools/make_release.py`, from the files git tracks only) and publishes them with
install notes. The installers fetch the newest release (or `main` until there is one).

Personal use only; nothing is downloaded or redistributed apart from subtitle text.

## Licence

MIT, see [LICENSE](LICENSE). The bundled players in `static/tv/lib/` keep their own licences
(hls.js and Shaka Player: Apache 2.0; core-js: MIT), listed in `static/tv/third_party_licenses/`.
The models Whisper and the translators download keep their own licences too.

/* XBOX-version: ändringar markerade med XBOX (se static/xbox/xbox.js). Original: SvenGustav/svtplay-lgtv @ 7ebbfa5.
 * SVT Sven Gustav (inofficiell, tidigare ”SVT Play Lite”) 0.5.2 – för äldre LG webOS-TV (webOS 3.x, Chromium 38).
 * Skriven i ES5. Program där SVT:s video-API anger rights.drmCopyProtection === false
 * spelas som vanligt (HLS). Kopieringsskyddade program spelas enbart med TV:ns egen,
 * licensierade DRM-modul (EME via Shaka Player, i reserv LG:s Luna-tjänst com.webos.service.drm)
 * och licens begärs på vanligt sätt från den licensserver som SVT:s eget manifest/JSON anger.
 * Ingen kringgåelse: inga nycklar plockas ut, inga kontroller hoppas över, ingen identitet
 * eller säkerhetsnivå förfalskas. Licenssvar läses aldrig av appen (bara storlek/status loggas),
 * och signaturen i licensadressen döljs i Diagnostik. Nekar servern TV:n stannar appen.
 *
 * Datakällor (se README-kommentarerna vid varje fråga för ursprung):
 *   K  = kodi-svtplay/xbmc-svtplay @ c98473176a52 (resources/lib/api/graphql.py)
 *   R  = retrospect-addon/plugin.video.retrospect @ 351ce8f91af9 (channels/channel.se/svt/chn_svt.py)
 *   Y  = yt-dlp/yt-dlp @ da452a569fb3 (yt_dlp/extractor/svt.py)
 *   D  = spaam/svtplay-dl @ 55db043765d4 (lib/svtplay_dl/service/svtplay.py)
 *
 * 0.5.2 – serier: programsidan byggs till en modell (alla säsonger och avsnitt i uppspelningsordning, klipp/tolkade versioner
 *   för sig, dubblettlistor bort, komplettering när listan ser avkortad ut). Ett avsnitt känns alltid igen på sitt video-id –
 *   aldrig på sin plats i listan. ”▶ Fortsätt/Nästa”, ”Fortsätt titta” och nästa-avsnitt-nedräkningen använder samma ordning.
 *   Fokus: knappkoder normaliseras, falska upprepningar och stulet fokus rättas, en vakthund kontrollerar att markeringen
 *   verkligen flyttade på skärmen. Uppspelning och DRM är oförändrade.
 */
(function () {
  'use strict';

  var T0 = new Date().getTime();
  var VERSION = '0.5.2';
  var APP_NAME = 'SVT Sven Gustav';
  var APP_ID = 'se.hemma.svtplaylite';
  var SITE = 'https://www.svtplay.se';
  var VIDEO_APIS = [                                  // D, Y, R
    'https://api.svt.se/video/',
    'https://api.svt.se/videoplayer-api/video/',
    'https://video.svt.se/video/'
  ];
  var GQL_MAIN = 'https://api.svt.se/contento/graphql';      // K, R, Y
  var GQL_ALT = 'https://contento.svt.se/graphql';           // R
  var GQL_SEARCH = 'https://contento-search.svt.se/graphql'; // R
  var GQL_UA = 'svtplaywebb-play-render-prod-client';        // R

  /* Sparade frågor (persisted queries): operationName + sha256Hash. */
  var PQ = {
    grid2: ['GridPage', 'a8248fc130da34208aba94c4d5cc7bd44187b5f36476d8d05e03724321aafb40'],          // R
    grid1: ['GridPage', '1e2d15ff7ffa578d33ebf1287d3f7af7fd47125552b564e96fd277a744345a69'],          // K, R
    start: ['StartPage', '7b7987111571da7a838426c3eb5fbd07182991e2ffe7d1301b18131465e5eb79'],         // R (kommentar)
    programs: ['ProgramsListing', '17252e11da632f5c0d1b924b32be9191f6854723a0f50fb2adb35f72bb670efa'], // K, R
    details: ['DetailsPageQuery', 'e240d515657bbb54f33cf158cea581f6303b8f01f3022ea3f9419fbe3a5614b0'], // K, R
    video: ['DetailsPageQuery', '5be42eb4028ed8f2680ce2302f6887df3fed2dcb6f61ac091ff5a37a3d0bf477'],   // K
    search2: ['AutoCompleteSearch', '8989b62115022fda8a6129d0f512b94f4d2de3bf2110415647c09c4316ce4a91'], // R
    search1: ['SearchPage', 'f097c31299aa9b4ecdc4aaaf98a14444efda5dfbbc8cdaaeb7c3be37ae2b036a'],      // K
    category: ['CategoryPageQuery', '00be06320342614f4b186e9c7710c29a7fc235a1936bde08a6ab0f427131bfaf'], // K, R
    genreAO: ['GenreProgramsAO', '189b3613ec93e869feace9a379cca47d8b68b97b3f53c04163769dcffa509318']  // R (kommentar)
  };

  var LIVE = [['SVT1', 'ch-svt1'], ['SVT2', 'ch-svt2'], ['SVT24', 'ch-svt24'],
              ['SVT Barn', 'ch-barnkanalen'], ['Kunskapskanalen', 'ch-kunskapskanalen']];      // D
  var GENRES = [['Drama', 'drama'], ['Dokumentär', 'dokumentar'], ['Humor', 'humor'], ['Barn', 'barn'],
    ['Nyheter', 'nyheter'], ['Sport', 'sport'], ['Serier', 'serier'], ['Scen', 'scen'],
    ['Livsstil & reality', 'livsstil-och-reality'], ['Underhållning', 'underhallning'], ['Filmer', 'filmer'],
    ['Kultur', 'kultur'], ['Samhälle', 'samhalle'], ['Fakta', 'fakta'], ['Musik', 'musik'],
    ['Djur & natur', 'djur-och-natur'], ['Öppet arkiv', 'oppet-arkiv']];                          // R

  var KEY = { LEFT: 37, UP: 38, RIGHT: 39, DOWN: 40, OK: 13, BACK: 461, BACKSPACE: 8, ESC: 27,
              PLAY: 415, PAUSE: 19, PLAYPAUSE: 10252, STOP: 413, FF: 417, RW: 412,
              RED: 403, GREEN: 404, YELLOW: 405, BLUE: 406, PGUP: 33, PGDN: 34 };
  var BLOCKED = 'blockerad (CORS/TLS)';

  function $(id) { return document.getElementById(id); }
  var headEl = $('head'), countEl = $('count'), noteEl = $('note'), inputEl = $('input'),
      listEl = $('list'), textEl = $('text'), statusEl = $('status'), startEl = $('startline'),
      playerEl = $('player'), video = $('video'), osd = $('osd'), osdTitle = $('osdTitle'),
      osdInfo = $('osdInfo'), subsEl = $('subs');

  /* ---------- Tid, ”vila” och spårning av tunga jobb (0.5.1) ----------
   * Allt som kan låsa huvudtråden (tolka stora svar, skriva till localStorage, ladda bibliotek) körs i små bitar och
   * bara när ingen knapp tryckts på en stund. Varje sådant jobb tidtas, så att Diagnostik kan säga vad som körde
   * när en knapptryckning fick vänta. */
  var raf = window.requestAnimationFrame || window.webkitRequestAnimationFrame || function (f) { return setTimeout(f, 16); };
  function now() { return new Date().getTime(); }
  function tick() { return (window.performance && window.performance.now) ? window.performance.now() : new Date().getTime() - T0; }
  function afterPaint(f) { raf(function () { setTimeout(f, 0); }); }
  var lastKeyAt = T0;                    // appstarten räknas som en knapptryckning: de första sekunderna är till för användaren
  var playing = false;
  var QUIET = 3000;                      // så länge ska det ha varit tyst innan bakgrundsjobb får köra
  var work = { last: null, top: {}, lib: '' };
  function workNote(name, t, d) {
    var g;
    if (d < 4) { return; }
    work.last = { n: name, t: t, d: d };
    g = name.split(' (')[0].split(': ')[0];
    if (!(work.top[g] >= d)) { work.top[g] = Math.round(d); }
  }
  function task(name, f) {
    var t = tick(), r;
    try { r = f(); } finally { workNote(name, t, tick() - t); }
    return r;
  }
  /* Kör f när ingen knapp tryckts på quiet ms och ingen video spelas. urgent() === true kör direkt (användaren väntar på resultatet).
     Väntar hur länge som helst: en användare som bläddrar oavbrutet ska aldrig bli avbruten av bakgrundsjobb. */
  function whenQuiet(quiet, f, urgent) {
    function poll() {
      var left = quiet - (now() - lastKeyAt);
      if (urgent && urgent()) { return f(); }
      if (left > 0 || playing) { setTimeout(poll, Math.max(120, Math.min(playing ? 1000 : left + 20, urgent ? 250 : 1000))); return; }
      f();
    }
    setTimeout(poll, 0);
  }

  /* ---------- Logg ---------- */

  var events = [];   // {t, kind:'req'|'play'|'info', text, url}
  function stamp() {
    var t = new Date();
    return ('0' + t.getHours()).slice(-2) + ':' + ('0' + t.getMinutes()).slice(-2) + ':' + ('0' + t.getSeconds()).slice(-2);
  }
  /* Signaturer/biljetter i adresser (t.ex. licensadressens ?s=…) visas aldrig i loggen. */
  function redact(s) { return String(s).replace(/([?&](?:s|sig|signature|token|access_token)=)[^&\s"'<>)]+/gi, '$1(dold)'); }
  function logEvent(kind, text, url) {
    var t = stamp();
    text = redact(text);
    events.push({ t: t, kind: kind, text: text, url: url ? redact(url) : '' });
    if (events.length > 700) { events.shift(); }
    try { sumFeed(text, t); } catch (e) {}
    if (cur() && cur().isDiag) { diagEvent(cur()); }
  }
  function playLog(s) { logEvent('play', s); }
  var statusTimer = null;
  function setStatus(s) {
    s = s || '';
    clearTimeout(statusTimer);
    if (statusEl._t !== s) { statusEl._t = s; statusEl.textContent = s; statusEl.className = s ? '' : 'hidden'; }
    if (s && s.slice(-1) !== '…') { statusTimer = setTimeout(function () { setStatus(''); }, 6000); }
  }
  function statusText(status, timedOut) {
    if (timedOut) { return 'tidsgräns (inget svar)'; }
    if (!status) { return BLOCKED; }
    return 'HTTP ' + status;
  }
  function pretty(url) {
    try { return decodeURIComponent(url); } catch (e) { return url; }
  }

  /* ---------- Nätverk ---------- */

  function get(url, tag, cb, timeoutMs) {
    if (window.XBOX) { url = window.XBOX.url(url); }   // XBOX: svtplay.se-sidor via servern (saknar CORS)
    var x = new XMLHttpRequest(), done = false, t0 = new Date().getTime();
    function finish(status, timedOut, thrown) {
      if (done) { return; }
      done = true;
      var ok = status >= 200 && status < 300;
      var txt = null;
      try { txt = x.responseText; } catch (e) {}
      var label = thrown ? 'fel: ' + thrown : statusText(status, timedOut);
      logEvent('req', '[' + tag + '] ' + (ok ? 'OK ' : 'FEL ') + label + ' · ' + (new Date().getTime() - t0) + ' ms', url);
      cb(ok ? null : { status: status, label: label }, txt, status);
    }
    try {
      x.open('GET', url, true);
      x.timeout = timeoutMs || 20000;
      x.onreadystatechange = function () { if (x.readyState === 4) { finish(x.status, !x.status && new Date().getTime() - t0 >= x.timeout - 200); } };
      x.ontimeout = function () { finish(0, true); };
      x.onerror = function () { finish(0, false); };
      x.send();
    } catch (e2) { finish(0, false, e2 && e2.message ? e2.message : String(e2)); }
  }

  /* gate(f): om angiven får den bestämma NÄR ett stort svar tolkas (JSON.parse går inte att dela upp; se loadPrograms). */
  function getJson(url, tag, cb, gate) {
    get(url, tag, function (err, text, status) {
      function parse() {
        var j = null;
        if (text) { j = task('JSON ' + tag + ' (' + Math.round(text.length / 1024) + ' kB)', function () { try { return JSON.parse(text); } catch (e) { return null; } }); }
        text = null;
        if (!err && !j) {
          err = { status: status, label: 'svaret är inte JSON' };
          logEvent('info', '[' + tag + '] svaret gick inte att tolka som JSON');
        }
        cb(err, j, status);
      }
      if (gate && text && text.length > 50000) { gate(parse); } else { parse(); }
    });
  }

  function enc(o) { return encodeURIComponent(JSON.stringify(o)); }

  /* GraphQL: cb(err, data). Loggar GraphQL-felmeddelandet så det syns i Diagnostik. */
  function gqlUrl(url, tag, cb, gate) {
    getJson(url, tag, function (err, j, status) {
      var msg = j && j.errors && j.errors[0] && j.errors[0].message;
      if (msg) { logEvent('info', '[' + tag + '] GraphQL-svar: ' + String(msg).slice(0, 300)); }
      if (j && j.data) {
        var has = false, k;
        for (k in j.data) { if (j.data.hasOwnProperty(k) && j.data[k]) { has = true; } }
        if (has) { return cb(null, j.data); }
      }
      cb(err || { status: status, label: msg ? 'GraphQL: ' + String(msg).slice(0, 80) : 'tomt svar' }, null);
    }, gate);
  }
  function persistedUrl(host, pq, vars) {
    return host + '?operationName=' + pq[0] + '&variables=' + enc(vars || {}) +
      '&extensions=' + enc({ persistedQuery: { version: 1, sha256Hash: pq[1] } }) + '&ua=' + GQL_UA;
  }
  /* Sparad fråga mot api.svt.se; om värden inte nås (status 0/5xx) provas contento.svt.se. */
  function persisted(pq, vars, tag, cb, host, gate) {
    gqlUrl(persistedUrl(host || GQL_MAIN, pq, vars), tag, function (err, data) {
      if (err && !host && (!err.status || err.status >= 500)) {
        return gqlUrl(persistedUrl(GQL_ALT, pq, vars), tag + ' alt', cb, gate);
      }
      cb(err, data);
    }, gate);
  }
  function plain(query, tag, cb, gate) {                 // Y: fri fråga via GET ?query=
    gqlUrl(GQL_MAIN + '?query=' + encodeURIComponent(query), tag, cb, gate);
  }

  /* Hämtar en svtplay.se-sida och plockar ut URQL_DATA (D, Y). */
  function getPageData(path, tag, cb) {
    get(SITE + path, tag, function (err, html) {
      if (err) { return cb(err); }
      var m = /URQL_DATA\s*=\s*\(?(\{.+\})\)?;/.exec(html || '');
      if (!m) { logEvent('info', '[' + tag + '] ingen URQL_DATA i sidan'); return cb({ label: 'ingen programdata i sidan' }); }
      var outer, entries = [], k;
      try { outer = task('JSON ' + tag, function () { return JSON.parse(m[1]); }); } catch (e) { return cb({ label: 'sidans data gick inte att tolka' }); }
      task('JSON ' + tag, function () {
        for (k in outer) {
          if (outer.hasOwnProperty(k) && outer[k] && outer[k].data) {
            try { entries.push(typeof outer[k].data === 'string' ? JSON.parse(outer[k].data) : outer[k].data); } catch (e2) {}
          }
        }
      });
      cb(null, entries);
    });
  }

  /* ---------- Tolkning av SVT-data ---------- */

  var TYPE_SV = { TvSeries: 'Serie', TvShow: 'Program', Episode: 'Avsnitt', Single: 'Program/film',
                  Clip: 'Klipp', Variant: 'Avsnitt', KidsTvShow: 'Barnprogram', Trailer: 'Trailer' };
  function isArr(o) { return Object.prototype.toString.call(o) === '[object Array]'; }
  function strip(s) { return String(s === undefined || s === null ? '' : s).replace(/<[^>]+>/g, '').replace(/&amp;/g, '&').replace(/\s+/g, ' ').replace(/^ | $/g, ''); }
  function isVideoPath(u) { return /^\/(video|klipp)\//.test(u); }

  /* Bildreferens {id, changed} (R: images.wide / image; K: teaser.images.wide, item.image). */
  function oneImg(c) {
    var keys = ['wide', 'cleanWide', 'wideImage', 'landscape'], i;
    if (!c || typeof c !== 'object') { return null; }
    for (i = 0; i < keys.length; i++) {
      if (c[keys[i]] && c[keys[i]].id && c[keys[i]].changed) { return { id: String(c[keys[i]].id), changed: String(c[keys[i]].changed) }; }
    }
    if (c.id && c.changed && typeof c.id !== 'object') { return { id: String(c.id), changed: String(c.changed) }; }
    return null;
  }
  function pickImg(o, it) {
    var c = [o && o.images, it && it.images, it && it.image, o && o.image, it && it.parent && it.parent.images, it && it.parent && it.parent.image], i, r;
    for (i = 0; i < c.length; i++) { r = oneImg(c[i]); if (r) { return r; } }
    return null;
  }

  /* o är antingen en Teaser ({heading, item:{...}}) eller själva objektet. */
  function normItem(o, section) {
    var it = (o.item && typeof o.item === 'object' && o.item.urls) ? o.item : o;
    var url = it.urls && it.urls.svtplay;
    if (typeof url !== 'string' || url.charAt(0) !== '/') { return null; }
    var name = strip(o.heading || o.name || it.name || it.nameRaw || it.heading || it.title);
    if (!name) { return null; }
    var sub = [], type = it.__typename || '';
    if (section) { sub.push(section); }
    if (TYPE_SV[type] && !section) { sub.push(TYPE_SV[type]); }
    if (it.parent && it.parent.name && strip(it.parent.name) !== name) { sub.push(strip(it.parent.name)); }
    if (o.subHeading && o !== it) { sub.push(strip(o.subHeading)); }
    if (typeof it.positionInSeason === 'string' && /\d/.test(it.positionInSeason)) { sub.push(strip(it.positionInSeason).replace(/s[äa]song\s+(\d+)/i, 'S$1').replace(/\s*[—–-]\s*/, ' · ')); }
    if (it.duration) { sub.push(Math.round(it.duration / 60) + ' min'); }
    var id = it.videoSvtId || (it.video && it.video.svtId) || null;
    var parent = it.parent && it.parent.name ? strip(it.parent.name) : '';
    var r = { name: name, url: url, sub: sub.join(' · '), type: type, svtId: typeof id === 'string' ? id : null,
              img: pickImg(o, it), desc: strip(o.description || it.shortDescription || it.description || '').slice(0, 400),
              parent: parent, section: section || '' };
    /* 0.5.2 – avsnittsuppgifter (R: positionInSeason ”Säsong 2 — Avsnitt 5”, nameRaw, validFrom, validTo, badge). Sätts bara när de finns. */
    var pos = it.positionInSeason, m, x;
    if (typeof pos === 'string' && pos) {
      m = /s[äa]song\s+(\d+)/i.exec(pos); if (m) { r.sn = parseInt(m[1], 10); }
      m = /avsnitt\s+(\d+)/i.exec(pos); if (m) { r.en = parseInt(m[1], 10); }
    }
    if (it.nameRaw && typeof it.nameRaw === 'string') { r.raw = strip(it.nameRaw); }
    x = isoMs(it.validFrom); if (x) { r.date = x; }
    x = isoMs(it.validTo); if (x) { r.exp = x; }
    if (it.duration) { r.dur = Math.round(it.duration / 60); }
    if (o !== it && o.subHeading) { r.sh = strip(o.subHeading); }
    x = (o.badge && (o.badge.altText || o.badge.text)) || (it.badge && it.badge.altText); if (x && typeof x === 'string') { r.badge = strip(x); }
    if (it.accessibility && typeof it.accessibility === 'string' && it.accessibility !== 'Default') { r.acc = it.accessibility; }
    x = it.parent && it.parent.urls && it.parent.urls.svtplay;
    if (typeof x === 'string' && x.charAt(0) === '/' && !isVideoPath(x) && it.parent.__typename !== 'Single') { r.showPath = x; }
    return r;
  }
  function isoMs(s) { var t = (typeof s === 'string' && s) ? Date.parse(s) : NaN; return isFinite(t) ? t : 0; }

  /* Går igenom ett svar och plockar ut titlarna. Samma ordning och regler som den rekursiva varianten i 0.5.0, men med egen
     stack så att arbetet kan delas upp: step(budgetMs) arbetar högst så länge och svarar true när allt är klart. */
  function collector(root, selfPath, section, out, seen) {
    var st = [root], dp = [0], guard = 0;
    out = out || []; seen = seen || {};
    function add(o) {
      var n = normItem(o, section);
      if (n && !seen[n.url] && n.url !== selfPath) { seen[n.url] = true; out.push(n); }
    }
    function step(budget) {
      var t0 = budget ? tick() : 0, n = 0, o, d, i, k, ks, x;
      while (st.length) {
        o = st.pop(); d = dp.pop();
        if (!o || typeof o !== 'object' || d > 40 || guard++ > 400000) { continue; }
        if (isArr(o)) {
          for (i = o.length - 1; i >= 0; i--) { x = o[i]; if (x && typeof x === 'object') { st.push(x); dp.push(d + 1); } }
        } else if (o.item && typeof o.item === 'object' && o.item.urls) { add(o); }
        else {
          if (o.urls && typeof o.urls.svtplay === 'string') { add(o); }
          ks = [];
          for (k in o) {
            if (o.hasOwnProperty(k) && k !== 'analytics' && k !== 'parent' && k !== 'images' && k !== 'image') { x = o[k]; if (x && typeof x === 'object') { ks.push(x); } }
          }
          for (i = ks.length - 1; i >= 0; i--) { st.push(ks[i]); dp.push(d + 1); }
        }
        if (budget && (++n & 31) === 0 && tick() - t0 >= budget) { return st.length === 0; }
      }
      return true;
    }
    return { step: step, out: out };
  }
  function collect(root, selfPath, section, out, seen) {
    var c = collector(root, selfPath, section, out, seen);
    c.step(0);
    return c.out;
  }
  /* Som collect, men i bitar om några millisekunder; gate(f) avgör när nästa bit får köra. */
  function collectSlow(root, selfPath, gate, cb) {
    var c = collector(root, selfPath);
    function go() {
      var done = task('tolkar lista', function () { return c.step(6); });
      if (done) { cb(c.out); } else { gate(go); }
    }
    go();
  }

  function findSvtId(root, path) {
    var found = null, any = null, guard = 0;
    function walk(o, depth) {
      if (found || !o || typeof o !== 'object' || depth > 40 || guard++ > 400000) { return; }
      var id = o.videoSvtId || (o.video && typeof o.video === 'object' && o.video.svtId);
      if (typeof id === 'string') {
        if (!path || (o.urls && o.urls.svtplay === path)) { found = id; return; }
        if (!any) { any = id; }
      }
      for (var k in o) { if (o.hasOwnProperty(k)) { walk(o[k], depth + 1); } }
    }
    walk(root, 0);
    return found || (path ? null : any);
  }

  /* ---------- Programsida / serie (0.5.2) ----------
   * Källor: K/R (detailsPageByPath.associatedContent[{id, name, selectionType, items[Teaser]}]), D (modules[{id, defaultSelection{name, itemsAdult}}]),
   * Y (listablesBySlug[0].associatedContent(include:[productionPeriod, season])). R hoppar över id ”upcoming” och kan dölja selectionType
   * ”accessibility”; D hoppar över ”upcoming”, ”related”, ”details…” och håller ”clips” för sig.
   * Tre steg: detUnits (svaret → avdelningar med titlar), detMerge (komplettering från en andra fråga), detBuild (serie-modell).
   * Modellen: items = alla titlar; först avsnitten i UPPSPELNINGSORDNING (säsong för säsong, äldst → nyast; ord = platsen),
   * sedan tolkade versioner, klipp/extra och länkar. Ett avsnitt känns alltid igen på sin nyckel (video-id, annars adress) – aldrig på sin plats.
   */
  var MON = ['jan', 'feb', 'mar', 'apr', 'maj', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec'];
  var DATEISH = /\b\d{1,2}\s+(jan|feb|mar|apr|maj|jun|jul|aug|sep|okt|nov|dec)|\bidag\b|\big[åa]r\b|\bikv[äa]ll\b|\d{4}-\d\d-\d\d|^\s*(m[åa]n|tis|ons|tors?|fre|l[öo]r|s[öo]n)(dag)?\b/i;
  function epKey(p) { return p ? (p.svtId || p.url || p.name || '') : ''; }
  function dayText(t, year) { var d = new Date(t); return d.getDate() + ' ' + MON[d.getMonth()] + (year || d.getFullYear() !== new Date().getFullYear() ? ' ' + d.getFullYear() : ''); }
  function isGone(p) { return !!(p && p.exp && p.exp < now()); }
  /* ”sista chansen”/sista dag, när SVT anger validTo (R) eller märker titeln (badge). */
  function expText(p) {
    var d, days;
    if (!p) { return ''; }
    if (!p.exp) { return p.badge && /sista chansen/i.test(p.badge) ? 'sista chansen' : ''; }
    d = p.exp - now();
    if (d < 0) { return 'har gått ut ' + dayText(p.exp); }
    days = Math.floor(d / 86400000);
    if (days < 1) { return 'sista chansen: går ut inom ett dygn'; }
    if (days <= 7) { return 'sista chansen: ' + days + (days === 1 ? ' dag' : ' dagar') + ' kvar (t.o.m. ' + dayText(p.exp) + ')'; }
    if (days <= 120) { return 'kan ses t.o.m. ' + dayText(p.exp); }
    return '';
  }
  function epNumOf(name) {
    var m = /^\s*(\d{1,3})\s*[.:]\s+\S/.exec(name) || /^\s*(?:avsnitt|del|episode)\s+(\d{1,4})\b/i.exec(name);
    return m ? parseInt(m[1], 10) : null;
  }
  function epTitleOf(name) {
    return String(name).replace(/^\s*\d{1,3}\s*[.:]\s+(?=\S)/, '').replace(/^\s*(?:avsnitt|del|episode)\s+\d{1,4}(?:\s+av\s+\d+)?\s*[.:–—-]?\s*/i, '');
  }
  /* Datum ur ett namn som ”Tors 26 nov 19:30”, ”26 nov 2025”, ”2026-11-26”, ”Idag 19:30” (dagliga program utan validFrom). */
  function nameDate(name) {
    var s = String(name || '').toLowerCase(), m, d, y, mi, t = now(), hm = /(\d{1,2})[.:](\d\d)\s*$/.exec(s), add = hm ? (parseInt(hm[1], 10) * 60 + parseInt(hm[2], 10)) * 60000 : 0, i;
    if ((m = /(\d{4})-(\d\d)-(\d\d)/.exec(s))) { return new Date(+m[1], +m[2] - 1, +m[3]).getTime() + add; }
    if (/\bidag\b|\bikv[äa]ll\b/.test(s)) { d = new Date(t); return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() + add; }
    if (/\big[åa]r\b/.test(s)) { d = new Date(t - 86400000); return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() + add; }
    m = /\b(\d{1,2})\s+(jan|feb|mar|apr|maj|jun|jul|aug|sep|okt|nov|dec)[a-z]*\.?(?:\s+((?:19|20)\d\d))?/.exec(s);
    if (!m) { return 0; }
    for (mi = 0, i = 0; i < 12; i++) { if (MON[i] === m[2]) { mi = i; } }
    y = m[3] ? +m[3] : new Date(t).getFullYear();
    d = new Date(y, mi, +m[1]).getTime();
    if (!m[3] && d > t + 2 * 86400000) { d = new Date(y - 1, mi, +m[1]).getTime(); }     // utan årtal: senaste gången datumet inföll
    return d + add;
  }
  function unitKind(id, type, name) {
    id = String(id || '').toLowerCase(); type = String(type || '').toLowerCase();
    if (id === 'upcoming' || type === 'upcoming' || id === 'related' || type === 'related' || id.indexOf('details') === 0) { return ''; }
    if (type === 'accessibility' || /syntolk|teckenspr[åa]k|teckentolk/i.test(name)) { return 'acc'; }
    if (id.indexOf('clip') >= 0 || type.indexOf('clip') >= 0 || /^(klipp|extramaterial|extra|bonus|trailer|bakom kulisserna)/i.test(name)) { return 'extra'; }
    if (type === 'season' || type === 'productionperiod' || /^season-|^productionperiod/.test(id) || /^s[äa]song\s+\d+/i.test(name)) { return 'season'; }
    return 'other';
  }
  function firstNum() { var i, x; for (i = 0; i < arguments.length; i++) { x = arguments[i]; if (typeof x === 'number' && isFinite(x) && x > 0) { return x; } } return 0; }
  function detUnits(d, path) {
    var raw = { title: '', smartId: null, desc: '', img: null, units: [], q: '', added: 0 }, secs, i, j, s, subs, u, id, type, nm, kind, items, pg;
    if (!d) { return raw; }
    raw.title = strip((d.item && d.item.name) || d.name || d.heading || '');
    raw.desc = strip(d.shortDescription || d.longDescription || d.description || (d.item && d.item.shortDescription) || '').slice(0, 220);
    raw.img = pickImg(d, d.item || {});
    raw.smartId = (d.smartStart && d.smartStart.videoSvtId) || (d.video && d.video.svtId) || null;
    if (!raw.smartId && path && isVideoPath(path)) { raw.smartId = findSvtId(d, path); }
    secs = d.associatedContent || d.modules || [];
    if (!isArr(secs)) { secs = []; }
    for (i = 0; i < secs.length; i++) {
      s = secs[i];
      if (!s || typeof s !== 'object') { continue; }
      subs = [];                                             // en modul kan ha flera urval (flikar/dragspel): defaultSelection, selection, selections[]
      if (s.defaultSelection && typeof s.defaultSelection === 'object') { subs.push(s.defaultSelection); }
      if (s.selection && typeof s.selection === 'object') { subs.push(s.selection); }
      if (isArr(s.selections)) { for (j = 0; j < s.selections.length; j++) { if (s.selections[j] && typeof s.selections[j] === 'object') { subs.push(s.selections[j]); } } }
      if (!subs.length) { subs.push(s); }
      for (j = 0; j < subs.length; j++) {
        u = subs[j];
        id = (u !== s && u.id && subs.length > 1) ? u.id : (s.id || u.id || '');
        type = u.selectionType || u.type || s.selectionType || s.type || '';
        nm = strip(u.name || u.heading || (subs.length > 1 ? '' : (s.name || s.heading)) || s.name || s.heading || '');
        kind = unitKind(id, type, nm);
        if (!kind) { continue; }
        items = collect(u.items || u.itemsAdult || u.itemsKids || u.teasers || u, path, '', [], {});
        pg = u.paging || u.pageInfo || u.pagination || {};
        raw.units.push({ id: String(id || ''), name: nm, type: String(type || ''), kind: kind, items: items,
                         total: firstNum(u.totalCount, u.total, u.count, u.numberOfItems, u.itemCount, pg.totalCount, pg.total, pg.count),
                         more: !!(u.hasMore || u.hasNextPage || u.nextPage || u.showMore || pg.hasNextPage || pg.hasMore || pg.next || pg.nextCursor || pg.endCursor && pg.hasNextPage) });
      }
    }
    for (i = 0, j = 0; i < raw.units.length; i++) { j += raw.units[i].items.length; }
    if (!j) {                                                // okänd form: ta allt som ser ut som titlar
      subs = [];
      for (i = 0; i < secs.length; i++) { s = secs[i]; if (s && typeof s === 'object' && unitKind(s.id, s.selectionType || s.type, strip(s.name || s.heading || ''))) { subs.push(s); } }
      items = collect(subs, path, '', [], {});
      if (items.length) { raw.units = [{ id: '', name: '', type: '', kind: 'other', items: items, total: 0, more: false }]; }
    }
    return raw;
  }
  /* Lägger titlar ur B som saknas i A i samma avdelning (id, annars namn); nya säsonger läggs till. Svarar med antalet tillagda. */
  function detMerge(A, B) {
    var have = {}, i, j, k, u, t, n = 0, p;
    for (i = 0; i < A.units.length; i++) { for (j = 0; j < A.units[i].items.length; j++) { have[epKey(A.units[i].items[j])] = 1; } }
    for (i = 0; i < B.units.length; i++) {
      u = B.units[i]; t = null;
      for (k = 0; k < A.units.length && !t; k++) {
        if ((u.id && A.units[k].id === u.id) || (u.name && A.units[k].name.toLowerCase() === u.name.toLowerCase())) { t = A.units[k]; }
      }
      for (j = 0; j < u.items.length; j++) {
        p = u.items[j];
        if (have[epKey(p)]) { continue; }
        have[epKey(p)] = 1; n++;
        if (!t) { t = { id: u.id, name: u.name, type: u.type, kind: u.kind, items: [], total: 0, more: false }; A.units.push(t); }
        t.items.push(p);
      }
      if (t) { t.more = false; if (t.total && t.items.length >= t.total) { t.total = 0; } }
    }
    A.added = (A.added || 0) + n;
    if (!A.title) { A.title = B.title; }
    if (!A.desc) { A.desc = B.desc; }
    return n;
  }
  function stableSort(a, cmp) {
    var i; for (i = 0; i < a.length; i++) { a[i]._o = i; }
    a.sort(function (x, y) { return cmp(x, y) || (x._o - y._o); });
    for (i = 0; i < a.length; i++) { delete a[i]._o; }
    return a;
  }
  function epLabel(p, u) {
    var parts = [], t;
    if (p.en !== null && p.en !== undefined) {
      if (u.sn) { parts.push('S' + u.sn); }
      parts.push('Avsnitt ' + p.en);
      t = p.raw || epTitleOf(p.name);
      if (t && t.toLowerCase() !== 'avsnitt ' + p.en && t.toLowerCase() !== 'del ' + p.en) { parts.push(t); }
      return parts.join(' · ');
    }
    if (u.daily && !DATEISH.test(p.name)) {
      if (p.sh && DATEISH.test(p.sh)) { return p.sh + ' · ' + p.name; }
      if (p.date) { return dayText(p.date) + ' · ' + p.name; }
    }
    return p.name;
  }
  function epCode(p, u) {
    if (p.en !== null && p.en !== undefined) { return u.sn ? 'S' + u.sn + 'A' + p.en : 'avsnitt ' + p.en; }
    return p.lbl.length > 24 ? p.lbl.slice(0, 23) + '…' : p.lbl;
  }
  function detBuild(raw, path) {
    var res = { title: raw.title, smartId: raw.smartId, desc: raw.desc, img: raw.img, items: [], secs: [], nEp: 0, daily: false, sig: '',
                info: { q: raw.q || '', units: [], dropped: [], added: raw.added || 0, incomplete: false, why: '' } };
    var claimed = {}, order = [], epU = [], accU = [], exU = [], more = [], keys = {}, i, j, u, p, k, n, cnt, m, lo, hi, dset, sigs = [], dailyN = 0, why = [];
    var rank = { season: 0, other: 1, acc: 2, extra: 3 };
    for (i = 0; i < raw.units.length; i++) { u = raw.units[i]; u._i = i; u._pl = 0; for (j = 0; j < u.items.length; j++) { if (isPlayable(u.items[j])) { u._pl++; } } order.push(u); }
    order.sort(function (a, b) { return (rank[a.kind] - rank[b.kind]) || (a.kind === 'other' ? b._pl - a._pl : 0) || (a._i - b._i); });
    for (i = 0; i < order.length; i++) {
      u = order[i]; u.fresh = []; cnt = 0; n = 0;
      for (j = 0; j < u.items.length; j++) {
        p = u.items[j]; k = epKey(p);
        if (claimed[k]) { continue; }
        claimed[k] = 1;
        if (isPlayable(p)) { u.fresh.push(p); if (p.type === 'Clip' || p.type === 'Trailer') { cnt++; } if (p.acc || /syntolk|teckenspr[åa]k/i.test(p.name)) { n++; } }
        else { p.section = 'Mer'; p.secKey = '~mer'; p.kind = 'more'; p.ord = -1; p.lbl = p.name; more.push(p); }
      }
      u.k2 = u.kind;
      if (u.kind === 'other') {
        if (!u.fresh.length) { if (u._pl) { res.info.dropped.push((u.name || u.id || 'namnlös') + ' (' + u._pl + ')'); } u.k2 = ''; }
        else if (cnt * 2 >= u.fresh.length || /special|extra|bonus|bakom|klipp|trailer/i.test(u.name)) { u.k2 = 'extra'; }
        else if (n * 2 > u.fresh.length) { u.k2 = 'acc'; }
        else { u.k2 = 'season'; }
      }
      if (!u.fresh.length) { u.k2 = ''; }
      res.info.units.push({ name: u.name, id: u.id, type: u.type, kind: u.k2 || (u.kind === 'other' ? 'dubblett' : 'tom'), n: u.fresh.length, got: u.items.length, total: u.total, more: u.more });
      if (u.more) { why.push((u.name || u.id) + ': fler finns'); }
      if (u.total && u.total > u.items.length) { why.push((u.name || u.id) + ': ' + u.items.length + ' av ' + u.total); }
      if (u.k2 === 'season') { epU.push(u); } else if (u.k2 === 'acc') { accU.push(u); } else if (u.k2 === 'extra') { exU.push(u); }
    }
    function prep(u, ep) {
      var a = u.fresh, numbered = 0, dated = 0, dateish = 0, snc = {}, best = 0, x, desc = true, last = null, t;
      m = /s[äa]song\s+(\d+)/i.exec(u.name); u.sn = m ? parseInt(m[1], 10) : 0;
      m = /\b((?:19|20)\d\d)\b/.exec(u.name); u.year = m ? parseInt(m[1], 10) + (/h[öo]st/i.test(u.name) ? 0.5 : 0) : 0;
      for (x = 0; x < a.length; x++) {
        p = a[x];
        if (p.en === undefined || p.en === null) {
          p.en = epNumOf(p.name);
          if (p.en === null && p.sh && (m = /avsnitt\s+(\d+)/i.exec(p.sh))) { p.en = parseInt(m[1], 10); }
          if (p.en === null && (m = /^del\s+(\d+)\s+av\s+\d+/i.exec(p.desc || ''))) { p.en = parseInt(m[1], 10); }
        }
        if (!p.date) { t = nameDate(p.name) || (p.sh ? nameDate(p.sh) : 0); if (t) { p.date = t; } }
        if (p.en !== null) { numbered++; }
        if (p.date) { dated++; }
        if (DATEISH.test(p.name) || (p.sh && DATEISH.test(p.sh))) { dateish++; }
        if (p.sn) { snc[p.sn] = (snc[p.sn] || 0) + 1; }
      }
      if (!u.sn) { for (x in snc) { if (snc.hasOwnProperty(x) && snc[x] > best && snc[x] * 2 > a.length) { best = snc[x]; u.sn = +x; } } }
      u.daily = a.length > 0 && numbered * 2 < a.length && (dateish * 2 >= a.length || (dated * 2 >= a.length && a.length >= 8));
      if (numbered === a.length) { stableSort(a, function (p1, p2) { return p1.en - p2.en; }); }
      else if (dated === a.length && (u.daily || !numbered)) { stableSort(a, function (p1, p2) { return p1.date - p2.date; }); }
      else if (u.daily) { a.reverse(); }                     // dagliga program utan datum: SVT listar nyast först
      else if (numbered > 1) {
        for (x = 0; x < a.length; x++) { if (a[x].en !== null) { if (last !== null && a[x].en >= last) { desc = false; } last = a[x].en; } }
        if (desc) { a.reverse(); }
      }
      u.min = 0;
      for (x = 0; x < a.length; x++) { if (a[x].date && (!u.min || a[x].date < u.min)) { u.min = a[x].date; } }
      if (ep && numbered === a.length && a.length > 1) {      // luckor mitt i numreringen: kan vara en avkortad lista
        dset = {}; lo = a[0].en; hi = a[a.length - 1].en; cnt = 0;
        for (x = 0; x < a.length; x++) { if (!dset[a[x].en]) { dset[a[x].en] = 1; cnt++; } }
        if (hi - lo + 1 > cnt) { why.push((u.name || u.id || 'avsnitt') + ': ' + (hi - lo + 1 - cnt) + ' nummer saknas'); }
      }
      u.key = u.id || u.name || 'avsnitt';
      while (keys[u.key]) { u.key += '+'; }
      keys[u.key] = 1;
      if (u.daily) { dailyN += a.length; }
    }
    for (i = 0; i < epU.length; i++) { prep(epU[i], true); }
    for (i = 0; i < accU.length; i++) { prep(accU[i], false); }
    for (i = 0; i < exU.length; i++) { prep(exU[i], false); exU[i].daily = false; }
    /* Säsongernas ordning i uppspelningen: numrerade säsonger i nummerordning, annars årtal, annars datum, annars SVT:s ordning. */
    function all(f) { var x; for (x = 0; x < epU.length; x++) { if (!f(epU[x])) { return false; } } return epU.length > 0; }
    for (i = 0, n = 0; i < epU.length; i++) { n += epU[i].fresh.length; }
    res.daily = n > 0 && dailyN * 2 >= n;
    if (all(function (x) { return x.sn > 0; })) { stableSort(epU, function (a, b) { return a.sn - b.sn; }); }
    else if (all(function (x) { return x.sn > 0 || x.year > 0; })) { stableSort(epU, function (a, b) { return (a.sn ? 0 : 1) - (b.sn ? 0 : 1) || (a.sn - b.sn) || (a.year - b.year); }); }
    else if (all(function (x) { return x.min > 0; })) { stableSort(epU, function (a, b) { return a.min - b.min; }); }
    else {
      stableSort(epU, function (a, b) { return (a.sn ? 0 : 1) - (b.sn ? 0 : 1) || (a.sn - b.sn); });
      if (res.daily && !all(function (x) { return x.sn > 0; })) { epU.reverse(); }
    }
    function put(u, kind) {
      var x, nm = u.name || (kind === 'ep' ? 'Avsnitt' : (kind === 'acc' ? 'Tolkade versioner' : 'Klipp och extra'));
      for (x = 0; x < u.fresh.length; x++) {
        p = u.fresh[x];
        p.section = nm; p.secKey = u.key; p.kind = kind; p.ord = kind === 'ep' ? res.nEp++ : -1;
        if (!p.sn && u.sn) { p.sn = u.sn; }
        p.lbl = epLabel(p, u); p.code = epCode(p, u);
        p.sub = p.dur ? p.dur + ' min' : '';
        if (drmKnown[p.url || p.svtId]) { p.sub = 'kopieringsskyddat' + (p.sub ? ' · ' + p.sub : ''); }
        if (!p.parent) { p.parent = res.title; }
        if (!p.showPath && path && !isVideoPath(path)) { p.showPath = path; }
        res.items.push(p);
        sigs.push(epKey(p) + '|' + p.lbl + '|' + (p.exp || '') + '|' + (p.img ? p.img.id + p.img.changed : '') + '|' + p.desc.length);
      }
      return { key: u.key, name: nm, kind: kind, sn: u.sn || 0, n: u.fresh.length, daily: !!u.daily };
    }
    for (i = 0; i < epU.length; i++) { res.secs.push(put(epU[i], 'ep')); }
    if (res.daily) { res.secs.reverse(); }                    // dagliga program: senaste perioden först bland flikarna
    for (i = 0; i < accU.length; i++) { res.secs.push(put(accU[i], 'acc')); }
    for (i = 0; i < exU.length; i++) { res.secs.push(put(exU[i], 'extra')); }
    if (more.length) {
      for (i = 0; i < more.length; i++) { res.items.push(more[i]); sigs.push(epKey(more[i])); }
      res.secs.push({ key: '~mer', name: 'Mer', kind: 'more', sn: 0, n: more.length, daily: false });
    }
    for (i = 0; i < res.secs.length; i++) { sigs.push(res.secs[i].key + '=' + res.secs[i].name); }
    res.sig = sigs.join('\n');
    res.info.why = why.join(', ');
    res.info.incomplete = why.length > 0;
    return res;
  }
  function parseDetails(d, path) { return detBuild(detUnits(d, path), path); }
  /* Var i modellen finns videon? (video-id i första hand, annars adress) */
  function modelFind(model, id, url) {
    var i, hit = -1;
    if (!model) { return -1; }
    for (i = 0; i < model.items.length; i++) {
      if (id && model.items[i].svtId === id) { return i; }
      if (url && hit < 0 && model.items[i].url === url) { hit = i; }
    }
    return hit;
  }
  /* Det avsnitt som kommer närmast efter items[i] i uppspelningsordningen (över säsongsgränser); utgångna hoppas över. −1 = serien är slut.
     Tolkade versioner fortsätter inom sin egen avdelning; klipp och extramaterial har inget ”nästa”. */
  function modelNext(model, i) {
    var p = model && model.items[i], j;
    if (!p) { return -1; }
    if (p.kind === 'ep') { for (j = i + 1; j < model.nEp; j++) { if (!isGone(model.items[j])) { return j; } } return -1; }
    if (p.kind === 'acc') { for (j = i + 1; j < model.items.length && model.items[j].secKey === p.secKey; j++) { if (!isGone(model.items[j])) { return j; } } }
    return -1;
  }

  /* ---------- Källkedjor med automatisk reserv ---------- */

  var SRC = { P: 'GraphQL', Q: 'GraphQL (fri fråga)', H: 'webbsidan', L: 'lokal filtrering', U: 'video-id i adressen' };
  var prefer = {};   // feature -> index för den källa som senast fungerade

  /* steps: [{src, run(cb(err, result))}]. ok(result) avgör om resultatet duger. */
  function chain(feature, steps, ok, cb) {
    var start = prefer[feature] || 0, n = 0, fails = [];
    function next() {
      if (n >= steps.length) { return cb({ label: fails.join(' · ') }, null, null); }
      var idx = (start + n) % steps.length, st = steps[idx];
      n++;
      st.run(function (err, result) {
        if (!err && ok(result)) { if (!st.noPrefer) { prefer[feature] = idx; } return cb(null, result, SRC[st.src] || st.src); }
        fails.push((SRC[st.src] || st.src) + ': ' + (err ? err.label : 'inget innehåll'));
        next();
      });
    }
    next();
  }
  function hasItems(r) { return !!(r && r.length); }

  var FRAG = '__typename ... on TvSeries{name urls{svtplay}} ... on TvShow{name urls{svtplay}} ' +
             '... on KidsTvShow{name urls{svtplay}} ... on Single{name urls{svtplay}} ' +
             '... on Episode{name urls{svtplay} videoSvtId} ... on Clip{name urls{svtplay}}';

  function loadSelectionNet(selId, cb) {
    var steps = [
      { src: 'P', run: function (c) { persisted(PQ.grid2, { includeFullOppetArkiv: true, selectionId: selId }, 'lista ' + selId, function (e, d) { c(e, d && collect(d)); }); } },
      { src: 'P', run: function (c) { persisted(PQ.grid1, { selectionId: selId }, 'lista ' + selId + ' (äldre)', function (e, d) { c(e, d && collect(d)); }); } },
      { src: 'Q', run: function (c) { plain('{selectionById(id:"' + selId + '"){items{heading item{' + FRAG + '}}}}', 'lista ' + selId + ' fri', function (e, d) { c(e, d && collect(d)); }); } }
    ];
    if (selId === 'popular_start') {
      steps.push({ src: 'P', run: function (c) { persisted(PQ.start, { includeFullOppetArkiv: true, userIsAbroad: false, includeMissingConsentForContinueWatchingBanner: false, includeSlurpBanner: false, kidsProfile: false }, 'startsida', function (e, d) { c(e, d && collect(d)); }); } });
      steps.push({ src: 'H', run: function (c) { getPageData('/', 'webbsida start', function (e, en) { c(e, en && collect(en, '/')); }); } });
    }
    chain('sel:' + selId, steps, hasItems, cb);
  }

  /* A–Ö-listan (flera tusen titlar, svar på 1–2 MB) är appens tyngsta jobb. 0.5.1: svaret tolkas och bearbetas i små bitar
     och bara när ingen knapp tryckts på 3 s – om inte användaren själv väntar på listan (A–Ö öppnad, lokal sökning). */
  var programs = null, programsSrc = null, programsWait = null, progUrgent = false;
  function sortKey(s) {
    return s.toLowerCase().replace(/å/g, '{').replace(/ä/g, '|').replace(/ö/g, '}').replace(/[éè]/g, 'e').replace(/ü/g, 'y');
  }
  function progGate(f) { whenQuiet(QUIET, f, function () { return progUrgent; }); }
  function loadProgramsNet(cb) {
    function slow(c) {
      return function (e, d) {
        if (!d) { return c(e, null); }
        collectSlow(d, undefined, progGate, function (l) { c(e, l); });
      };
    }
    chain('programs', [
      { src: 'P', run: function (c) { persisted(PQ.programs, {}, 'A–Ö', slow(c), null, progGate); } },
      { src: 'Q', run: function (c) { plain('{programAtillO{selections{items{heading item{' + FRAG + '}}}}}', 'A–Ö fri', slow(c), progGate); } },
      { src: 'H', run: function (c) { getPageData('/program', 'webbsida A–Ö', function (e, en) { c(e, en && collect(en, '/program')); }); } }
    ], hasItems, cb);
  }
  function progSort(list, cb) {
    var i = 0;
    function keys() {
      task('A–Ö: sorteringsnycklar', function () {
        var end = Math.min(list.length, i + 250);
        for (; i < end; i++) { list[i].key = sortKey(list[i].name); }
      });
      if (i < list.length) { return progGate(keys); }
      progGate(function () {
        task('A–Ö: sortering', function () { list.sort(function (a, b) { return a.key < b.key ? -1 : (a.key > b.key ? 1 : 0); }); });
        cb();
      });
    }
    keys();
  }
  /* Sparas hoppackad i bitar om 500 titlar (c:programs:0…) plus en liten huvudpost (c:programs) som skrivs sist. */
  var PROG_CHUNK = 500;
  function progSave(list, src) {
    var t = now(), n = Math.ceil(list.length / PROG_CHUNK), j;
    function chunk(j0) {
      return function () {
        var out = [], k, p, a, end = Math.min(list.length, (j0 + 1) * PROG_CHUNK);
        for (k = j0 * PROG_CHUNK; k < end; k++) {
          p = list[k]; a = [p.name, p.url, p.type, p.img ? p.img.id : 0, p.img ? p.img.changed : 0];
          if (p.sub !== (TYPE_SV[p.type] || '')) { a.push(p.sub); }
          out.push(a);
        }
        return JSON.stringify({ t: t, d: out });
      };
    }
    for (j = 0; j < n; j++) { kvPut('c:programs:' + j, chunk(j), 'big'); }
    kvPut('c:programs', JSON.stringify({ t: t, n: n, m: list.length, src: src, packed: 3 }), 'big');
  }
  function programsMeta() {
    var m = null;
    try { m = JSON.parse(lsRead('c:programs') || 'null'); } catch (e) { m = null; }
    return (m && m.packed === 3 && m.n > 0 && m.t && now() - m.t < 43200000) ? m : null;
  }
  function progFromDisk(meta, cb) {
    var j = 0, list = [];
    function step() {
      var ok = task('A–Ö ur sparad kopia', function () {
        var o = null, i, x, str = lsRead('c:programs:' + j);
        try { o = str ? JSON.parse(str) : null; } catch (e) { o = null; }
        if (!o || o.t !== meta.t || !isArr(o.d)) { return false; }
        for (i = 0; i < o.d.length; i++) {
          x = o.d[i];
          list.push({ name: x[0], url: x[1], sub: x.length > 5 ? x[5] : (TYPE_SV[x[2]] || ''), type: x[2], svtId: null, img: x[3] ? { id: x[3], changed: x[4] } : null, desc: '', parent: '', section: '' });
        }
        return true;
      });
      if (!ok) { return cb(null); }
      if (++j < meta.n) { progGate(step); } else { cb(list.length ? list : null); }
    }
    progGate(step);
  }
  /* urgent = användaren väntar på listan: då körs bitarna direkt efter varandra i stället för att vänta på vila. */
  function loadPrograms(cb, urgent) {
    var meta;
    if (programs) { return cb(null, programs, programsSrc); }
    if (urgent) { progUrgent = true; }
    if (programsWait) { programsWait.push(cb); return; }
    programsWait = [cb];
    function fin(err, list, src) {
      var w = programsWait || [], i;
      programsWait = null; progUrgent = false;
      if (list) { programs = list; programsSrc = src; }
      for (i = 0; i < w.length; i++) { w[i](err, list, src); }
    }
    function net() {
      loadProgramsNet(function (err, list, src) {
        if (!list || err) { return fin(err || { label: 'tomt svar' }, null, src); }
        progSort(list, function () { progSave(list, src); fin(null, list, src); });
      });
    }
    meta = programsMeta();
    if (!meta) { return net(); }
    progFromDisk(meta, function (list) {
      if (list) { fin(null, list, String(meta.src).replace(' (sparad kopia)', '') + ' (sparad kopia)'); } else { net(); }
    });
  }

  function slugOf(path) { var p = path.split('?')[0].split('/'); return p[p.length - 1]; }
  function gqlStr(s) { return JSON.stringify(String(s)); }

  /* Fri fråga med allt som behövs för en serie (Y:s fråga utökad med de fält R läser ur Episode). Okända fält → GraphQL-fel → nästa källa. */
  var EP_FIELDS = 'videoSvtId name nameRaw positionInSeason validFrom validTo duration urls{svtplay}';
  function listablesQuery(slug, level) {
    var item = level === 2 ? 'heading subHeading item{... on Episode{' + EP_FIELDS + '}}' : (level === 1 ? 'heading item{... on Episode{videoSvtId name urls{svtplay}}}' : 'item{... on Episode{videoSvtId}}');
    return '{listablesBySlug(slugs:[' + gqlStr(slug) + ']){associatedContent(include:[productionPeriod,season]){items{' + item + '} id name' + (level === 2 ? ' selectionType' : '') + '} id name shortDescription' + (level === 0 ? ' longDescription' : '') + '}}';
  }
  function rawFromListables(l, path, q) {
    var raw = detUnits(l, path), i, j, n = 0, sec, it, u;
    for (i = 0; i < raw.units.length; i++) { n += raw.units[i].items.length; }
    if (l && !n) {                                           // bara video-id (yt-dlp:s fråga): numrera avsnitten i SVT:s ordning
      raw.units = [];
      for (i = 0; i < (l.associatedContent || []).length; i++) {
        sec = l.associatedContent[i]; u = { id: String(sec.id || ''), name: strip(sec.name), type: '', kind: unitKind(sec.id, '', strip(sec.name)) || 'other', items: [], total: 0, more: false };
        for (j = 0; j < (sec.items || []).length; j++) {
          it = sec.items[j] && sec.items[j].item;
          if (it && typeof it.videoSvtId === 'string') { u.items.push({ name: 'Avsnitt ' + (j + 1), url: '', sub: '', type: 'Episode', svtId: it.videoSvtId, img: null, desc: '', parent: '', section: '' }); }
        }
        if (u.items.length) { raw.units.push(u); }
      }
    }
    raw.q = q;
    return raw;
  }
  function loadDetailsNet(path, cb) {
    var slug = slugOf(path);
    function okDet(r) { var i; if (!r) { return false; } for (i = 0; i < r.units.length; i++) { if (r.units[i].items.length) { return true; } } return !!r.smartId; }
    function free(level, tag, q) {
      return function (c) { plain(listablesQuery(slug, level), tag, function (e, d) { var l = d && d.listablesBySlug && d.listablesBySlug[0]; c(e, l && rawFromListables(l, path, q)); }); };
    }
    chain('details', [
      { src: 'P', run: function (c) { persisted(PQ.details, { includeFullOppetArkiv: true, path: path }, 'programsida', function (e, d) { var r = d && detUnits(d.detailsPageByPath, path); if (r) { r.q = 'DetailsPageQuery (sparad fråga)'; } c(e, r); }); } },
      { src: 'Q', run: free(2, 'programsida fri (utökad)', 'listablesBySlug (fri fråga, utökad)') },
      { src: 'Q', run: free(1, 'programsida fri', 'listablesBySlug (fri fråga)') },                 // Y, utökad med namn/adress
      { src: 'Q', run: free(0, 'programsida fri (yt-dlp)', 'listablesBySlug (fri fråga, bara video-id)') },   // Y, exakt som i yt-dlp
      { src: 'H', run: function (c) {
        getPageData(path, 'webbsida program', function (e, en) {
          if (e) { return c(e); }
          var i, r = null, items;
          for (i = 0; i < en.length; i++) { if (en[i] && en[i].detailsPageByPath) { r = detUnits(en[i].detailsPageByPath, path); } }
          if (!r) { r = detUnits(null, path); r.smartId = findSvtId(en, null); items = collect(en, path); if (items.length) { r.units.push({ id: '', name: '', type: '', kind: 'other', items: items, total: 0, more: false }); } }
          r.q = 'webbsidan (URQL_DATA)';
          c(null, r);
        });
      } }
    ], okDet, function (err, raw, src) {
      var model, n;
      if (err || !raw) { return cb(err, null, src); }
      model = task('tolkar programsida', function () { return detBuild(raw, path); });
      function done() { model.info.src = src; seriesLog(path, model); cb(null, model, src); }
      /* Ser listan avkortad ut (”visa fler”, färre titlar än SVT anger, luckor i numreringen) hämtas säsongerna en gång till
         med den fria frågan och det som saknas läggs till. */
      if (!model.info.incomplete || raw.q.indexOf('listablesBySlug') === 0 || isVideoPath(path)) { return done(); }
      logEvent('info', 'Programsida ' + path + ': listan kan vara ofullständig (' + model.info.why + ') – kompletterar med fri fråga');
      free(2, 'programsida komplettering', '')(function (e2, raw2) {
        function merge(r2) {
          var why0 = model.info.why;
          n = r2 ? detMerge(raw, r2) : 0;
          if (r2) { model = task('tolkar programsida', function () { return detBuild(raw, path); }); model.info.q = raw.q + ' + listablesBySlug'; }
          model.info.added = n; model.info.supp = r2 ? 'kompletterad (+' + n + ')' : 'komplettering misslyckades'; model.info.why0 = why0;
          done();
        }
        if (raw2 && okDet(raw2)) { return merge(raw2); }
        free(1, 'programsida komplettering (enkel)', '')(function (e3, raw3) { merge(raw3 && okDet(raw3) ? raw3 : null); });
      });
    });
  }

  /* Adress (/video/…) -> videoSvtId. */
  function resolveSvtId(path, cb) {
    function okId(r) { return typeof r === 'string' && r.length > 0; }
    chain('resolve', [
      { src: 'P', run: function (c) { persisted(PQ.video, { path: path }, 'video-id', function (e, d) { c(e, d && d.detailsPageByPath && ((d.detailsPageByPath.video && d.detailsPageByPath.video.svtId) || findSvtId(d, null))); }); } },
      { src: 'P', run: function (c) { persisted(PQ.details, { includeFullOppetArkiv: true, path: path }, 'video-id (programsida)', function (e, d) { var r = d && parseDetails(d.detailsPageByPath, path); c(e, r && r.smartId); }); } },
      { src: 'Q', run: function (c) { plain('{detailsPageByPath(path:' + gqlStr(path) + '){smartStart{videoSvtId}}}', 'video-id fri', function (e, d) { c(e, d && findSvtId(d, null)); }); } },
      { src: 'H', run: function (c) {
        getPageData(path, 'webbsida video', function (e, en) {
          if (e) { return c(e); }
          var i, id = null;
          for (i = 0; i < en.length && !id; i++) {
            if (en[i] && en[i].detailsPageByPath && en[i].detailsPageByPath.smartStart) { id = en[i].detailsPageByPath.smartStart.videoSvtId; }
          }
          c(null, id || findSvtId(en, null));
        });
      } },
      { src: 'U', noPrefer: true, run: function (c) { var p = path.split('/'); c(null, p.length > 2 ? p[2] : null); } }
    ], okId, cb);
  }

  function localSearch(q, list) {
    var words = q.toLowerCase().split(/\s+/), a = [], b = [], i, j, n, hit;
    for (i = 0; i < list.length; i++) {
      n = list[i].name.toLowerCase(); hit = true;
      for (j = 0; j < words.length; j++) { if (n.indexOf(words[j]) < 0) { hit = false; } }
      if (hit) { (n.indexOf(words[0]) === 0 ? a : b).push(list[i]); }
    }
    return a.concat(b).slice(0, 200);
  }
  function searchHits(d) {
    var hits = d && d.searchPage && d.searchPage.flat && d.searchPage.flat.hits, out = [], seen = {}, i, t, n;
    if (!hits) { return d ? collect(d) : null; }
    for (i = 0; i < hits.length; i++) {
      t = hits[i] && hits[i].teaser;
      n = t && normItem(t);
      if (n && !seen[n.url]) { seen[n.url] = true; out.push(n); }
    }
    return out;
  }
  function searchNet(q, cb) {
    chain('search', [
      { src: 'P', run: function (c) { persisted(PQ.search2, { querystring: q, searchClickHistory: [] }, 'sök', function (e, d) { c(e, searchHits(d)); }, GQL_SEARCH); } },
      { src: 'P', run: function (c) { persisted(PQ.search1, { query: q }, 'sök (äldre)', function (e, d) { c(e, searchHits(d)); }); } },
      { src: 'L', run: function (c) { loadPrograms(function (e, list) { c(e, list && localSearch(q, list)); }, true); } },
      { src: 'H', run: function (c) { getPageData('/sok?q=' + encodeURIComponent(q), 'webbsida sök', function (e, en) { c(e, en && collect(en, '/sok')); }); } }
    ], hasItems, cb);
  }

  function loadGenreNet(id, cb) {
    chain('genre', [
      { src: 'P', run: function (c) {
        persisted(PQ.category, { id: id, tab: 'all', includeFullOppetArkiv: true }, 'kategori', function (e, d) {
          var tabs = d && d.categoryPage && d.categoryPage.lazyLoadedTabs, out = null, i, j, sel;
          if (tabs) {
            for (i = 0; i < tabs.length && !out; i++) {
              sel = tabs[i].selections || [];
              for (j = 0; j < sel.length; j++) { if (sel[j].selectionType === 'all') { out = collect(sel[j]); } }
            }
          }
          c(e, out && out.length ? out : (d && collect(d)));
        });
      } },
      { src: 'P', run: function (c) { persisted(PQ.genreAO, { genre: [id] }, 'kategori (A–Ö)', function (e, d) { c(e, d && collect(d)); }); } },
      { src: 'H', run: function (c) { getPageData('/kategori/' + id + '?tab=all', 'webbsida kategori', function (e, en) { c(e, en && collect(en, '/kategori/' + id)); }); } }
    ], hasItems, cb);
  }

  /* ---------- Lagring (localStorage) ----------
   * 0.5.1: på TV:ns långsamma flashminne kan en enda skrivning låsa appen i 50–200 ms. Därför:
   *  - alla värden hålls i minnet; läsning rör aldrig localStorage mer än en gång per nyckel,
   *  - skrivningar köas och görs en i taget, aldrig i samma ögonblick som en knapp trycks:
   *    småvärden (inställningar) efter 0,2 s utan knapptryck, tittarpositionen direkt efter nästa bild, listpositioner efter 1,5 s, sparade listor efter 3 s,
   *  - oförändrade värden skrivs inte alls, och varje skrivning tidtas (visas i Diagnostik).
   */
  var kvMem = {}, kvDirty = {}, kvQueue = [], kvTimer = null, lsBroken = false, optMem = {};
  var ls = { n: 0, sum: 0, max: 0, maxKey: '', skip: 0 };
  var KV_WAIT = { soon: 0, small: 200, lazy: 1500, big: QUIET };
  function lsRead(k) { try { return window.localStorage.getItem(k); } catch (e) { lsBroken = true; return null; } }
  function lsWrite(k, str) {
    var t = tick(), d;
    try { if (str === null) { window.localStorage.removeItem(k); } else { window.localStorage.setItem(k, str); } } catch (e) {}
    d = tick() - t;
    ls.n++; ls.sum += d;
    if (d >= ls.max) { ls.max = Math.round(d); ls.maxKey = k + (str ? ', ' + Math.max(1, Math.round(str.length / 1024)) + ' kB' : ''); }
    workNote('lagring: ' + k, t, d);
  }
  function kvValue(d, k) { return typeof d.v === 'function' ? task('lagring: packar ' + k, d.v) : d.v; }
  function kvPut(k, val, kind) {
    if (!kvDirty[k]) { kvQueue.push(k); }
    kvDirty[k] = { v: val, kind: kind || 'small' };
    if (kind === 'soon') { afterPaint(function () { clearTimeout(kvTimer); kvTimer = null; kvPump(); }); kvKick(400); }      // tittarpositionen: direkt efter nästa bild, aldrig i själva knapptrycket
    else { if (kind !== 'big') { clearTimeout(kvTimer); kvTimer = null; } kvKick(20); }      // en väntande timer för stora poster får inte försena småvärden
  }
  function kvKick(ms) { if (!kvTimer && kvQueue.length) { kvTimer = setTimeout(kvPump, ms || 150); } }
  function kvPump() {
    var q = now() - lastKeyAt, i, d, k = null, str, next = 1000, w;
    kvTimer = null;
    for (i = 0; i < kvQueue.length; i++) {
      d = kvDirty[kvQueue[i]]; w = KV_WAIT[d.kind] - q;
      if (w <= 0 && !(d.kind === 'big' && playing)) { k = kvQueue[i]; kvQueue.splice(i, 1); break; }
      if (w > 0 && w < next) { next = w; }
    }
    if (k !== null) {
      d = kvDirty[k]; delete kvDirty[k];
      str = kvValue(d, k);
      if (str !== undefined) { lsWrite(k, str); } else { ls.skip++; }
      next = d.kind === 'big' ? 150 : 50;         // högst en skrivning åt gången, med luft emellan
    }
    kvKick(Math.max(60, next + 10));
  }
  /* Skriver det som väntar direkt (när appen lämnas). Stora listor hoppas över – de hämtas ändå igen. */
  function kvFlush() {
    var i, k, d, str, keep = [];
    for (i = 0; i < kvQueue.length; i++) {
      k = kvQueue[i]; d = kvDirty[k];
      if (d.kind === 'big') { keep.push(k); continue; }
      delete kvDirty[k];
      str = kvValue(d, k);
      if (str !== undefined) { lsWrite(k, str); }
    }
    kvQueue = keep;
  }
  function kvDrop(prefix) {
    var i, keep = [];
    for (i = 0; i < kvQueue.length; i++) { if (kvQueue[i].indexOf(prefix) === 0) { delete kvDirty[kvQueue[i]]; } else { keep.push(kvQueue[i]); } }
    kvQueue = keep;
  }
  function store(k, v, kind) {
    var r;
    if (v === undefined) {
      if (kvDirty[k] && typeof kvDirty[k].v === 'string') { return kvDirty[k].v; }      // väntar på att skrivas
      r = lsRead(k);
      return (r === null && lsBroken && kvMem.hasOwnProperty(k)) ? kvMem[k] : r;        // utan localStorage gäller minnet
    }
    v = String(v);
    kvMem[k] = v; delete optMem[k];
    kvPut(k, v, kind);
    return null;
  }
  function loadJson(k) {
    var o = null;
    try { o = JSON.parse(store(k) || 'null'); } catch (e) { o = null; }
    return (o && typeof o === 'object' && !isArr(o)) ? o : {};
  }
  function saveJson(k, o, kind) { try { store(k, JSON.stringify(o), kind); } catch (e) {} }

  /* ---------- Mellanlager: minne + localStorage med ålder ----------
   * Färsk kopia: svaras direkt utan nätanrop. Äldre kopia (upp till 3 dygn): visas direkt (cb med stale=true),
   * sedan hämtas nytt i bakgrunden och cb anropas igen med det färska. Nät som inte svarar förstör aldrig en visad kopia.
   * 0.5.1: i localStorage sparas bara startsidans rader (sel:/gen:), hoppackade och avkortade till de 24 första titlarna
   * (ca 5 kB per rad i stället för upp till 100 kB). En avkortad kopia (cut) duger för startsidans rad men aldrig som hel lista;
   * den räknas alltid som gammal, så raden uppdateras från nätet. Programsidor ligger bara i minnet.
   */
  var CACHE_STALE = 3 * 86400000, PERSIST_N = 24, cmem = {}, cwait = {}, cmiss = {}, cdisk = {};
  function packList(d) {
    var out = [], i, p;
    for (i = 0; i < d.length && i < PERSIST_N; i++) {
      p = d[i];
      out.push([p.name, p.url, p.sub, p.type, p.svtId || 0, p.img ? p.img.id : 0, p.img ? p.img.changed : 0, String(p.desc || '').slice(0, 160), p.parent || '', p.section || '']);
    }
    return out;
  }
  function unpackList(a) {
    var out = [], i, x;
    for (i = 0; i < a.length; i++) {
      x = a[i];
      if (!isArr(x) || typeof x[0] !== 'string' || typeof x[1] !== 'string') { continue; }
      out.push({ name: x[0], url: x[1], sub: x[2] || '', type: x[3] || '', svtId: x[4] || null, img: x[5] ? { id: String(x[5]), changed: String(x[6]) } : null, desc: x[7] || '', parent: x[8] || '', section: x[9] || '' });
    }
    return out;
  }
  function cacheDisk(key) { return key.indexOf('sel:') === 0 || key.indexOf('gen:') === 0; }
  /* allowCut: en avkortad kopia duger (startsidans rader). */
  function cacheGet(key, allowCut) {
    var c = cmem[key], str, o = null, d;
    if (!c && !cmiss[key] && cacheDisk(key)) {
      cmiss[key] = 1;
      str = lsRead('c:' + key);
      if (str) { try { o = JSON.parse(str); } catch (e) { o = null; } }
      if (o && o.t && isArr(o.d) && new Date().getTime() - o.t < CACHE_STALE) {
        if (o.packed === 2) {
          d = unpackList(o.d);
          if (d.length) {
            c = { t: o.t, d: d, src: String(o.src || ''), cut: o.n > d.length ? o.n : 0 };
            if (c.cut) { d.total = o.n; }
            cdisk[key] = { t: o.t, body: JSON.stringify(o.d) };
          }
        } else if (!o.packed && o.d.length && o.d[0] && typeof o.d[0].name === 'string' && typeof o.d[0].url === 'string') {
          c = { t: o.t, d: o.d, src: String(o.src || ''), cut: 0 };          // kopia sparad av 0.5.0 (hel lista)
        }
        if (c) { cmem[key] = c; }
      }
    }
    return (c && (!c.cut || allowCut)) ? c : null;
  }
  function cachePurge() {
    var i, k, del = [];
    kvDrop('c:');
    try {
      for (i = 0; i < window.localStorage.length; i++) { k = window.localStorage.key(i); if (k && (k.indexOf('c:') === 0 || k === 'cidx')) { del.push(k); } }
      for (i = 0; i < del.length; i++) { window.localStorage.removeItem(del[i]); }
    } catch (e) {}
  }
  function cacheClear() { cmem = {}; cmiss = {}; cdisk = {}; task('lagring: rensar sparade listor', cachePurge); }
  /* En gång efter uppgradering från 0.5.0: de gamla, stora posterna tas bort – en i taget, i vila. */
  function cacheMigrate() {
    var i, k;
    if (store('cv') === '2') { return; }
    try {
      for (i = 0; i < window.localStorage.length; i++) {
        k = window.localStorage.key(i);
        if (k && (k.indexOf('c:') === 0 || k === 'cidx')) { kvPut(k, null, 'big'); }
      }
    } catch (e) {}
    store('cv', '2', 'big');
  }
  function cacheSet(key, d, src, persist) {
    var c = { t: new Date().getTime(), d: d, src: src, cut: 0 };
    cmem[key] = c;
    if (!persist || !isArr(d) || !cacheDisk(key)) { return; }
    kvPut('c:' + key, function () {             // packas först när det är dags att skriva (i vila)
      var body = JSON.stringify(packList(d)), prev = cdisk[key];
      if (prev && prev.body === body && c.t - prev.t < 6 * 3600000) { return undefined; }     // oförändrat: ingen skrivning
      cdisk[key] = { t: c.t, body: body };
      return '{"t":' + c.t + ',"n":' + d.length + ',"src":' + JSON.stringify(String(src || '')) + ',"packed":2,"d":' + body + '}';
    }, 'big');
  }
  /* Billig jämförelse (0.5.0 gjorde JSON.stringify av båda listorna – tiotals ms på TV:n för en lång lista). */
  function sameList(a, b) {
    var i, x, y;
    if (!isArr(a) || !isArr(b) || a.length !== b.length) { return false; }
    for (i = 0; i < a.length; i++) {
      x = a[i]; y = b[i];
      if (x.url !== y.url || x.name !== y.name || x.sub !== y.sub || x.svtId !== y.svtId || x.desc !== y.desc || (x.img ? x.img.id + x.img.changed : '') !== (y.img ? y.img.id + y.img.changed : '')) { return false; }
    }
    return true;
  }
  function same(a, b) {
    if (isArr(a) || isArr(b)) { return sameList(a, b); }
    return !!(a && b && a.title === b.title && a.smartId === b.smartId && a.desc === b.desc && a.sig === b.sig);
  }
  /* run(cb(err, data, src)) hämtar från nätet. cb(err, data, src, stale) kan anropas två gånger (sparad kopia, sedan färsk). */
  function cached(key, fresh, persist, run, cb, force, allowCut) {
    var c = cacheGet(key, allowCut), age = c ? new Date().getTime() - c.t : 0;
    if (c && !force && age < fresh && !c.cut) { return cb(null, c.d, c.src); }
    if (c) { cb(null, c.d, c.src.replace(' (sparad kopia)', '') + ' (sparad kopia)', true); }
    function fin(err, d, src) {
      if (d && !err) {
        if (c && !c.cut && same(c.d, d)) { c.t = new Date().getTime(); c.src = src; d = c.d; cacheSet(key, d, src, persist); }
        else { cacheSet(key, d, src, persist); }
      }
      cb(err, d, src);
    }
    if (cwait[key]) { cwait[key].push(fin); return; }
    cwait[key] = [fin];
    run(function (err, d, src) {
      var w = cwait[key], i;
      delete cwait[key];
      for (i = 0; i < w.length; i++) { w[i](err, d, src); }
    });
  }
  function loadSelection(selId, cb, force, cut) { cached('sel:' + selId, 300000, true, function (c) { loadSelectionNet(selId, c); }, cb, force, cut); }
  function loadGenre(id, cb, force, cut) { cached('gen:' + id, 900000, true, function (c) { loadGenreNet(id, c); }, cb, force, cut); }
  function loadDetails(path, cb) { cached('det:' + path, 600000, false, function (c) { loadDetailsNet(path, c); }, cb); }
  function search(q, cb) { cached('q:' + q.toLowerCase(), 300000, false, function (c) { searchNet(q, c); }, cb); }

  /* ---------- Tittarposition och listpositioner ---------- */

  /* Tittarposition per video: prog[svtId] = {p, d, t, n, u, s, i, sp, f}. */
  var prog = loadJson('prog');
  function pruneMap(map, max, tkey) {
    var keys = [], k;
    for (k in map) { if (map.hasOwnProperty(k)) { keys.push(k); } }
    if (keys.length <= max) { return; }
    keys.sort(function (a, b) { return (map[b][tkey] || 0) - (map[a][tkey] || 0); });
    for (k = max; k < keys.length; k++) { delete map[keys[k]]; }
  }
  function showPathOf(url) {
    var p = String(url || '').split('?')[0].split('/');
    return (p.length > 4 && (p[1] === 'video' || p[1] === 'klipp')) ? '/' + p[3] : '';
  }
  function progOf(p) { return p && p.svtId && prog[p.svtId] ? prog[p.svtId] : null; }
  function progText(e) {
    if (!e) { return ''; }
    if (e.f) { return '✓ sedd'; }
    var left = Math.max(1, Math.round((e.d - e.p) / 60));
    return '▶ ' + left + ' min kvar';
  }
  /* 0.5.2 – Sedda avsnitt och minne per serie.
     sedda[videoId] = dagnummer: ✓ finns kvar även när tittarpositionen (högst 40 poster) gallrats – en lång serie har fler avsnitt än så.
     serie[sökväg] = { t, last: senast spelade video-id, pt: när, nx: nästa avsnitt [id, namn, adress, bild-id, bild-ändrad] när det senaste setts klart
                       (0 = serien är slut), sea: senast visade säsong (nyckel), k: avsnittet fokus stod på, st: när, ord: 'n' nyast först / 'o' äldst först }. */
  var seenMap = loadJson('sedda'), ser = loadJson('serie'), progSeq = 0;
  function isSeen(p) { var e = progOf(p); return !!(p && p.svtId && ((e && e.f) || seenMap[p.svtId])); }
  function serOf(path, make) {
    if (!path) { return null; }
    if (!ser[path] && make) { ser[path] = { t: now() }; }
    return ser[path] || null;
  }
  function serSave() { pruneMap(ser, 60, 't'); saveJson('serie', ser, 'lazy'); }
  function markSeen(id) {
    var keys, k;
    if (!id || seenMap[id]) { return; }
    seenMap[id] = Math.floor(now() / 86400000);
    keys = keysOf(seenMap);
    if (keys.length > 900) { keys.sort(function (a, b) { return seenMap[a] - seenMap[b]; }); for (k = 0; k < keys.length - 800; k++) { delete seenMap[keys[k]]; } }
    saveJson('sedda', seenMap, 'lazy');
  }
  /* ”Fortsätt titta”: EN bricka per serie – det senast spelade avsnittet om det inte är färdigsett, annars nästa avsnitt i ordning
     (räknas ut när ett avsnitt setts klart och varje gång seriens sida hämtas). Titlar utan serie visas var för sig som förut. */
  function continueItems() {
    var out = [], k, e, grp = {}, g, s, nx;
    for (k in prog) {
      if (prog.hasOwnProperty(k)) {
        e = prog[k];
        if (!e || !(e.d > 0)) { continue; }
        g = e.sp ? 's:' + e.sp : 'v:' + k;
        if (!grp[g] || (e.t || 0) > (grp[g].e.t || 0)) { grp[g] = { id: k, e: e }; }
      }
    }
    for (g in grp) {
      if (grp.hasOwnProperty(g)) {
        k = grp[g].id; e = grp[g].e;
        if (!e.f) {
          out.push({ name: e.n || k, url: e.u || '', sub: progText(e).slice(2), type: 'Episode', svtId: k, img: e.i || null,
                     desc: '', parent: '', section: '', frac: e.p / e.d, t: e.t || 0, showPath: e.sp || '' });
        } else {
          s = e.sp ? ser[e.sp] : null; nx = s && s.last === k && isArr(s.nx) ? s.nx : null;
          if (nx && nx[0] && !(prog[nx[0]] && prog[nx[0]].f) && !seenMap[nx[0]]) {
            out.push({ name: nx[1] || nx[0], url: nx[2] || '', sub: 'nästa avsnitt', type: 'Episode', svtId: nx[0], img: nx[3] ? { id: String(nx[3]), changed: String(nx[4]) } : null,
                       desc: '', parent: '', section: '', frac: 0, t: e.t || 0, showPath: e.sp, upNext: true });
          }
        }
      }
    }
    out.sort(function (a, b) { return b.t - a.t; });
    return out.slice(0, 12);
  }

  /* Senaste position i listor (per vy-nyckel). */
  var posMem = loadJson('pos');
  function rememberPos(v) {
    if (v && v.isShow) { return rememberShow(v, true); }
    if (!v || !v.posKey || !v.rows || !v.rows.length || v.failed) { return; }
    if (posMem[v.posKey] && posMem[v.posKey].i === v.idx) { return; }       // oförändrat: ingen skrivning
    posMem[v.posKey] = { i: v.idx, t: now() };
    pruneMap(posMem, 40, 't');
    saveJson('pos', posMem, 'lazy');
  }
  /* ---------- Mätning: tid till första bild, knapp→bild, frysningar ---------- */

  var perf = { first: 0, tiles: 0, tilesSrc: '', img: 0, keyN: 0, keySum: 0, keyMax: 0, keyLast: 0, block: 0, blockNow: 0, blockWhat: '', imgOk: 0, imgFail: 0, imgSkip: 0 };
  var beatT = tick(), imgLastAt = 0;
  /* Vad körde appen mellan t0 och t1? Svaret hamnar i knapploggen bredvid en knapp som fick vänta. */
  function whatRan(t0, t1) {
    var w = work.last;
    if (w && w.t + w.d >= t0 - 30 && w.t <= t1) { return w.n + ' ' + Math.round(w.d) + ' ms'; }
    if (work.lib) { return 'laddar ' + work.lib; }
    if (imgLastAt && imgLastAt >= t0 - 200 && imgLastAt <= t1 + 200) { return 'okänt – bilder kom in samtidigt (avkodning?)'; }
    return 'okänt (inget av appens tidtagna jobb)';
  }
  /* Hjärtslag var 100:e ms: kommer det för sent har huvudtråden stått still, och knappar har fått vänta. */
  setInterval(function () {
    var t = tick(), d = t - beatT - 100;
    beatT = t;
    if (document.hidden || document.webkitHidden || playing) { return; }
    if (d > perf.block) { perf.block = Math.round(d); perf.blockWhat = d > 60 ? whatRan(t - d - 100, t) : ''; }
    if (d > perf.blockNow) { perf.blockNow = Math.round(d); }
  }, 100);
  function ms(n) { return n >= 1000 ? (n / 1000).toFixed(1).replace('.', ',') + ' s' : Math.round(n) + ' ms'; }
  function perfLine() {
    return 'första bild ' + (perf.first ? ms(perf.first) : '–') + ' · brickor ' + (perf.tiles ? ms(perf.tiles) + ' (' + perf.tilesSrc + ')' : '–') +
      ' · första omslag ' + (perf.img ? ms(perf.img) : '–') +
      ' · knapp→bild: senast ' + perf.keyLast + ' ms, medel ' + (perf.keyN ? Math.round(perf.keySum / perf.keyN) : 0) + ' ms, max ' + perf.keyMax + ' ms (' + perf.keyN + ' tryck)' +
      ' · längsta frysning ' + ms(perf.block) + (perf.block > 60 && perf.blockWhat ? ' [' + perf.blockWhat + ']' : '') + ' (sedan förra visningen: ' + ms(perf.blockNow) + ')';
  }

  /* ---------- Knapplogg (alltid på, 0.5.1) ----------
   * För varje knapptryckning sparas: klockslag, knapp, var fokus stod, vad som hände (utförd / vid kant / ignorerad + orsak),
   * hur länge huvudtråden stått still precis före tryckningen, tiden till nästa bild och vad appen körde under tiden.
   * Kostar några objekt per tryck; de 80 senaste behålls. Sammanfattas i Diagnostik (raden ”Knappar”).
   */
  var KEYNAME = { 37: '◀', 38: '▲', 39: '▶', 40: '▼', 13: 'OK', 461: 'Tillbaka', 27: 'Esc', 8: 'Backsteg', 415: 'Play', 19: 'Paus', 10252: 'Play/Paus', 413: 'Stopp',
                  417: 'FF', 412: 'RW', 403: 'Röd', 404: 'Grön', 405: 'Gul', 406: 'Blå', 33: 'PgUp', 34: 'PgDn' };
  var VIEWNAME = { browse: 'Hem', grid: 'Rutnät', show: 'Program', search: 'Sök', diag: 'Diagnostik', list: 'Lista' };
  var klog = [], kstat = { n: 0, ok: 0, edge: 0, ign: 0, why: {}, slow: 0, worst: null, healed: 0, stuck: 0, stolen: 0, hidden: 0, odd: 0 }, kres = null;
  /* Anropas av knapphanterare som medvetet inte gör något, med orsaken. */
  function kset(r, why) { if (!kres) { kres = { r: r, why: why || '' }; } }
  function viewName() {
    var v = cur();
    if (playing) { return 'Spelare' + (attempt && attempt.next ? '/nedräkning' : ''); }
    if (!v) { return '–'; }
    if (nav.focus) { return 'Meny'; }
    return (VIEWNAME[v.type || 'list'] || v.type) + (v.zone ? '/' + v.zone : '') + (v.loading ? ' (hämtar)' : '');
  }
  function focusSig() {
    var v = cur(), sh;
    if (playing) { return 'P|' + (attempt ? attempt.idx + (attempt.next ? 'n' : '') : '-') + '|' + (video.paused ? 'p' : '') + '|' + (seek.target === null ? '' : seek.target) + '|' + subs.cur; }
    if (!v) { return ''; }
    sh = v.shelves && v.shelves[v.sIdx];
    return [stack.length, v._id, v.type || 'list', nav.focus ? 'N' + nav.idx : '', v.zone || '', v.idx, v.sIdx, sh ? sh.key + ':' + sh.col : '', v.chip, v.sea, v.kr, v.kc, v.scroll, v.q].join('|');
  }
  /* Står fokus vid en kant för den här knappen? (Fristående från knapphanterarna: används för att upptäcka knappar som borde ha flyttat fokus men inte gjorde det.) */
  function atEdge(k) {
    var v = cur(), t, n, sh, idxs, pos, key, typing;
    if (!v) { return true; }
    t = v.type || 'list'; n = v.rows ? v.rows.length : 0;
    if (nav.focus) { return k === KEY.LEFT || (k === KEY.UP && nav.idx <= 0) || (k === KEY.DOWN && nav.idx >= NAV.length - 1) || k === KEY.PGUP || k === KEY.PGDN || k === KEY.RW || k === KEY.FF; }
    if (k === KEY.LEFT && t !== 'diag' && !(t === 'search' && v.zone === 'input' && document.activeElement === inputEl)) { return false; }      // vänster går alltid någonstans (till slut menyn)
    if (t === 'browse') {
      sh = v.shelves && v.shelves[v.sIdx];
      if (!sh) { return false; }
      if (k === KEY.UP) { return false; }
      if (k === KEY.DOWN) { return v.sIdx >= v.shelves.length - 1; }
      if (k === KEY.RIGHT || k === KEY.PGDN || k === KEY.FF) { return sh.col >= sh.tiles.length - 1; }
      return sh.col <= 0;
    }
    if (t === 'grid') {
      if (k === KEY.UP) { return false; }
      if (k === KEY.DOWN) { return Math.floor(v.idx / COLS) >= Math.floor((n - 1) / COLS); }
      if (k === KEY.RIGHT || k === KEY.PGDN || k === KEY.FF) { return v.idx >= n - 1; }
      return v.idx <= 0;
    }
    if (t === 'show') {
      if (k === KEY.UP) { return false; }
      idxs = v.seasons && v.seasons[v.sea || 0] ? v.seasons[v.sea || 0].idx : [];
      if (v.zone !== 'eps') { return k === KEY.RIGHT ? v.chip >= v.chips.length - 1 : (k === KEY.DOWN ? !idxs.length : true); }
      pos = idxs.indexOf(v.idx);
      if (k === KEY.DOWN || k === KEY.RIGHT || k === KEY.PGDN || k === KEY.FF) { return pos >= idxs.length - 1; }
      return pos <= 0;
    }
    if (t === 'search') {
      typing = document.activeElement === inputEl;
      if (v.zone === 'input') { return typing ? !(k === KEY.UP || k === KEY.DOWN) : !(k === KEY.UP || k === KEY.DOWN || (k === KEY.RIGHT && n > 0)); }
      if (v.zone === 'osk') {
        key = oskKeyAt(v.kr, v.kc);
        if (k === KEY.UP) { return false; }
        if (k === KEY.DOWN) { return v.kr >= 7; }
        if (k === KEY.RIGHT) { return !!key && key.c1 >= 5 && !n; }
        return true;
      }
      if (k === KEY.UP) { return false; }
      if (k === KEY.DOWN || k === KEY.RIGHT || k === KEY.PGDN || k === KEY.FF) { return v.idx >= n - 1; }
      return v.idx <= 0;
    }
    if (t === 'diag') { return true; }                       // rullning: oförändrat läge = redan överst/nederst
    if (k === KEY.UP) { return false; }
    if (k === KEY.DOWN || k === KEY.RIGHT || k === KEY.PGDN || k === KEY.FF) { return v.idx >= n - 1; }
    return v.idx <= 0;
  }
  var healNoted = 0;
  /* ----- 0.5.2: knappar som fastnar -----
     1) keyOf: webOS 3.5 kan skicka en knapp utan keyCode (0/229) men med keyIdentifier/key; Enter finns i flera koder.
     2) e.repeat litas inte på blint: saknas keyup (t.ex. när appen doldes medan knappen hölls nere) kan en NY tryckning vara märkt som
        upprepning – då ignorerades OK i spelaren. Upprepning gäller bara samma knapp, utan keyup emellan, inom 1 s.
     3) Fokus som hamnat på videoelementet eller något annat än sidan tas tillbaka (grabFocus).
     4) Vakthund: en flyttknapp som inte står vid en kant ska ge en synlig flytt av markeringen. Kontrolleras två gånger – direkt
        (tillståndet) och efter att bilden ritats (skärmen). Uteblir flytten loggas läget (stuckLog), tillståndet läks och allt ritas om. */
  var KID = { Up: 38, Down: 40, Left: 37, Right: 39, Enter: 13, ArrowUp: 38, ArrowDown: 40, ArrowLeft: 37, ArrowRight: 39, Select: 13, Accept: 13, OK: 13,
              GoBack: 461, BrowserBack: 461, Back: 461, 'U+0008': 8, Backspace: 8, 'U+001B': 27, Escape: 27, Esc: 27, PageUp: 33, PageDown: 34,
              MediaPlay: 415, Play: 415, MediaPause: 19, Pause: 19, MediaPlayPause: 10252, MediaStop: 413, MediaFastForward: 417, MediaRewind: 412 };
  function keyOf(e) {
    var k = e.keyCode || e.which || 0, id;
    if (!k || k === 229) { id = e.key || e.keyIdentifier; if (id && KID.hasOwnProperty(id)) { k = KID[id]; } }
    if (k === 10 || k === 108 || k === 16777220 || k === 16777221) { k = 13; }          // radmatning, sifferdelens Enter, Qt:s Enter/Return
    return k;
  }
  var lastKey = { k: 0, t: 0, down: false };
  var focusEls = document.getElementsByClassName('focus');   // levande lista: kostar ingen layout att läsa
  function domSig() {
    var n = focusEls.length, i, e, p, out = String(n);
    for (i = 0; i < n && i < 5; i++) {
      e = focusEls[i]; p = e.parentNode && e.parentNode.parentNode;
      out += ';' + (e.id || e.getAttribute('data-r') || e.getAttribute('data-i') || e.getAttribute('data-n') || e.getAttribute('data-k') || '') + '/' + (p && p.getAttribute ? (p.getAttribute('data-i') || '') : '') +
        '/' + ((e._pt && e._pt._t) || (e._lbl && e._lbl._t) || e._t || '') + '/' + (e._y || 0);
    }
    return out;
  }
  function actText() {
    var a = document.activeElement;
    return !a ? 'inget' : (a === document.body ? 'sidan' : (a.tagName || '?') + (a.id ? '#' + a.id : ''));
  }
  /* Tangenthändelser går till det element som har fokus. Det ska vara sidan själv (eller sökrutan när man skriver med tangentbord). */
  function grabFocus(why) {
    var a = document.activeElement, v = cur();
    if (!a || a === document.body || a === document.documentElement) { return false; }
    if (a === inputEl && v && v.isSearch && !playing) { return false; }
    kstat.stolen++;
    if (kstat.stolen <= 8) { logEvent('info', 'Fokus låg på ' + actText() + ' (' + why + ') – återtaget till sidan'); }
    try { a.blur(); } catch (e) {}
    try { if (document.activeElement && document.activeElement !== document.body && window.focus) { window.focus(); } } catch (e2) {}
    return true;
  }
  function posText() {
    var v = cur(), t, sh, sea, idxs;
    if (playing) { return 'spelare' + (attempt && attempt.next ? ' nedräkning' : ''); }
    if (!v) { return '–'; }
    if (nav.focus) { return 'meny ' + (nav.idx + 1) + '/' + NAV.length; }
    t = v.type || 'list';
    if (t === 'browse') { sh = v.shelves && v.shelves[v.sIdx]; return 'rad ' + (v.sIdx + 1) + '/' + (v.shelves ? v.shelves.length : 0) + ' bricka ' + (sh ? (sh.col + 1) + '/' + sh.tiles.length : '?'); }
    if (t === 'show') {
      sea = v.seasons && v.seasons[v.sea || 0]; idxs = sea ? sea.idx : [];
      return v.zone === 'eps' ? 'avsnitt ' + (idxs.indexOf(v.idx) + 1) + '/' + idxs.length + ' flik ' + ((v.sea || 0) + 1) + '/' + (v.seasons ? v.seasons.length : 0) : 'flik ' + (v.chip + 1) + '/' + (v.chips ? v.chips.length : 0);
    }
    if (t === 'search') { return v.zone === 'osk' ? 'tangent ' + v.kr + ',' + v.kc : (v.zone === 'list' ? 'träff ' + (v.idx + 1) + '/' + v.rows.length : 'sökruta'); }
    if (t === 'diag') { return 'rullning ' + (v.scroll || 0); }
    return 'nr ' + (v.idx + 1) + '/' + (v.rows ? v.rows.length : 0);
  }
  var stuckLog = [], STUCK_SV = { 'ej flyttad': 'läget ändrades inte fast fokus inte stod vid en kant', 'ej ritad': 'läget ändrades men skärmen följde inte med', 'omarkerad': 'ingen markering fanns på skärmen' };
  function stuckNote(ent, kind, s0, d0) {
    var o = { t: ent.t, k: ent.k, v: ent.v, pos: posText(), kind: kind, act: actText(), hid: !!(document.hidden || document.webkitHidden), n: focusEls.length };
    kstat.stuck++;
    stuckLog.push(o);
    if (stuckLog.length > 5) { stuckLog.shift(); }
    if (kstat.stuck <= 12) {
      logEvent('info', 'FASTNAT (' + STUCK_SV[kind] + '): knapp ' + ent.k + ' i ' + ent.v + ' · ' + o.pos + ' · aktivt element: ' + o.act + (o.hid ? ' · appen dold' : '') + ' · markeringar på skärmen: ' + o.n +
        ' · läge före [' + s0 + '] · skärm före [' + String(d0).slice(0, 120) + '] efter [' + domSig().slice(0, 120) + '] · upptagen bildruta: ' + (frameBusy ? 'ja' : 'nej') + ' – läker och ritar om');
    }
    return o;
  }
  function stuckText(o) { return o.t + ' ' + o.k + ' ' + o.v + ' ' + o.pos + ' ' + o.kind + (o.act !== 'sidan' ? ', fokus på ' + o.act : '') + (o.hid ? ', dold' : ''); }
  /* Tvingad omritning: släpper bildrutespärren, glömmer vad som tros stå på skärmen för markeringen, läker tillståndet och ritar. */
  function forceRedraw() {
    var i, e, v = cur();
    clearTimeout(frameTimer); frameBusy = false; frameDirty = false;
    for (i = focusEls.length - 1; i >= 0; i--) { e = focusEls[i]; if (e) { e._c = null; e.className = e.className.replace(/(^|\s)focus(?=\s|$)/g, ''); } }
    chipsIn._offOwner = null;
    if (!v) { return; }
    try { heal(v); render(v); } catch (err) { logEvent('info', 'FEL vid omritning: ' + (err && err.message ? err.message : err)); }
    if (!playing && (v.type || 'list') !== 'diag' && focusEls.length === 0) {          // fortfarande ingen markering: bygg om listornas noder från grunden
      try { syncClear(listIn); syncClear(bIn); syncClear(chipsIn); render(v); } catch (err2) {}
    }
  }
  function onKeyUp(e) { if (keyOf(e) === lastKey.k) { lastKey.down = false; } }
  function onKeyDown(e) {
    var k = keyOf(e), t = tick(), pre = t - beatT - 100, ts = e.timeStamp, q = 0, wasPlaying = playing, s0, s1, d0, edge = false, ent, r, why = '', watch, hid, ev, rep, stale;
    if (ts > 1e11) { q = now() - ts; } else if (ts > 0 && ts <= t + 1) { q = t - ts; }      // Chromium 38: tidsstämpeln sätts först när händelsen behandlas, då blir q ≈ 0
    rep = !!e.repeat && lastKey.down && lastKey.k === k && t - lastKey.t < 1000;
    if (e.repeat && !rep) { kstat.odd++; if (kstat.odd <= 4) { logEvent('info', 'Knapp ' + (KEYNAME[k] || 'kod ' + k) + ' var märkt som upprepning utan att vara nedtryckt – behandlas som ett nytt tryck'); } }
    lastKey.k = k; lastKey.t = t; lastKey.down = true;
    ev = { keyCode: k, repeat: rep, preventDefault: function () { e.preventDefault(); } };
    lastKeyAt = now();
    hid = !!(document.hidden || document.webkitHidden);
    if (hid) { kstat.hidden++; if (kstat.hidden <= 4) { logEvent('info', 'Knapp ' + (KEYNAME[k] || 'kod ' + k) + ' kom medan appen var dold'); } }
    grabFocus('vid knapptryck');
    if (!wasPlaying && cur()) { try { heal(cur()); } catch (eh) {} }             // knappen ska alltid möta ett giltigt läge, även om en omritning väntar
    kres = null; s0 = focusSig(); d0 = domSig(); stale = frameDirty;             // väntar en omritning redan visar skärmen inte läget före tryckningen: då kan den inte jämföras
    ent = { t: stamp(), at: Math.round(t), k: KEYNAME[k] || 'kod ' + k, v: viewName(), r: '', why: '', pre: Math.max(pre > 60 ? Math.round(pre) : 0, q > 60 ? Math.round(q) : 0), ms: -1, what: '' };
    try {
      if (wasPlaying) { e.preventDefault(); playerKey(k, ev); }
      else { edge = !!NAV_KEYS[k] && k !== KEY.OK && atEdge(k); listKey(k, ev); prefetchWant(); }
    } catch (err) {
      kres = { r: 'ign', why: 'FEL: ' + (err && err.message ? err.message : err) };
      logEvent('info', 'FEL i appen vid knapp ' + ent.k + ' i ' + ent.v + ': ' + (err && err.message ? err.message : err));
      forceRedraw();
    }
    s1 = focusSig();
    if (kres) { r = kres.r; why = kres.why; }
    else if (s1 !== s0 || wasPlaying) { r = 'ok'; }
    else if (NAV_KEYS[k] && k !== KEY.OK) {
      if (edge) { r = 'edge'; }
      else {                                                 // borde ha flyttat fokus: rätta tillståndet och rita om
        r = 'ign'; why = 'fokus flyttade inte';
        kstat.healed++;
        stuckNote(ent, 'ej flyttad', s0, d0);
        if (healNoted++ < 8) { logEvent('info', 'Knapp ' + ent.k + ' flyttade inte fokus i ' + ent.v + ' [' + s0 + '] – tillståndet kontrolleras och ritas om'); }
        forceRedraw();
      }
    }
    else if (k === KEY.OK || k === KEY.BACK || k === KEY.ESC || k === KEY.BACKSPACE) { r = 'ok'; }
    else {
      r = 'ign'; why = 'knappen används inte här';
      if (!KEYNAME[k] && !(k >= 48 && k <= 90) && (kstat.unk = (kstat.unk || 0) + 1) <= 6) { logEvent('info', 'Okänd knappkod ' + (e.keyCode || 0) + ' (which ' + (e.which || 0) + ', keyIdentifier ' + (e.keyIdentifier || '–') + ', key ' + (e.key || '–') + ')'); }
    }
    ent.r = r; ent.why = why;
    kstat.n++; kstat[r]++;
    if (r === 'ign') { kstat.why[why] = (kstat.why[why] || 0) + 1; }
    klog.push(ent);
    if (klog.length > 80) { klog.shift(); }
    watch = r === 'ok' && !stale && !wasPlaying && !playing && !!NAV_KEYS[k] && k !== KEY.OK && s1 !== s0 && cur() && (cur().type || 'list') !== 'diag';
    afterPaint(function () {
      var d = Math.round(tick() - t), tot = d + ent.pre;
      ent.ms = d;
      if (tot > 150) { ent.what = ent.pre > d ? whatRan(t - ent.pre - 100, t) : whatRan(t, t + d); }
      if (tot > 200) { kstat.slow++; }
      if (!kstat.worst || tot > kstat.worst.ms + kstat.worst.pre) { kstat.worst = ent; if (!ent.what) { ent.what = tot > 60 ? whatRan(t - ent.pre - 100, t + d) : ''; } }
      if (!wasPlaying) {
        perf.keyLast = d; perf.keyN++; perf.keySum += d;
        if (d > perf.keyMax) { perf.keyMax = d; }
      }
      /* Vakthundens andra kontroll: läget ändrades av tryckningen (och ingen ny tryckning har kommit) – då ska markeringen på skärmen ha flyttat. */
      if (playing || wasPlaying || !cur() || (cur().type || 'list') === 'diag' || !NAV_KEYS[k]) { return; }
      if (watch && focusSig() === s1 && domSig() === d0) {
        ent.r = 'ign'; ent.why = 'skärmen följde inte med'; kstat.ok--; kstat.ign++; kstat.why[ent.why] = (kstat.why[ent.why] || 0) + 1; kstat.healed++;
        stuckNote(ent, 'ej ritad', s0, d0);
        forceRedraw();
      } else if (focusEls.length === 0) {                    // ingen markering alls på skärmen (t.ex. vid en kant, där inget ritas om)
        kstat.healed++;
        stuckNote(ent, 'omarkerad', s0, d0);
        forceRedraw();
      }
    });
  }
  function keyText(e) {
    return e.t + ' ' + e.k + ' i ' + e.v + ': ' + (e.r === 'ok' ? 'utförd' : (e.r === 'edge' ? 'vid kant' : 'IGNORERAD (' + e.why + ')')) +
      ' · ' + (e.ms < 0 ? 'ingen bild ritad än' : e.ms + ' ms till bild') + (e.pre ? ' + ca ' + e.pre + ' ms väntan före' : '') + (e.what ? ' · körde: ' + e.what : '');
  }
  function keyLine(jobsOnly) {
    var k, top = '', n = 0, w = kstat.worst, jobs = [], out, sl = stuckLog;
    for (k in kstat.why) { if (kstat.why.hasOwnProperty(k) && kstat.why[k] > n) { n = kstat.why[k]; top = k; } }
    for (k in work.top) { if (work.top.hasOwnProperty(k) && work.top[k] >= 30) { jobs.push([k, work.top[k]]); } }
    jobs.sort(function (a, b) { return b[1] - a[1]; });
    if (jobsOnly) {
      return 'lagring: ' + ls.n + ' skrivningar' + (ls.n ? ', längsta ' + ls.max + ' ms (' + ls.maxKey.slice(0, 40) + ')' : '') + (ls.skip ? ', ' + ls.skip + ' överhoppade (oförändrat)' : '') + (kvQueue.length ? ', ' + kvQueue.length + ' väntar' : '') +
        ' · tyngsta jobb: ' + (jobs.length ? jobs.slice(0, 4).map(function (j) { return j[0].slice(0, 34) + ' ' + j[1] + ' ms'; }).join(', ') : 'inget över 30 ms') +
        (kstat.cursor ? ' · pekaren visad ' + kstat.cursor + ' ggr' : '') + (kstat.healed ? ' · självläkningar: ' + kstat.healed : '') +
        (kstat.stolen ? ' · fokus återtaget ' + kstat.stolen + ' ggr' : '') + (kstat.hidden ? ' · tryck i dolt läge: ' + kstat.hidden : '') + (kstat.odd ? ' · falska upprepningar: ' + kstat.odd : '') +
        (sl.length > 2 ? ' · FASTNAT tidigare: ' + sl.slice(0, sl.length - 2).map(stuckText).join(' | ') : '');
    }
    out = kstat.n + ' tryck: ' + kstat.ok + ' utförda, ' + kstat.edge + ' vid kant, ' + kstat.ign + ' ignorerade' + (kstat.ign ? ' (vanligast: ' + top.slice(0, sl.length ? 30 : 60) + ' ×' + n + ')' : '') +
      ' · över 200 ms: ' + kstat.slow +
      ' · sämst: ' + (w ? (w.ms + w.pre) + ' ms (' + w.k + ' i ' + w.v + ' ' + w.t + (w.pre ? ', varav ca ' + w.pre + ' ms väntan före' : '') + (w.what ? '; körde: ' + w.what.slice(0, sl.length ? 40 : 70) : '') + ')' : '–') +
      ' · fastnat: ' + kstat.stuck + (sl.length ? ' – senast: ' + sl.slice(-2).reverse().map(stuckText).join(' | ') : '');
    return out;
  }

  /* ---------- Gränssnitt: grundstenar ---------- */

  var mainEl = $('main'), navIn = $('navIn'), heroEl = $('hero'), heroImg = $('heroImg'), heroTitle = $('heroTitle'), heroMeta = $('heroMeta'),
      heroDesc = $('heroDesc'), heroHint = $('heroHint'), bIn = $('bIn'), chipsIn = $('chipsIn'), listIn = $('listIn'), oskEl = $('osk');
  var stack = [];
  var IS_TV = !!window.PalmSystem || !!window.XBOX;   // XBOX: stora skärmtangentbordet även på Xbox
  var TILE_W = 316, SHELF_H = 312, GRID_H = 270, TTILE_H = 132, COLS = 5, SHELF_VIS = 5, ROW_H = 96, EROW_H = 124, SHELF_MAX = 20;
  function cur() { return stack[stack.length - 1]; }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) { e.className = cls; e._c = cls; }
    if (text !== undefined && text !== null) { e.textContent = text; e._t = text; }
    return e;
  }
  function row(label, sub, action) { return { label: label, sub: sub || '', action: action }; }
  function setTxt(e, s) { if (e._t !== s) { e._t = s; e.textContent = s; } }
  function setCls(e, c) { if (e._c !== c) { e._c = c; e.className = c; } }
  function setPos(n, x, y) { if (n._x !== x || n._y !== y) { n._x = x; n._y = y; n.style.left = x + 'px'; n.style.top = y + 'px'; } }
  /* Rullning görs med transform (ingen omflödning); utan övergång om animationer är avstängda. */
  function setShift(e, x, y) {
    var k = x + ',' + y, t;
    if (e._s === k) { return; }
    e._s = k;
    t = 'translate3d(' + x + 'px,' + y + 'px,0)';
    e.style.webkitTransform = t; e.style.transform = t;
  }
  /* Inställningar läses vid varje omritning (per bricka): hålls i minnet i stället för att fråga localStorage varje gång. */
  function opt(k, def) {
    var s = optMem.hasOwnProperty(k) ? optMem[k] : (optMem[k] = store(k));
    return s === null || s === undefined || s === '' ? def : s;
  }
  function imgMode() { return opt('imgMode', 'on'); }
  function applyAnim() { document.body.className = opt('anim', 'on') === 'on' ? 'anim' : ''; }

  /* ---------- Bilder: små, köade (högst 2 åt gången), bara det som syns ----------
   * Mönster: https://www.svtstatic.se/image/{form}/{bredd}/{id}/{changed}[?quality=70]
   *   R: wide/720 och wide/1920 med ?quality=70, wide/650, medium/480 (testdata) · K: medium/800, wide/1920, large/1080.
   * Bredden är alltså en fri parameter hos SVT:s bildtjänst. Brickorna är 300 px breda, så wide/320 begärs först.
   * Skulle servern neka 320 används medium/480 (belagd i R) och sist wide/720; efter två sådana nej hoppas 320 över helt.
   */
  var IMG_NONE = 'data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==';   // avbryter en pågående hämtning utan nytt nätanrop
  var IMG_MAX = 3, imgOk = {}, imgBad = {}, imgLater = {}, imgLive = [], imgRun = [], imgTimer = null;
  var imgSmall = { off: false, fail: 0, ok: 0 };
  (function () { var s = store('imgSmall'), t = s ? parseInt(s, 10) : 0; if (t && now() - t < 7 * 86400000) { imgSmall.off = true; } })();
  function imgOkRef(img) { return !!(img && /^[\w\/-]+$/.test(img.id) && /^[\w-]+$/.test(img.changed)); }
  function imgCands(img, big) {
    var b = 'https://www.svtstatic.se/image/', t = '/' + img.id + '/' + img.changed, a = [], out = [], i;
    if (!big && !imgSmall.off) { a.push(b + 'wide/320' + t + '?quality=70'); }
    a.push(b + 'medium/480' + t);
    a.push(b + 'wide/720' + t + '?quality=70');
    for (i = 0; i < a.length; i++) { if (!imgBad[a[i]]) { out.push(a[i]); } }
    return out;
  }
  function imgUrl(img, alt) { return imgOkRef(img) ? 'https://www.svtstatic.se/image/' + (alt ? 'wide/720/' : 'medium/480/') + img.id + '/' + img.changed + (alt ? '?quality=70' : '') : ''; }
  function mkImg(cls) {
    var e = el('img', cls);
    e._base = cls; e._key = ''; e._u = ''; e._urls = []; e._shown = false; e._pri = 5;
    imgLive.push(e);
    return e;
  }
  /* zone: 'home' (startsidans rader och stora bilden), 'list' (rutnät, avsnitt, sök). big = stor bild. */
  function setImg(e, img, zone, big, pri) {
    var mode = imgMode(), use = imgOkRef(img) && mode !== 'off' && !(mode === 'lists' && (zone !== 'list' || big));
    var key = use ? (big ? 'B' : 'S') + img.id + '/' + img.changed + (imgSmall.off ? 'x' : '') : '';
    e._pri = pri || 5;
    if (e._key === key) { return; }
    e._key = key;
    e._urls = use ? imgCands(img, big) : [];
    e._u = e._urls[0] || '';
    e._shown = false;
    if (e._u && imgOk[e._u]) { imgShow(e); return; }
    setCls(e, e._base);
    if (e._u) { imgKick(); }
  }
  function imgShow(e) {
    e._shown = true;
    if (e.getAttribute('src') !== e._u) { e.src = e._u; }
    setCls(e, e._base + ' ok');
  }
  function imgKick(fast) {
    clearTimeout(imgTimer);
    imgTimer = setTimeout(imgPump, fast ? 0 : 160);
  }
  function imgDone(job, ok) {
    var i, e, u = job.u, n, show = [];
    clearTimeout(job.timer);
    job.im.onload = null; job.im.onerror = null;
    for (i = imgRun.length - 1; i >= 0; i--) { if (imgRun[i] === job) { imgRun.splice(i, 1); } }
    if (ok === true) {
      imgOk[u] = 1; perf.imgOk++;
      if (!perf.img) { perf.img = Math.round(tick()); }
      if (u.indexOf('/wide/320/') > 0) { imgSmall.ok++; }
    } else if (ok === false) {
      imgBad[u] = 1; perf.imgFail++;
      if (u.indexOf('/wide/320/') > 0 && !imgSmall.ok && ++imgSmall.fail >= 2 && !imgSmall.off) {
        imgSmall.off = true; store('imgSmall', String(now()));
        logEvent('info', 'Bilder: servern lämnar inte ut storleken wide/320 – använder medium/480 i fortsättningen');
        for (i = 0; i < imgLive.length; i++) {               // köade brickor ska inte heller prova 320
          e = imgLive[i];
          if (!e._shown && e._urls.length > 1 && e._urls[0].indexOf('/wide/320/') > 0 && e._urls[0] !== u) { e._urls = e._urls.slice(1); e._u = e._urls[0]; }
        }
      }
    } else { imgLater[u] = now(); perf.imgSkip++; }
    if (ok === true) { imgLastAt = tick(); }
    for (i = 0; i < imgLive.length; i++) {                   // först bara läsning (offsetParent tvingar fram layout) …
      e = imgLive[i];
      if (e._u === u && !e._shown) {
        if (ok === true) { if (e.offsetParent) { show.push(e); } }
        else {
          n = [];
          for (var j = 0; j < e._urls.length; j++) { if (e._urls[j] !== u) { n.push(e._urls[j]); } }
          e._urls = n; e._u = n[0] || '';
          if (e._u && imgOk[e._u]) { show.push(e); }
        }
      }
    }
    for (i = 0; i < show.length; i++) { imgShow(show[i]); }  // … sedan alla ändringar på en gång
    imgKick(true);
  }
  function imgPump() {
    var want = {}, order = [], show = [], i, e, u, job, t = now();
    if (playing) { return; }
    for (i = 0; i < imgLive.length; i++) {
      e = imgLive[i]; u = e._u;
      if (!u || e._shown || !e.offsetParent) { continue; }              // bara det som faktiskt visas just nu
      if (imgOk[u]) { show.push(e); continue; }
      if (imgLater[u] && t - imgLater[u] < 30000) { continue; }
      if (want[u] === undefined || e._pri < want[u]) { if (want[u] === undefined) { order.push(u); } want[u] = e._pri; }
    }
    for (i = 0; i < show.length; i++) { imgShow(show[i]); }
    for (i = imgRun.length - 1; i >= 0; i--) {                           // det som rullat ur bild avbryts, så att kön inte blockerar
      job = imgRun[i];
      if (want[job.u] === undefined) { clearTimeout(job.timer); job.im.onload = null; job.im.onerror = null; job.im.src = IMG_NONE; imgRun.splice(i, 1); perf.imgSkip++; }
      else { delete want[job.u]; }
    }
    order.sort(function (a, b) { return (want[a] === undefined ? 99 : want[a]) - (want[b] === undefined ? 99 : want[b]); });
    for (i = 0; i < order.length && imgRun.length < IMG_MAX; i++) {
      if (want[order[i]] !== undefined) { imgStart(order[i]); }
    }
  }
  function imgStart(u) {
    var job = { u: u, im: new window.Image() };
    job.im.onload = function () { imgDone(job, true); };
    job.im.onerror = function () { imgDone(job, false); };
    job.timer = setTimeout(function () { imgDone(job, null); job.im.src = IMG_NONE; }, 12000);
    imgRun.push(job);
    job.im.src = u;
  }

  /* ---------- Återanvända noder i fönstrade listor ---------- */

  var pools = { tile: [], row: [], shelf: [], chip: [] };
  var MAKE = {
    tile: function () {
      var d = el('div', 'tile'), ph = el('div', 'ph');
      d._pt = el('span', 'pt'); d._img = mkImg('timg'); d._bar = el('div', 'pbar hidden'); d._fill = el('div', 'pfill');
      d._bar.appendChild(d._fill);
      ph.appendChild(d._pt); ph.appendChild(d._img); ph.appendChild(d._bar);
      d._lbl = el('span', 'lbl'); d._sub = el('span', 'sub');
      d.appendChild(ph); d.appendChild(d._lbl); d.appendChild(d._sub);
      return d;
    },
    row: function () {
      var d = el('div', 'erow'), ph = el('div', 'eph');
      d._ph = ph; d._img = mkImg('rimg'); d._bar = el('div', 'pbar hidden'); d._fill = el('div', 'pfill');
      d._bar.appendChild(d._fill);
      ph.appendChild(d._img); ph.appendChild(d._bar);
      d._lbl = el('span', 'lbl'); d._sub = el('span', 'sub');
      d.appendChild(ph); d.appendChild(d._lbl); d.appendChild(d._sub);
      return d;
    },
    shelf: function () {
      var d = el('div', 'shelf');
      d._title = el('div', 'shTitle'); d._msg = el('div', 'shMsg'); d._in = el('div', 'shIn');
      d.appendChild(d._title); d.appendChild(d._msg); d.appendChild(d._in);
      return d;
    },
    chip: function () { return el('div', 'chip'); }
  };
  function syncClear(box) {
    var m = box._m, k;
    if (!m) { return; }
    for (k in m) {
      if (m.hasOwnProperty(k)) {
        if (m[k]._in) { syncClear(m[k]._in); }
        box.removeChild(m[k]); pools[box._kind].push(m[k]);
      }
    }
    box._m = null; box._owner = null;
  }
  /* Håller box fylld med noderna from..to-1. fill(nod, index) anropas för alla; den jämför själv mot det som redan står där. */
  function sync(box, owner, kind, from, to, fill) {
    var m, k, n, i;
    if (box._owner !== owner || box._kind !== kind) { syncClear(box); box._owner = owner; box._kind = kind; box._m = {}; }
    m = box._m;
    for (k in m) {
      if (m.hasOwnProperty(k) && (+k < from || +k >= to)) {
        if (m[k]._in) { syncClear(m[k]._in); }
        box.removeChild(m[k]); pools[kind].push(m[k]); delete m[k];
      }
    }
    for (i = from; i < to; i++) {
      n = m[i];
      if (!n) { n = pools[kind].pop() || MAKE[kind](); m[i] = n; n.setAttribute('data-i', String(i)); fill(n, i); box.appendChild(n); }
      else { fill(n, i); }
    }
  }
  function fracOf(p) { var e = progOf(p); return p.frac || (e && !e.f && e.d > 0 ? e.p / e.d : 0); }
  function itemSub(p) {
    var e = progOf(p), t = e ? progText(e) : (p.svtId && seenMap[p.svtId] ? '✓ sedd' : ''), x = (p.exp || p.badge) ? expText(p) : '', out = t;
    if (p.sub) { out += (out ? ' · ' : '') + p.sub; }
    if (x) { out += (out ? ' · ' : '') + x; }
    return out;
  }
  /* t: {label, sub, item, text} */
  function fillTile(n, x, y, t, focus, zone, pri) {
    var p = t.item, f = p ? fracOf(p) : 0, w;
    setPos(n, x, y);
    setCls(n, 'tile' + (t.text ? ' txt' : '') + (focus ? ' focus' : ''));
    setTxt(n._pt, t.label);
    setTxt(n._lbl, t.text ? '' : t.label);
    setTxt(n._sub, p ? itemSub(p) : (t.sub || ''));
    setImg(n._img, t.text ? null : (p && p.img), zone, false, focus ? 1 : pri);
    w = f ? Math.round(Math.min(1, f) * 100) : 0;
    if (n._w !== w) { n._w = w; setCls(n._bar, w ? 'pbar' : 'pbar hidden'); n._fill.style.width = w + '%'; }
  }
  function fillRow(n, y, r, focus, thumbs, compact) {
    var p = r.item, f = p ? fracOf(p) : 0, w;
    setPos(n, 0, y);
    setCls(n, 'erow' + (thumbs ? ' thumb' : '') + (compact ? ' compact' : '') + (focus ? ' focus' : ''));
    setTxt(n._lbl, (thumbs && p && isSeen(p) ? '✓ ' : '') + r.label);
    setTxt(n._sub, p ? itemSub(p) : (r.sub || ''));
    setImg(n._img, thumbs && p ? p.img : null, 'list', false, focus ? 1 : 4);
    w = thumbs && f ? Math.round(Math.min(1, f) * 100) : 0;
    if (n._w !== w) { n._w = w; setCls(n._bar, w ? 'pbar' : 'pbar hidden'); n._fill.style.width = w + '%'; }
  }

  /* Vänsterlisten (Hem, Sök, Kategorier, A–Ö, Direkt, Inställningar). */
  var NAV = [['Hem', viewHome], ['Sök', viewSearch], ['Kategorier', viewGenres], ['A–Ö', viewLetters], ['Direkt', viewLive], ['Inställningar', viewSettings]];
  var nav = { focus: false, idx: 0, at: 0, els: [] };
  function buildNav() {
    var i, d;
    for (i = 0; i < NAV.length; i++) { d = el('div', 'nv', NAV[i][0]); d.setAttribute('data-n', String(i)); navIn.appendChild(d); nav.els.push(d); }
  }
  function renderNav() {
    var i;
    for (i = 0; i < nav.els.length; i++) { setCls(nav.els[i], 'nv' + (i === nav.at ? ' at' : '') + (nav.focus && i === nav.idx ? ' focus' : '')); }
  }
  function goRoot(i) {
    rememberPos(cur());
    playTok++;
    stack = []; nav.at = i; nav.idx = i; nav.focus = false;
    setStatus('');
    NAV[i][1]();
  }
  function navKey(k) {
    if (k === KEY.UP) { if (nav.idx > 0) { nav.idx--; } }
    else if (k === KEY.DOWN) { if (nav.idx < NAV.length - 1) { nav.idx++; } }
    else if (k === KEY.RIGHT || k === KEY.BACK || k === KEY.ESC || k === KEY.BACKSPACE) { nav.focus = false; nav.idx = nav.at; }
    else if (k === KEY.OK) { return goRoot(nav.idx); }
    else { return; }
    render(cur());
  }
  function toNav() { nav.focus = true; nav.idx = nav.at; render(cur()); }

  /* ---------- Stora rutan överst (startsidan och programsidan) ---------- */

  var heroTimer = null, heroRef = null;
  heroImg._base = 'himg'; heroImg._c = 'himg'; heroImg._key = ''; heroImg._u = ''; heroImg._urls = []; heroImg._shown = false; heroImg._pri = 2;
  imgLive.push(heroImg);
  function setHero(title, meta, desc, hint, img) {
    setTxt(heroTitle, title || ''); setTxt(heroMeta, meta || ''); setTxt(heroDesc, desc || ''); setTxt(heroHint, hint || '');
    if (heroRef === img) { return; }
    heroRef = img;
    clearTimeout(heroTimer);
    if (heroImg._key) { setImg(heroImg, null, 'home', true); }             // töm direkt, hämta när fokus stått still
    heroTimer = setTimeout(function () { setImg(heroImg, img, 'home', true, 3); }, 380);
  }

  /* ---------- Startsidan: rader med brickor ---------- */

  var homeLists = { pop: null, latest: null };
  var shelfData = {};            // key -> {items, state: 'load'|'ok'|'fail', src}
  var shelfTimer = null;
  function liveTiles() {
    var out = [], i;
    for (i = 0; i < LIVE.length; i++) {
      (function (ch) { out.push({ label: ch[0], sub: 'Direkt', text: true, desc: 'Direktsändning i ' + ch[0] + '.', action: function () { playSvtId(ch[1], ch[0], true); } }); })(LIVE[i]);
    }
    return out;
  }
  function tilesOf(items, title, loader) {
    var out = [], i;
    for (i = 0; i < items.length && i < SHELF_MAX; i++) { out.push({ label: items[i].name, item: items[i] }); }
    if (items.length > SHELF_MAX && loader) {
      out.push({ label: 'Visa alla', sub: (items.total || items.length) + ' titlar', text: true, desc: 'Öppnar hela listan ”' + title + '”.', action: function () { listView(title, loader); } });
    }
    return out;
  }
  function shelfDefs() {
    var d = [], i;
    d.push({ key: 'pop', title: 'Populärt just nu', sel: 'popular_start' });
    d.push({ key: 'latest', title: 'Senaste', sel: 'latest_start' });
    d.push({ key: 'last', title: 'Sista chansen', sel: 'lastchance_start' });
    d.push({ key: 'live', title: 'Direkt' });
    for (i = 0; i < GENRES.length; i++) { d.push({ key: 'g:' + GENRES[i][1], title: GENRES[i][0], genre: GENRES[i][1] }); }
    return d;
  }
  function shelfLoader(def) {
    return def.sel ? function (c, force, cut) { loadSelection(def.sel, c, force, cut); } : function (c, force, cut) { loadGenre(def.genre, c, force, cut); };
  }
  /* En bricka känns igen på sitt innehåll (adress/video-id), inte på sin plats i raden. */
  function tileId(t) { return t ? (t.item ? (t.item.url || t.item.svtId || t.label) : 'T:' + t.label) : ''; }
  function clampInt(x, lo, hi) { x = Math.round(+x); if (!(x >= lo)) { x = lo; } if (x > hi) { x = hi; } return x; }      // även NaN/undefined → lo
  /* Bygger om raderna. Fokus följer med innehållet: samma rad (nyckel) och samma bricka (id) som förut om de finns kvar,
     annars närmaste giltiga. En rad utan brickor (hämtas ännu) får en platshållare, så att fokus alltid står på något. */
  function buildShelves(v) {
    var old = v.shelves || [], out = [], cont = continueItems(), defs = shelfDefs(), i, j, d, sd, s, curKey = old[v.sIdx] ? old[v.sIdx].key : null;
    var atTop = !v.sIdx && (!old[0] || !old[0].col);
    function add(key, title, tiles, state) {
      var o = null, ot, id, k;
      if (!tiles.length) { tiles = [{ label: 'Hämtar…', sub: '', text: true, wait: true }]; }
      s = { key: key, title: title, tiles: tiles, state: state, col: 0, off: 0 };
      for (j = 0; j < old.length; j++) { if (old[j].key === key) { o = old[j]; } }
      ot = o ? o.tiles[o.col] : null;
      if (ot && !ot.wait) {
        id = tileId(ot); s.col = -1;
        for (k = 0; k < tiles.length && s.col < 0; k++) { if (tileId(tiles[k]) === id) { s.col = k; } }
        if (s.col < 0) { s.col = clampInt(o.col, 0, tiles.length - 1); }
        s.off = clampInt((o.off || 0) + (s.col - o.col), 0, s.col);
      }
      out.push(s);
      return s;
    }
    if (cont.length) { add('cont', 'Fortsätt titta', tilesOf(cont, 'Fortsätt titta'), 'ok'); }
    for (i = 0; i < defs.length; i++) {
      d = defs[i];
      if (d.key === 'live') { add('live', d.title, liveTiles(), 'ok'); continue; }
      sd = shelfData[d.key];
      if (sd && sd.state === 'fail') { continue; }                          // en rad som inte gick att hämta visas inte
      s = add(d.key, d.title, sd && sd.items ? tilesOf(sd.items, d.title, shelfLoader(d)) : [], sd ? sd.state : 'idle');
      s.def = d;
    }
    v.shelves = out;
    v.sIdx = clampInt(v.sIdx, 0, out.length - 1);
    for (i = 0; i < out.length; i++) { if (out[i].key === curKey) { v.sIdx = i; } }
    if (out[0].key === 'cont' && (!old.length || old[0].key !== 'cont') && atTop) { v.sIdx = 0; }     // ny ”Fortsätt titta” får fokus om man står överst
  }
  function loadShelf(def, force) {
    var sd = shelfData[def.key];
    if (sd && (sd.state === 'load' || (sd.state === 'ok' && !force))) { return; }
    shelfData[def.key] = { items: sd ? sd.items : null, state: sd && sd.items ? 'ok' : 'load', busy: true };
    shelfLoader(def)(function (err, list, src) {
      var had = shelfData[def.key] && shelfData[def.key].items;
      if (list && list.length) { shelfData[def.key] = { items: list, state: 'ok', src: src }; }
      else if (!had) { shelfData[def.key] = { items: null, state: 'fail' }; }
      else { shelfData[def.key].busy = false; }
      if (def.key === 'pop' && list) { homeLists.pop = list; }
      if (def.key === 'latest' && list) { homeLists.latest = list; }
      if (list && list.length && !perf.tiles) { perf.tiles = Math.round(tick()); perf.tilesSrc = /sparad/.test(src || '') ? 'sparad kopia' : 'nätet'; }
      refreshHome();
    }, force, true);
  }
  /* Rader nära fokus hämtas först när bläddringen stannat upp en stund. */
  function shelfWant(v) {
    clearTimeout(shelfTimer);
    shelfTimer = setTimeout(function () {
      var i, s;
      if (cur() !== v || playing) { return; }
      for (i = Math.max(0, v.sIdx - 1); i < v.shelves.length && i <= v.sIdx + 3; i++) {
        s = v.shelves[i];
        if (s.def && s.state === 'idle') { loadShelf(s.def); }
      }
    }, 220);
  }
  function renderBrowse(v) {
    var n, from, to, s, t;
    n = v.shelves.length;
    from = Math.max(0, v.sIdx - 1); to = Math.min(n, v.sIdx + 4);
    sync(bIn, v, 'shelf', from, to, function (node, i) {
      var sh = v.shelves[i], m = sh.tiles.length, a, b;
      setPos(node, 0, i * SHELF_H);
      setCls(node, 'shelf' + (i === v.sIdx && !nav.focus ? ' cur' : ''));
      setTxt(node._title, sh.title + (i === v.sIdx && m > SHELF_VIS ? '   ' + (sh.col + 1) + ' / ' + m : ''));
      setTxt(node._msg, '');
      if (sh.col < sh.off) { sh.off = sh.col; }
      if (sh.col >= sh.off + SHELF_VIS) { sh.off = sh.col - SHELF_VIS + 1; }
      a = Math.max(0, sh.off - 1); b = Math.min(m, sh.off + SHELF_VIS + 2);
      sync(node._in, sh.key, 'tile', a, b, function (tn, j) {             // ägaren är radens nyckel: en uppdaterad rad behåller sina noder (0.5.0 byggde om dem)
        fillTile(tn, j * TILE_W, 0, sh.tiles[j], i === v.sIdx && j === sh.col && !nav.focus, 'home', i === v.sIdx ? 2 : 3 + Math.abs(i - v.sIdx) + (j < sh.off || j >= sh.off + SHELF_VIS ? 3 : 0));
      });
      setShift(node._in, -sh.off * TILE_W, 0);
    });
    setShift(bIn, 0, -v.sIdx * SHELF_H);
    s = v.shelves[v.sIdx]; t = s && s.tiles[s.col];
    if (t && !t.wait) { setHero(t.label, t.item ? itemSub(t.item) : (t.sub || ''), (t.item && t.item.desc) || t.desc || '', t.item ? (isPlayable(t.item) ? 'OK: spela' : 'OK: öppna') : 'OK: välj', t.item ? t.item.img : null); }
    else { setHero(APP_NAME, '', s && s.state !== 'ok' ? 'Hämtar program från SVT…' : '', '', null); }
    shelfWant(v);
  }
  function browseKey(v, k) {
    var s = v.shelves[v.sIdx], t;
    if (!s) { v.dirty = true; return render(v); }               // ska inte kunna hända; render() rättar i så fall tillståndet
    if (k === KEY.LEFT) { if (s.col > 0) { s.col--; } else { return toNav(); } }
    else if (k === KEY.RIGHT) { if (s.col < s.tiles.length - 1) { s.col++; } }
    else if (k === KEY.UP) { if (v.sIdx > 0) { v.sIdx--; } else { return toNav(); } }
    else if (k === KEY.DOWN) { if (v.sIdx < v.shelves.length - 1) { v.sIdx++; } }
    else if (k === KEY.PGDN || k === KEY.FF) { s.col = Math.min(s.tiles.length - 1, s.col + SHELF_VIS); }
    else if (k === KEY.PGUP || k === KEY.RW) { s.col = Math.max(0, s.col - SHELF_VIS); }
    else if (k === KEY.OK) {
      t = s.tiles[s.col];
      if (!t || t.wait) { return kset('ign', 'raden hämtas ännu'); }
      setStatus('');
      return t.action ? t.action() : openItem(t.item, null);
    }
    else { return; }
    kick();
  }
  function viewHome() {
    var v = push({ type: 'browse', title: 'Hem', isHome: true, shelves: null, sIdx: 0 });
    return v;
  }
  function refreshHome() {
    var i;
    for (i = 0; i < stack.length; i++) { if (stack[i].isHome) { stack[i].dirty = true; } }
    if (cur() && cur().isHome && !playing) { render(cur()); }
  }

  /* ---------- Rutnät och listor ---------- */

  function renderGrid(v) {
    var rows = v.rows || [], text = v.tiles === 'text', n = rows.length, ph = text ? TTILE_H : GRID_H, H = 950;
    var visRows = Math.max(1, Math.floor(H / ph)), r0, topRow, from, to;
    v.cols = COLS; v.vis = visRows * COLS;
    if (v.idx >= n) { v.idx = Math.max(0, n - 1); }
    r0 = Math.floor(v.idx / COLS); topRow = Math.floor((v.top || 0) / COLS);
    if (r0 < topRow) { topRow = r0; }
    if (r0 >= topRow + visRows) { topRow = r0 - visRows + 1; }
    v.top = topRow * COLS;
    from = Math.max(0, v.top - COLS); to = Math.min(n, v.top + (visRows + 1) * COLS);
    sync(listIn, v, 'tile', from, to, function (node, i) {
      var r = rows[i];
      fillTile(node, (i % COLS) * TILE_W, Math.floor(i / COLS) * ph, { label: r.label, sub: r.sub, item: r.item, text: text || !r.item }, i === v.idx && !nav.focus, 'list', 3 + Math.abs(Math.floor(i / COLS) - r0));
    });
    setShift(listIn, 0, -topRow * ph);
    setTxt(countEl, n > v.vis ? (v.idx + 1) + ' / ' + n : '');
  }
  /* Rader (inställningar, meddelanden, avsnitt, sökträffar). idxs = vilka rader ur v.rows som visas (eller null = alla). */
  function renderRows(v, idxs, focusPos, pitch, H, thumbs, showFocus, compact) {
    var rows = v.rows || [], n = idxs ? idxs.length : rows.length, vis = Math.max(1, Math.floor(H / pitch)), from, to;
    v.vis = vis;
    if (focusPos < 0) { focusPos = 0; }
    if (focusPos < (v.top || 0)) { v.top = focusPos; }
    if (focusPos >= (v.top || 0) + vis) { v.top = focusPos - vis + 1; }
    if ((v.top || 0) > Math.max(0, n - vis)) { v.top = Math.max(0, n - vis); }
    if (!v.top || v.top < 0) { v.top = 0; }
    from = Math.max(0, v.top - 1); to = Math.min(n, v.top + vis + 1);
    sync(listIn, v, 'row', from, to, function (node, i) {
      var k = idxs ? idxs[i] : i;
      node.setAttribute('data-r', String(k));
      fillRow(node, i * pitch, rows[k], showFocus && i === focusPos && !nav.focus, thumbs, compact);
    });
    setShift(listIn, 0, -v.top * pitch);
    return n;
  }
  function renderList(v) {
    var nk = (v.note || '') + '|' + (v.noteCls || ''), top, H, n;
    if (noteEl._hk !== nk) { noteEl._hk = nk; noteEl._h = v.note ? noteEl.offsetHeight : 0; }      // mäts bara när texten ändrats (mätningen tvingar fram en layout)
    top = 118 + (v.note ? noteEl._h + 18 : 0); H = 1080 - top - 10;
    if (listEl._top !== top) { listEl._top = top; listEl.style.top = top + 'px'; listEl.style.height = (1080 - top) + 'px'; }
    if (v.idx >= v.rows.length) { v.idx = Math.max(0, v.rows.length - 1); }
    n = renderRows(v, null, v.idx, ROW_H, H, false, true);
    setTxt(countEl, n > v.vis ? (v.idx + 1) + ' / ' + n : '');
  }

  /* ---------- Programsida: stor bild, beskrivning, säsongsväljare, avsnitt med bild och förlopp ---------- */

  /* Vilket avsnitt ska ”▶”-knappen spela? Det senast spelade om det inte är färdigsett (Fortsätt), annars första osedda efter det
     i uppspelningsordningen – även in i nästa säsong (Nästa). Inget påbörjat: första avsnittet, för dagliga program det senaste.
     Utgångna avsnitt väljs aldrig. */
  function pickStart(model, path) {
    var s = serOf(path), last = -1, bestT = 0, i, j, p, e, first = -1, latest = -1;
    if (!model || !model.nEp) { return null; }
    for (i = 0; i < model.nEp; i++) {
      p = model.items[i]; e = progOf(p);
      if (e && (e.t || 0) > bestT) { bestT = e.t; last = i; }
      if (!isGone(p)) { if (first < 0) { first = i; } latest = i; }
    }
    if (s && s.last && (s.pt || 0) >= bestT) { j = modelFind(model, s.last); if (j >= 0 && j < model.nEp) { last = j; bestT = s.pt || bestT; } }
    if (last >= 0) {
      p = model.items[last];
      if (!isSeen(p) && !isGone(p)) { return { i: last, mode: 'resume', t: bestT, last: last }; }
      for (j = last + 1; j < model.nEp; j++) { if (!isSeen(model.items[j]) && !isGone(model.items[j])) { return { i: j, mode: 'next', t: bestT, last: last }; } }
      return first < 0 ? null : { i: model.daily ? latest : first, mode: 'done', t: bestT, last: last };
    }
    return first < 0 ? null : { i: model.daily ? latest : first, mode: 'start', t: 0, last: -1 };
  }
  function pickLabel(model, pk) {
    var p = model.items[pk.i];
    if (pk.mode === 'resume') { return '▶ Fortsätt ' + p.code; }
    if (pk.mode === 'next') { return '▶ Nästa: ' + p.code; }
    if (model.daily) { return '▶ Spela senaste'; }
    return (pk.mode === 'done' ? '▶ Se igen från ' : '▶ Spela ') + p.code;
  }
  function newestFirst(v, s) { return !!s && s.kind === 'ep' && (v.ord ? v.ord === 'n' : !!s.daily); }
  function buildSeasons(v) {
    var rows = v.rows || [], map = {}, i, k, secs = v.model ? v.model.secs : null, chips = [], s, idx, multi = 0, firstEp = null;
    for (i = 0; i < rows.length; i++) {
      if (!rows[i].item) { continue; }
      k = rows[i].item.secKey || (isPlayable(rows[i].item) ? 'Avsnitt' : 'Mer');
      if (!map[k]) { map[k] = []; }
      map[k].push(i);
    }
    if (!secs) { secs = []; for (k in map) { if (map.hasOwnProperty(k)) { secs.push({ key: k, name: k, kind: 'ep', daily: false }); } } }
    v.seasons = [];
    v.pick = v.model ? pickStart(v.model, v.path) : null; v._ps = progSeq;
    if (v.pick) { chips.push({ label: pickLabel(v.model, v.pick), play: true }); }
    else if (v.smartId) { chips.push({ label: '▶ Spela', play: true }); }
    for (i = 0; i < secs.length; i++) {
      s = secs[i]; idx = map[s.key];
      if (!idx) { continue; }
      if (s.kind === 'ep') { if (idx.length > 1) { multi++; } if (!firstEp) { firstEp = s; } }
      if (newestFirst(v, s)) { idx = idx.slice().reverse(); }
      v.seasons.push({ name: s.name, key: s.key, kind: s.kind, idx: idx, daily: !!s.daily });
      chips.push({ label: s.name, sea: v.seasons.length - 1 });
    }
    if (multi) { chips.push({ label: newestFirst(v, firstEp) ? 'Ordning: nyast först' : 'Ordning: äldst först', ord: true }); }
    v.chips = chips;
  }
  /* Bygger om flikarna (ny ordning, nytt ”▶”-val) utan att fokus byter avsnitt, säsong eller flik. */
  function reseason(v) {
    var c = v.chips && v.chips[v.chip], id = !c || c.wait ? '' : (c.play ? 'p' : (c.ord ? 'o' : 's:' + (v.seasons[c.sea] ? v.seasons[c.sea].key : ''))),
        seaKey = v.seasons && v.seasons[v.sea || 0] ? v.seasons[v.sea || 0].key : null, i, x;
    buildSeasons(v);
    for (i = 0; i < v.seasons.length; i++) { if (v.seasons[i].key === seaKey) { v.sea = i; } }
    for (i = 0; i < v.chips.length; i++) {
      x = v.chips[i];
      if (id && id === (x.play ? 'p' : (x.ord ? 'o' : 's:' + v.seasons[x.sea].key))) { v.chip = i; }
    }
    v._chipKey = '';
  }
  function seasonOf(v, idx) {
    var i;
    for (i = 0; i < v.seasons.length; i++) { if (v.seasons[i].idx.indexOf(idx) >= 0) { return i; } }
    return 0;
  }
  function setSeason(v, i) {
    var idx = v.seasons[i].idx;
    v.sea = i; v.top = 0;
    v.idx = (v.pick && idx.indexOf(v.pick.i) >= 0) ? v.pick.i : idx[0];          // står man mitt i säsongen hamnar fokus på ”sitt” avsnitt
  }
  /* Minns senast visade säsong och avsnitt för serien – bara när användaren själv har bläddrat (annars gäller avsnittet man tittar på). */
  function rememberShow(v) {
    var s, sea, k;
    if (!v || !v.loaded || !v.model || v.failed || !v.moved || !v.seasons || !v.seasons.length) { return; }
    sea = v.seasons[v.sea || 0];
    if (!sea) { return; }
    k = v.zone === 'eps' && v.rows[v.idx] && v.rows[v.idx].item ? epKey(v.rows[v.idx].item) : '';
    s = serOf(v.path, true);
    if (s.sea === sea.key && (s.k || '') === k) { return; }
    s.sea = sea.key; s.k = k; s.st = now(); s.t = now();
    serSave();
  }
  function renderShow(v) {
    var sea, idxs, pos, r, p, i, n;
    if (!v.seasons) { buildSeasons(v); }
    else if (v._ps !== progSeq && v.model) { reseason(v); }
    if (v.zone === 'eps' && v.seasons.length) { v.sea = seasonOf(v, v.idx); }
    sea = v.seasons[v.sea || 0];
    idxs = sea ? sea.idx : [];
    if (sea && idxs.indexOf(v.idx) < 0) { v.idx = idxs[0]; v.top = 0; }
    pos = idxs.indexOf(v.idx);
    n = v.chips.length;
    if (v.chip >= n) { v.chip = Math.max(0, n - 1); }
    sync(chipsIn, v, 'chip', 0, n, function (node, k) {
      var c = v.chips[k];
      setTxt(node, c.label);
      setCls(node, 'chip' + (c.play ? ' play' : '') + (c.ord ? ' ord' : '') + (c.sea === (v.sea || 0) && !c.play && !c.wait ? ' at' : '') + (v.zone === 'chips' && k === v.chip && !nav.focus ? ' focus' : ''));
    });
    chipScroll(v);
    renderRows(v, idxs, pos, EROW_H, 600, true, v.zone === 'eps');
    r = v.zone === 'eps' ? v.rows[v.idx] : null; p = r && r.item;
    i = v.zone === 'chips' ? v.chips[v.chip] : null;
    setHero(v.title, p ? r.label + (itemSub(p) ? ' · ' + itemSub(p) : '') : (i && i.play && v.pick && v.model ? v.model.items[v.pick.i].lbl : (v.note || '')), (p && p.desc) || v.desc || '',
      i && i.play ? 'OK: spela' : (i && i.ord ? 'OK: byt ordning på avsnitten' : (p ? (isPlayable(p) ? 'OK: spela avsnittet' : 'OK: öppna') : '')), v.img || null);
    setTxt(countEl, '');
    i = idxs.length;
    setTxt($('epCount'), i > v.vis ? (pos + 1) + ' / ' + i : '');
  }
  /* Många säsonger får inte plats på en rad: fliken i fokus rullas in i bild (mäts bara när fliken eller flikarna ändrats). */
  function chipScroll(v) {
    var key = v.chip + '/' + v.chips.length + '/' + (v.chips[0] ? v.chips[0].label : '') + '/' + (v.chips.length ? v.chips[v.chips.length - 1].label : ''), node = chipsIn._m && chipsIn._m[v.chip], x, w, off = v.chipOff || 0, W = 1500;
    if (v._chipKey === key && chipsIn._offOwner === v) { return; }
    v._chipKey = key; chipsIn._offOwner = v;
    if (node) {
      x = node.offsetLeft; w = node.offsetWidth;
      if (x - off < 0) { off = Math.max(0, x - 12); }
      if (x + w - off > W) { off = x + w - W; }
    } else { off = 0; }
    v.chipOff = off;
    setShift(chipsIn, -off, 0);
  }
  function showKey(v, k) {
    var sea = v.seasons && v.seasons[v.sea || 0], idxs = sea ? sea.idx : [], pos = idxs.indexOf(v.idx), c;
    if (v.failed || v.loading) {                             // medan sidan hämtas står fokus på platshållaren ”Hämtar avsnitt…”
      if (k === KEY.LEFT || k === KEY.UP) { return toNav(); }
      if (k === KEY.OK) { kset('ign', 'programmet hämtas ännu'); }
      if (v.loading && (k === KEY.OK || k === KEY.DOWN || k === KEY.RIGHT)) { setStatus('Avsnitten hämtas fortfarande – Tillbaka avbryter'); }     // synligt svar, så att knappen inte verkar död
      return;
    }
    if (v.zone === 'chips') {
      c = v.chips[v.chip];
      if (k === KEY.LEFT) { if (v.chip > 0) { v.chip--; } else { return toNav(); } }
      else if (k === KEY.RIGHT) { if (v.chip < v.chips.length - 1) { v.chip++; } }
      else if (k === KEY.DOWN) { if (idxs.length) { v.zone = 'eps'; } }
      else if (k === KEY.UP) { return toNav(); }
      else if (k === KEY.OK) {
        if (c && c.play) { setStatus(''); return playPick(v); }
        if (c && c.ord) { toggleOrder(v); return kick(); }
        if (idxs.length) { v.zone = 'eps'; }
      }
      else { return; }
      c = v.chips[v.chip];
      if (c && typeof c.sea === 'number' && c.sea !== v.sea && v.zone === 'chips' && v.seasons[c.sea]) { setSeason(v, c.sea); }
      v.moved = true;
      rememberShow(v);
      return kick();
    }
    if (k === KEY.UP) { if (pos > 0) { v.idx = idxs[pos - 1]; } else { v.zone = 'chips'; v.chip = chipOfSeason(v); } }
    else if (k === KEY.DOWN) { if (pos < idxs.length - 1) { v.idx = idxs[pos + 1]; } }
    else if (k === KEY.PGUP || k === KEY.RW) { v.idx = idxs[Math.max(0, pos - (v.vis || 4))]; }
    else if (k === KEY.RIGHT || k === KEY.PGDN || k === KEY.FF) { v.idx = idxs[Math.min(idxs.length - 1, pos + (v.vis || 4))]; }
    else if (k === KEY.LEFT) { return toNav(); }
    else if (k === KEY.OK) { return activate(v); }
    else { return; }
    v.moved = true;
    kick();
  }
  function toggleOrder(v) {
    var i, first = null, s;
    for (i = 0; i < v.seasons.length && !first; i++) { if (v.seasons[i].kind === 'ep') { first = v.seasons[i]; } }
    v.ord = newestFirst(v, first) ? 'o' : 'n';
    s = serOf(v.path, true); s.ord = v.ord; s.t = now(); serSave();
    reseason(v);
    v.top = 0;
    logEvent('info', 'Avsnittsordning för ' + v.path + ': ' + (v.ord === 'n' ? 'nyast först' : 'äldst först'));
  }
  /* ”▶”-fliken: spelar exakt det avsnitt som fliken namnger (v.pick) och ställer fokus på dess rad. */
  function playPick(v) {
    var pk = v.pick, p;
    if (pk && v.rows[pk.i] && v.rows[pk.i].item) {
      p = v.rows[pk.i].item;
      v.idx = pk.i; v.sea = seasonOf(v, pk.i); v.zone = 'eps'; v.moved = false;
      render(v);
      return openItem(p, { v: v });
    }
    if (v.smartId) { return playSvtId(v.smartId, v.title, false, { name: v.title, url: v.path, sub: '', svtId: v.smartId, img: v.img, parent: '', section: '' }); }
    kset('ign', 'inget att spela');
  }
  function chipOfSeason(v) {
    var i;
    for (i = 0; i < v.chips.length; i++) { if (v.chips[i].sea === (v.sea || 0) && !v.chips[i].play) { return i; } }
    return 0;
  }

  /* ---------- Skärmtangentbord för sök ---------- */

  var OSK_ROWS = ['abcdef', 'ghijkl', 'mnopqr', 'stuvwx', 'yzåäö-', '012345'], oskKeys = [], oskBuilt = false;
  function buildOsk() {
    var r, c, line, k, last;
    function key(id, label, cls, r2, c0, c1) {
      var d = el('div', 'key' + (cls ? ' ' + cls : ''), label);
      d._base = d.className;
      d.setAttribute('data-k', id);
      oskKeys.push({ id: id, r: r2, c0: c0, c1: c1, el: d });
      return d;
    }
    for (r = 0; r < OSK_ROWS.length; r++) {
      line = el('div', 'krow');
      for (c = 0; c < 6; c++) { k = OSK_ROWS[r].charAt(c); line.appendChild(key(k, k.toUpperCase(), '', r, c, c)); }
      oskEl.appendChild(line);
    }
    line = el('div', 'krow');
    for (c = 0; c < 4; c++) { k = '6789'.charAt(c); line.appendChild(key(k, k, '', 6, c, c)); }
    line.appendChild(key('space', '␣', '', 6, 4, 4));
    line.appendChild(key('bs', '⌫', '', 6, 5, 5));
    oskEl.appendChild(line);
    last = el('div', 'krow');
    last.appendChild(key('clr', 'Rensa', 'wide', 7, 0, 2));
    last.appendChild(key('go', 'Sök', 'wide go', 7, 3, 5));
    oskEl.appendChild(last);
    oskBuilt = true;
  }
  function oskKeyAt(r, c) {
    var i;
    for (i = 0; i < oskKeys.length; i++) { if (oskKeys[i].r === r && c >= oskKeys[i].c0 && c <= oskKeys[i].c1) { return oskKeys[i]; } }
    return null;
  }
  function renderSearch(v) {
    var i, f = v.zone === 'osk' && !nav.focus ? oskKeyAt(v.kr, v.kc) : null, n;
    if (!oskBuilt) { buildOsk(); }
    for (i = 0; i < oskKeys.length; i++) { setCls(oskKeys[i].el, oskKeys[i].el._base + (oskKeys[i] === f ? ' focus' : '')); }
    setCls(inputEl, v.zone === 'input' && !nav.focus ? 'focus' : '');
    if (inputEl.value !== v.q && document.activeElement !== inputEl) { inputEl.value = v.q; }
    if ((v.zone !== 'input' || nav.focus) && document.activeElement === inputEl) { inputEl.blur(); }
    // På TV:n fokuseras textfältet aldrig av appen (då öppnas systemtangentbordet); i en vanlig webbläsare gör det det.
    if (v.zone === 'input' && !nav.focus && !IS_TV && document.activeElement !== inputEl) { inputEl.focus(); }
    n = renderRows(v, null, v.idx, EROW_H, 840, true, v.zone === 'list');
    setTxt(countEl, n > v.vis ? (v.idx + 1) + ' / ' + n : '');
  }

  /* ---------- Rita aktuell vy ---------- */

  /* Självläkning: före varje omritning rättas fokus så att det alltid pekar på något som finns.
     Tomma listor får en platshållare, index hålls inom gränserna, zoner utan innehåll lämnas. */
  function waitRow() { return { label: '…', sub: 'Hämtar', wait: true, action: null }; }
  function heal(v) {
    var t = v.type || 'list', sh, idxs;
    nav.idx = clampInt(nav.idx, 0, NAV.length - 1);
    if (!v.rows) { v.rows = []; }
    if (t === 'browse') {
      if (!v.shelves || !v.shelves.length || v.dirty) { buildShelves(v); v.dirty = false; }
      v.sIdx = clampInt(v.sIdx, 0, v.shelves.length - 1);
      for (idxs = 0; idxs < v.shelves.length; idxs++) {        // alla rader, inte bara den i fokus (0.5.2): Tillbaka kan hoppa till en annan rad innan nästa omritning
        sh = v.shelves[idxs];
        sh.col = clampInt(sh.col, 0, sh.tiles.length - 1); sh.off = clampInt(sh.off, 0, sh.col);
      }
      return;
    }
    if (t === 'diag') { return; }
    if (t === 'show') {
      if (v.loading) {
        v.zone = 'chips'; v.chip = 0; v.seasons = [];
        v.chips = [{ label: 'Hämtar avsnitt…', wait: true }];
        return;
      }
      if (!v.seasons || !v.chips) { buildSeasons(v); }
      if (!v.chips.length) { v.chips = [{ label: 'Inga avsnitt', wait: true }]; }
      v.sea = clampInt(v.sea, 0, Math.max(0, v.seasons.length - 1));
      v.chip = clampInt(v.chip, 0, v.chips.length - 1);
      idxs = v.seasons[v.sea] ? v.seasons[v.sea].idx : [];
      if (v.zone !== 'eps' || !idxs.length) { v.zone = 'chips'; }
      return;
    }
    if (t === 'search') {
      v.kr = clampInt(v.kr, 0, 7); v.kc = clampInt(v.kc, 0, 5);
      if (v.zone !== 'input' && v.zone !== 'osk' && v.zone !== 'list') { v.zone = 'osk'; }
      if (v.zone === 'list' && !v.rows.length) { v.zone = 'osk'; }       // träfflistan tömdes under fokus
      v.idx = clampInt(v.idx, 0, Math.max(0, v.rows.length - 1));
      return;
    }
    if (!v.rows.length) { v.rows = [v.wait && !v.failed ? waitRow() : row('Tillbaka', '', back)]; }
    v.idx = clampInt(v.idx, 0, v.rows.length - 1);
  }

  var frameBusy = false, frameDirty = false, frameTimer = null;
  function render(v) {
    if (!v || v !== cur()) { return; }
    heal(v);
    frameDirty = false;
    var t = v.type || 'list';
    var nc = v.noteCls || '';
    setCls(mainEl, 't-' + t + (nc.indexOf('big') >= 0 ? ' n-big' : '') + (nc.indexOf('err') >= 0 ? ' n-err' : '') + (v.note && t !== 'show' ? '' : ' n-none') + (t === 'grid' && v.rows[0] && v.rows[0].wait ? ' n-wait' : ''));
    setTxt(headEl, v.title || '');
    setTxt(noteEl, t === 'show' ? '' : (v.note || ''));
    if (!v.isSearch && document.activeElement === inputEl) { inputEl.blur(); }
    renderNav();
    if (t === 'browse') { renderBrowse(v); }
    else if (t === 'grid') { renderGrid(v); }
    else if (t === 'show') { renderShow(v); }
    else if (t === 'search') { renderSearch(v); }
    else if (t === 'diag') { setTxt(countEl, v.count || ''); }
    else { renderList(v); }
    if (t !== 'browse' && t !== 'show') { clearTimeout(heroTimer); }
    imgKick();
  }
  /* Efter en knapptryckning: rita direkt, men högst en gång per bildruta (håller man in en knapp slås tryck ihop).
     Tillståndet ändras alltid direkt – inget tryck kastas. 0.5.1: skulle bildrutan aldrig komma (requestAnimationFrame
     går inte när appen är dold eller webbläsaren är upptagen) släpper en timer spärren, så att ritandet inte kan fastna. */
  function frameEnd() {
    if (!frameBusy) { return; }
    clearTimeout(frameTimer);
    frameBusy = false;
    if (frameDirty) { kick(); }
  }
  function kick() {
    if (frameBusy) { frameDirty = true; return; }
    render(cur());
    frameBusy = true;
    raf(frameEnd);
    frameTimer = setTimeout(frameEnd, 150);
  }
  function push(v) {
    v.idx = v.idx || 0; v.top = 0; v.rows = v.rows || []; v._id = ++viewSeq;
    stack.push(v);
    render(v);
    return v;
  }
  var viewSeq = 0, playTok = 0;
  function back() {
    playTok++;                                               // Tillbaka avbryter en uppspelning som ännu inte hunnit starta
    if (stack.length > 1) { rememberPos(cur()); stack.pop(); setStatus(''); render(cur()); if (cur().isDiag) { renderDiag(cur()); } return; }
    if (nav.at !== 0) { return goRoot(0); }
    if (window.PalmSystem && window.PalmSystem.platformBack) { window.PalmSystem.platformBack(); }
  }
  function setRows(v, rows, note, noteCls) {
    var first = !v.loaded, m, old = v.rows && v.rows[v.idx], id = old && !old.wait ? rowId(old) : '', i, hit = -1;
    v.rows = rows; v.note = note || ''; v.noteCls = noteCls || ''; v.wait = false;
    if (id) { for (i = 0; i < rows.length && hit < 0; i++) { if (rowId(rows[i]) === id) { hit = i; } } }
    if (hit >= 0) { v.idx = hit; }                           // fokus följer med samma titel när listan byts ut
    else { v.idx = clampInt(v.idx, 0, Math.max(0, rows.length - 1)); }
    if (first && v.posKey && !v.failed) {
      v.loaded = true;
      m = posMem[v.posKey];
      if (m && m.i > 0 && m.i < rows.length) { v.idx = m.i; }
    }
    render(v);
  }
  function rowId(r) { return r ? (r.item ? (r.item.url || r.item.svtId || r.label) : 'L:' + r.label) : ''; }
  function failRows(v, text) {
    v.failed = true; v.loading = false; v.type = 'list'; v.idx = 0; v.top = 0;
    setRows(v, [row('Tillbaka', '', back), row('Diagnostik', 'Visa vad som gick fel', viewDiag)], text, 'err');
  }
  function messageView(title, text, cls, extra) {
    return push({ type: 'list', title: title, note: text, noteCls: 'big ' + (cls || ''), rows: [row('Tillbaka', '', back)].concat(extra || []) });
  }

  var drmKnown = {};
  function itemRow(p) {
    var r = row(p.lbl || p.name, p.sub, function (v) { if (v && v.isShow) { v.moved = false; } openItem(p, v && v.isShow ? { v: v } : null); });
    r.item = p;
    return r;
  }
  function itemRows(list) { var out = [], i; for (i = 0; i < list.length; i++) { out.push(itemRow(list[i])); } return out; }

  function openItem(p, ctx) {
    if (p.svtId) { return playSvtId(p.svtId, p.lbl || p.name, false, p, ctx); }
    if (isVideoPath(p.url)) { return playPath(p.url, p.lbl || p.name, p, ctx); }
    viewShow(p.url, p.name, p);
  }

  function playPath(path, name, item, ctx) {
    var tok = ++playTok;
    setStatus('Letar upp videon…');
    resolveSvtId(path, function (err, id, src) {
      if (tok !== playTok) { return; }                       // användaren har gått vidare
      if (err || !id) { setStatus(''); return messageView(name, 'Kunde inte hitta videon.\n' + (err ? err.label : '') + '\n\nSe Diagnostik för detaljer.', 'err'); }
      playLog(path + ' → video-id ' + id + ' (via ' + src + ')');
      playSvtId(id, name, false, item, ctx);
    });
  }

  function listView(title, loader, emptyText) {
    var v = push({ type: 'grid', title: title, note: 'Hämtar…', posKey: 'lista:' + title, wait: true });
    loader(function (err, list, src) {
      if (!list || !list.length) {
        if (v.loaded) { return; }                                       // en sparad kopia visas redan
        return failRows(v, (emptyText || 'Kunde inte hämta listan.') + '\n' + (err ? err.label : ''));
      }
      setRows(v, itemRows(list), '');
      if (v === cur()) { setStatus(list.length + ' titlar · källa: ' + src); }
    });
    return v;
  }

  function viewLive() {
    var rows = [], i;
    for (i = 0; i < LIVE.length; i++) {
      (function (ch) { rows.push(row(ch[0], 'Direkt', function () { playSvtId(ch[1], ch[0], true); })); })(LIVE[i]);
    }
    push({ type: 'grid', title: 'Direkt', rows: rows, tiles: 'text' });
  }

  function letterOf(p) {
    var c = p.name.charAt(0).toUpperCase();
    return /[A-ZÅÄÖ]/.test(c) ? c : '#';
  }
  function viewLetters() {
    var v = push({ type: 'grid', title: 'Program A–Ö', note: 'Hämtar programlistan…', tiles: 'text', wait: true });
    loadPrograms(function (err, list, src) {
      if (err || !list) { return failRows(v, 'Kunde inte hämta programlistan.\n' + (err ? err.label : '')); }
      var letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZÅÄÖ#'.split(''), counts = {}, rows = [], i, c;
      for (i = 0; i < list.length; i++) { c = letterOf(list[i]); counts[c] = (counts[c] || 0) + 1; }
      for (i = 0; i < letters.length; i++) {
        (function (L) {
          if (!counts[L]) { return; }
          rows.push(row(L === '#' ? '0–9 och övrigt' : L, counts[L] + ' program', function () {
            var sub = [], j;
            for (j = 0; j < list.length; j++) { if (letterOf(list[j]) === L) { sub.push(list[j]); } }
            var lv = push({ type: 'grid', title: 'Program på ' + L, posKey: 'bokstav:' + L });
            setRows(lv, itemRows(sub), '');
          }));
        })(letters[i]);
      }
      setRows(v, rows, '');
      if (v === cur()) { setStatus(list.length + ' program · källa: ' + src); }
    }, true);
  }

  function viewGenres() {
    var rows = [], i;
    for (i = 0; i < GENRES.length; i++) {
      (function (g) { rows.push(row(g[0], '', function () { listView(g[0], function (c) { loadGenre(g[1], c); }); })); })(GENRES[i]);
    }
    push({ type: 'grid', title: 'Kategorier', rows: rows, tiles: 'text' });
  }

  function isPlayable(p) { return !!(p && (p.svtId || isVideoPath(p.url))); }
  var lastSeries = null;
  function packNx(model, n) {
    var p = n >= 0 ? model.items[n] : null;
    return p ? [p.svtId || '', (model.title ? model.title + ' – ' : '') + p.lbl, p.url || '', p.img ? p.img.id : 0, p.img ? p.img.changed : 0] : 0;
  }
  /* ”Nästa avsnitt” för Fortsätt titta = samma val som programsidans ▶-flik: första osedda efter det senast spelade.
     Räknas om när ett avsnitt setts klart och varje gång seriens sida hämtas (nya avsnitt kan ha kommit, gamla gått ut). */
  function serRefresh(path, model) {
    var pk = pickStart(model, path), s, p, nx, was, id;
    if (!pk || pk.last < 0) { return; }
    p = model.items[pk.last]; id = p.svtId || '';
    if (!id || !isSeen(p)) { return; }
    s = serOf(path, true);
    nx = pk.mode === 'next' ? packNx(model, pk.i) : 0; was = s.nx;
    if (s.last === id && (isArr(was) ? was[0] + was[2] : String(was)) === (isArr(nx) ? nx[0] + nx[2] : String(nx))) { return; }
    s.last = id; s.nx = nx; s.t = now();
    serSave(); refreshHome();
  }
  function viewShow(path, name, from) {
    var s0 = serOf(path);
    var v = push({ type: 'show', title: name, note: 'Hämtar avsnitt…', loading: true, isShow: true, path: path, posKey: 'program:' + path, zone: 'chips', chip: 0, sea: 0,
                   img: (from && from.img) || null, desc: (from && from.desc) || '', chips: [], seasons: [], ord: (s0 && s0.ord) || '' });
    loadDetails(path, function (err, det, src) {
      var first = !v.loaded, keep, zone, chipId, c, seaKey, i, s, pk, hit;
      if (!det) {
        if (v.loaded) { return; }
        return failRows(v, 'Kunde inte hämta programmet.\n' + (err ? err.label : ''));
      }
      if (v.failed) { return; }
      if (!first && v.model === det) { if (v === cur() && !playing) { setStatus(det.nEp + ' avsnitt · källa: ' + src); } return; }       // oförändrat
      keep = !first && v.rows[v.idx] && v.rows[v.idx].item ? epKey(v.rows[v.idx].item) : ''; zone = v.zone;
      c = !first && v.chips ? v.chips[v.chip] : null;
      chipId = !c || c.wait ? '' : (c.play ? 'p' : (c.ord ? 'o' : 's:' + (v.seasons[c.sea] ? v.seasons[c.sea].key : '')));
      seaKey = !first && v.seasons && v.seasons[v.sea || 0] ? v.seasons[v.sea || 0].key : null;
      v.model = det; v.smartId = det.smartId || null;
      v.rows = itemRows(det.items);
      v.img = det.img || v.img; v.desc = det.desc || v.desc;
      if (det.title && (!v.title || v.title === path)) { v.title = det.title; }
      v.loading = false;
      v.note = det.nEp ? det.nEp + ' avsnitt' + (det.secs.length > 1 ? ' · ' + det.secs.length + ' flikar' : '') : '';
      buildSeasons(v);
      if (!first) {                               // uppdatering av en sparad kopia: samma avsnitt (nyckel), samma säsong, samma flik
        hit = -1;
        for (i = 0; i < v.rows.length && hit < 0; i++) { if (keep && epKey(v.rows[i].item) === keep) { hit = i; } }
        v.zone = zone;
        for (i = 0; i < v.seasons.length; i++) { if (v.seasons[i].key === seaKey) { v.sea = i; } }
        v.sea = clampInt(v.sea, 0, Math.max(0, v.seasons.length - 1));
        if (hit >= 0) { v.idx = hit; if (zone === 'eps') { v.sea = seasonOf(v, hit); } }
        else if (v.seasons[v.sea]) { v.idx = v.seasons[v.sea].idx[0]; }
        if (v.seasons[v.sea] && v.seasons[v.sea].idx.indexOf(v.idx) < 0) { v.idx = v.seasons[v.sea].idx[0]; }
        for (i = 0; i < v.chips.length; i++) { c = v.chips[i]; if (chipId && chipId === (c.play ? 'p' : (c.ord ? 'o' : 's:' + v.seasons[c.sea].key))) { v.chip = i; } }
      } else {
        s = serOf(path); pk = v.pick; hit = -1; v.chip = 0; v.sea = 0; v.idx = 0;
        if (s && s.sea && (s.st || 0) > (pk ? pk.t : 0)) {             // användaren bläddrade här senast (efter senaste uppspelningen): samma säsong och rad
          for (i = 0; i < v.seasons.length; i++) { if (v.seasons[i].key === s.sea) { hit = i; } }
        }
        if (hit >= 0) {
          v.sea = hit; v.idx = v.seasons[hit].idx[0]; v.zone = 'eps';
          for (i = 0; i < v.seasons[hit].idx.length; i++) { if (s.k && epKey(v.rows[v.seasons[hit].idx[i]].item) === s.k) { v.idx = v.seasons[hit].idx[i]; } }
        } else if (pk) { v.idx = pk.i; v.sea = seasonOf(v, pk.i); v.zone = 'eps'; }
        else if (v.seasons.length) { v.idx = v.seasons[0].idx[0]; v.zone = 'eps'; }
        else { v.zone = 'chips'; }
        v.top = 0;
      }
      if (v.zone === 'chips' && !chipId) { v.chip = v.chips.length && v.chips[0].play ? 0 : chipOfSeason(v); }
      v.loaded = true; v.moved = !first && v.moved;
      lastSeries = { path: path, model: det, src: src };
      serRefresh(path, det);
      render(v);
      if (v === cur() && !playing) { setStatus(det.nEp + ' avsnitt · källa: ' + src); }
    });
  }

  /* ----- Sök med skärmtangentbord ----- */

  function recentQueries() { var r = loadJson('sok').q; return isArr(r) ? r : []; }
  function addRecent(q) {
    var r = recentQueries(), out = [q], i;
    for (i = 0; i < r.length && out.length < 6; i++) { if (r[i] !== q) { out.push(r[i]); } }
    saveJson('sok', { q: out });
  }
  var SEARCH_HELP = 'Välj bokstäver med pilarna och OK. Träffarna visas till höger medan du skriver. Du kan också ange ett video-id (t.ex. jXvk2Lx) eller en svtplay.se-adress.';
  function viewSearch() {
    var v = push({ type: 'search', title: 'Sök', isSearch: true, zone: IS_TV ? 'osk' : 'input', kr: 0, kc: 0, q: '', seq: 0, lastQ: null, note: SEARCH_HELP });
    inputEl.value = '';
    inputEl.placeholder = 'Sökord, video-id eller adress';
    recentRows(v);
  }
  function recentRows(v) {
    var r = recentQueries(), rows = [], i;
    for (i = 0; i < r.length; i++) {
      (function (q) { rows.push(row(q, 'Tidigare sökning', function () { setQuery(v, q, true); runSearch(v, true); })); })(r[i]);
    }
    v.rows = rows; v.idx = 0; v.note = SEARCH_HELP; v.noteCls = '';
    render(v);
  }
  function setQuery(v, q, noLive) {
    v.q = q;
    inputEl.value = q;
    clearTimeout(v.liveTimer);
    if (noLive) { return; }
    if (q.replace(/\s/g, '').length >= 2) { v.liveTimer = setTimeout(function () { if (cur() === v) { runSearch(v, false); } }, 700); }
    else if (!q) { v.lastQ = null; v.seq++; recentRows(v); }
  }
  function runSearch(v, submitted) {
    var q = v.q.replace(/^\s+|\s+$/g, ''), seq, direct = [], m;
    clearTimeout(v.liveTimer);
    if (!q) { return; }
    if (q === v.lastQ && !submitted) { return; }
    if (q === v.lastQ && submitted && v.done) { if (v.rows.length) { v.zone = 'list'; v.idx = 0; render(v); } return; }
    v.lastQ = q; v.done = false; seq = ++v.seq;
    m = /svtplay\.se(\/[^\s?#]+)/.exec(q) || /^(\/(?:video|klipp)\/[^\s?#]+)/.exec(q);
    if (m) {
      direct.push(itemRow({ name: 'Öppna ' + m[1], url: m[1], sub: 'Adress', type: '' }));
    } else if (/^[A-Za-z0-9_-]{5,12}$/.test(q) && /[0-9A-Z]/.test(q.slice(1))) {
      direct.push(row('Spela video-id ' + q, 'Direkt via SVT:s video-API', function () { playSvtId(q, 'Video ' + q, false); }));
    }
    v.note = 'Söker efter ”' + q + '”…'; v.noteCls = ''; v.rows = direct; v.idx = 0;
    if (submitted) { v.zone = 'list'; }
    render(v);
    search(q, function (err, list, src) {
      if (seq !== v.seq) { return; }
      var rows = direct.concat(list ? itemRows(list) : []);
      v.done = true;
      if (submitted) { v.zone = rows.length ? 'list' : 'osk'; if (list && list.length) { addRecent(q); } }
      setRows(v, rows, list && list.length ? list.length + ' träffar på ”' + q + '” (källa: ' + src + ')'
        : 'Inga träffar på ”' + q + '”.' + (err ? '\n' + err.label : ''), list && list.length ? '' : 'err');
    });
  }
  function oskPress(v, id) {
    if (id === 'go') { return runSearch(v, true); }
    if (id === 'clr') { return setQuery(v, ''); }
    if (id === 'bs') { return setQuery(v, v.q.slice(0, -1)); }
    setQuery(v, v.q + (id === 'space' ? ' ' : id));
  }
  function searchKey(v, k, e) {
    var typing = document.activeElement === inputEl, n = v.rows.length;
    if (v.zone === 'input') {
      if (k === KEY.OK) { e.preventDefault(); if (typing) { v.q = inputEl.value; inputEl.blur(); } runSearch(v, true); if (v.zone === 'input' && !v.rows.length) { render(v); } return; }
      if (k === KEY.DOWN) { e.preventDefault(); if (typing) { v.q = inputEl.value; } v.zone = 'osk'; v.kr = 0; render(v); return; }
      if (k === KEY.UP) { e.preventDefault(); if (typing) { v.q = inputEl.value; } return toNav(); }
      if (k === KEY.RIGHT && !typing && n) { e.preventDefault(); v.zone = 'list'; render(v); return; }
      if (k === KEY.LEFT && !typing) { e.preventDefault(); return toNav(); }          // på TV:n (inget textfält i fokus) ska vänster inte vara en återvändsgränd
      if (k === KEY.BACKSPACE && !typing) { e.preventDefault(); setQuery(v, v.q.slice(0, -1)); render(v); }
      return;                                    // övriga tangenter går till textfältet
    }
    if (!(k === KEY.OK || k === KEY.UP || k === KEY.DOWN || k === KEY.LEFT || k === KEY.RIGHT || k === KEY.BACKSPACE || k === KEY.PLAY ||
          k === KEY.GREEN || k === KEY.PGUP || k === KEY.PGDN || k === KEY.RW || k === KEY.FF)) { return; }   // t.ex. siffror: hanteras som tecken
    e.preventDefault();
    if (v.zone === 'osk') {
      if (k === KEY.OK) { oskPress(v, oskKeyAt(v.kr, v.kc).id); if (cur() === v) { render(v); } }
      else if (k === KEY.UP) { if (v.kr > 0) { v.kr--; } else { v.zone = 'input'; } kick(); }
      else if (k === KEY.DOWN) { if (v.kr < 7) { v.kr++; } kick(); }
      else if (k === KEY.LEFT) { var kk = oskKeyAt(v.kr, v.kc); if (kk.c0 > 0) { v.kc = kk.c0 - 1; kick(); } else { toNav(); } }
      else if (k === KEY.RIGHT) { var k2 = oskKeyAt(v.kr, v.kc); if (k2.c1 < 5) { v.kc = k2.c1 + 1; } else if (n) { v.zone = 'list'; } kick(); }
      else if (k === KEY.BACKSPACE) { setQuery(v, v.q.slice(0, -1)); render(v); }
      else if (k === KEY.PLAY || k === KEY.GREEN) { runSearch(v, true); }
      return;
    }
    if (k === KEY.LEFT || k === KEY.BACKSPACE) { v.zone = 'osk'; kick(); }
    else if (k === KEY.UP) { if (v.idx > 0) { v.idx--; } else { v.zone = 'input'; } kick(); }
    else if (k === KEY.DOWN) { if (v.idx < n - 1) { v.idx++; kick(); } }
    else if (k === KEY.PGUP || k === KEY.RW) { v.idx = Math.max(0, v.idx - (v.vis || 6)); kick(); }
    else if (k === KEY.RIGHT || k === KEY.PGDN || k === KEY.FF) { v.idx = Math.min(n - 1, v.idx + (v.vis || 6)); kick(); }
    else if (k === KEY.OK) { activate(v); }
  }
  function activate(v) {
    var r = v.rows[v.idx];
    if (r && r.wait) { return kset('ign', 'listan hämtas ännu'); }
    if (r && r.action) { setStatus(''); rememberPos(v); r.action(v, v.idx); }
    else { kset('ign', 'inget att välja'); }
  }

  /* ----- Inställningar (med diagnostik och TV-tester undanstoppade här) ----- */

  var IMG_MODES = [['on', 'på'], ['lists', 'bara i listor'], ['off', 'av']];
  var SETTINGS_NOTE = 'Kopieringsskyddade program spelas med TV:ns egen, licensierade DRM-modul och licens från SVT:s licensserver. Inget skydd kringgås.';
  function viewSettings() {
    var v = push({ type: 'list', title: 'Inställningar', note: SETTINGS_NOTE, isSettings: true });
    function redraw(msg) { setRows(v, build(), msg || SETTINGS_NOTE); }
    function build() {
      var m = imgMode(), mi = 0, i, last = store('drmOk');
      for (i = 0; i < IMG_MODES.length; i++) { if (IMG_MODES[i][0] === m) { mi = i; } }
      return [
        row('Bilder: ' + IMG_MODES[mi][1], 'OK växlar: på / av / bara i listor. ”Bara i listor” hoppar över startsidans omslag och de stora bilderna – snabbast med bilder. ”Av” är allra snabbast.',
          function () { store('imgMode', IMG_MODES[(mi + 1) % IMG_MODES.length][0]); logEvent('info', 'Inställning: bilder ' + IMG_MODES[(mi + 1) % IMG_MODES.length][1]); redraw(); }),
        row('Animationer: ' + (opt('anim', 'on') === 'on' ? 'på' : 'av'), 'Mjuk rullning och förstoring av brickan i fokus. Stäng av om TV:n känns seg.',
          function () { store('anim', opt('anim', 'on') === 'on' ? 'off' : 'on'); applyAnim(); redraw(); }),
        row('Diagnostik', 'Sammanfattning på en skärm (fotografera den) och hela loggen under', viewDiag),
        row('Testa TV:ns DRM-stöd', 'Frågar TV:n vad den kan (EME, Widevine, PlayReady, LG:s DRM-tjänst). Ändrar ingenting.', function () {
          v.note = 'Testar… resultatet visas här och i Diagnostik.'; render(v);
          drmProbe(function (lines) { redraw(lines.join('\n')); });
        }),
        row('Testa TV:ns DASH-spelare utan DRM', 'Spelar ett program UTAN kopieringsskydd som DASH i TV:ns egen spelare.', function () { dashTest('ndash', v, redraw); }),
        row('Testa Shaka/MSE med DASH utan DRM', 'Samma program genom Shaka Player (webbläsarens MSE).', function () { dashTest('shaka', v, redraw); }),
        row('Glöm senast fungerande spelsätt', last ? 'Skyddat: ' + last.split('|').slice(0, 2).join(' / ') + '. OK nollställer, så provas alla sätt i grundordning igen.' : 'Inget sparat för skyddade program ännu.',
          function () { store('drmOk', ''); store('lastOk', ''); redraw('Nollställt.'); }),
        row('Rensa sparade listor', 'Tömmer mellanlagrade programlistor (tittarpositioner behålls).', function () { cacheClear(); redraw('Sparade listor rensade.'); }),
        row('Om', APP_NAME + ' ' + VERSION + ' · inofficiell app för äldre LG webOS-TV', function () {})
      ];
    }
    redraw();
  }

  /* ---------- Diagnostik och startkontroll ---------- */

  var health = { video: '…', list: '…', popular: '…' };
  function healthLine() {
    return 'Video: ' + health.video + ' · Sök/lista: ' + health.list + ' · Populärt: ' + health.popular;
  }
  function showHealth() {
    var s = healthLine(), bad = /fel|blockerad/.test(s);
    startEl.textContent = s;
    setCls(startEl, bad ? 'bad' : '');
  }
  function shortErr(err) {
    if (!err) { return 'fel'; }
    var l = err.label || 'fel';
    return l.indexOf(BLOCKED) >= 0 ? BLOCKED : 'fel';
  }
  /* Startsidans rader hämtas först (parallellt); den stora A–Ö-listan sist och först när ingen trycker på knappar. */
  /* urgent = användaren bad om kontrollen (OK i Diagnostik): då väntar inget på vila.
     0.5.1: A–Ö-svaret hämtas direkt (det kostar inget) men tolkas först när ingen tryckt på 3 s, i små bitar.
     Finns en sparad A–Ö-lista läses den inte in alls förrän den behövs. Spelarbiblioteken laddas efter ytterligare 3 s vila,
     ett i taget. 0.5.0 väntade högst 6 s och körde sedan allt detta även mitt i bläddrandet. */
  function startupCheck(urgent) {
    var left = 3;
    health = { video: 'testar…', list: 'testar…', popular: 'testar…' };
    showHealth();
    function listDone(e3, l3, src3) {
      health.list = l3 ? 'OK via ' + src3 : shortErr(e3);
      showHealth();
      logEvent('info', 'Startkontroll: ' + healthLine());
      logEvent('info', 'Tider: ' + perfLine());
      whenQuiet(QUIET, function () { loadLibs(function () {}, true); }, function () { return libsUrgent; });
    }
    function done() {
      var m;
      if (--left > 0) { return; }
      m = programs || urgent ? null : programsMeta();
      if (m) { return listDone(null, true, String(m.src).replace(' (sparad kopia)', '') + ' (sparad kopia)'); }
      loadPrograms(listDone, urgent);
    }
    loadSelection('popular_start', function (e2, list, src, stale) {
      if (list) { shelfData.pop = { items: list, state: 'ok', src: src }; homeLists.pop = list; if (!perf.tiles) { perf.tiles = Math.round(tick()); perf.tilesSrc = stale ? 'sparad kopia' : 'nätet'; } refreshHome(); }
      if (stale) { return; }
      health.popular = list ? 'OK via ' + src : shortErr(e2);
      if (!list && !(shelfData.pop && shelfData.pop.items)) { shelfData.pop = { items: null, state: 'fail' }; refreshHome(); }
      showHealth(); done();
    }, true, true);
    loadSelection('latest_start', function (e4, l4, src, stale) {
      if (l4) { shelfData.latest = { items: l4, state: 'ok', src: src }; homeLists.latest = l4; refreshHome(); }
      if (stale) { return; }
      if (!l4 && !(shelfData.latest && shelfData.latest.items)) { shelfData.latest = { items: null, state: 'fail' }; refreshHome(); }
      done();
    }, true, true);
    getJson(VIDEO_APIS[0] + 'ch-svt1', 'start: video', function (err, j, status) {
      health.video = (j && j.videoReferences) ? 'OK' : (status ? 'fel (HTTP ' + status + ')' : BLOCKED);
      showHealth(); done();
    });
  }
  function emeKind() {
    /* TV:ns EGEN EME, avläst vid start. */
    return nativeEme() + (!NATIVE_EME.std && navigator.requestMediaKeySystemAccess ? ' + Shakas anpassning till standard-EME' : '');
  }

  /* Sammanfattningen byggs av det som loggas: varje viktig rad fångas här när den skrivs. */
  var sum = { ks: {}, mpd: '', enc: '', chosen: '', licReq: 0, licRes: 0, licFrom: '', licLast: '', dash: {}, fail: '', failT: '', played: '', probe: [] };
  var KS_SHORT = { 'com.widevine.alpha': 'Widevine', 'com.microsoft.playready': 'PlayReady', 'org.w3.clearkey': 'ClearKey' };
  function sumFeed(text, t) {
    var m, s = text.indexOf('DRM: ') === 0 ? text.slice(5) : text;
    if ((m = /^nyckelsystem (\S+): (.*)$/.exec(s))) {
      sum.ks[m[1]] = m[2].replace(/TV:ns egen EME \([^)]*\) canPlayType → /, 'egen EME: ').replace(/prefixad EME \(webkitGenerateKeyRequest\) finns inte/, 'egen prefixad EME saknas')
        .replace(/requestMediaKeySystemAccess( \(via Shakas anpassning\))? → /, 'rMKSA$1: ').replace(/requestMediaKeySystemAccess finns inte/, 'rMKSA saknas');
    }
    else if ((m = /^test: EME (\S+): (.*)$/.exec(s))) { sum.ks[m[1]] = 'rMKSA: ' + m[2]; }
    else if ((m = /^test: TV:ns egen EME, canPlayType med (\S+): (.*)$/.exec(s))) { sum.ks[m[1]] = 'egen EME: "' + m[2] + '"' + (sum.ks[m[1]] && sum.ks[m[1]].indexOf('rMKSA') === 0 ? ' · ' + sum.ks[m[1]] : ''); }
    else if (/^test: (LG DRM-tjänst|Nyckelsystem enligt Shaka)/.test(s)) { sum.probe.push(s.slice(6)); if (sum.probe.length > 2) { sum.probe.shift(); } }
    else if (s.indexOf('experiment startar') === 0 || s.indexOf('skyddad titel:') === 0) { sum.mpd = ''; sum.enc = ''; sum.chosen = ''; sum.licReq = 0; sum.licRes = 0; sum.licFrom = ''; sum.licLast = ''; }
    else if ((m = /^MPD: krypteringsschema enligt manifestet \(value\): (.*)$/.exec(s))) { sum.mpd = m[1].replace('skyddssystem appen kan mappa', 'kan mappas').replace('system TV:n saknar/okända', 'okända'); }
    else if (/^MPD: inga ContentProtection-element/.test(s)) { sum.mpd = 'inga ContentProtection-element (ingen kryptering angiven)'; }
    else if ((m = /^MPD: kunde inte hämtas av appen \(([^)]*)\)/.exec(s))) { sum.mpd = 'manifestet kunde inte hämtas av appen (' + m[1] + ')'; }
    else if ((m = /^KRYPTERING: (.*)$/.exec(s))) { sum.enc = m[1]; }
    else if ((m = /TV:n valde nyckelsystem (\S+)/.exec(s))) { sum.chosen = m[1]; }
    else if ((m = /använder den som strömmen själv anger \(([^)]*)\)/.exec(s))) { sum.licFrom = m[1]; }
    else if (/^licensuppgifter för /.test(s) && s.indexOf('ingen licensadress hittades') < 0) { sum.licFrom = 'SVT:s JSON'; }
    else if (/^licensfråga skickas/.test(s)) { sum.licReq++; sum.licLast = t + ' fråga skickad'; }
    else if (/^licenssvar mottaget/.test(s)) { sum.licRes++; sum.licLast = t + ' svar OK (2xx)'; }
    else if ((m = /licensservern svarade HTTP (\d+)/.exec(s))) { sum.licLast = t + ' servern svarade HTTP ' + m[1] + ' (nej)'; }
    else if (/licensservern kunde inte nås/.test(s)) { sum.licLast = t + ' servern kunde inte nås'; }
    else if ((m = /^DASH-TEST RESULTAT: (JA|NEJ) – (TV:ns egen spelare|Shaka\/MSE)/.exec(s))) { sum.dash[m[2]] = m[1] + ' (' + t + ')'; }
    if (/Misslyckades/.test(s) || /^FEL i appen/.test(s)) { sum.fail = s; sum.failT = t; }
    if ((m = /^Spelar (.*)$/.exec(s))) { sum.played = m[1] + ' (' + t + ')'; }
  }
  /* Diagnostik för serier: vad SVT:s svar innehöll och vad appen gjorde av det. */
  function secShort(name) { var m = /^s[äa]song\s+(\d+)$/i.exec(name); return m ? 'S' + m[1] : (name.length > 18 ? name.slice(0, 17) + '…' : name); }
  function seriesText(path, model, max) {
    var ep = [], other = [], i, s, inf = model.info, nSea = 0;
    for (i = 0; i < model.secs.length; i++) {
      s = model.secs[i];
      if (s.kind === 'ep') { nSea++; ep.push(secShort(s.name) + ' ' + s.n); } else { other.push(secShort(s.name) + ' ' + s.n); }
    }
    if (max && ep.length > max) { ep = ep.slice(0, max).concat(['… (+' + (ep.length - max) + ')']); }
    return (model.title || '?') + ' (' + path + ') · källa: ' + (inf.src || '?') + ', ' + (inf.q || '?') + ' · ' + nSea + (nSea === 1 ? ' säsong' : ' säsonger') + ', ' + model.nEp + ' avsnitt' + (model.daily ? ' (dagligt, datumordning)' : '') +
      (ep.length ? ': ' + ep.join(', ') : '') + (other.length ? ' · övrigt: ' + other.join(', ') : '') + (inf.dropped.length ? ' · dubblettlistor: ' + inf.dropped.join(', ').slice(0, max ? 60 : 400) : '') +
      (inf.supp ? ' · ' + inf.supp + (inf.why0 ? ' pga ' + inf.why0.slice(0, max ? 50 : 300) : '') : '') + (inf.incomplete ? ' · KAN VARA OFULLSTÄNDIG: ' + inf.why.slice(0, max ? 70 : 400) : '');
  }
  function seriesLine() {
    var l = lastSeries, v = cur(), i;
    for (i = stack.length - 1; i >= 0; i--) { if (stack[i].isShow && stack[i].model) { l = { path: stack[i].path, model: stack[i].model }; break; } }
    return l ? seriesText(l.path, l.model, 14) : 'ingen serie öppnad än (öppna en serie och gå sedan hit)';
  }
  function seriesLog(path, model) {
    var i, u, a = [];
    for (i = 0; i < model.info.units.length; i++) { u = model.info.units[i]; a.push((u.name || '–') + ' [id ' + (u.id || '–') + ', typ ' + (u.type || '–') + ' → ' + u.kind + '] ' + u.n + '/' + u.got + (u.total ? ' av ' + u.total : '') + (u.more ? ' (fler finns)' : '')); }
    logEvent('info', 'Serie: ' + seriesText(path, model, 0) + ' · avdelningar i svaret: ' + (a.join('; ') || 'inga'));
  }
  function sumLines() {
    var ms2 = window.MediaSource || window.WebKitMediaSource, ua = navigator.userAgent, m = /(Web0S|webOS)[^)]*\)?/.exec(ua), c = /Chrom(?:e|ium)\/([\d.]+)/.exec(ua), L = [], k, ks = [], d;
    function add(label, val, cls) { L.push({ k: label, v: val, c: cls || '' }); }
    add('App', APP_NAME + ' ' + VERSION + ' · ' + (m ? 'webOS' : 'inte webOS') + (c ? ' · Chromium ' + c[1] : '') + ' · ' + stamp());
    add('Start', healthLine(), /fel|blockerad/.test(healthLine()) ? 'bad' : 'hl');
    add('Tider', perfLine());
    add('Knappar', keyLine(), kstat.slow || kstat.healed || kstat.stuck || kstat.why['fokus flyttade inte'] ? 'bad' : '');
    add('Tunga jobb', keyLine(true), stuckLog.length > 2 ? 'bad' : '');
    add('Serie', seriesLine());
    add('Bilder', IMG_MODES[imgMode() === 'on' ? 0 : (imgMode() === 'lists' ? 1 : 2)][1] + ' · storlek ' + (imgSmall.off ? 'medium/480 (320 nekas av servern)' : 'wide/320') +
      ' · hämtade ' + perf.imgOk + ', fel ' + perf.imgFail + ', avbrutna/överhoppade ' + perf.imgSkip + ' · högst ' + IMG_MAX + ' åt gången');
    add('Spelare', 'MediaSource ' + (ms2 ? 'ja' : 'nej') + (ms2 && ms2.isTypeSupported ? ', H.264 ' + (ms2.isTypeSupported('video/mp4; codecs="avc1.64001f,mp4a.40.2"') ? 'ja' : 'nej') : '') +
      ' · TV-spelare HLS: ' + (video.canPlayType('application/vnd.apple.mpegurl') || 'okänt') + ' · hls.js: ' + (window.Hls && window.Hls.isSupported() ? 'ja' : (libsDone ? 'nej' : 'laddas vid behov')) +
      ' · Shaka: ' + (window.shaka && window.shaka.Player ? window.shaka.Player.version : 'inte laddad än'));
    add('EME', emeKind() + ' · LG DRM-tjänst (Luna): ' + (lunaAvailable() ? 'brygga finns' : 'saknas') + (sum.probe.length ? ' · ' + sum.probe.join(' · ') : ''));
    for (k in sum.ks) { if (sum.ks.hasOwnProperty(k)) { ks.push(k); } }
    ks.sort();
    if (!ks.length) { add('Nyckelsystem', 'inte provade än (spela en skyddad titel eller kör ”Testa TV:ns DRM-stöd”)'); }
    for (k = 0; k < ks.length && k < 4; k++) { add(KS_SHORT[ks[k]] || ks[k], sum.ks[ks[k]]); }
    add('Manifestets skydd', sum.mpd || '–');
    add('KRYPTERING', sum.enc || '–');
    add('Licens', (sum.chosen ? 'valt nyckelsystem ' + sum.chosen + ' · ' : '') + (sum.licFrom ? 'adress från ' + sum.licFrom + ' · ' : '') + sum.licReq + ' frågor skickade, ' + sum.licRes + ' svar' + (sum.licLast ? ' · senast: ' + sum.licLast : ''));
    d = store('drmOk');
    add('Senast spelat', (sum.played || '–') + (d ? ' · sparat sätt för skyddat: ' + d.split('|').slice(0, 2).join(' / ') : ''));
    add('DASH-test', 'TV:ns egen spelare: ' + (sum.dash['TV:ns egen spelare'] || 'inte kört') + ' · Shaka/MSE: ' + (sum.dash['Shaka/MSE'] || 'inte kört'));
    add('Senaste fel', sum.fail ? sum.failT + ' ' + sum.fail.slice(0, 330) : 'inget', sum.fail ? 'bad' : '');
    return L;
  }
  var DIAG_H = 950, diagTimer = null, sumEl = $('sum'), logEl = $('log'), textIn = $('textIn');
  function diagScroll(v, y) {
    var max = Math.max(0, textIn.offsetHeight - DIAG_H), page;
    y = Math.max(0, Math.min(max, y));
    v.scroll = y;
    textEl.scrollTop = y;
    /* Skulle TV:ns webbläsare inte flytta en överflödesdold ruta med scrollTop görs flytten med transform i stället. */
    if (Math.abs(textEl.scrollTop - y) > 2) { setShift(textIn, 0, -(y - textEl.scrollTop)); } else { setShift(textIn, 0, 0); }
    page = y === 0 ? 'Sammanfattning' : (y <= sumEl.offsetHeight ? 'Logg, början' : 'Logg ' + Math.round(100 * y / (max || 1)) + ' %') + (y >= max ? ' (slut)' : '');
    v.count = page + '  ·  ▼▲ bläddrar · ◀▶ hel sida' + (v.pending ? '  ·  +' + v.pending + ' nya rader (▲ till toppen visar dem)' : '');
    setTxt(countEl, v.count);
  }
  function renderDiag(v) {
    if (v !== cur()) { return; }
    var L = sumLines(), i, e, d, frag = document.createDocumentFragment(), bad;
    sumEl.innerHTML = '';
    for (i = 0; i < L.length; i++) {
      d = el('div', 'sl ' + L[i].c + (L[i].v.length > 300 ? ' sm' : ''));
      d.appendChild(el('span', 'sk', L[i].k));
      d.appendChild(document.createTextNode(L[i].v));
      sumEl.appendChild(d);
    }
    sumEl.appendChild(el('div', 'sl dim', 'OK: kör startkontrollen igen · ▼: hela loggen (senaste först) · status 0 visas som ”' + BLOCKED + '”'));
    logEl.innerHTML = '';
    frag.appendChild(el('div', 'kl play', 'KNAPPLOGG – de senaste ' + Math.min(klog.length, 40) + ' av ' + kstat.n + ' tryck (senaste först)' + (kstat.cursor ? ' · pekaren har visats ' + kstat.cursor + ' ggr' : '')));
    for (i = klog.length - 1; i >= 0 && i >= klog.length - 40; i--) {
      frag.appendChild(el('div', 'kl' + (klog[i].r === 'ign' || klog[i].ms + klog[i].pre > 200 ? ' bad' : ''), keyText(klog[i])));
    }
    frag.appendChild(el('div', 'kl play', 'HÄNDELSELOGG (senaste först)'));
    for (i = events.length - 1; i >= 0; i--) {
      e = events[i];
      bad = e.text.indexOf('FEL') >= 0 || e.text.indexOf('Misslyckades') >= 0;
      frag.appendChild(el('div', 'dl ' + e.kind + (bad ? ' bad' : ''), e.t + ' ' + e.text + (e.url ? '\n    ' + pretty(e.url) : '')));
    }
    logEl.appendChild(frag);
    v.pending = 0;
    perf.blockNow = 0;
    diagScroll(v, v.scroll || 0);
  }
  function diagEvent(v) {
    if (v.scroll > 0) { v.pending = (v.pending || 0) + 1; return; }      // loggen ritas inte om under fötterna på den som bläddrar
    if (diagTimer) { return; }
    diagTimer = setTimeout(function () { diagTimer = null; if (cur() === v && !v.scroll) { renderDiag(v); } }, 400);
  }
  function diagKey(v, k) {
    var y = v.scroll || 0, line = 26, half = Math.floor(DIAG_H / 2 / line) * line, full = Math.floor((DIAG_H - 2 * line) / line) * line, sh = sumEl.offsetHeight;
    if (k === KEY.DOWN) { diagScroll(v, y < sh ? sh : y + half); }
    else if (k === KEY.UP) { y = y <= sh ? 0 : Math.max(sh, y - half); if (y === 0 && v.pending) { v.scroll = 0; return renderDiag(v); } diagScroll(v, y); }
    else if (k === KEY.RIGHT || k === KEY.PGDN || k === KEY.FF) { diagScroll(v, y < sh ? sh : y + full); }
    else if (k === KEY.LEFT || k === KEY.PGUP || k === KEY.RW) { y = y <= sh ? 0 : Math.max(sh, y - full); if (y === 0 && v.pending) { v.scroll = 0; return renderDiag(v); } diagScroll(v, y); }
    else if (k === KEY.OK) { v.scroll = 0; programs = null; prefer = {}; cacheClear(); startupCheck(true); renderDiag(v); }
    else if (k === KEY.BACKSPACE) { back(); }
  }
  function viewDiag() {
    var v = push({ type: 'diag', title: 'Diagnostik – ' + APP_NAME, isDiag: true, scroll: 0 });
    renderDiag(v);
  }


  /* ---------- Uppspelning ---------- */

  var hls = null, shakaP = null, osdTimer = null, startTimer = null, attempt = null, subTimer = null,
      barTimer = null, saveTimer = null, nextTimer = null;
  var subs = { tracks: [], cur: -1, cues: [], last: '' };
  var seek = { target: null, timer: null, n: 0, dir: 0 };
  var luna = { clientId: null, sub: null, msgIds: [] };
  var osdBar = $('osdBar'), osdFill = $('osdFill'), osdMark = $('osdMark'), osdCur = $('osdCur'), osdDur = $('osdDur'),
      osdHelp = $('osdHelp'), nextBox = $('nextBox');
  var HELP_VOD = 'OK: paus/spela · ◀ ▶: spola (håll in för snabbare) · ▲ ▼: textning · Röd: från början · Tillbaka: stäng';
  var HELP_LIVE = 'OK: paus/spela · ▲ ▼: textning · Tillbaka: stäng';

  function isHlsRef(r) {
    var f = String(r.format || r.playerType || '').toLowerCase(), u = String(r.url || '');
    if (/dash|drm|widevine|playready|fairplay/.test(f)) { return false; }
    if (r.keySystem || r.licenseUrl || r.drm) { return false; }
    return u.indexOf('.m3u8') >= 0 || f.indexOf('hls') === 0;
  }
  function rankRef(r) {
    var f = String(r.format || '').toLowerCase(), s = 0;
    if (f.indexOf('hevc') >= 0 || f.indexOf('h265') >= 0 || f.indexOf('av1') >= 0) { s -= 10; }
    if (f.indexOf('-ts') >= 0 || f.indexOf('ts-') >= 0 || f === 'hls') { s += 3; }
    if (f.indexOf('avc') >= 0) { s += 2; }
    if (f.indexOf('cmaf') >= 0) { s -= 1; }
    if (f.indexOf('full') >= 0) { s -= 1; }
    if (f.indexOf('lb') >= 0 || f.indexOf('vtt') >= 0) { s -= 2; }
    return s;
  }

  function fetchVideoJson(svtId, cb, n) {
    n = n || 0;
    getJson(VIDEO_APIS[n] + encodeURIComponent(svtId), 'video-API' + (n ? ' reserv ' + n : ''), function (err, j, status) {
      if (j && (j.videoReferences || j.rights)) { return cb(null, j); }
      if (n + 1 < VIDEO_APIS.length) { return fetchVideoJson(svtId, cb, n + 1); }
      cb(err || { label: 'tomt svar' }, null, status);
    });
  }

  function subRefsOf(j) {
    var sr = j.subtitleReferences || (j.subtitles && j.subtitles.subtitleReferences) || j.subtitles || [];
    return isArr(sr) ? sr : [];
  }
  function metaFor(svtId, name, item, ctx) {
    var show = (ctx && ctx.v && ctx.v.title) || (item && item.parent) || '';
    return { id: svtId, name: (show && show !== name ? show + ' – ' : '') + name, url: (item && item.url) || '',
             img: (item && item.img) || (ctx && ctx.v && ctx.v.img) || null,
             sp: (ctx && ctx.v && ctx.v.isShow && !isVideoPath(ctx.v.path) && ctx.v.path) || (item && item.showPath) || showPathOf(item && item.url),
             show: show, sn: (item && item.sn) || 0, en: item && typeof item.en === 'number' ? item.en : null };   // XBOX: för engelsk textning
  }

  function playSvtId(svtId, name, live, item, ctx) {
    var tok = ++playTok;
    if (window.XBOX) { window.XBOX.channel = live ? svtId : null; }   // XBOX: kanal för engelsk direkttextning
    setStatus('Hämtar videoinfo…');
    loadLibs(function () {});                   // hinner oftast klart medan video-API:t svarar
    fetchVideoJson(svtId, function (err, j, status) {
      if (!libsDone) { return loadLibs(function () { gotJson(err, j, status); }); }
      gotJson(err, j, status);
    });
    function gotJson(err, j, status) {
      if (tok !== playTok) { playLog('Avbrutet: ”' + name + '” startas inte – användaren gick vidare innan videon hann börja'); return; }
      setStatus('');
      if (err || !j) {
        playLog('Misslyckades: video-API för ' + svtId + ': ' + (err ? err.label : 'tomt svar'));
        return messageView(name, 'Kunde inte hämta videon från SVT (' + (err ? err.label : 'tomt svar') + ').\nProgrammet kan ha tagits bort.\n\nSe Diagnostik för detaljer.', 'err');
      }
      var drm = j.rights ? j.rights.drmCopyProtection : undefined;
      var meta = live ? null : metaFor(svtId, name, item, ctx);
      if (drm !== false) {
        if (item && item.sub !== undefined) { drmKnown[item.url || svtId] = true; if (item.sub.indexOf('kopieringsskyddat') < 0) { item.sub = 'kopieringsskyddat' + (item.sub ? ' · ' + item.sub : ''); } markRows(item); }
        if (drm === true) {          // skyddat: TV:ns egen DRM-modul, licens från den server SVT anger
          return drmExperiment(svtId, name, j, live || !!j.live, meta, ctx);
        }
        playLog(svtId + ': uppgift om kopieringsskydd saknas – spelas inte');
        return messageView(name, 'SVT anger inte om programmet är kopieringsskyddat, så det spelas inte.', 'err');
      }
      var all = j.videoReferences || [], fmts = [], refs = [], i;
      for (i = 0; i < all.length; i++) { fmts.push(all[i].format); if (isHlsRef(all[i])) { refs.push(all[i]); } }
      playLog(svtId + ' format: ' + fmts.join(', ') + ' · DRM: nej');
      refs.sort(function (a, b) { return rankRef(b) - rankRef(a); });
      if (!refs.length) {
        return messageView(name, 'Hittade inget HLS-format som TV:n kan spela.\nFormat från SVT: ' + (fmts.join(', ') || 'inga'), 'err');
      }
      var plan = [], last = store('lastOk'), hasHlsJs = !!(window.Hls && window.Hls.isSupported && window.Hls.isSupported());
      for (i = 0; i < refs.length; i++) {
        plan.push({ ref: refs[i], mode: 'native' });
        if (hasHlsJs) { plan.push({ ref: refs[i], mode: 'hlsjs' }); }
      }
      if (last) {   // det som fungerade senast provas först
        plan.sort(function (a, b) {
          var ka = (a.ref.format + '|' + a.mode) === last ? 0 : 1, kb = (b.ref.format + '|' + b.mode) === last ? 0 : 1;
          return ka - kb;
        });
      }
      if (window.XBOX && (live || j.live) && hasHlsJs) {   // XBOX: hls.js ger bildens klocktid, som den engelska direkttextningen behöver
        plan.sort(function (a, b) { return (a.mode === 'hlsjs' ? 0 : 1) - (b.mode === 'hlsjs' ? 0 : 1); });
      }
      startPlayback(plan, name, live || !!j.live, subRefsOf(j), meta, ctx, false);
    }
  }
  function markRows(item) {
    var v = cur(), i;
    if (!v || !v.rows) { return; }
    for (i = 0; i < v.rows.length; i++) { if (v.rows[i].item === item) { v.rows[i].sub = item.sub; } }
  }

  function resolveRef(ref, cb) {
    if (!ref.resolve) { return cb(null, ref.url); }
    getJson(ref.resolve, 'resolve ' + ref.format, function (err, j) {
      if (j && j.location) { return cb(null, j.location); }
      if (ref.url) { return cb(null, ref.url); }
      cb(err || { label: 'resolve misslyckades' });
    });
  }

  function startPlayback(plan, name, live, subRefs, meta, ctx, isDrm, test) {
    var e = meta && prog[meta.id];
    clearTimeout(imgTimer); clearTimeout(pfTimer); clearTimeout(shelfTimer);
    playerEl.className = '';
    playing = true;
    osdTitle.textContent = meta ? meta.name : name;
    osdHelp.textContent = live ? HELP_LIVE : HELP_VOD;
    nextBox.className = 'hidden';
    attempt = { plan: plan, idx: -1, name: name, live: live, errors: [], meta: meta, ctx: ctx || null, drm: !!isDrm, test: test || '', started: false,
                resume: (e && !e.f && e.p > 5) ? Math.max(0, e.p - 3) : 0, next: null };
    seek.target = null; seek.n = 0;
    setupSubs(subRefs, attempt);
    clearInterval(barTimer); barTimer = setInterval(updateBar, 500);
    clearInterval(saveTimer); saveTimer = setInterval(saveProgress, 10000);
    updateBar();
    nextAttempt();
  }

  function saveProgress() {
    var a = attempt, d, p, e, fin;
    if (!a || a.live || !a.meta || !a.started) { return; }
    d = video.duration; p = video.currentTime;
    if (!isFinite(d) || d <= 0 || !isFinite(p)) { return; }
    e = prog[a.meta.id];
    if (p < 5 && !e) { return; }
    prog[a.meta.id] = { p: Math.floor(p), d: Math.floor(d), t: now(), n: a.meta.name, u: a.meta.url, i: a.meta.img, sp: a.meta.sp };
    fin = video.ended || d - p < Math.max(15, d * 0.04);
    if (fin) { prog[a.meta.id].f = 1; markSeen(a.meta.id); }
    pruneMap(prog, 40, 't');
    saveJson('prog', prog, 'soon');
    progSeq++;
    serNote(a, fin);
  }
  /* Seriens minne: senast spelade avsnitt och – när det setts klart – vilket som är nästa (för ”Fortsätt titta”). */
  function serNote(a, fin) {
    var sp = a.meta.sp, id = a.meta.id, s, ch = false;
    if (!sp) { return; }
    s = serOf(sp, true);
    if (s.last !== id) { s.last = id; s.nx = null; ch = true; }
    if (!fin && s.nx) { s.nx = null; ch = true; a.nxAsked = false; }
    if (fin && !a.nxAsked) {
      a.nxAsked = true; ch = true;
      findNext(a, function (nx, why, model) {
        var s2 = serOf(sp, true);
        if (s2.last !== id) { return; }
        if (model && modelFind(model, id) >= 0) { s2.last = ''; serRefresh(sp, model); s2.last = id; }          // samma val som programsidans ▶-flik
        else { s2.nx = 0; }
        serSave(); refreshHome();
      });
    }
    if (ch) { s.pt = now(); s.t = now(); serSave(); }
  }

  function lunaRelease() {
    if (luna.sub) { try { luna.sub.cancel(); } catch (e) {} luna.sub = null; }
    if (luna.clientId) {
      var id = luna.clientId;
      luna.clientId = null;
      lunaCall('unload', { clientId: id }, function (r) { playLog('DRM/Luna: unload ' + (r && r.returnValue !== false ? 'OK' : 'misslyckades' + lunaErr(r))); });
    }
    luna.msgIds = [];
  }
  /* Stoppar allt. Shaka river sin MediaSource asynkront, så nästa försök väntar på cb. */
  function stopVideo(cb) {
    var p = shakaP, done = false, t;
    function fin() { if (!done) { done = true; clearTimeout(t); if (cb) { cb(); } } }
    clearTimeout(startTimer);
    watchStop();
    if (hls) { try { hls.destroy(); } catch (e) {} hls = null; }
    video.onerror = null; video.onplaying = null; video.onended = null;
    lunaRelease();
    try { video.pause(); } catch (e2) {}
    while (video.firstChild) { video.removeChild(video.firstChild); }
    if (p) {
      shakaP = null;
      t = setTimeout(fin, 3000);
      try { p.destroy().then(fin, fin); } catch (e4) { fin(); }
      return;
    }
    video.removeAttribute('src');
    try { video.load(); } catch (e3) {}
    fin();
  }

  function stepLabel(step) {
    var m = { 'native': 'TV-spelare', hlsjs: 'hls.js', shaka: step.ref && attempt && attempt.test ? 'Shaka/MSE (utan DRM)' : 'Shaka (EME)', ndash: 'TV-spelare DASH (utan DRM)', luna: 'TV:ns DRM-tjänst (PlayReady) ' + (step.variant ? 'B' : 'A') };
    return step.ref.format + ' / ' + m[step.mode];
  }

  function nextAttempt() {
    var a = attempt;
    if (!a) { return; }
    stopVideo(function () {
      if (attempt !== a) { return; }
      a.idx++;
      if (a.idx >= a.plan.length) {
        showOsd((a.drm ? 'TV:n kunde inte spela det kopieringsskyddade programmet.\n' : 'Kunde inte spela upp.\n') + a.errors.slice(-6).join('\n') + '\n\nTryck Tillbaka och öppna Diagnostik för detaljer.', true);
        playLog('Misslyckades: alla ' + a.plan.length + ' försök för ”' + a.name + '”');
        if (a.test) {
          playLog('DASH-TEST RESULTAT: NEJ – ' + a.test + ' kunde INTE spela SVT:s DASH ens utan kopieringsskydd (' + a.errors.slice(-1)[0] + '). ' +
            (a.plan[0].mode === 'ndash' ? 'Då kan TV:ns egen spelare inte heller spela skyddad DASH; kvar finns bara Shaka/EME.' : 'Då är det DASH/MSE i sig som inte fungerar här, inte kopieringsskyddet.'));
        }
        return;
      }
      var step = a.plan[a.idx], label = stepLabel(step);
      showOsd('Startar… (' + (a.idx + 1) + '/' + a.plan.length + ': ' + label + ')', true);
      resolveRef(step.ref, function (err, url) {
        if (attempt !== a) { return; }
        var run = { failed: false, started: false, url: url };
        run.fail = function (why, final) {
          if (run.failed || attempt !== a) { return; }
          run.failed = true;
          a.errors.push(label + ': ' + why);
          logEvent('play', 'Misslyckades ' + label + ': ' + why, url);
          if (final) { return drmStop(a, final); }
          if (run.started) { saveProgress(); showOsd('Uppspelningen avbröts (' + why + ').', true); stopVideo(); return; }
          nextAttempt();
        };
        if (err) { return run.fail(err.label); }
        logEvent('play', 'Försök ' + (a.idx + 1) + '/' + a.plan.length + ': ' + label, url);
        if ((a.drm || a.test) && step.mode !== 'native' && step.mode !== 'hlsjs') {
          return inspectStream(url, step.ref.format, function (info) { if (attempt === a && !run.failed) { step.info = info; begin(); } });
        }
        begin();
        function begin() {
        video.onplaying = function () {
          clearTimeout(startTimer);
          var info = a.live ? 'Direkt' : 'Spelar';
          if (!run.started) {
            run.started = true; a.started = true;
            logEvent('play', 'Spelar ' + label + ' (' + video.videoWidth + '×' + video.videoHeight + ')');
            if (a.test) { playLog('DASH-TEST RESULTAT: JA – ' + a.test + ' spelar SVT:s DASH utan kopieringsskydd (' + video.videoWidth + '×' + video.videoHeight + ')'); }
            if (!a.drm && !a.test) { store('lastOk', step.ref.format + '|' + step.mode); }
            if (a.drm) { store('drmOk', drmKey(step)); }
            if (step.mode === 'hlsjs') { hlsSubsFallback(); }
            if (a.resume > 0 && !a.live) {
              try { video.currentTime = a.resume; info = 'Fortsätter från ' + fmtTime(a.resume) + ' (Röd: från början)'; } catch (e0) {}
              a.resume = 0;
            }
          }
          showOsd(info, false);
        };
        video.onended = function () { onEnded(a); };
        video.onerror = function () { run.fail('mediafel ' + (video.error ? video.error.code : '?')); };
        var secs = step.mode === 'native' ? 20 : (step.mode === 'hlsjs' ? 25 : 40);
        startTimer = setTimeout(function () {
          if (a.drm || a.test) { playLog('läge vid tidsgränsen: ' + vState() + (run.lic ? ' · licensfrågor: ' + run.lic.req + ' skickade, ' + run.lic.res + ' svar' : '')); }
          run.fail('startade inte inom ' + secs + ' s' + (a.drm || a.test ? ' (readyState ' + video.readyState + ', networkState ' + video.networkState + ')' : ''));
        }, secs * 1000);
        if (a.drm || a.test) { watchStart(run, secs); }
        if (step.mode === 'native') {
          video.src = url;
          video.load();
          safePlay(run);
        } else if (step.mode === 'hlsjs') {
          hls = new window.Hls({ enableWorker: false, maxBufferLength: 30, startLevel: -1, emeEnabled: false,
                                 liveSyncDurationCount: window.XBOX && a.live ? 5 : 3 });   // XBOX: lite längre efter direkt, så hinner översättningen före
          if (window.XBOX) { window.XBOX.hls = hls; }
          hls.on(window.Hls.Events.ERROR, function (ev, data) {
            if (data && data.fatal) { run.fail('hls.js ' + data.type + ' ' + data.details); }
          });
          hls.on(window.Hls.Events.MANIFEST_PARSED, function () {
            try { hls.subtitleTrack = -1; hls.subtitleDisplay = false; } catch (e4) {}
            safePlay(null);
          });
          hls.loadSource(url);
          hls.attachMedia(video);
        } else if (step.mode === 'shaka') {
          runShaka(a, step, url, run);
        } else if (step.mode === 'ndash') {
          runNativeDash(url, run);
        } else {
          runLuna(a, step, url, run);
        }
        }
      });
    });
  }
  function safePlay(run) {
    var p;
    try { p = video.play(); } catch (e) { if (run) { run.fail('play(): ' + (e && e.name)); } return; }
    if (p && p['catch']) { p['catch'](function (e) { if (run && e && e.name !== 'AbortError') { run.fail('play(): ' + (e && e.name)); } }); }
  }

  /* Stänger spelaren. Varje steg är skyddat: vad som än går fel ska knapparna aldrig bli kvar hos en spelare som inte syns. */
  function closePlayer() {
    var a = attempt, v, i;
    if (window.XBOX) { window.XBOX.stop(); }   // XBOX
    try { saveProgress(); } catch (e1) { logEvent('info', 'FEL när positionen sparades: ' + (e1 && e1.message)); }
    attempt = null;
    try { stopVideo(); } catch (e2) { logEvent('info', 'FEL när videon stoppades: ' + (e2 && e2.message)); }
    clearInterval(subTimer); clearInterval(barTimer); clearInterval(saveTimer); clearInterval(nextTimer);
    clearTimeout(seek.timer); seek.target = null;
    subsEl.textContent = ''; subsEl.className = 'hidden';
    nextBox.className = 'hidden';
    playing = false;
    playerEl.className = 'hidden';
    setStatus('');
    try {
      v = cur();
      if (v && v.isShow && v.model && a && a.meta && v.zone !== undefined && !v.loading && !v.failed) {       // fokus på det avsnitt som just spelades
        i = modelFind(v.model, a.meta.id, a.meta.url);
        if (i >= 0 && v.rows[i]) { v.idx = i; v.zone = 'eps'; v.sea = seasonOf(v, i); v.moved = false; }
      }
      refreshHome();
      if (cur() && !cur().isHome) { render(cur()); }
    } catch (e3) { logEvent('info', 'FEL när sidan ritades om efter spelaren: ' + (e3 && e3.message)); }
    grabFocus('spelaren stängdes');
  }

  function fmtTime(s) {
    if (!isFinite(s)) { return '--:--'; }
    s = Math.floor(s);
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    return (h ? h + ':' + ('0' + m).slice(-2) : m) + ':' + ('0' + sec).slice(-2);
  }
  function subLabel() {
    if (!subs.tracks.length) { return 'Textning: saknas'; }
    return 'Textning: ' + (subs.cur < 0 ? 'av' : subs.tracks[subs.cur].label) + ' (▲▼ byter)';
  }
  function updateBar() {
    var a = attempt, d = video.duration, t, b;
    if (!a || a.live || !a.started || !d || !isFinite(d)) { osdBar.className = 'hidden'; osdCur.textContent = ''; osdDur.textContent = ''; return; }
    t = seek.target !== null ? seek.target : video.currentTime;
    osdBar.className = seek.target !== null ? 'seeking' : '';
    osdFill.style.width = (Math.max(0, Math.min(1, t / d)) * 100).toFixed(2) + '%';
    b = video.currentTime / d;
    osdMark.style.left = (Math.max(0, Math.min(1, b)) * 100).toFixed(2) + '%';
    osdCur.textContent = fmtTime(t);
    osdDur.textContent = '−' + fmtTime(Math.max(0, d - t)) + '  /  ' + fmtTime(d);
  }
  function showOsd(info, sticky) {
    clearTimeout(osdTimer);
    osdInfo.textContent = (info || '') + (attempt && attempt.idx < attempt.plan.length ? '\n' + subLabel() : '');
    osd.className = '';
    if (playing) { playerEl.className = 'osdOn'; }        // lyfter textningen ovanför OSD
    updateBar();
    if (!sticky) { osdTimer = setTimeout(function () { if (seek.target === null && !video.paused) { osd.className = 'faded'; if (playing) { playerEl.className = ''; } } }, 4000); }
  }

  /* ----- Spolning: tryck = 30 s, håll in = allt större steg; hoppet görs när knappen släppts ----- */

  function seekKey(dir, repeat) {
    var d = video.duration, base, step;
    if (!attempt || attempt.live || !attempt.started || !d || !isFinite(d)) { return; }
    if (seek.target === null || seek.dir !== dir) { seek.n = 0; }
    seek.dir = dir;
    seek.n += 1;
    step = seek.n > 14 ? 120 : (seek.n > 6 ? 60 : 30);
    base = seek.target !== null ? seek.target : video.currentTime;
    seek.target = Math.max(0, Math.min(Math.max(0, d - 5), base + dir * step));
    showOsd((dir > 0 ? '▶▶ ' : '◀◀ ') + fmtTime(seek.target), true);
    clearTimeout(seek.timer);
    seek.timer = setTimeout(commitSeek, repeat ? 600 : 450);
  }
  function commitSeek() {
    var t = seek.target;
    clearTimeout(seek.timer);
    if (t === null) { return; }
    seek.target = null; seek.n = 0;
    try { video.currentTime = t; } catch (e) {}
    showOsd(video.paused ? 'Pausad' : 'Spelar', video.paused);
  }

  /* ----- Nästa avsnitt med nedräkning ----- */

  /* Nästa avsnitt = det som följer närmast i seriens uppspelningsordning (modelNext), även över en säsongsgräns. Serien hämtas ur
     den öppna programsidan eller – när man startade från startsidan, sök, A–Ö eller en kategori – med seriens adress.
     cb(nx | null, orsak, modell): orsak 'slut' = det spelade avsnittet var seriens sista. */
  function findNext(a, cb) {
    var c = a.ctx, sp = a.meta && a.meta.sp, done = false;
    function from(model, v) {
      var at, n;
      if (done) { return; }
      done = true;
      at = modelFind(model, a.meta.id, a.meta.url);
      if (at < 0) { return cb(null, 'okänd', model); }
      n = modelNext(model, at);
      cb(n >= 0 ? { item: model.items[n], ctx: v ? { v: v } : null } : null, n >= 0 ? '' : (model.items[at].kind === 'ep' ? 'slut' : ''), model);
    }
    if (!a.meta) { return cb(null, ''); }
    if (c && c.v && c.v.isShow && c.v.model && modelFind(c.v.model, a.meta.id, a.meta.url) >= 0) { return from(c.v.model, c.v); }
    if (!sp) { return cb(null, ''); }
    loadDetails(sp, function (err, det) {
      if (!det) { if (!done) { done = true; cb(null, ''); } return; }
      from(det, null);
    });
  }
  function onEnded(a) {
    if (attempt !== a || a.live) { return; }
    saveProgress();
    showOsd('Programmet är slut.', true);
    findNext(a, function (nx, why) {
      if (attempt !== a || a.next) { return; }
      if (!nx) {
        if (why === 'slut') { showOsd('Programmet är slut. Det var seriens sista avsnitt.', true); playLog('Serien är slut: inget avsnitt efter ' + a.meta.name); }
        return;
      }
      a.next = nx; a.nextLeft = 10;
      function draw() { nextBox.textContent = 'Nästa avsnitt om ' + a.nextLeft + ' s\n' + (nx.item.lbl || nx.item.name) + '\nOK: spela nu · Tillbaka: avbryt'; nextBox.className = ''; }
      draw();
      clearInterval(nextTimer);
      nextTimer = setInterval(function () {
        if (attempt !== a) { clearInterval(nextTimer); return; }
        a.nextLeft--;
        if (a.nextLeft <= 0) { playNext(a); } else { draw(); }
      }, 1000);
    });
  }
  function playNext(a) {
    var nx = a.next, v, i;
    clearInterval(nextTimer);
    if (!nx) { return; }
    playLog('Nästa avsnitt: ' + (nx.item.lbl || nx.item.name) + ' (' + (nx.item.svtId || nx.item.url) + ')');
    closePlayer();
    v = nx.ctx && nx.ctx.v;
    if (v && v === cur() && v.model) {
      i = modelFind(v.model, nx.item.svtId, nx.item.url);
      if (i >= 0) { v.idx = i; v.zone = 'eps'; v.sea = seasonOf(v, i); render(v); }
    }
    openItem(nx.item, nx.ctx);
  }

  /* ----- Textning: egen överlagring från subtitleReferences (D, Y, R) ----- */

  function vttTime(s) {
    var p = s.replace(',', '.').split(':'), n = 0, i;
    for (i = 0; i < p.length; i++) { n = n * 60 + parseFloat(p[i]); }
    return n;
  }
  function parseVtt(text, offset, out) {
    var blocks = String(text).replace(/\r/g, '').split(/\n\n+/), i, lines, j, m, body;
    for (i = 0; i < blocks.length; i++) {
      lines = blocks[i].split('\n');
      for (j = 0; j < lines.length; j++) {
        m = /^\s*((?:\d+:)?\d+:\d+[.,]\d+)\s+-->\s+((?:\d+:)?\d+:\d+[.,]\d+)/.exec(lines[j]);
        if (m) {
          body = lines.slice(j + 1).join('\n').replace(/<[^>]+>/g, '').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&nbsp;/g, ' ');
          if (body) { out.push({ s: vttTime(m[1]) + offset, e: vttTime(m[2]) + offset, t: body }); }
          break;
        }
      }
    }
    return out;
  }
  function tsMapOffset(text) {
    var m = /X-TIMESTAMP-MAP=([^\n]+)/.exec(text), a, b;
    if (!m) { return 0; }
    a = /MPEGTS:(\d+)/.exec(m[1]); b = /LOCAL:([\d:.]+)/.exec(m[1]);
    return (a ? parseInt(a[1], 10) / 90000 : 0) - (b ? vttTime(b[1]) : 0);
  }
  function absUrl(base, rel) {
    if (/^https?:\/\//.test(rel)) { return rel; }
    if (rel.charAt(0) === '/') { return base.replace(/^(https?:\/\/[^\/]+).*$/, '$1') + rel; }
    return base.split('?')[0].replace(/[^\/]*$/, '') + rel;
  }
  function loadSubTrack(tr, a) {
    if (tr.cues || tr.loading) { return; }
    tr.loading = true;
    var cues = [];
    function done() { cues.sort(function (x, y) { return x.s - y.s; }); tr.cues = cues; tr.loading = false; playLog('Textning ”' + tr.label + '”: ' + cues.length + ' repliker'); }
    get(tr.url, 'textning', function (err, text) {
      if (attempt !== a) { return; }
      if (err || !text) { tr.loading = false; tr.failed = true; playLog('Misslyckades: textning ”' + tr.label + '” (' + (err ? err.label : 'tom') + ')'); return; }
      if (text.indexOf('#EXTM3U') !== 0) { parseVtt(text, 0, cues); return done(); }
      var lines = text.split('\n'), segs = [], i, l, base = null, active = 0, pos = 0;
      for (i = 0; i < lines.length; i++) { l = lines[i].replace(/\s+$/, ''); if (l && l.charAt(0) !== '#') { segs.push(absUrl(tr.url, l)); } }
      segs = segs.slice(0, 600);
      function pump() {
        if (attempt !== a) { return; }
        if (pos >= segs.length && !active) { return done(); }
        while (active < 3 && pos < segs.length) {
          active++;
          get(segs[pos++], 'textning del', function (e2, t2) {
            active--;
            if (t2 && !e2) {
              var off = tsMapOffset(t2);
              if (base === null) { base = off; }
              parseVtt(t2, off - base, cues);
              cues.sort(function (x, y) { return x.s - y.s; });
              tr.cues = cues;
            }
            pump();
          });
        }
      }
      pump();
    });
  }
  function setupSubs(refs, a) {
    var i, r, lang, sdh, pick = -1;
    clearInterval(subTimer);
    subs = { tracks: [], cur: -1, last: '' };
    subsEl.textContent = ''; subsEl.className = 'hidden';
    for (i = 0; i < refs.length; i++) {
      r = refs[i];
      if (!r || !r.url) { continue; }
      lang = String(r.language || (r.label || 'sv').slice(0, 2)).toLowerCase();
      sdh = String(r.type || '').toLowerCase().indexOf('sdh') >= 0;
      subs.tracks.push({ url: r.url, label: (r.label || (lang === 'sv' ? 'Svenska' : lang)) + (sdh && String(r.label || '').indexOf('SDH') < 0 ? ' (för hörselskadade)' : ''), lang: lang, sdh: sdh });
    }
    for (i = 0; i < subs.tracks.length; i++) { if (subs.tracks[i].lang === 'sv' && !subs.tracks[i].sdh && pick < 0) { pick = i; } }
    if (store('subsPref') === 'off') { pick = -1; }
    else if (store('subsPref') === 'on' && pick < 0 && subs.tracks.length) { pick = 0; }
    if (window.XBOX) { pick = window.XBOX.subs(subs.tracks, a, pick, video); }   // XBOX: engelskt spår (OpenSubtitles/Whisper)
    subs.cur = pick;
    if (pick >= 0) { loadSubTrack(subs.tracks[pick], a); }
    subTimer = setInterval(tickSubs, 250);
  }
  function tickSubs() {
    var tr = subs.cur >= 0 ? subs.tracks[subs.cur] : null, txt = '', t, i, c;
    if (tr && tr.cues && !video.paused) {
      t = video.currentTime;
      for (i = 0; i < tr.cues.length; i++) {
        c = tr.cues[i];
        if (c.s > t) { break; }
        if (c.e > t) { txt = txt ? txt + '\n' + c.t : c.t; }
      }
    } else if (tr && tr.cues) { return; }
    if (txt !== subs.last) { subs.last = txt; subsEl.textContent = txt; subsEl.className = txt ? '' : 'hidden'; }
  }
  /* Saknas subtitleReferences men HLS-listan har textspår: låt hls.js visa det svenska. */
  function hlsSubsFallback() {
    if (!hls || (subs.tracks.length && !(subs.tracks.length === 1 && subs.tracks[0].xbox))) { return; }   // XBOX: engelska spåret räknas inte
    var t = hls.subtitleTracks || [], i;
    for (i = 0; i < t.length; i++) {
      subs.tracks.push({ hlsIndex: i, label: t[i].name || t[i].lang || 'Text ' + (i + 1), lang: String(t[i].lang || '').toLowerCase(), cues: [] });
    }
  }
  function cycleSubs(dir) {
    if (!subs.tracks.length) { return showOsd('', false); }
    var n = subs.tracks.length + 1, c = ((subs.cur + 1 + dir) % n + n) % n - 1, tr;
    subs.cur = c;
    store('subsPref', c < 0 ? 'off' : 'on');
    subs.last = ''; subsEl.textContent = ''; subsEl.className = 'hidden';
    tr = c >= 0 ? subs.tracks[c] : null;
    if (window.XBOX) { window.XBOX.picked(tr); }   // XBOX
    if (hls) { try { hls.subtitleTrack = tr && tr.hlsIndex !== undefined ? tr.hlsIndex : -1; hls.subtitleDisplay = !!(tr && tr.hlsIndex !== undefined); } catch (e) {} }
    if (tr && tr.url) { loadSubTrack(tr, attempt); }
    showOsd(video.paused ? 'Pausad' : 'Spelar', false);
  }

  function playerKey(k, e) {
    var a = attempt;
    if (a && a.next) {                              // nedräkning till nästa avsnitt
      if (k === KEY.OK || k === KEY.PLAY || k === KEY.PLAYPAUSE) { playNext(a); }
      else if (k === KEY.BACK || k === KEY.ESC || k === KEY.BACKSPACE || k === KEY.STOP) { closePlayer(); }
      else if (a.nextLeft > 0) {                    // annan knapp: nedräkningen stannar (syns direkt), nästa avsnitt startar inte av sig självt
        clearInterval(nextTimer); a.nextLeft = -1;
        nextBox.textContent = 'Nedräkningen stoppad\nNästa avsnitt: ' + (a.next.item.lbl || a.next.item.name) + '\nOK: spela nästa · Tillbaka: stäng';
        playLog('Nedräkningen till nästa avsnitt stoppades med ' + (KEYNAME[k] || 'kod ' + k));
      }
      else { kset('ign', 'nedräkningen är stoppad: OK spelar nästa avsnitt, Tillbaka stänger'); }
      return;
    }
    if (k === KEY.BACK || k === KEY.ESC || k === KEY.BACKSPACE || k === KEY.STOP) { closePlayer(); return; }
    if (k === KEY.OK || k === KEY.PLAYPAUSE || k === KEY.PLAY || k === KEY.PAUSE) {
      if (e && e.repeat) { return; }
      if (seek.target !== null) { commitSeek(); return; }
      if (video.paused && k !== KEY.PAUSE) { safePlay(null); showOsd('Spelar', false); }
      else if (!video.paused && k !== KEY.PLAY) { video.pause(); saveProgress(); showOsd('Pausad', true); }
      return;
    }
    if (k === KEY.UP || k === KEY.DOWN || k === KEY.YELLOW) { cycleSubs(k === KEY.UP ? -1 : 1); return; }
    if (a && !a.live && (k === KEY.LEFT || k === KEY.RIGHT || k === KEY.FF || k === KEY.RW)) {
      seekKey((k === KEY.RIGHT || k === KEY.FF) ? 1 : -1, !!(e && e.repeat));
      return;
    }
    if (a && !a.live && a.started && (k === KEY.RED || k === 48)) {
      seek.target = null;
      try { video.currentTime = 0; } catch (e2) {}
      showOsd('Från början', false);
      return;
    }
    showOsd(video.paused ? 'Pausad' : (a && a.live ? 'Direkt' : 'Spelar'), video.paused);
  }

  /* ---------- Kopieringsskyddat via TV:ns egen DRM-modul ----------
   *
   * Källor (LG:s officiella utvecklardokumentation, läst 2026-11-29):
   *   L1 https://webostv.developer.lge.com/develop/references/drm
   *      Luna-tjänsten luna://com.webos.service.drm: load {drmType:"playready", appId} -> clientId;
   *      sendDrmMessage {clientId, msgType:"application/vnd.ms-playready.initiator+xml", msg,
   *      drmSystemId:"urn:dvb:casystemid:19219"} -> msgId, resultCode, resultMsg;
   *      getRightsError {clientId, subscribe:true} -> errorState (0 licens saknas, 1 ogiltig licens),
   *      contentId (= msgId), rightIssueUrl; unload {clientId}. Felkoder 500–599.
   *   L2 https://webostv.developer.lge.com/develop/guides/drm-content-playback
   *      <source type="…;mediaOption=" + encodeURIComponent(JSON.stringify({option:{drm:{type, clientId}}}))>;
   *      ”för MSE-spelare: använd EME”.
   *   L3 https://webostv.developer.lge.com/develop/specifications/streaming-protocol-drm
   *      webOS TV 3.5: PlayReady 3.0, Widevine Modular 3.0.5, EME = Editor's Draft 2012 (0.1b), MSE = utkast dec 2013.
   *   L4 https://webostv.developer.lge.com/develop/guides/mediaoption-parameter
   *      mediaTransportType: bara URI och HLS dokumenterade; exemplen använder typen video/mp4. DASH nämns inte.
   *   L2:s exempelmeddelande är PlayReadyInitiator/LicenseAcquisition/Header/WRMHEADER (+CustomData) – det används i 0.4
   *   när SVT:s JSON saknar licensadress men manifestet har ett PlayReady-huvud (mspr:pro).
   *   Händelsen 'umsmediainfo' på videoelementet finns i webOS men är inte dokumenterad av LG; den bara loggas.
   * Mönster för hur tjänsten kopplas till TV-spelaren (LicenseServerUriOverride/SetCustomData-meddelanden,
   * mediaTransportType "MPEG-DASH"): lennylxx/webos-iptv-player @ 798929ef (Apache-2.0),
   * src/services/playready-drm.ts och src/utils/webos-media-option.ts. Den appen kräver webOS 4+.
   * Ordning: 1) Shaka Player 2.5.23 (EME, även 0.1b-prefix)  2) Luna-tjänsten + TV:ns egen spelare.
   * Licensfrågan går alltid till den adress SVT anger, med de huvuden SVT anger – inget annat läggs till.
   */

  var WV = 'com.widevine.alpha', PR = 'com.microsoft.playready';
  var DRM_URI = 'luna://com.webos.service.drm/';

  function ksOf(s) {
    s = String(s);
    if (/^https?:/i.test(s) || /fairplay|apple/i.test(s)) { return null; }
    if (/widevine/i.test(s)) { return WV; }
    if (/playready/i.test(s)) { return PR; }
    if (/^[a-z0-9]+(\.[a-z0-9]+){2,}$/.test(s)) { return s; }     // redan ett EME-nyckelsystem-id
    return null;
  }
  function isHttp(s) { return typeof s === 'string' && /^https?:\/\//i.test(s); }
  function licFrom(val) {
    var out = { url: '', headers: {}, customData: '' }, k, h, x;
    if (isHttp(val)) { out.url = val; return out; }
    if (!val || typeof val !== 'object' || isArr(val)) { return null; }
    for (k in val) {
      if (!val.hasOwnProperty(k)) { continue; }
      x = val[k];
      if (isHttp(x) && !out.url && !/cert/i.test(k) && /licen|la_?url|server|acquisition|^url$/i.test(k)) { out.url = x; }
      else if (typeof x === 'string' && /custom_?data/i.test(k)) { out.customData = x; }
      else if (x && typeof x === 'object' && !isArr(x) && /header/i.test(k)) {
        for (h in x) { if (x.hasOwnProperty(h) && typeof x[h] === 'string') { out.headers[h] = x[h]; } }
      }
    }
    return out.url ? out : null;
  }
  /* Letar licensuppgifter per nyckelsystem i SVT:s JSON, oavsett exakt var de ligger. */
  function findLicenses(root, out) {
    out = out || {};
    var guard = 0;
    function walk(o, depth) {
      var k, id, l;
      if (!o || typeof o !== 'object' || depth > 8 || guard++ > 5000) { return; }
      if (isArr(o)) { for (k = 0; k < o.length; k++) { walk(o[k], depth + 1); } return; }
      for (k in o) {
        if (o.hasOwnProperty(k)) {
          id = ksOf(k);
          if (id && !out[id]) { l = licFrom(o[k]); if (l) { out[id] = l; } }
        }
      }
      id = null;
      for (k in o) {
        if (o.hasOwnProperty(k) && typeof o[k] === 'string' && /^(key_?system|drm|drm_?type|drm_?system|type|name|system|scheme)$/i.test(k) && ksOf(o[k])) { id = ksOf(o[k]); }
      }
      if (id && !out[id]) { l = licFrom(o); if (l) { out[id] = l; } }
      for (k in o) { if (o.hasOwnProperty(k) && o[k] && typeof o[k] === 'object') { walk(o[k], depth + 1); } }
    }
    walk(root, 0);
    return out;
  }
  function keysOf(o) { var a = [], k; for (k in o) { if (o.hasOwnProperty(k)) { a.push(k); } } return a; }
  function hostOf(u) { var m = /^https?:\/\/([^\/?#]+)/i.exec(String(u)); return m ? m[1] : String(u).slice(0, 60); }
  function isDashRef(r) { return String(r.url || '').split('?')[0].indexOf('.mpd') >= 0 || /dash/i.test(String(r.format || '')); }
  function rankDrmRef(r) {
    var f = String(r.format || '').toLowerCase(), s = 0;
    if (f.indexOf('avc') >= 0) { s += 3; }
    if (f.indexOf('hevc') >= 0 || f.indexOf('av1') >= 0) { s -= 3; }
    if (f.indexOf('lb') >= 0) { s -= 2; }
    if (f.indexOf('hbbtv') >= 0) { s += 1; }
    if (f.indexOf('live') >= 0 || f.indexOf('timeline') >= 0) { s += 1; }
    return s;
  }
  function dlog(s, url) { logEvent('play', 'DRM: ' + s, url); }

  function drmKey(step) { return step.ref.format + '|' + stepLabel(step).split(' / ')[1] + '|' + step.mode + (step.variant ? '1' : '0'); }
  function drmExperiment(svtId, name, j, live, meta, ctx) {
    var all = j.videoReferences || [], i, r, extra, k, dash = [], other = [], lic, plan = [], ids, global, last;
    dlog('skyddad titel: uppspelning startar för ' + svtId + ' ”' + name + '” (drmCopyProtection=true)');
    dlog('rights: ' + JSON.stringify(j.rights || {}).slice(0, 400) + ' · fält i svaret: ' + keysOf(j).join(', '));
    global = {};
    for (k in j) { if (j.hasOwnProperty(k) && k !== 'videoReferences' && k !== 'subtitleReferences') { global[k] = j[k]; } }
    global = findLicenses(global);
    for (i = 0; i < all.length; i++) {
      r = all[i]; extra = {};
      for (k in r) { if (r.hasOwnProperty(k) && k !== 'url' && k !== 'resolve' && k !== 'redirect') { extra[k] = r[k]; } }
      dlog('videoReference ' + (i + 1) + '/' + all.length + ': ' + JSON.stringify(extra).slice(0, 700), r.url);
      if (!r.url) { continue; }
      (isDashRef(r) ? dash : other).push(r);
    }
    dash.sort(function (a, b) { return rankDrmRef(b) - rankDrmRef(a); });
    other.sort(function (a, b) { return rankDrmRef(b) - rankDrmRef(a); });
    function licFor(ref) {
      var l = findLicenses(ref), g;
      for (g in global) { if (global.hasOwnProperty(g) && !l[g]) { l[g] = global[g]; } }
      return l;
    }
    function describe(l) {
      var a = [], id;
      for (id in l) { if (l.hasOwnProperty(id)) { a.push(id + ' → ' + hostOf(l[id].url) + (keysOf(l[id].headers).length ? ' (huvuden: ' + keysOf(l[id].headers).join(', ') + ')' : '') + (l[id].customData ? ' (customData)' : '')); } }
      return a.length ? a.join(' · ') : 'ingen licensadress hittades i SVT:s svar (manifestets egen adress används om den finns)';
    }
    for (i = 0; i < dash.length && i < 2; i++) {
      lic = licFor(dash[i]);
      dlog('licensuppgifter för ' + dash[i].format + ': ' + describe(lic));
      plan.push({ ref: dash[i], mode: 'shaka', lic: lic });
    }
    if (!dash.length && other.length) {
      lic = licFor(other[0]);
      dlog('inget DASH-format; provar ' + other[0].format + ' i Shaka. Licensuppgifter: ' + describe(lic));
      plan.push({ ref: other[0], mode: 'shaka', lic: lic });
    }
    if (dash.length) {
      lic = licFor(dash[0]);
      plan.push({ ref: dash[0], mode: 'luna', variant: 0, lic: lic });
      plan.push({ ref: dash[0], mode: 'luna', variant: 1, lic: lic });
    }
    if (!plan.length) {
      dlog('Misslyckades: SVT:s svar innehåller ingen ström att prova');
      return messageView(name, 'Kunde inte spela: SVT:s svar innehåller ingen ström som TV:n kan prova.\n\nSe Diagnostik för detaljer.', 'err', [row('Diagnostik', 'Visa loggen', viewDiag)]);
    }
    last = store('drmOk');
    if (last) {          // det sätt som fungerade senast provas först (stabil sortering)
      for (i = 0; i < plan.length; i++) { plan[i].ord = i; }
      plan.sort(function (a, b) { return ((drmKey(a) === last ? 0 : 1) - (drmKey(b) === last ? 0 : 1)) || (a.ord - b.ord); });
      dlog('senast fungerande sätt för skyddat: ' + last.split('|').slice(0, 2).join(' / ') + ' – provas först');
    }
    ids = [];
    for (i = 0; i < plan.length; i++) { ids.push(stepLabel(plan[i])); }
    dlog('plan: ' + ids.join('  →  '));
    dlog('grundordning: DASH (helst dash-hbbtv-avc) via Shaka/EME med det nyckelsystem och den licensadress som SVT:s manifest/JSON anger – det sätt som fungerat på webOS 3.5; TV:ns egen spelare + PlayReady-tjänsten är reserv');
    loadShaka(function () { startPlayback(plan, name, live, subRefsOf(j), meta, ctx, true); });
  }

  /* Slutgiltigt nej (licensservern eller TV:ns DRM-modul): visa svaret och stanna. */
  function drmStop(a, f) {
    var text = f.title + '\n\n' + f.detail + '\n\nAppen stannar här och försöker inte kringgå skyddet. Titta på svtplay.se i en dator eller nyare enhet i stället.';
    dlog('Misslyckades – stannar: ' + f.title + ' ' + f.detail.replace(/\s+/g, ' ').slice(0, 600));
    closePlayer();
    messageView(a.name, text, 'err', [row('Diagnostik', 'Visa loggen (fotografera den)', viewDiag)]);
  }
  function tidy(s) { return String(s === undefined || s === null ? '' : s).replace(/<[^>]{0,200}>/g, ' ').replace(/\s+/g, ' ').replace(/^ | $/g, '').slice(0, 420); }

  /* gentle = förladdning i bakgrunden: varje fil (273 kB + 624 kB JavaScript som tolkas i ett svep på huvudtråden) laddas
     först när ingen knapp tryckts på 3 s. Ska något spelas (gentle utelämnat) laddas resten direkt. */
  var libsWait = null, libsDone = false, libsUrgent = false;
  function loadLibs(cb, gentle) {
    var files = ['lib/core-js.min.js', 'lib/hls.min.js'], n = 0, t0 = tick();
    if (libsDone) { return cb(); }
    if (!gentle) { libsUrgent = true; }
    if (libsWait) { libsWait.push(cb); return; }
    libsWait = [cb];
    function fin(ok) {
      var d = tick() - beatT - 100;                          // skriptet tolkas mellan två hjärtslag: förseningen är tolkningstiden
      if (d > 20) { workNote('bibliotek ' + files[n], tick() - d, d); }
      if (!ok) { logEvent('info', 'FEL: ' + files[n] + ' kunde inte laddas'); }
      work.lib = '';
      n++; next();
    }
    function go() {
      var s2 = document.createElement('script');
      work.lib = files[n];
      s2.onload = function () { fin(true); };
      s2.onerror = function () { fin(false); };
      s2.src = files[n];
      document.getElementsByTagName('head')[0].appendChild(s2);
    }
    function next() {
      var w, i;
      if (n >= files.length) {
        libsDone = true; w = libsWait; libsWait = null;
        logEvent('info', 'Spelarbibliotek laddade (core-js, hls.js) på ' + ms(tick() - t0) + ' · hls.js: ' + (window.Hls && window.Hls.isSupported && window.Hls.isSupported() ? 'ja' : 'nej'));
        for (i = 0; i < w.length; i++) { w[i](); }
        return;
      }
      if (libsUrgent) { go(); } else { whenQuiet(QUIET, go, function () { return libsUrgent; }); }
    }
    next();
  }

  var shakaWait = null;
  function loadShaka(cb) {
    if (!libsDone) { return loadLibs(function () { loadShaka(cb); }); }
    if (window.shaka && window.shaka.Player) { return cb(); }
    if (shakaWait) { shakaWait.push(cb); return; }
    shakaWait = [cb];
    var s = document.createElement('script'), done = false;
    function fin(ok) {
      if (done) { return; }
      done = true;
      dlog(ok && window.shaka ? 'Shaka Player ' + window.shaka.Player.version + ' laddad' : 'Misslyckades: lib/shaka-player.compiled.js kunde inte laddas');
      var w = shakaWait, i; shakaWait = null;
      for (i = 0; i < w.length; i++) { w[i](); }
    }
    s.onload = function () { fin(true); };
    s.onerror = function () { fin(false); };
    s.src = 'lib/shaka-player.compiled.js';
    document.getElementsByTagName('head')[0].appendChild(s);
  }

  var SHAKA_MSG = { 1001: 'servern svarade med felstatus', 1002: 'nätverksfel/' + BLOCKED, 1003: 'tidsgräns mot servern',
    3016: 'videodekodern rapporterade mediafel', 4032: 'TV:n kan inte spela något av videoformaten i manifestet',
    6000: 'manifestet anger inget nyckelsystem som appen känner igen', 6001: 'TV:ns webbläsare erbjuder inget av nyckelsystemen via EME',
    6002: 'DRM-modulen (CDM) kunde inte startas', 6003: 'DRM-sessionen kunde inte skapas', 6006: 'DRM-modulen kunde inte skapa någon licensfråga',
    6010: 'servercertifikat krävs men saknas', 6012: 'licensadress saknas', 6014: 'licensen har gått ut' };
  function shakaFail(e, run, lic) {
    var code = e && e.code, d = (e && e.data) || [], inner = d[0], txt;
    if (e && e.severity === 1) { dlog('Shaka varning ' + code + ' (återhämtningsbar)'); return; }
    if (code === 6007) {
      if (inner && inner.code === 1001) {
        return run.fail('licensservern svarade HTTP ' + inner.data[1], { title: 'SVT:s licensserver nekade den här TV:n.',
          detail: 'Licensservern ' + hostOf(inner.data[0]) + ' svarade HTTP ' + inner.data[1] + ' (' + (inner.data[2] ? String(inner.data[2]).length : 0) + ' tecken; svarets innehåll visas inte).' });
      }
      return run.fail('licensservern kunde inte nås (' + (inner && inner.code === 1003 ? 'tidsgräns' : BLOCKED) + ')');
    }
    if (code === 6008) {
      return run.fail('DRM-modulen godtog inte licenssvaret', { title: 'TV:ns DRM-modul godtog inte licensen från SVT.',
        detail: 'Meddelande från DRM-modulen: ' + (tidy(d[0]) || '(inget)') });
    }
    txt = 'Shaka-fel ' + code + (SHAKA_MSG[code] ? ': ' + SHAKA_MSG[code] : '');
    if (code === 6001) { txt += ' (' + (keysOf(lic).join(', ') || 'inga angivna') + ')'; }
    if (code === 1001) { txt += ' HTTP ' + d[1]; }
    if ((code === 6002 || code === 6003 || code === 6006 || code === 3016) && d[0]) { txt += ' – ' + tidy(d[0]).slice(0, 120); }
    if (!code) { txt = 'fel i Shaka: ' + tidy(e && e.message ? e.message : e).slice(0, 160); }
    run.fail(txt);
  }
  function runShaka(a, step, url, run) {
    var S = window.shaka, lic = step.lic, servers = {}, id, p, net, LIC, info = step.info, noted = {}, probe = [WV, PR];
    if (!S || !S.Player) { return run.fail('Shaka Player kunde inte laddas'); }
    try { S.polyfill.installAll(); } catch (e) {}
    dlog('Shaka: EME i webbläsaren: ' + emeKind());
    if (!S.Player.isBrowserSupported()) { return run.fail('webbläsaren saknar det Shaka kräver (MediaSource/EME/Promise)'); }
    for (id in lic) { if (lic.hasOwnProperty(id)) { servers[id] = lic[id].url; } }
    if (info && info.ok) {
      for (id in info.ks) {
        if (info.ks.hasOwnProperty(id)) {
          if (probe.indexOf(id) < 0) { probe.push(id); }
          if (!servers[id] && isHttp(info.ks[id].laUrl)) {
            servers[id] = info.ks[id].laUrl;
            dlog('Shaka: SVT:s JSON anger ingen licensadress för ' + id + '; använder den som strömmen själv anger (' + info.ks[id].from + ')', info.ks[id].laUrl);
          } else if (!servers[id]) { dlog('Shaka: ingen licensadress för ' + id + ' – varken i SVT:s JSON eller i strömmen (ger fel 6012 om TV:n väljer det systemet)'); }
        }
      }
    }
    for (id in servers) { if (servers.hasOwnProperty(id) && probe.indexOf(id) < 0) { probe.push(id); } }
    run.lic = { req: 0, res: 0 };
    try {
      p = new S.Player(video);
      shakaP = p;
      p.configure({ drm: { servers: servers, retryParameters: { maxAttempts: 1 } },
                    manifest: { retryParameters: { maxAttempts: 2 }, dash: { customScheme: function (el) { return mapScheme(el, noted); } } },
                    streaming: { bufferingGoal: 20, rebufferingGoal: 2 } });
      net = p.getNetworkingEngine();
      LIC = S.net.NetworkingEngine.RequestType.LICENSE;
      net.registerRequestFilter(function (type, req) {
        var k, h, names = [];
        if (type !== LIC) { return; }
        run.lic.req++;
        for (k in lic) {
          if (lic.hasOwnProperty(k) && lic[k].url === req.uris[0]) {
            for (h in lic[k].headers) { if (lic[k].headers.hasOwnProperty(h)) { req.headers[h] = lic[k].headers[h]; names.push(h); } }
          }
        }
        dlog('licensfråga skickas (' + (req.body ? (req.body.byteLength || req.body.length || 0) : 0) + ' byte' + (names.length ? ', huvuden från SVT: ' + names.join(', ') : '') + ')', req.uris[0]);
      });
      net.registerResponseFilter(function (type, resp) {
        var fixed;
        if (type === LIC) { run.lic.res++; dlog('licenssvar mottaget (' + (resp.data ? resp.data.byteLength : 0) + ' byte, servern svarade OK/2xx) – lämnas till TV:ns DRM-modul', resp.uri); }
        if (type === S.net.NetworkingEngine.RequestType.MANIFEST && resp.data) { fixed = addPsshFromPro(resp.data); if (fixed) { resp.data = fixed; } }
      });
      p.addEventListener('error', function (ev) { if (shakaP === p) { shakaFail(ev.detail, run, servers); } });
      if (!a.drm) { return go(); }
      ksProbe(probe, function () { if (shakaP === p && !run.failed) { go(); } });
    } catch (e5) { run.fail('fel i Shaka: ' + (e5 && e5.message ? e5.message : e5)); }
    function go() {
     try {
      dlog('Shaka: laddar manifest, nyckelsystem med licensadress: ' + (keysOf(servers).join(', ') || 'inga'), url);
      p.load(url).then(function () {
        if (shakaP !== p) { return; }
        var ks = '';
        try { ks = p.keySystem(); } catch (e2) {}
        dlog('Shaka: manifest laddat' + (ks ? ', TV:n valde nyckelsystem ' + ks : ', inget nyckelsystem behövdes'));
        try { p.setTextTrackVisibility(false); } catch (e3) {}
        safePlay(null);
      }, function (e4) { if (shakaP === p) { shakaFail(e4, run, servers); } });
     } catch (e6) { run.fail('fel i Shaka: ' + (e6 && e6.message ? e6.message : e6)); }
    }
  }

  /* ---------- Strömanalys (0.4): varför spelar det inte? ----------
   * Läser enbart metadata: manifestets text och init-segmentets rubrikfält (schm/tenc/pssh-systemid).
   * Inget dekrypteras, inga nycklar hanteras. Licensadressen (LA_URL) är den som strömmen själv anger.
   */

  var NATIVE_EME = (function () {
    var P = window.HTMLMediaElement && window.HTMLMediaElement.prototype;
    return { std: !!navigator.requestMediaKeySystemAccess, webkit: !!(P && P.webkitGenerateKeyRequest),
             plain: !!(P && P.generateKeyRequest), ms: !!window.MSMediaKeys };
  })();
  var CENC_NS = 'urn:mpeg:cenc:2013';
  var SYS_PR = '9a04f07998404286ab92e65be0885f95';
  var SYSTEMS = {
    'edef8ba979d64acea3c827dcd51d21ed': ['Widevine', WV],
    '9a04f07998404286ab92e65be0885f95': ['PlayReady', PR],
    '79f0049a40988642ab92e65be0885f95': ['PlayReady (omkastad byteordning)', PR],
    '1077efecc0b24d02ace33c1e52e2fb4b': ['W3C ClearKey/gemensam PSSH', 'org.w3.clearkey'],
    'e2719d58a985b3c9781ab030af78d30e': ['DASH-IF ClearKey', 'org.w3.clearkey'],
    '94ce86fb07ff4f43adb893d2fa968ca2': ['FairPlay', null],
    '5e629af538da4063897797ffbd9902d4': ['Marlin', null],
    'f239e769efa348509c16a903c6932efb': ['Adobe Primetime', null],
    'adb41c242dbf4a6d958b4457c0d27b95': ['Nagra', null],
    '9a27dd82fde247258cbc4234aa06ec09': ['Verimatrix', null],
    '80a6be7e14484c379e70d5aebe04c8d2': ['Irdeto', null]
  };
  /* Det Shaka 2.5 själv känner igen som schemeIdUri (lib/shaka-player.compiled.js, tabellen före ContentProtection-tolkningen). */
  var SHAKA_KNOWN = { 'urn:uuid:1077efec-c0b2-4d02-ace3-3c1e52e2fb4b': 1, 'urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed': 1,
    'urn:uuid:9a04f079-9840-4286-ab92-e65be0885f95': 1, 'urn:uuid:79f0049a-4098-8642-ab92-e65be0885f95': 1, 'urn:uuid:f239e769-efa3-4850-9c16-a903c6932efb': 1 };
  var MP4PROT = 'urn:mpeg:dash:mp4protection:2011';

  function b64Bytes(s) {
    var bin, out, i;
    try { bin = window.atob(String(s).replace(/\s+/g, '')); } catch (e) { return null; }
    out = new Uint8Array(bin.length);
    for (i = 0; i < bin.length; i++) { out[i] = bin.charCodeAt(i); }
    return out;
  }
  function bytesB64(b) { var s = '', i; for (i = 0; i < b.length; i++) { s += String.fromCharCode(b[i]); } return window.btoa(s); }
  function hexOf(b, o, n) { var s = '', i; for (i = o; i < o + n && i < b.length; i++) { s += ('0' + b[i].toString(16)).slice(-2); } return s; }
  function u32(b, o) { return b[o] * 16777216 + (b[o + 1] << 16) + (b[o + 2] << 8) + b[o + 3]; }
  function fourcc(b, o) { return String.fromCharCode(b[o], b[o + 1], b[o + 2], b[o + 3]); }
  function uuidFmt(h) { return h.length === 32 ? h.slice(0, 8) + '-' + h.slice(8, 12) + '-' + h.slice(12, 16) + '-' + h.slice(16, 20) + '-' + h.slice(20) : h; }
  function sysName(hex) { return SYSTEMS[hex] ? SYSTEMS[hex][0] : 'okänt system ' + uuidFmt(hex); }
  function unXml(s) { return String(s).replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&apos;/g, '\'').replace(/&amp;/g, '&').replace(/^\s+|\s+$/g, ''); }

  /* PlayReady Object: längd (LE32), antal poster (LE16), poster {typ LE16, längd LE16, data}. Typ 1 = WRMHEADER (UTF-16LE XML). */
  function parsePro(b) {
    var n, o = 6, i, type, rl, k, xml = '', m;
    if (!b || b.length < 10) { return null; }
    n = b[4] | (b[5] << 8);
    for (i = 0; i < n && o + 4 <= b.length; i++) {
      type = b[o] | (b[o + 1] << 8); rl = b[o + 2] | (b[o + 3] << 8); o += 4;
      if (type === 1 && !xml) { for (k = o; k + 1 < o + rl && k + 1 < b.length; k += 2) { xml += String.fromCharCode(b[k] | (b[k + 1] << 8)); } }
      o += rl;
    }
    xml = xml.replace(/^﻿/, '');
    if (xml.indexOf('<WRMHEADER') < 0) { return null; }
    xml = xml.slice(xml.indexOf('<WRMHEADER'));
    m = /<LA_URL>([\s\S]*?)<\/LA_URL>/i.exec(xml);
    return { wrm: xml, laUrl: m ? unXml(m[1]) : '' };
  }
  function parsePssh(b) {
    var o = 28, ver, kids = 0, dl, sys;
    if (!b || b.length < 32 || fourcc(b, 4) !== 'pssh') { return null; }
    ver = b[8]; sys = hexOf(b, 12, 16);
    if (ver > 0) { kids = u32(b, o); o += 4 + 16 * kids; }
    if (o + 4 > b.length) { return { sys: sys, ver: ver, kids: kids, dataLen: 0, pro: null }; }
    dl = u32(b, o);
    return { sys: sys, ver: ver, kids: kids, dataLen: dl, pro: sys === SYS_PR ? parsePro(b.subarray(o + 4, o + 4 + dl)) : null };
  }
  /* PlayReady-huvudet i PSSH-form (samma omslag som nyare Shaka/dash.js gör av mspr:pro). Innehållet ändras inte. */
  function proToPssh(pro) {
    var out = new Uint8Array(32 + pro.length), i, n = out.length;
    out[0] = (n >>> 24) & 255; out[1] = (n >>> 16) & 255; out[2] = (n >>> 8) & 255; out[3] = n & 255;
    out[4] = 112; out[5] = 115; out[6] = 115; out[7] = 104;
    for (i = 0; i < 16; i++) { out[12 + i] = parseInt(SYS_PR.substr(i * 2, 2), 16); }
    out[28] = (pro.length >>> 24) & 255; out[29] = (pro.length >>> 16) & 255; out[30] = (pro.length >>> 8) & 255; out[31] = pro.length & 255;
    out.set(pro, 32);
    return out;
  }
  function kidsOf(node, name) {
    var out = [], c = node ? node.childNodes : [], i;
    for (i = 0; i < c.length; i++) { if (c[i].nodeType === 1 && (!name || (c[i].localName || c[i].nodeName) === name)) { out.push(c[i]); } }
    return out;
  }
  function attrOf(nodes, name) {
    var i, v;
    for (i = 0; i < nodes.length; i++) { v = nodes[i] && nodes[i].getAttribute ? nodes[i].getAttribute(name) : null; if (v) { return v; } }
    return '';
  }
  function parseXml(text) {
    var doc;
    try { doc = new window.DOMParser().parseFromString(text, 'text/xml'); } catch (e) { return null; }
    if (!doc || !doc.documentElement || doc.getElementsByTagName('parsererror').length) { return null; }
    return doc;
  }
  function allByLocal(doc, name) {
    var l = doc.getElementsByTagNameNS ? doc.getElementsByTagNameNS('*', name) : doc.getElementsByTagName(name), out = [], i;
    for (i = 0; i < l.length; i++) { out.push(l[i]); }
    return out;
  }
  /* Tolkar ETT ContentProtection-element. Används både för loggen och för Shakas customScheme. */
  function cpInfo(el) {
    var scheme = String(el.getAttribute('schemeIdUri') || ''), low = scheme.toLowerCase(), m, c = kidsOf(el), i, n, b, p,
        o = { scheme: scheme, low: low, value: el.getAttribute('value') || '', sys: '', name: '', ks: null, pssh: [], pro: null, proBytes: null, laurl: '', other: [],
              kid: (el.getAttributeNS && el.getAttributeNS(CENC_NS, 'default_KID')) || el.getAttribute('cenc:default_KID') || '' };
    m = /([0-9a-f]{8})-?([0-9a-f]{4})-?([0-9a-f]{4})-?([0-9a-f]{4})-?([0-9a-f]{12})/.exec(low);
    if (m) { o.sys = m[1] + m[2] + m[3] + m[4] + m[5]; o.name = sysName(o.sys); o.ks = SYSTEMS[o.sys] ? SYSTEMS[o.sys][1] : null; }
    else if (low === MP4PROT) { o.name = 'gemensam kryptering (MP4)'; }
    else if (/playready|casystemid:19219/.test(low)) { o.name = 'PlayReady (äldre beteckning)'; o.ks = PR; }
    else if (/widevine/.test(low)) { o.name = 'Widevine (äldre beteckning)'; o.ks = WV; }
    else { o.name = 'okänt schema'; }
    for (i = 0; i < c.length; i++) {
      n = c[i].localName || c[i].nodeName;
      if (n === 'pssh') {
        b = b64Bytes(c[i].textContent); p = parsePssh(b);
        o.pssh.push({ bytes: b, info: p });
        if (p && p.pro && !o.pro) { o.pro = p.pro; }
      } else if (n === 'pro') {
        b = b64Bytes(c[i].textContent); o.proBytes = b; o.hasPro = true;
        p = parsePro(b); if (p) { o.pro = p; }
        if (!o.ks) { o.ks = PR; if (o.name === 'okänt schema') { o.name = 'PlayReady (enligt mspr:pro)'; } }
      } else if (/^laurl$/i.test(n)) { o.laurl = unXml(c[i].textContent || ''); }
      else { o.other.push(c[i].nodeName); }
    }
    o.shakaKnows = !!SHAKA_KNOWN[low];
    o.lic = (o.pro && o.pro.laUrl) || o.laurl || '';
    return o;
  }
  function baseOf(url, nodes) {
    var i, b;
    for (i = 0; i < nodes.length; i++) { b = kidsOf(nodes[i], 'BaseURL')[0]; if (b && b.textContent) { url = absUrl(url, b.textContent.replace(/^\s+|\s+$/g, '')); } }
    return url;
  }
  function analyseMpd(text, url) {
    var doc = parseXml(text), info = { url: url, ok: false, lines: [], warn: [], cps: [], ks: {}, pr: null, value: '', init: {}, enc: '' },
        mpd, periods, p, sets, s, reps, r, i, j, k, seen = {}, cp, key, list, kinds = {}, kidSet = {}, codecs, tpl, sb, kind, mime, maxW, maxH, addr, d, x, txt,
        vAvc = false, vOther = [], aAac = false, aOther = [], timeline = false, known = [], unknown = [];
    if (!doc || (doc.documentElement.localName || doc.documentElement.nodeName) !== 'MPD') {
      info.lines.push('svaret är inte ett DASH-manifest (börjar: ' + tidy(String(text).slice(0, 80)) + ')');
      return info;
    }
    info.ok = true; mpd = doc.documentElement; periods = kidsOf(mpd, 'Period');
    info.lines.push(text.length + ' tecken · type=' + (mpd.getAttribute('type') || 'static') + ' · profiler: ' + (mpd.getAttribute('profiles') || '(inga)') +
      ' · perioder: ' + periods.length + (mpd.getAttribute('mediaPresentationDuration') ? ' · längd ' + mpd.getAttribute('mediaPresentationDuration') : ''));
    for (i = 0; i < periods.length; i++) {
      p = periods[i]; sets = kidsOf(p, 'AdaptationSet');
      for (j = 0; j < sets.length; j++) {
        s = sets[j]; reps = kidsOf(s, 'Representation'); codecs = []; maxW = 0; maxH = 0;
        mime = attrOf([s].concat(reps), 'mimeType');
        kind = s.getAttribute('contentType') || mime.split('/')[0] || '?';
        for (k = 0; k < reps.length; k++) {
          r = reps[k]; x = attrOf([r, s], 'codecs');
          if (x && codecs.indexOf(x) < 0) { codecs.push(x); }
          if (+attrOf([r, s], 'height') > maxH) { maxH = +attrOf([r, s], 'height'); maxW = +attrOf([r, s], 'width'); }
        }
        tpl = null; sb = null;
        for (k = 0, list = [reps[0], s, p]; k < list.length; k++) {
          if (list[k] && !tpl && !sb) { tpl = kidsOf(list[k], 'SegmentTemplate')[0] || null; sb = tpl ? null : (kidsOf(list[k], 'SegmentBase')[0] || kidsOf(list[k], 'SegmentList')[0] || null); }
        }
        addr = '?';
        if (tpl) {
          x = kidsOf(tpl, 'SegmentTimeline').length > 0;
          if (x) { timeline = true; }
          addr = 'SegmentTemplate ' + (/\$Time\$/.test(tpl.getAttribute('media') || '') ? '$Time$' : '$Number$') + (x ? ' + SegmentTimeline' : ' (fast segmentlängd)');
        } else if (sb) { addr = (sb.localName || sb.nodeName) + (sb.getAttribute('indexRange') ? ' (en fil, index ' + sb.getAttribute('indexRange') + ')' : ''); }
        for (k = 0; k < codecs.length; k++) {
          x = codecs[k].toLowerCase();
          if (kind === 'video') { if (/^avc[13]/.test(x)) { vAvc = true; } else if (vOther.indexOf(x.split('.')[0]) < 0) { vOther.push(x.split('.')[0]); } }
          if (kind === 'audio') { if (/^mp4a/.test(x)) { aAac = true; } else if (aOther.indexOf(x.split('.')[0]) < 0) { aOther.push(x.split('.')[0]); } }
        }
        txt = kind + ' ' + mime + ' · codecs ' + (codecs.join(', ') || '(anges inte)') + ' · ' + reps.length + ' varianter' + (maxH ? ' upp till ' + maxW + '×' + maxH : '') +
          (s.getAttribute('lang') ? ' · språk ' + s.getAttribute('lang') : '') + ' · segment: ' + addr;
        if (!kinds[txt]) { kinds[txt] = 1; if (keysOf(kinds).length <= 8) { info.lines.push((periods.length > 1 ? 'period ' + (i + 1) + ': ' : '') + txt); } }
        if (i === 0 && reps[0] && !info.init[kind] && (kind === 'video' || kind === 'audio')) {
          d = baseOf(url, [mpd, p, s, reps[0]]);
          if (tpl && tpl.getAttribute('initialization')) {
            info.init[kind] = { url: absUrl(d, tpl.getAttribute('initialization').replace(/\$RepresentationID\$/g, reps[0].getAttribute('id') || '').replace(/\$Bandwidth\$/g, reps[0].getAttribute('bandwidth') || '').replace(/\$\$/g, '$')), range: '' };
          } else if (sb) {
            x = kidsOf(sb, 'Initialization')[0];
            info.init[kind] = { url: x && x.getAttribute('sourceURL') ? absUrl(d, x.getAttribute('sourceURL')) : d, range: (x && x.getAttribute('range')) || '0-8191' };
          }
        }
      }
    }
    list = allByLocal(doc, 'ContentProtection');
    for (i = 0; i < list.length; i++) {
      cp = cpInfo(list[i]);
      if (cp.kid) { kidSet[cp.kid.toLowerCase()] = 1; }
      key = cp.low + '|' + cp.value + '|' + cp.kid + '|' + cp.pssh.length + '|' + (cp.hasPro ? 1 : 0) + '|' + cp.lic;
      if (seen[key]) { continue; }
      seen[key] = 1;
      cp.where = (list[i].parentNode && (list[i].parentNode.localName || list[i].parentNode.nodeName)) || '';
      info.cps.push(cp);
      if (cp.low === MP4PROT && cp.value) { info.value = cp.value.toLowerCase(); }
      if (cp.low !== MP4PROT) { (cp.ks ? known : unknown).push(cp.name + (cp.shakaKnows ? '' : ' [inte i Shakas tabell]')); }
      if (cp.ks) {
        if (!info.ks[cp.ks]) { info.ks[cp.ks] = { laUrl: '', from: '' }; }
        if (cp.lic && !info.ks[cp.ks].laUrl) { info.ks[cp.ks].laUrl = cp.lic; info.ks[cp.ks].from = cp.pro && cp.pro.laUrl ? 'PlayReady-huvudets LA_URL' : 'manifestets Laurl-element'; }
        if (cp.ks === PR && cp.pro && !info.pr) { info.pr = cp.pro; }
      }
    }
    if (!info.cps.length) { info.lines.push('inga ContentProtection-element: manifestet anger ingen kryptering'); }
    for (i = 0; i < info.cps.length; i++) {
      cp = info.cps[i]; x = [];
      for (j = 0; j < cp.pssh.length; j++) { x.push(cp.pssh[j].info ? sysName(cp.pssh[j].info.sys) + ', v' + cp.pssh[j].info.ver + ', ' + cp.pssh[j].info.dataLen + ' byte data' : 'oläsbar'); }
      info.lines.push('ContentProtection ' + (i + 1) + '/' + info.cps.length + ' (i ' + cp.where + '): schemeIdUri="' + cp.scheme + '" → ' + cp.name +
        ' · value="' + cp.value + '" · default_KID=' + (cp.kid || '(saknas)') +
        ' · cenc:pssh: ' + (x.length ? 'ja (' + x.join('; ') + ')' : 'nej') + ' · mspr:pro: ' + (cp.hasPro ? 'ja (' + cp.proBytes.length + ' byte)' : 'nej') +
        (cp.pro ? ' · LA_URL i PlayReady-huvudet: ' + (cp.pro.laUrl || '(saknas)') : '') + (cp.laurl ? ' · Laurl: ' + cp.laurl : '') +
        (cp.other.length ? ' · övriga barn: ' + cp.other.join(', ') : ''));
    }
    if (info.cps.length) {
      info.lines.push('krypteringsschema enligt manifestet (value): ' + (info.value || 'anges inte') + ' · skyddssystem appen kan mappa: ' + (known.join(', ') || 'INGA') + (unknown.length ? ' · övriga: ' + unknown.join(', ') : ''));
      x = false;
      for (i = 0; i < info.cps.length; i++) { if (info.cps[i].low !== MP4PROT && info.cps[i].shakaKnows) { x = true; } }
      d = false;
      for (i = 0; i < info.cps.length; i++) { if (info.cps[i].low !== MP4PROT) { d = true; } }
      if (d && !x) {
        info.lines.push('FÖRKLARING till Shaka-fel 6000: inget schemeIdUri står i Shaka 2.5:s tabell (Widevine/PlayReady/ClearKey som urn:uuid:…). ' +
          (keysOf(info.ks).length ? 'Appen mappar nu själv: ' + keysOf(info.ks).join(', ') + '.' : 'Manifestet nämner varken PlayReady eller Widevine – TV:ns DRM-moduler kan då inte användas för den här strömmen.'));
      } else if (!d) {
        info.lines.push('manifestet anger bara gemensam kryptering utan att nämna skyddssystem; Shaka antar då alla system och behöver licensadress från SVT:s JSON');
      }
    }
    if (periods.length > 1) { info.warn.push('flera perioder (' + periods.length + ') – äldre TV-spelare klarar ofta bara en'); }
    if ((mpd.getAttribute('type') || '') === 'dynamic') { info.warn.push('dynamiskt (direktsänt) manifest'); }
    if (timeline) { info.warn.push('SegmentTimeline – stöds inte av alla äldre TV-spelare'); }
    if (vOther.length) { info.warn.push('video i ' + vOther.join('/') + (vAvc ? ' (H.264 finns också)' : ' och INGEN H.264-variant – webOS 3.x-webbläsaren (MSE) spelar bara H.264')); }
    if (aOther.length) { info.warn.push('ljud i ' + aOther.join('/') + (aAac ? ' (AAC finns också)' : ' och INGET AAC-spår – MSE på webOS 3.x spelar normalt bara AAC')); }
    if (info.value && info.value !== 'cenc') { info.warn.push('krypteringsschema ' + info.value + ' (inte cenc) – se init-segmentet nedan'); }
    if (keysOf(kidSet).length > 1) { info.warn.push(keysOf(kidSet).length + ' olika nyckel-id (olika nycklar för olika spår/kvaliteter)'); }
    info.lines.push(info.warn.length ? 'OBS, sådant äldre spelare kan ha svårt med: ' + info.warn.join(' · ') : 'inga kända svårigheter för äldre spelare i manifestets uppbyggnad (en period, H.264/AAC, ingen SegmentTimeline)');
    return info;
  }

  function getBytes(url, range, tag, cb) {
    var x = new XMLHttpRequest(), done = false, t0 = now();
    function fin(ok, label) {
      if (done) { return; }
      done = true;
      var b = null;
      try { if (ok && x.response) { b = new Uint8Array(x.response); } } catch (e) {}
      logEvent('req', '[' + tag + '] ' + (b ? 'OK ' : 'FEL ') + label + (b ? ' · ' + b.length + ' byte' : '') + ' · ' + (now() - t0) + ' ms', url);
      cb(b);
    }
    try {
      x.open('GET', url, true);
      x.responseType = 'arraybuffer';
      x.timeout = 8000;
      if (range) { x.setRequestHeader('Range', 'bytes=' + range); }
      x.onload = function () { fin(x.status >= 200 && x.status < 300, 'HTTP ' + x.status); };
      x.ontimeout = function () { fin(false, 'tidsgräns (inget svar)'); };
      x.onerror = function () { fin(false, statusText(x.status, false)); };
      x.send();
    } catch (e2) { fin(false, 'fel: ' + (e2 && e2.message)); }
  }
  /* Läser rubrikfälten i ett init-segment: spårtyp, sample entry, sinf/frma/schm/tenc och vilka pssh-system som finns. */
  function parseInit(b) {
    var res = { tracks: [], pssh: [], boxes: [] }, cur = null, CONT = { moov: 1, trak: 1, mdia: 1, minf: 1, stbl: 1, mvex: 1, sinf: 1, schi: 1 }, guard = 0;
    function walk(o, end, top) {
      var size, type, hdr, n, p, i, es, q;
      while (o + 8 <= end && guard++ < 400) {
        size = u32(b, o); type = fourcc(b, o + 4); hdr = 8;
        if (size === 1) { size = u32(b, o + 12); hdr = 16; }
        if (size === 0) { size = end - o; }
        if (size < hdr) { return; }
        if (top) { res.boxes.push(type); }
        if (o + size > end) { if (!CONT[type]) { return; } size = end - o; }     // avklippt svar: läs det som finns
        if (type === 'trak') { cur = { handler: '?', entry: '', frma: '', schm: '', tenc: null }; res.tracks.push(cur); }
        if (type === 'pssh') { res.pssh.push(hexOf(b, o + 12, 16)); }
        else if (type === 'hdlr' && cur) { cur.handler = fourcc(b, o + 16); }
        else if (type === 'stsd' && cur) {
          n = u32(b, o + 12); p = o + 16;
          for (i = 0; i < n && p + 8 <= o + size; i++) {
            es = u32(b, p); if (es < 8) { break; }
            if (!cur.entry) { cur.entry = fourcc(b, p + 4); }
            for (q = p + 12; q + 4 <= p + es && q + 4 <= end; q++) {
              if (b[q] === 115 && b[q + 1] === 105 && b[q + 2] === 110 && b[q + 3] === 102) { walk(q - 4, Math.min(p + es, end), false); break; }
            }
            p += es;
          }
        }
        else if (type === 'frma' && cur) { cur.frma = fourcc(b, o + 8); }
        else if (type === 'schm' && cur) { cur.schm = fourcc(b, o + 12); }
        else if (type === 'tenc' && cur && o + 32 <= end) {
          cur.tenc = { ver: b[o + 8], crypt: b[o + 13] >> 4, skip: b[o + 13] & 15, prot: b[o + 14], iv: b[o + 15], kid: hexOf(b, o + 16, 16), civ: (b[o + 14] && !b[o + 15] && o + 33 <= end) ? b[o + 32] : 0 };
        }
        else if (CONT[type]) { walk(o + hdr, o + size, false); }
        o += size;
      }
    }
    try { walk(0, b.length, true); } catch (e) {}
    return res;
  }
  var ENC_TEXT = {
    cenc: 'cenc (AES-CTR) – det schema som PlayReady 3.0 och Widevine på webOS 3.x är byggda för. Krypteringssättet är alltså INTE hindret.',
    cbcs: 'cbcs (AES-CBC med mönster) – kräver PlayReady 4.0 eller nyare och nyare Widevine. webOS 3.x har PlayReady 3.0, som bara kan cenc. ' +
          'TV:ns DRM-modul kan då sannolikt inte dekryptera strömmen även om licensen beviljas. Trolig förklaring till att det slutat fungera.',
    cbc1: 'cbc1 (AES-CBC, hela block) – stöds normalt inte av PlayReady 3.0/webOS 3.x.',
    cens: 'cens (AES-CTR med mönster) – stöds normalt inte av PlayReady 3.0/webOS 3.x.'
  };
  function inspectInit(info, kind, cb) {
    var loc = info.init[kind];
    if (!loc) { return cb(); }
    getBytes(loc.url, loc.range, 'init-segment ' + kind, function (b) {
      var r, i, t, names = [], line;
      if (!b) { dlog('init-segment ' + kind + ': kunde inte hämtas – krypteringsschemat kan inte läsas ur filen'); return cb(); }
      r = parseInit(b);
      for (i = 0; i < r.pssh.length; i++) { if (names.indexOf(sysName(r.pssh[i])) < 0) { names.push(sysName(r.pssh[i])); } }
      if (!r.tracks.length) { dlog('init-segment ' + kind + ': ' + b.length + ' byte, inget spår hittades (lådor: ' + r.boxes.join(', ') + ')'); return cb(); }
      for (i = 0; i < r.tracks.length; i++) {
        t = r.tracks[i];
        line = 'init-segment ' + kind + ': ' + b.length + ' byte · spår ' + t.handler + ' · sample entry ' + (t.entry || '?') + (t.frma ? ' (original ' + t.frma + ')' : '');
        if (t.schm || t.tenc) {
          line += ' · schm=' + (t.schm || '(saknas)');
          if (t.tenc) {
            line += ' · tenc: skyddad=' + t.tenc.prot + ', IV ' + (t.tenc.iv || t.tenc.civ) + ' byte' + (t.tenc.civ ? ' (konstant)' : '') +
              (t.tenc.ver > 0 || t.tenc.crypt || t.tenc.skip ? ', mönster ' + t.tenc.crypt + ':' + t.tenc.skip : '') + ', KID ' + uuidFmt(t.tenc.kid);
          }
          if (t.schm && (kind === 'video' || !info.enc)) { info.enc = t.schm; }
        } else { line += ' · ingen kryptering angiven (ingen sinf/schm)'; }
        line += ' · pssh i filen: ' + (names.join(', ') || 'ingen');
        dlog(line);
      }
      info.initPssh = (info.initPssh || []).concat(r.pssh);
      cb();
    });
  }
  /* Hämtar och analyserar manifest + init-segment en gång per adress. cb(info) – info.ok=false om det inte är DASH. */
  var streamCache = {};
  function inspectStream(url, fmt, cb) {
    if (streamCache[url]) { return cb(streamCache[url]); }
    get(url, 'MPD ' + fmt, function (err, text, status) {
      var info, i;
      if (err || !text) {
        dlog('MPD: kunde inte hämtas av appen (' + (err ? err.label : 'tomt svar') + ') – analysen uteblir, uppspelningen provas ändå');
        return cb(null);
      }
      info = analyseMpd(text, url);
      for (i = 0; i < info.lines.length; i++) { dlog('MPD: ' + info.lines[i]); }
      if (!info.ok) { return cb(info); }
      streamCache[url] = info;
      inspectInit(info, 'video', function () {
        inspectInit(info, 'audio', function () {
          var e = info.enc || info.value;
          if (info.enc && info.value && info.enc !== info.value) { dlog('OBS: manifestet säger ' + info.value + ' men init-segmentet säger ' + info.enc); }
          if (e) { dlog('KRYPTERING: ' + (ENC_TEXT[e] || e + ' – okänt schema')); info.enc = e; }
          else if (info.cps.length) { dlog('KRYPTERING: schemat gick inte att läsa (varken value i manifestet eller schm i init-segmentet)'); }
          if (info.ks[PR] && !info.pr && (info.initPssh || []).indexOf(SYS_PR) < 0) { dlog('OBS: PlayReady nämns men varken manifestet eller init-segmentet innehåller något PlayReady-huvud – TV:n har då inget att begära licens med'); }
          cb(info);
        });
      });
    }, 10000);
  }

  /* Shakas customScheme: mappar ContentProtection-element som Shaka 2.5 inte har i sin tabell. */
  function mapScheme(el, noted) {
    var cp, init = [], i;
    try { cp = cpInfo(el); } catch (e) { return null; }
    if (!cp.ks) { return null; }
    for (i = 0; i < cp.pssh.length; i++) { if (cp.pssh[i].bytes) { init.push({ initData: cp.pssh[i].bytes, initDataType: 'cenc', keyId: null }); } }
    if (!init.length && cp.proBytes && cp.ks === PR) { init.push({ initData: proToPssh(cp.proBytes), initDataType: 'cenc', keyId: null }); }
    if (!noted[cp.low]) { noted[cp.low] = 1; dlog('Shaka: schemeIdUri "' + cp.scheme + '" mappas av appen till ' + cp.ks + (init.length ? ' (init-data ur manifestet, ' + init.length + ' st)' : ' (init-data tas ur mediafilen)')); }
    return [{ keySystem: cp.ks, licenseServerUri: '', distinctiveIdentifierRequired: false, persistentStateRequired: false,
              audioRobustness: '', videoRobustness: '', serverCertificate: null, initData: init, keyIds: [] }];
  }
  /* Shaka 2.5 läser inte mspr:pro. Finns PlayReady-huvudet bara där läggs samma huvud till som cenc:pssh (det nyare Shaka gör själv). */
  function addPsshFromPro(buf) {
    var bin = '', u8 = new Uint8Array(buf), i, text, doc, list, cp, n = 0, node, out, res;
    try {
      for (i = 0; i < u8.length; i++) { bin += String.fromCharCode(u8[i]); }
      text = decodeURIComponent(window.escape(bin));
      if (text.indexOf(':pro') < 0) { return null; }
      doc = parseXml(text);
      if (!doc) { return null; }
      list = allByLocal(doc, 'ContentProtection');
      for (i = 0; i < list.length; i++) {
        cp = cpInfo(list[i]);
        if (cp.shakaKnows && cp.ks === PR && cp.proBytes && !cp.pssh.length) {
          node = doc.createElementNS(CENC_NS, 'cenc:pssh');
          node.appendChild(doc.createTextNode(bytesB64(proToPssh(cp.proBytes))));
          list[i].appendChild(node); n++;
        }
      }
      if (!n) { return null; }
      out = window.unescape(encodeURIComponent(new window.XMLSerializer().serializeToString(doc)));
      res = new Uint8Array(out.length);
      for (i = 0; i < out.length; i++) { res[i] = out.charCodeAt(i); }
      dlog('Shaka: PlayReady-huvudet fanns bara som mspr:pro; samma huvud läggs till som cenc:pssh i ' + n + ' element så att Shaka 2.5 hittar det');
      return res.buffer;
    } catch (e) { return null; }
  }
  /* Frågar TV:n om varje nyckelsystem, både med TV:ns egen (äldre) EME och genom Shakas anpassning. cb() */
  function nativeEme() {
    return NATIVE_EME.std ? 'standard' : (NATIVE_EME.webkit ? 'äldre (webkit-prefix)' : (NATIVE_EME.plain ? 'äldre (0.1b utan prefix)' : (NATIVE_EME.ms ? 'äldre (ms-prefix)' : 'saknas')));
  }
  function ksProbe(list, cb) {
    var mp4 = 'video/mp4; codecs="avc1.64001f"', i = 0;
    function next() {
      var ks = list[i++], line, c = '';
      if (!ks) { return cb(); }
      line = 'nyckelsystem ' + ks + ': ';
      if (NATIVE_EME.webkit || NATIVE_EME.plain) {
        try { c = video.canPlayType(mp4, ks); } catch (e) { c = 'fel'; }
        line += 'TV:ns egen EME (' + (NATIVE_EME.webkit ? 'webkitGenerateKeyRequest finns' : 'generateKeyRequest finns') + ') canPlayType → "' + c + '"';
      } else { line += 'prefixad EME (webkitGenerateKeyRequest) finns inte'; }
      if (!navigator.requestMediaKeySystemAccess) { dlog(line + ' · requestMediaKeySystemAccess finns inte'); return next(); }
      line += ' · requestMediaKeySystemAccess' + (NATIVE_EME.std ? '' : ' (via Shakas anpassning)') + ' → ';
      try {
        navigator.requestMediaKeySystemAccess(ks, [{ initDataTypes: ['cenc'], videoCapabilities: [{ contentType: mp4 }] }]).then(
          function () { dlog(line + 'FINNS'); next(); }, function () { dlog(line + 'finns inte'); next(); });
      } catch (e2) { dlog(line + 'fel'); next(); }
    }
    next();
  }

  /* ----- Videoelementets händelser och läge under startfönstret ----- */

  var WATCH_EV = ['loadstart', 'durationchange', 'loadedmetadata', 'loadeddata', 'canplay', 'canplaythrough', 'play', 'playing', 'waiting', 'stalled',
    'suspend', 'abort', 'emptied', 'error', 'ended', 'pause', 'seeking', 'seeked', 'resize', 'progress', 'timeupdate',
    'encrypted', 'webkitneedkey', 'webkitkeymessage', 'webkitkeyadded', 'webkitkeyerror', 'umsmediainfo'];   // umsmediainfo: webOS-händelse, inte dokumenterad av LG
  var RS_NAMES = ['HAVE_NOTHING', 'HAVE_METADATA', 'HAVE_CURRENT_DATA', 'HAVE_FUTURE_DATA', 'HAVE_ENOUGH_DATA'];
  var NS_NAMES = ['NETWORK_EMPTY', 'NETWORK_IDLE', 'NETWORK_LOADING', 'NETWORK_NO_SOURCE'];
  var MEDIA_ERR = ['', 'ABORTED', 'NETWORK', 'DECODE', 'SRC_NOT_SUPPORTED', 'ENCRYPTED'];
  var watch = null;
  function vState() {
    var b = '–', t = 0;
    try { if (video.buffered && video.buffered.length) { b = video.buffered.start(0).toFixed(1) + '–' + video.buffered.end(video.buffered.length - 1).toFixed(1) + ' s'; } } catch (e) {}
    try { t = video.currentTime || 0; } catch (e2) {}
    return 'readyState ' + video.readyState + ' (' + (RS_NAMES[video.readyState] || '?') + '), networkState ' + video.networkState + ' (' + (NS_NAMES[video.networkState] || '?') + ')' +
      ', t=' + t.toFixed(1) + ', buffrat ' + b + (video.videoWidth ? ', bild ' + video.videoWidth + '×' + video.videoHeight : '') +
      (video.error ? ', fel ' + video.error.code + ' (' + (MEDIA_ERR[video.error.code] || '?') + ')' : '');
  }
  function watchStop() {
    var w = watch, i;
    if (!w) { return; }
    watch = null;
    clearInterval(w.timer);
    for (i = 0; i < WATCH_EV.length; i++) { video.removeEventListener(WATCH_EV[i], w.fn, false); }
  }
  function watchStart(run, secs) {
    watchStop();
    var w = { counts: {}, lines: 0, t0: now(), run: run, quiet: { progress: 1, timeupdate: 1, suspend: 1, stalled: 1, waiting: 1 } }, i;
    function summary() {
      var a = [], k;
      for (k in w.counts) { if (w.counts.hasOwnProperty(k)) { a.push(k + (w.counts[k] > 1 ? '×' + w.counts[k] : '')); } }
      return a.join(', ') || 'inga';
    }
    w.fn = function (ev) {
      var n = ev.type, x = '', d;
      w.counts[n] = (w.counts[n] || 0) + 1;
      if (watch !== w || w.lines > 45 || (w.quiet[n] && w.counts[n] > 1)) { return; }
      if (n === 'error') { x = ' kod ' + (video.error ? video.error.code + ' (' + (MEDIA_ERR[video.error.code] || '?') + ')' + (video.error.message ? ' ' + tidy(video.error.message).slice(0, 120) : '') : '? (inget felobjekt)'); }
      if (n === 'webkitkeyerror') { x = ' kod ' + (ev.errorCode ? ev.errorCode.code : '?') + ', systemkod ' + (ev.systemCode !== undefined ? ev.systemCode : '?'); }
      if (n === 'webkitkeymessage') { x = ' (licensfråga från DRM-modulen, ' + (ev.message ? ev.message.length || ev.message.byteLength || 0 : 0) + ' byte' + (ev.defaultURL ? ', modulens förvalda adress: ' + hostOf(ev.defaultURL) : '') + ')'; }
      if (n === 'webkitneedkey' || n === 'encrypted') { x = ' (init-data ' + (ev.initData ? ev.initData.length || ev.initData.byteLength || 0 : 0) + ' byte)'; }
      if (n === 'umsmediainfo') { d = ev.detail; try { x = ' ' + tidy(typeof d === 'string' ? d : JSON.stringify(d)).slice(0, 300); } catch (e) {} }
      w.lines++;
      playLog('video-händelse ' + n + x + ' · ' + ((now() - w.t0) / 1000).toFixed(1) + ' s · ' + vState());
    };
    for (i = 0; i < WATCH_EV.length; i++) { video.addEventListener(WATCH_EV[i], w.fn, false); }
    w.timer = setInterval(function () {
      var s = Math.round((now() - w.t0) / 1000);
      if (watch !== w) { return; }
      playLog('läge efter ' + s + ' s: ' + vState() + (video.mediaId ? ', mediaId ' + video.mediaId : '') + ' · händelser hittills: ' + summary() +
        (run.lic ? ' · licensfrågor: ' + run.lic.req + ' skickade, ' + run.lic.res + ' svar' : ''));
      if (s >= secs + 4 || run.started || run.failed) { clearInterval(w.timer); }
    }, 5000);
    watch = w;
  }

  /* ----- Jämförelsetest: SVT:s DASH UTAN kopieringsskydd ----- */

  function dashTest(mode, v, rebuild) {
    var cands = [], seen = {}, i, tried = 0, what = mode === 'ndash' ? 'TV:ns egen spelare' : 'Shaka/MSE';
    function note(s) { v.note = s; if (v === cur()) { render(v); } }
    function addAll(l) { var k; for (k = 0; l && k < l.length; k++) { if (isPlayable(l[k]) && !seen[l[k].url]) { seen[l[k].url] = 1; cands.push(l[k]); } } }
    addAll(homeLists.pop); addAll(homeLists.latest);
    playLog('DASH-TEST (' + what + ', utan DRM): letar efter en titel utan kopieringsskydd som har DASH-format…');
    function start(j, name, live) {
      var refs = [], k;
      for (k = 0; k < (j.videoReferences || []).length; k++) { if (j.videoReferences[k].url && isDashRef(j.videoReferences[k])) { refs.push(j.videoReferences[k]); } }
      if (!refs.length) { return false; }
      refs.sort(function (a, b) { return rankDrmRef(b) - rankDrmRef(a); });
      playLog('DASH-TEST: använder ”' + name + '”' + (live ? ' (direktsändning)' : '') + ', format ' + refs[0].format + ' (drmCopyProtection=false)');
      rebuild();
      function go() { startPlayback([{ ref: refs[0], mode: mode, lic: {} }], 'DASH-test: ' + name, live, [], null, null, false, mode === 'ndash' ? 'TV:ns egen spelare' : 'Shaka/MSE'); }
      if (mode === 'shaka') { loadShaka(go); } else { go(); }
      return true;
    }
    function fallback() {
      fetchVideoJson('ch-svt1', function (err, j) {
        if (v !== cur()) { return; }
        if (j && j.rights && j.rights.drmCopyProtection === false && start(j, 'SVT1', true)) { return; }
        playLog('DASH-TEST: Misslyckades – hittade ingen titel utan kopieringsskydd med DASH-format');
        rebuild('Hittade ingen titel utan kopieringsskydd som har ett DASH-format. Testet kunde inte köras.');
      });
    }
    function next() {
      var p = cands[i++];
      if (v !== cur()) { return; }
      if (!p || tried >= 8) { return fallback(); }
      tried++;
      function withId(id) {
        fetchVideoJson(id, function (err, j) {
          if (v !== cur()) { return; }
          if (j && j.rights && j.rights.drmCopyProtection === false && !j.live && start(j, p.name, false)) { return; }
          next();
        });
      }
      if (p.svtId) { return withId(p.svtId); }
      resolveSvtId(p.url, function (err, id) { if (id) { withId(id); } else { next(); } });
    }
    i = 0;
    note('Letar efter en titel utan kopieringsskydd…');
    next();
  }

  /* ----- Luna: LG:s DRM-tjänst (L1, L2) ----- */

  function lunaAvailable() {
    return typeof window.PalmServiceBridge === 'function' || !!(window.webOS && window.webOS.service && window.webOS.service.request);
  }
  function lunaErr(r) {
    if (!r) { return ' (inget svar)'; }
    return (r.errorCode !== undefined ? ' (felkod ' + r.errorCode + ')' : '') + (r.errorText ? ' ' + String(r.errorText).slice(0, 200) : '');
  }
  /* cb(svar). Returnerar {cancel()} så att en prenumeration kan avslutas. */
  function lunaCall(method, params, cb) {
    var b = null, h = { cancel: function () {} }, req;
    function reply(msg) {
      var o = msg;
      if (typeof msg === 'string') { try { o = JSON.parse(msg); } catch (e) { o = { returnValue: false, errorText: 'oläsbart svar' }; } }
      try { cb(o || { returnValue: false }); } catch (e2) { logEvent('info', 'FEL i Luna-svar: ' + (e2 && e2.message)); }
    }
    try {
      if (typeof window.PalmServiceBridge === 'function') {
        b = new window.PalmServiceBridge();
        b.onservicecallback = reply;
        h.cancel = function () { try { b.cancel(); } catch (e3) {} };
        b.call(DRM_URI + method, JSON.stringify(params));
      } else if (window.webOS && window.webOS.service && window.webOS.service.request) {
        req = window.webOS.service.request(DRM_URI.replace(/\/$/, ''), { method: method, parameters: params, subscribe: !!params.subscribe, onSuccess: reply, onFailure: reply });
        h.cancel = function () { try { req.cancel(); } catch (e4) {} };
      } else {
        setTimeout(function () { reply({ returnValue: false, errorText: 'Luna-brygga saknas (inte en webOS-TV)' }); }, 0);
      }
    } catch (e5) { setTimeout(function () { reply({ returnValue: false, errorText: 'undantag: ' + (e5 && e5.message) }); }, 0); }
    return h;
  }
  function xmlEsc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&apos;'); }
  var PR_NS = '<?xml version="1.0" encoding="utf-8"?><PlayReadyInitiator xmlns="http://schemas.microsoft.com/DRM/2007/03/protocols/">';
  function runLuna(a, step, url, run) {
    var lic = step.lic[PR] || null, msgs = [], t = 'DRM/Luna: ', pro = (step.info && step.info.pr) || null;
    if (step.info && step.info.ok && !step.info.ks[PR]) { playLog(t + 'OBS: manifestet nämner inte PlayReady – TV:ns PlayReady-tjänst har troligen inget att arbeta med'); }
    playLog(t + 'OBS: licensfrågan görs här av TV:ns DRM-tjänst, inte av appen. Appen ser varken frågan eller svaret – bara rättighetsfel (getRightsError) och videoelementets händelser nedan.');
    if (!lunaAvailable()) { return run.fail('LG:s DRM-tjänst finns inte här (Luna-brygga saknas)'); }
    function ok() { return attempt === a && !run.failed; }
    playLog(t + 'load (drmType playready, appId ' + APP_ID + ')…');
    lunaCall('load', { drmType: 'playready', appId: APP_ID }, function (r) {
      if (!r || r.returnValue === false || !r.clientId) {
        return run.fail('load misslyckades' + lunaErr(r));
      }
      if (!ok()) { lunaCall('unload', { clientId: r.clientId }, function () {}); return; }
      luna.clientId = r.clientId; luna.msgIds = [];
      playLog(t + 'load OK, clientId ' + r.clientId);
      luna.sub = lunaCall('getRightsError', { clientId: r.clientId, subscribe: true }, function (m) {
        if (!ok() || !m) { return; }
        if (typeof m.errorState !== 'number') { playLog(t + 'getRightsError-prenumeration: ' + JSON.stringify(m).slice(0, 300)); return; }
        if (m.contentId && luna.msgIds.length && luna.msgIds.indexOf(m.contentId) < 0) {     // gäller en annan app
          playLog(t + 'getRightsError: meddelande för annat contentId (' + String(m.contentId).slice(0, 40) + ', errorState ' + m.errorState + ') – ignoreras');
          return;
        }
        playLog(t + 'rättighetsfel: ' + JSON.stringify(m).slice(0, 400));
        run.fail('rättighetsfel errorState ' + m.errorState, { title: 'TV:ns DRM-modul fick ingen giltig licens från SVT.',
          detail: 'Besked från TV:ns DRM-tjänst: ' + (m.errorState === 0 ? 'licens saknas' : 'ogiltig licens') + ' (errorState ' + m.errorState + ')' +
            (m.rightIssueUrl || m.rightsIssuerUrl ? '\nLicensserver: ' + hostOf(m.rightIssueUrl || m.rightsIssuerUrl) : '') });
      });
      if (lic && lic.url) { msgs.push(['licensadress (LicenseServerUriOverride)', PR_NS + '<LicenseServerUriOverride><LA_URL>' + xmlEsc(lic.url) + '</LA_URL></LicenseServerUriOverride></PlayReadyInitiator>']); }
      else if (pro && pro.wrm && !step.variant) {
        /* L2: LG:s eget exempel – PlayReadyInitiator/LicenseAcquisition/Header med strömmens WRMHEADER, oförändrat. */
        playLog(t + 'SVT:s JSON anger ingen PlayReady-licensadress; skickar strömmens eget PlayReady-huvud (LA_URL: ' + (pro.laUrl ? hostOf(pro.laUrl) : 'saknas') + ') enligt LG:s exempel');
        msgs.push(['strömmens PlayReady-huvud (LicenseAcquisition)', PR_NS + '<LicenseAcquisition><Header>' + pro.wrm + '</Header></LicenseAcquisition></PlayReadyInitiator>']);
      } else if (pro && isHttp(pro.laUrl)) {
        playLog(t + 'SVT:s JSON anger ingen PlayReady-licensadress; anger den adress strömmens PlayReady-huvud själv pekar ut (' + hostOf(pro.laUrl) + ')');
        msgs.push(['licensadress ur strömmens PlayReady-huvud (LicenseServerUriOverride)', PR_NS + '<LicenseServerUriOverride><LA_URL>' + xmlEsc(pro.laUrl) + '</LA_URL></LicenseServerUriOverride></PlayReadyInitiator>']);
      } else { playLog(t + 'SVT anger ingen PlayReady-licensadress och appen hittade inget PlayReady-huvud i manifestet; inget DRM-meddelande skickas (TV:n får klara sig med det som finns i mediafilen)'); }
      if (lic && lic.customData) { msgs.push(['customData från SVT (SetCustomData)', PR_NS + '<SetCustomData><CustomData>' + xmlEsc(lic.customData) + '</CustomData></SetCustomData></PlayReadyInitiator>']); }
      if (lic && keysOf(lic.headers).length) { playLog(t + 'OBS: SVT anger HTTP-huvuden för licensfrågan (' + keysOf(lic.headers).join(', ') + '). TV:ns DRM-tjänst gör frågan själv och kan inte skicka dem.'); }
      function send(n) {
        if (!ok()) { return; }
        if (n >= msgs.length) { return startNative(); }
        playLog(t + 'sendDrmMessage: ' + msgs[n][0] + '…');
        lunaCall('sendDrmMessage', { clientId: luna.clientId, msgType: 'application/vnd.ms-playready.initiator+xml', msg: msgs[n][1], drmSystemId: 'urn:dvb:casystemid:19219' }, function (s) {
          if (!ok()) { return; }
          playLog(t + 'sendDrmMessage svar: ' + JSON.stringify(s || {}).slice(0, 500));
          if (!s || s.returnValue === false) { return run.fail('sendDrmMessage misslyckades' + lunaErr(s)); }
          if (s.msgId) { luna.msgIds.push(s.msgId); }
          if (s.resultCode !== undefined && s.resultCode !== 0) {
            return run.fail('sendDrmMessage resultCode ' + s.resultCode, { title: 'TV:ns DRM-tjänst kunde inte behandla licensuppgifterna.',
              detail: 'resultCode ' + s.resultCode + ' (' + (['', 'okänt fel', 'kan inte behandla begäran', 'okänd meddelandetyp', 'användarens medgivande krävs'][s.resultCode] || 'okänd kod') + ')' +
                (s.resultMsg ? '\nSvar: ' + tidy(s.resultMsg) : '') });
          }
          send(n + 1);
        });
      }
      function startNative() {
        var opt = step.variant ? { option: { drm: { type: 'playready', clientId: luna.clientId } } }
                               : { mediaTransportType: 'MPEG-DASH', option: { drm: { type: 'playready', clientId: luna.clientId } } };
        var type = (step.variant ? 'application/dash+xml' : 'video/mp4') + ';mediaOption=' + encodeURIComponent(JSON.stringify(opt));
        var src = document.createElement('source');
        playLog(t + 'startar TV:ns egen spelare med <source type="' + (step.variant ? 'application/dash+xml' : 'video/mp4') + ';mediaOption=' + JSON.stringify(opt) + '">');
        src.setAttribute('src', url);
        src.setAttribute('type', type);
        src.onerror = function () { run.fail('TV-spelaren kunde inte öppna strömmen (källfel)'); };
        video.appendChild(src);
        try { video.load(); } catch (e) {}
        safePlay(run);
      }
      send(0);
    });
  }

  /* Jämförelsetestet: SVT:s DASH utan DRM i TV:ns egen spelare, utan mediaOption. */
  function runNativeDash(url, run) {
    var src = document.createElement('source');
    playLog('DASH-TEST: TV:ns egen spelare med <source type="application/dash+xml"> utan mediaOption · canPlayType("application/dash+xml") = "' + video.canPlayType('application/dash+xml') + '"');
    src.setAttribute('src', url);
    src.setAttribute('type', 'application/dash+xml');
    src.onerror = function () { run.fail('TV-spelaren kunde inte öppna DASH-strömmen (källfel, networkState ' + video.networkState + ')'); };
    video.appendChild(src);
    try { video.load(); } catch (e) {}
    safePlay(run);
  }

  /* Frågar TV:n vad den kan. Ändrar ingenting; allt loggas. cb(rader) */
  function drmProbe(cb) {
    var lines = [], left = 1, MS = window.MediaSource || window.WebKitMediaSource, i, t;
    var mp4 = 'video/mp4; codecs="avc1.64001f"', kss = [WV, PR, 'com.youtube.playready'];
    function add(s) { lines.push(s); dlog('test: ' + s); }
    function done() { left--; if (left === 0) { cb(lines); } }
    add('EME: ' + emeKind() + ' · MediaSource: ' + (MS ? 'ja' : 'nej') + (MS && MS.isTypeSupported ? ' · H.264 ' + (MS.isTypeSupported(mp4) ? 'ja' : 'nej') + ' · HEVC ' + (MS.isTypeSupported('video/mp4; codecs="hvc1.1.6.L120.90"') ? 'ja' : 'nej') : ''));
    for (i = 0; i < kss.length; i++) {
      t = '';
      try { t = video.canPlayType(mp4, kss[i]); } catch (e) { t = 'fel'; }
      if (!NATIVE_EME.std) { add('TV:ns egen EME, canPlayType med ' + kss[i] + ': ' + (t || 'nej')); }
    }
    add('canPlayType("application/dash+xml") i TV:ns egen spelare: "' + video.canPlayType('application/dash+xml') + '"');
    if (NATIVE_EME.std) {
      for (i = 0; i < 2; i++) {
        (function (ks) {
          left++;
          try {
            navigator.requestMediaKeySystemAccess(ks, [{ initDataTypes: ['cenc'], videoCapabilities: [{ contentType: mp4 }] }]).then(
              function () { add('EME ' + ks + ': finns'); done(); }, function () { add('EME ' + ks + ': finns inte'); done(); });
          } catch (e2) { add('EME ' + ks + ': fel'); done(); }
        })(kss[i]);
      }
    }
    left++;
    if (!lunaAvailable()) { add('LG DRM-tjänst (Luna): bryggan saknas – inte en webOS-TV?'); done(); }
    else {
      lunaCall('load', { drmType: 'playready', appId: APP_ID }, function (r) {
        if (r && r.returnValue !== false && r.clientId) {
          add('LG DRM-tjänst (Luna): load playready OK (clientId ' + r.clientId + ')');
          lunaCall('unload', { clientId: r.clientId }, function () {});
        } else { add('LG DRM-tjänst (Luna): load playready misslyckades' + lunaErr(r)); }
        done();
      });
    }
    left++;
    loadShaka(function () {
      var S = window.shaka, ok = false;
      if (!S || !S.Player) { add('Shaka Player: kunde inte laddas'); return done(); }
      try { S.polyfill.installAll(); ok = S.Player.isBrowserSupported(); } catch (e3) {}
      add('Shaka Player ' + S.Player.version + ': ' + (ok ? 'webbläsaren stöds' : 'webbläsaren stöds INTE') + ' · EME efter Shakas anpassning: ' + emeKind());
      if (!ok) { return done(); }
      try {
        S.Player.probeSupport().then(function (sup) {
          var k, yes = [];
          for (k in (sup && sup.drm) || {}) { if (sup.drm.hasOwnProperty(k) && sup.drm[k]) { yes.push(k); } }
          add('Nyckelsystem enligt Shaka: ' + (yes.join(', ') || 'inga'));
          done();
        }, function () { add('Nyckelsystem enligt Shaka: frågan misslyckades'); done(); });
      } catch (e4) { done(); }
    });
    done();
  }


  /* ---------- Tangenter ---------- */

  function gridKey(v, k) {
    var n = v.rows.length, c = v.cols || COLS, i = v.idx;
    if (k === KEY.LEFT) { if (i % c > 0) { i--; } else { return toNav(); } }
    else if (k === KEY.RIGHT) { if (i < n - 1) { i++; } }
    else if (k === KEY.UP) { if (i - c >= 0) { i -= c; } else { return toNav(); } }
    else if (k === KEY.DOWN) {
      if (i + c < n) { i += c; }
      else if (Math.floor(i / c) < Math.floor((n - 1) / c)) { i = n - 1; }
    }
    else if (k === KEY.PGUP || k === KEY.RW) { i = Math.max(0, i - (v.vis || c)); }
    else if (k === KEY.PGDN || k === KEY.FF) { i = Math.min(n - 1, i + (v.vis || c)); }
    else if (k === KEY.OK) { return activate(v); }
    else { return; }
    if (i !== v.idx) { v.idx = i; kick(); }
  }
  function rowsKey(v, k, e) {
    var n = v.rows.length, step = 1;
    if (e.repeat) { v.rep = (v.rep || 0) + 1; step = v.rep > 50 ? 5 : (v.rep > 20 ? 2 : 1); } else { v.rep = 0; }
    if (k === KEY.UP) { if (v.idx > 0) { v.idx = Math.max(0, v.idx - step); kick(); } else { toNav(); } }
    else if (k === KEY.DOWN) { if (v.idx < n - 1) { v.idx = Math.min(n - 1, v.idx + step); kick(); } }
    else if (k === KEY.LEFT) { toNav(); }
    else if (k === KEY.PGUP || k === KEY.RW) { v.idx = Math.max(0, v.idx - (v.vis || 7)); kick(); }
    else if (k === KEY.RIGHT || k === KEY.PGDN || k === KEY.FF) { v.idx = Math.min(n - 1, v.idx + (v.vis || 7)); kick(); }
    else if (k === KEY.OK) { activate(v); }
  }
  var NAV_KEYS = {};
  (function () { var a = [KEY.LEFT, KEY.UP, KEY.RIGHT, KEY.DOWN, KEY.OK, KEY.PGUP, KEY.PGDN, KEY.RW, KEY.FF], i; for (i = 0; i < a.length; i++) { NAV_KEYS[a[i]] = 1; } })();

  function listKey(k, e) {
    var v = cur(), t;
    if (!v) { return; }
    t = v.type || 'list';
    if (nav.focus) {
      if (NAV_KEYS[k] || k === KEY.BACK || k === KEY.ESC || k === KEY.BACKSPACE) { e.preventDefault(); navKey(k); }
      return;
    }
    if (k === KEY.BACK || k === KEY.ESC) {
      e.preventDefault();
      if (v.isHome && (v.sIdx > 0 || (v.shelves[v.sIdx] && v.shelves[v.sIdx].col > 0))) {          // först tillbaka till början av startsidan
        if (v.shelves[v.sIdx].col > 0) { v.shelves[v.sIdx].col = 0; } else { v.sIdx = 0; }
        return kick();
      }
      return back();
    }
    if (t === 'diag') { e.preventDefault(); return diagKey(v, k); }
    if (t === 'search') { return searchKey(v, k, e); }
    if (k === KEY.BACKSPACE) { e.preventDefault(); return back(); }
    if (!NAV_KEYS[k]) { return; }
    e.preventDefault();
    if (t === 'browse') { browseKey(v, k); }
    else if (t === 'grid') { gridKey(v, k); }
    else if (t === 'show') { showKey(v, k); }
    else { rowsKey(v, k, e); }
  }

  /* Knapptryck behandlas alltid direkt: bara tillstånd och en billig omritning här. Nät och bilder väntar aldrig in. */
  document.addEventListener('keydown', onKeyDown, false);
  document.addEventListener('keyup', onKeyUp, false);
  /* LG:s pekfjärr (Magic Remote): när pekaren visas skickar webOS händelsen cursorStateChange. Loggas bara, så att nästa
     Diagnostik-bild visar om pekaren var framme när fokus inte gick att flytta. */
  document.addEventListener('cursorStateChange', function (e) {
    var vis = !!(e && e.detail && e.detail.visibility);
    if (vis) { kstat.cursor = (kstat.cursor || 0) + 1; }
    logEvent('info', 'Pekare (Magic Remote): ' + (vis ? 'visas' : 'dold'));
  }, false);

  // Fysiskt tangentbord (och fjärrkontrollens sifferknappar) i sökvyn: tecknen hamnar i sökrutan.
  document.addEventListener('keypress', function (e) {
    var v = cur(), c = e.charCode || 0;
    if (playing || !v || !v.isSearch || nav.focus || document.activeElement === inputEl || c < 32 || e.ctrlKey || e.metaKey || e.altKey) { return; }
    e.preventDefault();
    v.zone = 'input';
    setQuery(v, v.q + String.fromCharCode(c));
    render(v);
  }, false);
  inputEl.addEventListener('input', function () {
    var v = cur();
    if (v && v.isSearch) { setQuery(v, inputEl.value); }
  }, false);
  inputEl.addEventListener('focus', function () { var v = cur(); if (v && v.isSearch && v.zone !== 'input') { v.zone = 'input'; nav.focus = false; render(v); } }, false);

  // Pekare (Magic Remote) och mus: klick väljer bricka, rad, flik eller tangent.
  function findAttr(t, stop, name) {
    while (t && t !== stop && !(t.getAttribute && t.getAttribute(name) !== null)) { t = t.parentNode; }
    return (t && t !== stop) ? t : null;
  }
  $('list').addEventListener('click', function (e) {
    var v = cur(), t = findAttr(e.target, listIn, 'data-i'), i;
    if (!t || !v || playing) { return; }
    nav.focus = false;
    i = parseInt(t.getAttribute(t.getAttribute('data-r') !== null ? 'data-r' : 'data-i'), 10);
    v.idx = i;
    if (v.isSearch) { v.zone = 'list'; }
    if (v.type === 'show') { v.zone = 'eps'; }
    render(v);
    activate(v);
  }, false);
  bIn.addEventListener('click', function (e) {
    var v = cur(), t = findAttr(e.target, bIn, 'data-i'), sh, s;
    if (!t || !v || !v.isHome || playing || !t.parentNode || !t.parentNode.parentNode) { return; }
    sh = t.parentNode.parentNode;
    if (sh.parentNode !== bIn) { return; }
    s = v.shelves[parseInt(sh.getAttribute('data-i'), 10)];
    if (!s) { return; }
    nav.focus = false;
    v.sIdx = parseInt(sh.getAttribute('data-i'), 10);
    s.col = parseInt(t.getAttribute('data-i'), 10);
    render(v);
    browseKey(v, KEY.OK);
  }, false);
  chipsIn.addEventListener('click', function (e) {
    var v = cur(), t = findAttr(e.target, chipsIn, 'data-i');
    if (!t || !v || v.type !== 'show' || playing) { return; }
    nav.focus = false; v.zone = 'chips'; v.chip = clampInt(parseInt(t.getAttribute('data-i'), 10), 0, Math.max(0, v.chips.length - 1));
    if (v.chips[v.chip] && typeof v.chips[v.chip].sea === 'number' && v.seasons[v.chips[v.chip].sea]) { setSeason(v, v.chips[v.chip].sea); v.moved = true; render(v); }
    else { render(v); showKey(v, KEY.OK); }
  }, false);
  navIn.addEventListener('click', function (e) {
    var t = findAttr(e.target, navIn, 'data-n');
    if (t && !playing) { goRoot(parseInt(t.getAttribute('data-n'), 10)); }
  }, false);
  oskEl.addEventListener('click', function (e) {
    var t = findAttr(e.target, oskEl, 'data-k'), v = cur(), i;
    if (!t || !v || !v.isSearch) { return; }
    nav.focus = false;
    for (i = 0; i < oskKeys.length; i++) { if (oskKeys[i].el === t) { v.zone = 'osk'; v.kr = oskKeys[i].r; v.kc = oskKeys[i].c0; } }
    oskPress(v, t.getAttribute('data-k'));
    if (cur() === v) { render(v); }
  }, false);

  /* Lätt förhämtning: har fokus vilat 1,5 s på ett program hämtas dess sida i förväg (en i taget), så att OK öppnar den direkt. */
  var pfTimer = null, pfBusy = false;
  function focusedItem() {
    var v = cur(), s, t, r;
    if (!v || nav.focus) { return null; }
    if (v.type === 'browse') { s = v.shelves && v.shelves[v.sIdx]; t = s && s.tiles[s.col]; return t ? t.item : null; }
    if (v.type === 'grid' || (v.type === 'search' && v.zone === 'list')) { r = v.rows[v.idx]; return r ? r.item : null; }
    return null;
  }
  function prefetchWant() {
    clearTimeout(pfTimer);
    pfTimer = setTimeout(function () {
      var p = focusedItem(), c;
      if (!p || playing || pfBusy || isPlayable(p) || !p.url) { return; }
      c = cacheGet('det:' + p.url);
      if (c && now() - c.t < 600000) { return; }
      pfBusy = true;
      loadDetails(p.url, function (err, d, src, stale) { if (!stale) { pfBusy = false; } });
    }, 1500);
  }

  // Pausa och spara positionen när användaren lämnar appen
  var wasHidden = false;
  function onHide() {
    var hid = !!(document.hidden || document.webkitHidden);
    if (hid && playing) { saveProgress(); try { video.pause(); } catch (e) {} }
    if (hid) { kvFlush(); wasHidden = true; lastKey.down = false; return; }
    if (wasHidden) { wasHidden = false; onResume('appen visas igen'); }
  }
  /* Tillbaka från dolt läge (annan app, TV:ns meny, skärmsläckare): en nedtryckt knapp gäller inte längre, bildrutespärren släpps,
     fokus tas tillbaka till sidan och allt ritas om. Spelar man står videon pausad – det sägs ut, så att OK inte verkar död. */
  function onResume(why) {
    lastKey.down = false;
    logEvent('info', 'Åter i förgrunden (' + why + ') · ' + viewName() + ' · ' + posText() + ' · aktivt element: ' + actText());
    grabFocus(why);
    if (playing) {
      try { if (attempt && !attempt.next) { showOsd(video.paused ? 'Pausad – tryck OK för att fortsätta' : (attempt.live ? 'Direkt' : 'Spelar'), video.paused); } } catch (e) {}
      return;
    }
    forceRedraw();
  }
  document.addEventListener('webOSRelaunch', function () { onResume('appen startades om från hemskärmen'); }, false);
  window.addEventListener('focus', function () { lastKey.down = false; grabFocus('fönstret fick fokus'); }, false);
  window.addEventListener('blur', function () { lastKey.down = false; }, false);
  /* Inget annat än sidan (och sökrutan) ska kunna ha fokus – inte videoelementet och inget inbäddat. */
  document.addEventListener('focusin', function (e) {
    var t = e && e.target;
    if (t && t !== document.body && t !== inputEl && t !== document && t !== window) { setTimeout(function () { grabFocus('fokus flyttades till ' + (t.tagName || '?')); }, 0); }
  }, false);
  try { video.setAttribute('tabindex', '-1'); video.addEventListener('focus', function () { setTimeout(function () { grabFocus('videon tog fokus'); }, 0); }, false); } catch (eV) {}
  document.addEventListener('webkitvisibilitychange', onHide, false);
  document.addEventListener('visibilitychange', onHide, false);
  window.addEventListener('unload', function () { saveProgress(); kvFlush(); lunaRelease(); }, false);

  window.onerror = function (msg, src, line) { logEvent('info', 'FEL i appen: ' + msg + ' (rad ' + line + ')'); };

  /* Krok för tester och mätning (ändrar inget i appen). */
  window.SVTLITE = {
    perf: perf,
    go: function (name) { var i; for (i = 0; i < NAV.length; i++) { if (NAV[i][0] === name) { goRoot(i); } } },
    view: function () { var v = cur(); return v ? { type: v.type || 'list', title: v.title, idx: v.idx, zone: v.zone || '', nav: nav.focus, navIdx: nav.idx, stack: stack.length, sIdx: v.sIdx, note: v.note || '' } : null; },
    count: function (what) {
      var box = what.indexOf('browse') === 0 ? bIn : listIn, sel = what.indexOf('Img') > 0 ? 'img.ok' : '.tile';
      return mainEl.className.indexOf(what.indexOf('browse') === 0 ? 't-browse' : 't-grid') < 0 ? 0 : box.querySelectorAll(sel).length;
    },
    focus: function () {
      var v = cur(), t = v ? v.type || 'list' : '', e;
      if (nav.focus) { e = document.querySelector('#nav .nv.focus'); return e ? 'nav:' + e.textContent : ''; }
      if (t === 'browse') { e = bIn.querySelector('.tile.focus .pt'); }
      else if (t === 'grid') { e = listIn.querySelector('.tile.focus .pt'); }
      else { e = document.querySelector('#chipsIn .chip.focus') || listIn.querySelector('.erow.focus .lbl') || document.querySelector('#osk .key.focus'); }
      return e ? e.textContent : '';
    },
    rows: function () {
      var v = cur(), out = [], i, idxs;
      if (!v) { return out; }
      idxs = v.type === 'show' && v.seasons && v.seasons[v.sea || 0] ? v.seasons[v.sea || 0].idx : null;
      for (i = 0; i < (idxs ? idxs.length : v.rows.length); i++) { if (!v.rows[idxs ? idxs[i] : i].wait) { out.push(v.rows[idxs ? idxs[i] : i].label); } }
      return out;
    },
    shelves: function () {
      var v = cur(), out = [], i, j, t;
      if (!v || !v.shelves) { return out; }
      for (i = 0; i < v.shelves.length; i++) { t = []; for (j = 0; j < v.shelves[i].tiles.length; j++) { if (!v.shelves[i].tiles[j].wait) { t.push(v.shelves[i].tiles[j].label); } } out.push({ key: v.shelves[i].key, title: v.shelves[i].title, tiles: t, col: v.shelves[i].col, state: v.shelves[i].state }); }
      return out;
    },
    chips: function () { var v = cur(), out = [], i; for (i = 0; v && v.chips && i < v.chips.length; i++) { if (!v.chips[i].wait) { out.push(v.chips[i].label); } } return out; },
    /* Rått tillstånd för slumptesterna (test/t05_fuzz.py räknar själv ut var kanterna är). */
    state: function () {
      var v = cur(), sh, idxs, key;
      if (!v) { return null; }
      sh = v.shelves && v.shelves[v.sIdx];
      idxs = v.type === 'show' && v.seasons && v.seasons[v.sea || 0] ? v.seasons[v.sea || 0].idx : [];
      key = v.type === 'search' ? oskKeyAt(v.kr, v.kc) : null;
      return { sig: focusSig(), playing: playing, next: !!(attempt && attempt.next), type: v.type || 'list', title: v.title, stack: stack.length, nav: nav.focus, navIdx: nav.idx, navN: NAV.length,
               zone: v.zone || '', idx: v.idx, n: v.rows.length, cols: COLS, sIdx: v.sIdx, shelves: v.shelves ? v.shelves.length : 0, col: sh ? sh.col : -1, tiles: sh ? sh.tiles.length : 0,
               shelfKey: sh ? sh.key : '', tileId: sh ? tileId(sh.tiles[sh.col]) : '', rowId: v.rows[v.idx] ? rowId(v.rows[v.idx]) : '',
               chip: v.chip, chips: v.chips ? v.chips.length : 0, pos: idxs.indexOf(v.idx), eps: idxs.length, loading: !!v.loading, kr: v.kr, kc: v.kc, c0: key ? key.c0 : -1, c1: key ? key.c1 : -1,
               typing: document.activeElement === inputEl, busy: frameBusy, queue: kvQueue.length };
    },
    keys: function () { return { n: kstat.n, ok: kstat.ok, edge: kstat.edge, ign: kstat.ign, why: kstat.why, slow: kstat.slow, healed: kstat.healed, worst: kstat.worst, log: klog.slice(-30), line: keyLine(), jobs: keyLine(true), ls: ls, top: work.top }; },
    /* Stör appen på de sätt som nätet och tiden gör: ny hämtning av startsidans rader, ”Fortsätt titta” som kommer och går, trasigt tillstånd. */
    poke: function (what, arg) {
      var defs = shelfDefs(), i, v = cur();
      if (what === 'refresh') { for (i = 0; i < defs.length; i++) { if (defs[i].key !== 'live' && shelfData[defs[i].key] && shelfData[defs[i].key].state !== 'load') { loadShelf(defs[i], true); } } }
      else if (what === 'cont') { prog = {}; for (i = 0; i < arg; i++) { prog['FZ' + i] = { p: 100 + i, d: 1800, t: now() - i * 1000, n: 'Påbörjad ' + i, u: '/video/fz' + i + '/x/y', i: null, sp: '' }; } refreshHome(); }
      else if (what === 'corrupt' && v) { v.idx = arg; v.sIdx = arg; v.chip = arg; v.kr = arg; v.kc = arg; nav.idx = arg; if (v.shelves && v.shelves[0]) { v.shelves[0].col = arg; } render(v); }
      else if (what === 'norAF') { raf = function () {}; }
      else if (what === 'stale') { for (i in cmem) { if (cmem.hasOwnProperty(i) && i.indexOf('det:') === 0) { cmem[i].t = arg ? 0 : now() - 601000; } } }     // programsidor räknas som gamla (arg: helt glömda)
      else if (what === 'drop') { for (i in cmem) { if (cmem.hasOwnProperty(i) && i.indexOf('det:') === 0) { delete cmem[i]; } } }
      else if (what === 'watched') { for (i = 0; i < arg.length; i++) { prog[arg[i][0]] = { p: arg[i][1], d: arg[i][2], t: now() - (arg.length - i), n: arg[i][3] || arg[i][0], u: '', i: null, sp: arg[i][4] || '' }; if (arg[i][1] >= arg[i][2]) { prog[arg[i][0]].f = 1; markSeen(arg[i][0]); } } progSeq++; saveJson('prog', prog, 'soon'); refreshHome(); if (v && !v.isHome) { render(v); } }
      else if (what === 'desync' && v) { for (i = focusEls.length - 1; i >= 0; i--) { focusEls[i].className = focusEls[i].className.replace(/(^|\s)focus(?=\s|$)/g, ''); } }       // markeringen försvinner från skärmen utan att appen vet om det
      else if (what === 'freeze') { frameBusy = true; frameDirty = false; clearTimeout(frameTimer); }                                                                           // bildrutespärren fastnar
      else if (what === 'ended' && attempt) { onEnded(attempt); }
    },
    /* 0.5.2: serie-modellen, raderna i den visade säsongen, vad som spelas och vad som sparats (för test/t052_series.py). */
    series: function () {
      var v = cur(), l = v && v.isShow && v.model ? { path: v.path, model: v.model } : lastSeries, m = l && l.model, eps = [], i, p;
      if (!m) { return null; }
      for (i = 0; i < m.items.length; i++) { p = m.items[i]; eps.push({ id: p.svtId || '', url: p.url, lbl: p.lbl, code: p.code || '', sn: p.sn || 0, en: p.en === undefined ? null : p.en, ord: p.ord, kind: p.kind, sec: p.secKey, gone: isGone(p), exp: expText(p) }); }
      return { path: l.path, title: m.title, daily: m.daily, nEp: m.nEp, secs: m.secs, info: m.info, eps: eps, line: seriesLine(),
               pick: v && v.pick && v.model === m ? { i: v.pick.i, mode: v.pick.mode, id: m.items[v.pick.i].svtId || m.items[v.pick.i].url } : null };
    },
    showRows: function () {
      var v = cur(), out = [], i, p, idxs;
      if (!v || !v.isShow || !v.seasons || !v.seasons[v.sea || 0]) { return out; }
      idxs = v.seasons[v.sea || 0].idx;
      for (i = 0; i < idxs.length; i++) { p = v.rows[idxs[i]].item; out.push({ id: p.svtId || p.url, label: v.rows[idxs[i]].label, sub: itemSub(p), seen: isSeen(p), frac: fracOf(p), focus: v.zone === 'eps' && idxs[i] === v.idx }); }
      return out;
    },
    playing: function () {
      var a = attempt;
      return a && playing ? { id: a.meta ? a.meta.id : '', name: a.meta ? a.meta.name : a.name, sp: a.meta ? a.meta.sp : '', started: a.started,
                              next: a.next ? (a.next.item.svtId || a.next.item.url) : null, nextLeft: a.next ? a.nextLeft : null } : null;
    },
    saved: function () { return { prog: prog, ser: ser, seen: seenMap, cont: continueItems() }; },
    stuck: function () { return { n: kstat.stuck, log: stuckLog.slice(), stolen: kstat.stolen, hidden: kstat.hidden, odd: kstat.odd, act: actText(), dom: domSig() }; },
    health: function () { return healthLine(); },
    log: function (t) { logEvent('info', t); },
    imgs: function () { return { running: imgRun.length, ok: perf.imgOk, fail: perf.imgFail, skip: perf.imgSkip, small: !imgSmall.off }; }
  };

  /* ---------- Start: rita direkt ur sparad kopia, hämta nytt efteråt ---------- */

  applyAnim();
  buildNav();
  cacheMigrate();
  (function () {
    var keys = [['pop', 'sel:popular_start'], ['latest', 'sel:latest_start'], ['last', 'sel:lastchance_start']], i, c;
    for (i = 0; i < keys.length; i++) {
      c = cacheGet(keys[i][1], true);
      if (c && c.d && c.d.length) { shelfData[keys[i][0]] = { items: c.d, state: 'ok', src: c.src }; if (keys[i][0] !== 'last') { homeLists[keys[i][0]] = c.d; } }
    }
    if (shelfData.pop) { perf.tilesSrc = 'sparad kopia'; }
  })();
  viewHome();
  if (shelfData.pop) { perf.tiles = Math.round(tick()); }
  afterPaint(function () { perf.first = Math.round(tick()); });
  setTimeout(startupCheck, 0);
})();

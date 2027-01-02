/* undertext – web app.
 *
 * Mouse/scroll first (Edge on Xbox uses the controller as a pointer; B is browser Back),
 * styled after SVT Play's site and Netflix. The catalogue comes from this PC's server
 * (/api/browse/*, which reads the same data svtplay.se renders from); video and images
 * come straight from SVT. English subtitles: OpenSubtitles or Whisper via /api/queue and
 * /api/jobs/…/cues, and for live channels /api/live/…/cues (wall-clock times).
 */
(function () {
  'use strict';

  var SITE = 'https://www.svtplay.se';
  var VIDEO_API = 'https://api.svt.se/video/';
  var IS_XBOX = /Xbox/i.test(navigator.userAgent);
  var IS_TV = !!window.LG_TV;  // /lg/: an old LG TV and its remote (static/lg/remote.js)
  /* The TV adds to a page (more rows, more tiles) while the remote rests: drawing three rows takes it 150 ms and
     more, which was felt as a slow key press when it fell in the middle of one. Only when the end of what is
     drawn is about to come on screen does it draw at once. */
  var lastKeyAt = 0, lastTypeAt = 0;  // (the TV's keyboard types without key presses: lastTypeAt is the search box's last letter)
  function typing() { return IS_TV && Date.now() - lastTypeAt < 900; }
  if (IS_TV) { window.addEventListener('keydown', function () { lastKeyAt = Date.now(); }, true); }
  function roomBelow(el, screens) {  // true when `el` ends within that many screens below the top of the screen
    return el.getBoundingClientRect().bottom < window.innerHeight * screens;
  }
  function mayDraw(el) { return !typing() && (roomBelow(el, 1.4) || (Date.now() - lastKeyAt > 350 && roomBelow(el, 4))); }
  // How far down the page is. On the TV nothing scrolls: static/lg/compat.js moves the page itself (TVPAGE),
  // and window.scrollTo there moves it the same way.
  function pageY() { return window.TVPAGE ? window.TVPAGE.y : window.scrollY; }
  /* The TV lays out and paints close to a millisecond an element, and a page of rows has a thousand: showing it
     again (Back from a film) took over a second. Rows well outside the screen keep their place and height but
     are not laid out at all (`far`, static/lg/tv.css); they come back before the page reaches them. */
  function cull(only) {  // only: just bring back what is near (while the remote is moving); else also put away what is far
    if (!IS_TV) { return; }
    var rows = $('view').querySelectorAll('.row'), vh = window.innerHeight || 1080, box = [], i, r, far;
    for (i = 0; i < rows.length; i++) { box.push(rows[i].getBoundingClientRect()); }  // (all read first, then written: one layout)
    for (i = 0; i < rows.length; i++) {
      r = rows[i]; far = box[i].bottom < -0.7 * vh || box[i].top > 1.8 * vh;
      if (far === !!r._far || (far && only) || (far && !box[i].height) || (far && r.contains(document.activeElement))) { continue; }
      r._far = far;
      if (far) { r.style.height = box[i].height + 'px'; r.classList.add('far'); }
      else { r.classList.remove('far'); r.style.height = ''; }
    }
  }
  if (IS_TV) {
    window.addEventListener('scroll', function () { cull(true); }, true);
    setInterval(function () { if (Date.now() - lastKeyAt > 600 && !document.hidden) { cull(false); } }, 1000);
  }
  function tvFocus(el) { if (window.TV_FOCUS) { window.TV_FOCUS(el); } else if (IS_TV && el && el.focus) { el.focus(); } }  // (the remote's marker, put back on something drawn again)
  /* Kanaler on the TV: the list of groups on the left stays on the screen while the channels move past it (on a
     computer the browser does that itself: "sticky", which the TV doesn't know). */
  var tvSide = null;
  function sideStay() {
    var el = tvSide;
    if (!el || !document.body.contains(el) || !el.offsetHeight) { return; }
    var was = el._ty || 0, home = el.getBoundingClientRect().top - was;  // where it would be if it moved with the page
    var ty = Math.max(0, Math.round(92 - home));
    if (ty === was) { return; }
    el._ty = ty;
    el.style.webkitTransform = el.style.transform = ty ? 'translate3d(0,' + ty + 'px,0)' : '';
  }
  if (window.TVPAGE) { window.addEventListener('scroll', sideStay); }

  /* ================================================================ helpers */
  function $(id) { return document.getElementById(id); }
  function h(tag, attrs, kids) {
    var e = document.createElement(tag), k;
    for (k in attrs || {}) {
      if (attrs[k] == null || attrs[k] === false) { continue; }
      if (k === 'class') { e.className = attrs[k]; }
      else if (k === 'text') { e.textContent = attrs[k]; }
      else if (k === 'html') { e.innerHTML = attrs[k]; }
      else if (k.slice(0, 2) === 'on') { e.addEventListener(k.slice(2), attrs[k]); }
      else if (k === 'style') { e.style.cssText = attrs[k]; }
      else { e.setAttribute(k, attrs[k]); }
    }
    (kids || []).forEach(function (c) { if (c != null && c !== false) { e.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); } });
    return e;
  }
  var ICON = {
    play: '<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>',
    pause: 'M6 19h4V5H6v14zm8-14v14h4V5h-4z',
    playPath: 'M8 5v14l11-7z',
    info: '<svg viewBox="0 0 24 24"><path d="M11 7h2v2h-2zm0 4h2v6h-2zm1-9a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm0 18a8 8 0 1 1 0-16 8 8 0 0 1 0 16z"/></svg>',
    left: '<svg viewBox="0 0 24 24"><path d="M15.41 7.41 14 6l-6 6 6 6 1.41-1.41L10.83 12z"/></svg>',
    right: '<svg viewBox="0 0 24 24"><path d="M10 6 8.59 7.41 13.17 12l-4.58 4.59L10 18l6-6z"/></svg>',
    muted: '<svg viewBox="0 0 24 24"><path d="M3 9v6h4l5 5V4L7 9H3zm13.6 3 2.7-2.7-1.4-1.4-2.7 2.7-2.7-2.7-1.4 1.4 2.7 2.7-2.7 2.7 1.4 1.4 2.7-2.7 2.7 2.7 1.4-1.4z"/></svg>',
    plus: '<svg viewBox="0 0 24 24"><path d="M11 5h2v6h6v2h-6v6h-2v-6H5v-2h6z"/></svg>',
    check: '<svg viewBox="0 0 24 24"><path d="M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4z"/></svg>',
    down: '<svg viewBox="0 0 24 24"><path d="M7.41 8.59 12 13.17l4.59-4.58L18 10l-6 6-6-6z"/></svg>',
    sound: '<svg viewBox="0 0 24 24"><path d="M3 9v6h4l5 5V4L7 9H3zm13.5 3A4.5 4.5 0 0 0 14 8v8a4.5 4.5 0 0 0 2.5-4zM14 3.2v2.1a7 7 0 0 1 0 13.4v2.1a9 9 0 0 0 0-17.6z"/></svg>'
  };
  // The TV gets pictures at the size it shows them: far fewer points to unpack and no shrinking, which is most of
  // what its slow processor does while one moves around. (SVT's picture service makes any width.)
  var TV_W = { 640: 352, 960: 600, 400: 220 };
  function img(ref, w, kind) {
    var want = IS_TV ? (w < 1280 ? TV_W[w] || w : 1280) : 0;
    if (typeof ref === 'string') {  // a whole address (e.g. from the server)
      if (!want) { return ref; }
      // (the addresses SVT's own lists carry ask for 720 to 1144 points across, for a tile 210 to 290 wide)
      var tmdb = want <= 230 ? 185 : want <= 352 ? 300 : want <= 600 ? 500 : 0;
      return ref.replace(/(svtstatic\.se\/image\/[a-z]+\/)(\d+)\//, function (m, a, n) { return +n > want ? a + want + '/' : m; })
                .replace(/(image\.tmdb\.org\/t\/p\/w)(\d+)\//, function (m, a, n) { return tmdb && +n > tmdb ? a + tmdb + '/' : m; });
    }
    if (want) { w = want; }
    return ref ? 'https://www.svtstatic.se/image/' + (kind || 'wide') + '/' + w + '/' + ref[0] + '/' + ref[1] : '';
  }
  function picture(ref, w, kind, alt, fallback) {  // fallback: a second address to try when the first doesn't load
    // On the TV the row pictures wait (data-src) until remote.js sees them near the screen: it has no lazy loading.
    var later = IS_TV && w < 1280;
    var i = h('img', { alt: alt || '', loading: w >= 1280 ? 'eager' : 'lazy', decoding: 'async', src: later ? null : img(ref, w, kind), 'data-src': later ? img(ref, w, kind) : null });
    i.addEventListener('load', function () {
      i.classList.add('ok');
      if (IS_TV) { var ph = i.parentNode && i.parentNode.querySelector('.ph'); if (ph) { ph.style.display = 'none'; } }  // (covered now: one thing less to draw)
    });
    i.addEventListener('error', function () { if (fallback) { i.src = img(fallback, w, kind); fallback = null; } else { i.remove(); } });
    return i;
  }
  /* Asked ahead (the TV): a page's data is fetched before the page is opened, the tabs' when the app is idle
     and a title's while the focus rests on its tile, so opening the page doesn't wait for the network. Only
     fetched, though: the TV takes about 15 ms to read 1 KB of an answer, with everything else stopped meanwhile,
     so it is read when the page is opened (reading every answer ahead made moving around stop and start).
     An answer is used for as long as it was asked to be kept. */
  var PRE = {};
  function ahead(path, ttl) {
    var now = Date.now(), p = PRE[path];
    if (p && p.until - now > ttl / 2) { return; }
    var keys = Object.keys(PRE);
    if (keys.length > 24) { keys.sort(function (a, b) { return PRE[a].until - PRE[b].until; }); delete PRE[keys[0]]; }
    delete PRE[path];
    var raw = fetchIn(path, null, 20000);
    raw.catch(function () { if (PRE[path] && PRE[path].raw === raw) { delete PRE[path]; } });
    PRE[path] = { until: now + ttl, raw: raw, p: null };
  }
  function api(path, opts) {
    var kept = null;
    if (!opts && PRE[path]) {
      if (PRE[path].until > Date.now()) { kept = PRE[path]; if (kept.p) { return kept.p; } }
      else { delete PRE[path]; }
    }
    var early = kept ? kept.raw : !opts && window.EARLY && window.EARLY[path];  // asked ahead, or by index.html before this file arrived
    if (early && !kept) { delete window.EARLY[path]; }
    var read = !opts || !opts.method || opts.method === 'GET', tries = 0;
    function once() {
      var f = early || fetchIn(path, opts, read ? 20000 : 45000); early = null;
      return f.then(function (r) {
        return r.json().catch(function (e) {
          if (read && r.ok) { throw e && /ingen kontakt/.test(e.message) ? e : new Error('ingen kontakt med servern (halvt svar)'); }  // (cut off, or a page of someone else's: not an empty answer)
          return {};
        }).then(function (j) {
          if (!r.ok) { var e = new Error(j && typeof j.detail === 'string' && j.detail || 'HTTP ' + r.status); e.status = r.status; throw e; }
          return j;
        });
      });
    }
    // A read that got no answer at all (Wi-Fi dropped, the server restarting) is tried twice more. An answer,
    // even an error, is final: the server says what went wrong.
    function attempt() {
      return once().catch(function (e) {
        if (!read || e.status || tries >= 2 || (opts && opts.once)) { throw e; }
        tries++;
        return new Promise(function (ok) { setTimeout(ok, tries < 2 ? 300 : 3000); }).then(attempt);
      });
    }
    var out = attempt();
    if (kept) { kept.p = out; out.catch(function () { if (PRE[path] === kept) { delete PRE[path]; } }); }
    return out;
  }
  function fetchIn(path, opts, ms) {  // fetch, given up after ms: a lost connection can otherwise leave it hanging
    var o = { credentials: 'same-origin' }, k;  // (the parental lock knows the device by its cookie; older browsers leave it out unasked)
    for (k in opts || {}) { o[k] = opts[k]; }
    if (!window.AbortController) { return fetch(path, o); }
    var c = new AbortController(), t = setTimeout(function () { c.abort(); }, ms);
    function over(e) { clearTimeout(t); throw e && e.name === 'AbortError' ? new Error('ingen kontakt med servern') : e; }
    o.signal = c.signal;
    return fetch(path, o).then(function (r) {
      var json = r.json;
      clearTimeout(t);
      r.json = function () {  // (a connection lost halfway hung for ever. Timed from here: an answer asked for ahead is read much later)
        t = setTimeout(function () { c.abort(); }, ms);
        return json.call(r).then(function (j) { clearTimeout(t); return j; }, over);
      };
      return r;
    }, over);
  }
  // Fullscreen, with Safari's (iPad) older names; the iPhone has none for a page element.
  function fsEl() { return document.fullscreenElement || document.webkitFullscreenElement || null; }
  function quiet(p) { if (p && p.catch) { p.catch(function () {}); } }
  function fsEnter(el) {
    var f = el.requestFullscreen || el.webkitRequestFullscreen;
    if (f && !fsEl()) { try { quiet(f.call(el)); } catch (e) {} }
  }
  function fsExit() {
    var f = document.exitFullscreen || document.webkitExitFullscreen;
    if (f && fsEl()) { try { quiet(f.call(document)); } catch (e) {} }
  }
  var toastTimer;
  function toast(text, ms) {
    var t = $('toast');
    t.textContent = text; t.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.classList.add('hidden'); }, ms || 2500);
  }
  function fmt(s) {
    s = Math.max(0, Math.floor(s || 0));
    var hh = Math.floor(s / 3600), mm = Math.floor(s % 3600 / 60), ss = s % 60;
    return (hh ? hh + ':' + (mm < 10 ? '0' : '') : '') + mm + ':' + (ss < 10 ? '0' : '') + ss;
  }
  function listOf(v) { return Array.isArray(v) ? v : []; }  // (what a browser kept can be from an older version, or damaged)
  function objectOf(v) { return v && typeof v === 'object' && !Array.isArray(v) ? v : {}; }
  function wordOf(k, or) { var v = store(k); return typeof v === 'string' && v ? v : or; }
  function numberOf(k, or) { var v = store(k); return typeof v === 'number' && isFinite(v) ? v : or; }
  function store(k, v) {
    try {
      if (v === undefined) { return JSON.parse(localStorage.getItem('sg.' + k)); }
      localStorage.setItem('sg.' + k, JSON.stringify(v));
    } catch (e) { return null; }
  }

  /* Swedish order (å ä ö last). The collator is made once: with localeCompare an old browser makes one for every
     comparison, and sorting A–Ö took the TV's browser seconds, in which nothing answered. */
  var SV = window.Intl && Intl.Collator ? new Intl.Collator('sv') : null;
  function bySv(a, b) { return SV ? SV.compare(a, b) : a.localeCompare(b); }
  /* The TV says what took long (static/lg/remote.js sends it to the server's log): `spent('rows', t0)`. */
  function spent(label, t0) { if (window.TV_SPENT) { window.TV_SPENT(label, Date.now() - t0); } }
  /* The layout a drawing causes, timed apart: from the drawing's end to the first moment after the next frame. (It was
     forced at once to time it, el.offsetHeight: a second layout of the whole page whenever more was drawn after it,
     0.6 s of the TV's 1.6 s opening Kanaler.) */
  function laid(el, t0) {
    if (!window.TV_SPENT) { return; }
    spent('add', t0);
    var t1 = Date.now();
    requestAnimationFrame(function () { setTimeout(function () { spent('layout', t1); }, 0); });
  }

  /* ================================================================ watch progress */
  function progressAll() { return objectOf(store('progress')); }
  (function () {  // once, when the app opens: a damaged note is thrown away (one stopped the start page, and every note after it from being kept)
    var all = progressAll(), bad = Object.keys(all).filter(function (k) { return !all[k] || typeof all[k].at !== 'number'; });
    if (bad.length) { bad.forEach(function (k) { delete all[k]; }); store('progress', all); }
  })();
  /* A film that two lists have is one film: what was watched of either copy counts for both (the newest). */
  function twins() { return objectOf(store('twins')); }
  function noteTwin(a, b) {
    var t = twins(), keys;
    if (!a || !b || a === b || t[a] === b) { return; }
    t[a] = b; t[b] = a;
    keys = Object.keys(t); keys.slice(0, Math.max(0, keys.length - 600)).forEach(function (k) { delete t[k]; });
    store('twins', t);
  }
  function progressOf(id) {
    if (!id) { return null; }
    var all = progressAll(), p = all[id], t = twins()[id], q = t ? all[t] : null;
    return q && (!p || q.at > p.at) ? q : p;
  }
  /* Where something begun before goes on, in seconds: a few seconds before where it was left. A film from a list is made
     in pieces of 6 s, and the picture can only be drawn from the beginning of one: it goes on there (1.5 to 7.5 s back),
     and not in the middle of a piece, whose first seconds the TV had to fetch and work through unseen. */
  function goesOn(id, p) {
    if (!p || p.done || !(p.t > 20)) { return 0; }
    return /^vod-/.test(id) ? Math.floor((p.t - 1.5) / 6) * 6 : Math.max(0, p.t - 3);
  }
  function carryProgress(from, to) {  // the same film in another list (the first one's isn't answering, or is in use): on from where it was
    var all = progressAll(), p = all[from];
    noteTwin(from, to);
    if (p && !all[to]) { saveProgress(to, p); }
  }
  function saveProgress(id, data) {
    var all = progressAll(), keys;
    all[id] = data;
    keys = Object.keys(all).sort(function (a, b) { return all[b].at - all[a].at; });
    keys.slice(200).forEach(function (k) { delete all[k]; });
    store('progress', all);
    pushSoon(id, P.open ? 30000 : 2000);
  }
  /* "Fortsätt titta" follows from one device to the next: what is watched here is sent to the server (while
     playing, every half minute; at once when the player closes), and what the other devices have sent since is
     asked for when the start page or Min lista shows. The newest note of a title counts. A device can keep to
     itself (Min lista): it then neither sends nor asks. */
  var SYNC = { dirty: {}, gone: {}, timer: 0, pulling: false, pulled: 0 };
  function shares() { return store('share') !== false; }
  function pushSoon(id, wait) {
    if (!shares()) { return; }
    SYNC.dirty[id] = 1;
    if (!SYNC.timer) { SYNC.timer = setTimeout(pushNow, wait); }
  }
  function dropShared(id) {  // a note taken away here (its title is under another id now) is taken away on the other devices too
    SYNC.gone[id] = Date.now();
    pushSoon(id, 2000);
  }
  function pushNow(leaving) {
    clearTimeout(SYNC.timer); SYNC.timer = 0;
    var ids = Object.keys(SYNC.dirty), all = progressAll(), items = {}, n = 0, body;
    SYNC.dirty = {};
    if (!shares()) { return; }
    ids.forEach(function (k) {
      if (all[k]) { items[k] = all[k]; n++; } else if (SYNC.gone[k]) { items[k] = { at: SYNC.gone[k], gone: 1 }; n++; }
    });
    if (!n) { return; }
    body = JSON.stringify({ now: Date.now(), items: items });
    if (leaving === true && navigator.sendBeacon && window.Blob) {
      try { if (navigator.sendBeacon('/api/progress', new Blob([body], { type: 'application/json' }))) { return; } } catch (e) {}
    }
    fetchIn('/api/progress', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: body }, 15000)
      .catch(function () { ids.forEach(function (k) { SYNC.dirty[k] = 1; }); });  // (sent with the next one)
  }
  function pullProgress(then, often) {
    if (!shares() || SYNC.pulling || Date.now() - SYNC.pulled < (often || 60000)) { return; }
    SYNC.pulling = true; SYNC.pulled = Date.now();
    var since = numberOf('progSince', 0);
    if (!since) { Object.keys(progressAll()).forEach(function (k) { SYNC.dirty[k] = 1; }); pushNow(); }  // the first time: what this device has
    fetchIn('/api/progress?gone=1&since=' + since + '&now=' + Date.now() + '&limit=' + (IS_TV ? 40 : 200), null, 15000).then(function (r) {
      return r.ok ? r.json() : null;
    }).then(function (d) {
      SYNC.pulling = false;
      if (!d || !d.items) { return; }
      var all = progressAll(), changed = 0, k, keys;
      if (P.open && d.items[P.id]) { movedOn(d.items[P.id], all[P.id]); }
      for (k in d.items) {
        if (d.items[k].gone) {  // taken away on another device since it was watched here
          if (all[k] && d.items[k].at >= all[k].at && !(P.open && P.id === k)) { delete all[k]; changed++; }
        } else if ((!all[k] || d.items[k].at > all[k].at + 1000) && !(P.open && P.id === k)) { all[k] = d.items[k]; changed++; }
      }
      if (changed) {
        keys = Object.keys(all).sort(function (a, b) { return all[b].at - all[a].at; });
        keys.slice(200).forEach(function (x) { delete all[x]; });
        store('progress', all);
      }
      store('progSince', d.now);
      if (changed && then) { then(); }
    }).catch(function () { SYNC.pulling = false; });
  }
  /* Paused here and watched further on another device: the paused picture moves to where that one stopped, so Play
     goes on from there. */
  function movedOn(note, mine) {
    var t = goesOn(P.id, note);
    if (P.live || note.gone || !video.paused || (P.en && P.en.held) || P.savedId !== P.id || !(video.duration > 0)) { return; }
    if (mine && note.at <= mine.at + 1000) { return; }
    var all = progressAll(); all[P.id] = note; store('progress', all);
    if (t && Math.abs(note.t - video.currentTime) > 10) {
      video.currentTime = t; toast('Fortsätter där du slutade på din andra enhet', 5000);
    }
    P.theirs = true;  // (until Play is pressed this place is no news: leaving the player must not write over the other device's)
  }
  function handOver(leaving) {  // paused, or put away: the other devices are told at once where
    if (P.open && P.savedId === P.id && !(P.en && P.en.held)) { saveNow(); }
    pushNow(leaving);
  }
  window.addEventListener('pagehide', function () { handOver(true); });
  document.addEventListener('visibilitychange', function () {
    if (document.hidden) { handOver(true); } else { askOthers(2000); }
  });
  function askOthers(often) {
    if (document.hidden || (P.open ? P.live || !video.paused : curKey !== '/' && curKey !== '/min-lista')) { return; }
    pullProgress(function () {
      var c = !P.open && cache[curKey];
      if (c && c.node._onNotes) { c.node._onNotes(); }
    }, often);
  }
  setInterval(function () { askOthers(14000); }, 15000);
  function watchedShows(n) {  // programmes watched most recently, newest first (finished ones too)
    var all = progressAll(), out = [];
    Object.keys(all).map(function (k) { return all[k]; }).sort(function (a, b) { return b.at - a.at; }).forEach(function (p) {
      var s = p.showPath || (p.path && !/^\/video\//.test(p.path) ? p.path : null);
      if (s && out.indexOf(s) < 0 && (p.done || p.t > 120)) { out.push(s); }
    });
    return out.slice(0, n);
  }
  /* "Min lista": titles saved with + on a title page, kept in this browser. */
  var BRAND = window.BRAND || 'undertext';  // the app's name: undertext or sven play (app/brand.py)
  var MYLIST = 'svengustav.minlista';
  function listKey(t) { return t.path || t.href || t.id || t.title; }
  function myList() { try { return listOf(JSON.parse(localStorage.getItem(MYLIST) || '[]')).filter(function (x) { return x && typeof x === 'object'; }); } catch (e) { return []; } }
  function inList(t) { var k = listKey(t); return myList().some(function (x) { return listKey(x) === k; }); }
  function toggleList(t) {
    var k = listKey(t), l = myList(), had = l.some(function (x) { return listKey(x) === k; });
    l = l.filter(function (x) { return listKey(x) !== k; });
    if (!had) {
      var keep = {};
      ['title', 'sub', 'path', 'href', 'id', 'type', 'img', 'portrait', 'alt', 'rating', 'preview', 'kind', 'video', 'duration'].forEach(function (f) { if (t[f] != null) { keep[f] = t[f]; } });
      l.unshift(keep);
    }
    try { localStorage.setItem(MYLIST, JSON.stringify(l.slice(0, 200))); } catch (e) {}
    return !had;
  }
  function listButton(t) {  // "+ Min lista" on a title page
    var b = h('button', { class: 'btn btn-ghost btn-list' });
    function show() { var on = inList(t); b.innerHTML = (on ? ICON.check : ICON.plus) + 'Min lista'; b.setAttribute('aria-pressed', on ? 'true' : 'false'); }
    b.onclick = function () { var on = toggleList(t); show(); toast(on ? 'Sparad i Min lista' : 'Borttagen från Min lista'); };
    show();
    return b;
  }
  /* "Fortsätt titta": for each series the episode watched last decides. Half seen: that one. Seen to the end: the
     episode after it (a series left at the credits used to fall out of the row, and had to be searched for again). */
  // The episode after a noted one. (Notes from when a list's second copy of the same episode came next have that one.)
  function nextIn(p) { var n = p.next; return n && !(n.sn && n.sn === p.sn && n.en === p.en) ? n : null; }
  function continueItems() {
    var all = progressAll(), seen = {}, out = [], tw = twins();
    Object.keys(all).map(function (k) { all[k].video = k; return all[k]; })
      .sort(function (a, b) { return b.at - a.at; })
      .forEach(function (p) {
        var key = p.showPath || p.video, n = nextIn(p), q;
        if (seen[key] || !p.d || (tw[p.video] && seen['v ' + tw[p.video]])) { return; }  // (the other list's copy of it is there already)
        seen[key] = true; seen['v ' + p.video] = true;
        if (p.done) {
          q = n && n.video ? all[n.video] : null;
          if (!n || !n.video || (q && q.done)) { return; }  // a film, the last episode, or the next one seen already
          if (!q) { q = { title: n.title, show: n.show || p.show, sub: n.sub, img: n.img || p.img, path: n.path, showPath: n.showPath || p.showPath, sn: n.sn, en: n.en, next: n.next }; }
          p = q; p.video = n.video;
        }
        out.push({ title: p.show || p.title, sub: p.show && p.title !== p.show ? p.title : (p.sub || ''), img: p.img, video: p.video,
                   path: p.path, type: 'Episode', resume: p });
      });
    return out;
  }
  /* The episode after `id` in its series (null when there is none). A tile knows only one step ahead, so the second
     episode played in a row had no next one: the player and "Fortsätt titta" ask here. */
  function nextOf(id, showPath) {
    var m = /^\/iptv\/serie\/(.+)$/.exec(showPath || '');
    if (m) {
      return api('/api/iptv/serie/' + m[1]).then(function (d) {
        var eps = [], i, n;
        (d.also || []).forEach(function (e) { if (e.video === id) { id = e['as']; } });  // (another copy of an episode)
        d.seasons.forEach(function (s) { s.episodes.forEach(function (e) { eps.push(e); }); });
        for (i = 0; i < eps.length && eps[i].video !== id; i++) {}
        n = eps[i + 1];
        return n ? { video: n.video, show: d.title, title: 'S' + n.sn + ' E' + n.en + ' · ' + n.title, img: n.img || d.poster, sn: n.sn, en: n.en, showPath: showPath } : null;
      }).catch(function () { return null; });
    }
    if (!showPath || /^\/(iptv|yt)\//.test(showPath)) { return Promise.resolve(null); }
    return api('/api/browse/title?path=' + encodeURIComponent(showPath)).then(function (d) {
      var eps = [], i, n;
      (d.groups || []).forEach(function (g) { if (g.type !== 'related' && g.type !== 'upcoming') { eps = eps.concat(g.items); } });
      for (i = 0; i < eps.length && eps[i].video !== id; i++) {}
      n = eps[i + 1];
      if (!n || !isPlayable(n) || /^trailer\b/i.test(n.title || '')) { return null; }  // (the trailers come after the last episode)
      n = metaOf(n); n.show = d.show || d.title; n.showPath = d.path;
      return n;
    }).catch(function () { return null; });
  }
  /* Series finished with before the next episode was kept: looked up now (at most six, and each at most twice a day). */
  function mendNext(then) {
    var all = progressAll(), seen = {}, n = 0;
    Object.keys(all).sort(function (a, b) { return all[b].at - all[a].at; }).forEach(function (k) {
      var p = all[k], key = p.showPath || k;
      if (seen[key]) { return; }
      seen[key] = true;
      if (!p.done || nextIn(p) || !p.showPath || /^\/iptv\/film\//.test(p.showPath) || n >= 6 || Date.now() - (p.nextAt || 0) < 12 * 3600000) { return; }
      n++;
      nextOf(k, p.showPath).then(function (nx) {
        var now = progressAll();
        if (!now[k] || nextIn(now[k])) { return; }
        now[k].nextAt = Date.now();
        if (nx) { now[k].next = nx; }
        store('progress', now);
        if (nx) { then(); }
      });
    });
  }

  /* ================================================================ cards & rows */
  function isPlayable(t) {
    return !!t.video && (t.live || /^\/video\//.test(t.path || '') && t.type !== 'Single' && t.type !== 'TvSeries' && t.type !== 'TvShow');
  }
  /* Sports: Material Symbols (Google, Apache 2.0). By the sport's name, or by the league for those under "Annat". */
  var SPORT_ICON = {
    Fotboll: 'M480-80q-83 0-156-31.5T197-197q-54-54-85.5-127T80-480q0-83 31.5-156T197-763q54-54 127-85.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 83-31.5 156T763-197q-54 54-127 85.5T480-80Zm200-500 54-18 16-54q-32-48-77-82.5T574-786l-54 38v56l160 112Zm-400 0 160-112v-56l-54-38q-54 17-99 51.5T210-652l16 54 54 18Zm-42 308 46-4 30-54-58-174-56-20-40 30q0 65 18 118.5T238-272Zm242 112q26 0 51-4t49-12l28-60-26-44H378l-26 44 28 60q24 8 49 12t51 4Zm-90-200h180l56-160-146-102-144 102 54 160Zm332 88q42-50 60-103.5T800-494l-40-28-56 18-58 174 30 54 46 4Z',
    Ishockey: 'M80-160v-120q0-17 11.5-28.5T120-320h40v160H80Zm120 0v-160h160l34-78 64 140-34 76q-5 11-15 16.5t-21 5.5H200Zm600 0v-160h40q17 0 28.5 11.5T880-280v120h-80Zm-40 0H572q-11 0-21-5.5T536-182L254-800h134l92 208 92-208h134L544-446l56 126h160v160Z',
    Handboll: 'm368-4-70-40 120-208-68-40-60 104-70-40 206-356q-38-39-57-89t-19-103q0-36 9-71.5t29-68.5l68 40q-14 23-20 47.5t-6 50.5q0 53 26 99.5t74 74.5l90 52q62 36 91 103.5T740-322q0 38-10 74t-28 68l-70-40q14-24 20-49t6-51q0-32-9-62t-29-56L368-4Zm272-596q-33 0-56.5-23.5T560-680q0-33 23.5-56.5T640-760q33 0 56.5 23.5T720-680q0 33-23.5 56.5T640-600ZM540-800q-26 0-43-18t-17-42q0-26 18-43t42-17q26 0 43 18t17 42q0 26-18 43t-42 17Z',
    Basket: 'M82-521q5-51 21-96.5t44-85.5q35 36 58.5 83.5T236-521H82Zm642 0q7-51 30-98t59-83q28 39 44 85t21 96H724ZM147-258q-28-39-44-84.5T82-439h154q-7 51-30.5 98T147-258Zm666 0q-36-36-59-83t-30-98h154q-5 50-21 96t-44 85ZM317-521q-8-72-39-133t-81-110q48-48 109.5-77T439-878v357H317Zm204 0v-357q71 8 132.5 37T763-764q-51 48-81.5 109.5T643-521H521ZM439-82q-72-8-133-37.5T197-197q51-48 81.5-109T317-439h122v357Zm82 0v-357h122q8 72 38.5 133.5T763-196q-48 48-109.5 77T521-82Z',
    Annat: 'M280-120v-80h160v-124q-49-11-87.5-41.5T296-442q-75-9-125.5-65.5T120-640v-40q0-33 23.5-56.5T200-760h80v-80h400v80h80q33 0 56.5 23.5T840-680v40q0 76-50.5 132.5T664-442q-18 46-56.5 76.5T520-324v124h160v80H280Zm0-408v-152h-80v40q0 38 22 68.5t58 43.5Zm400 0q36-13 58-43.5t22-68.5v-40h-80v152Z',
    kampsport: 'M320-120q-17 0-28.5-11.5T280-160v-120h400v120q0 17-11.5 28.5T640-120H320Zm440-520v120q0 3-2 8l-30 152q-3 18-16.5 29T680-320H280q-18 0-31.5-11T232-360l-30-152q-2-5-2-8v-240q0-33 23.5-56.5T280-840h320q33 0 56.5 23.5T680-760v120q0-17 11.5-28.5T720-680q17 0 28.5 11.5T760-640Zm-440 80h240v-120H320v120Z',
    skidor: 'M740-40q-26 0-50.5-4T642-56L80-261l20-57 276 101 69-178-143-149q-27-28-21.5-66.5T320-669l139-80q17-10 34.5-11.5T528-755q17 6 29.5 19t18.5 31l13 43q13 43 42.5 76t70.5 50l21-64 57 18-45 138q-74-12-131-58t-84-114l-101 58 121 138-89 230 124 45 84-257q14 5 28 9t29 7l-85 262 31 11q18 6 37.5 9.5T740-100q26 0 49.5-5t45.5-15l45 45q-32 17-67 26t-73 9Zm-80-660q-33 0-56.5-23.5T580-780q0-33 23.5-56.5T660-860q33 0 56.5 23.5T740-780q0 33-23.5 56.5T660-700Z',
    dart: 'M480-80q-83 0-156-31.5T197-197q-54-54-85.5-127T80-480q0-83 31.5-156T197-763q54-54 127-85.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 83-31.5 156T763-197q-54 54-127 85.5T480-80Zm0-80q134 0 227-93t93-227q0-134-93-227t-227-93q-134 0-227 93t-93 227q0 134 93 227t227 93Zm0-80q-100 0-170-70t-70-170q0-100 70-170t170-70q100 0 170 70t70 170q0 100-70 170t-170 70Zm0-80q66 0 113-47t47-113q0-66-47-113t-113-47q-66 0-113 47t-47 113q0 66 47 113t113 47Zm0-80q-33 0-56.5-23.5T400-480q0-33 23.5-56.5T480-560q33 0 56.5 23.5T560-480q0 33-23.5 56.5T480-400Z',
    snooker: 'M480-80q-83 0-156-31.5T197-197q-54-54-85.5-127T80-480q0-83 31.5-156T197-763q54-54 127-85.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 83-31.5 156T763-197q-54 54-127 85.5T480-80Zm-40-200h80q33 0 56.5-23.5T600-360v-60q0-25-17.5-42.5T540-480q25 0 42.5-17.5T600-540v-60q0-33-23.5-56.5T520-680h-80q-33 0-56.5 23.5T360-600v60q0 25 17.5 42.5T420-480q-25 0-42.5 17.5T360-420v60q0 33 23.5 56.5T440-280Zm0-320h80v80h-80v-80Zm0 240v-80h80v80h-80Z'
  };
  /* (the Sport page's cards of a sport with no photo) */
  var MORE_ICONS = {
    'Motorsport': 'M480-480Zm88 260q106 0 179-77.5T820-482q0-110-78.5-184T553-740q-56 0-105 13.5T345-684l121 45q51 19 69.5 54.5T554-504q0 60-40 100.5T416-363H146q-5 23-5.5 61.5T140-220h428ZM153-423h257q37 0 60.5-23.5T494-504q0-29-13.5-49T441-582l-154-64q-50 44-83 99t-51 124Zm415 263H140q-24 0-42-18t-18-42v-75q0-108 36-200.5t99.5-160q63.5-67.5 150-106T553-800q67 0 126.5 24.5t104 67.5Q828-665 854-607t26 125q0 66-24.5 125t-67 102.5q-42.5 43.5-99 69T568-160Z',
    'Tennis': 'm123-159-43-43 174-174q33-33 47-82.5T315-597q0-57 25-112t76-106q88-88 193-100t173 56q68 68 56 174T738-491q-51 51-106 75t-112 24q-89 0-139.5 13T297-333L123-159Zm290-332q49 49 133 36.5T697-534q67-67 80-149.5T741-815q-49-49-132.5-36.5T458-772q-67 67-80.5 149.5T413-491ZM634-82q-42-42-42-102t42-102q42-42 102-42t102 42q42 42 42 102T838-82q-42 42-102 42T634-82Zm162-42q24-24 24-60t-24-60q-24-24-60-24t-60 24q-24 24-24 60t24 60q24 24 60 24t60-24Zm-60-60Z',
    'Golf': 'M281.5-401.5Q200-483 200-600t81.5-198.5Q363-880 480-880t198.5 81.5Q760-717 760-600t-81.5 198.5Q597-320 480-320t-198.5-81.5ZM636-444q64-64 64-156t-64-156q-64-64-156-64t-156 64q-64 64-64 156t64 156q64 64 156 64t156-64ZM417-623q9-9 9-21t-9-21q-9-9-21-9t-21 9q-9 9-9 21t9 21q9 9 21 9t21-9Zm168 0q9-9 9-21t-9-21q-9-9-21-9t-21 9q-9 9-9 21t9 21q9 9 21 9t21-9Zm-84-90q9-9 9-21t-9-21q-9-9-21-9t-21 9q-9 9-9 21t9 21q9 9 21 9t21-9ZM450-80v-48q0-36-23-59t-59-23h-88v-60h400v60h-88q-36 0-59 23t-23 59v48h-60Zm30-520Z',
    'Cykling': 'M194.95-80Q114-80 57-137.05q-57-57.06-57-138Q0-356 57.05-413q57.06-57 138-57Q276-470 333-412.95q57 57.06 57 138Q390-194 332.95-137q-57.06 57-138 57ZM291-179q39-39 39-96t-39-96q-39-39-96-39t-96 39q-39 39-39 96t39 96q39 39 96 39t96-39Zm159-27v-200L315-525q-11-9-16-21.84-5-12.83-5-27 0-14.16 5.5-26.16t15.5-22l119-119q11-11 24.59-16t28.5-5q14.91 0 28.41 5t24.5 16l78 78q30 30 68.25 48T767-597v60q-55.22 0-105.11-22T573-620l-40-40-111 112 88 95v247h-60Zm117.5-569.42q-21.5-21.42-21.5-51.5t21.42-51.58q21.42-21.5 51.5-21.5t51.58 21.42q21.5 21.42 21.5 51.5t-21.42 51.58q-21.42 21.5-51.5 21.5t-51.58-21.42ZM764.95-80Q684-80 627-137.05q-57-57.06-57-138Q570-356 627.05-413q57.06-57 138-57Q846-470 903-412.95q57 57.06 57 138Q960-194 902.95-137q-57.06 57-138 57ZM861-179q39-39 39-96t-39-96q-39-39-96-39t-96 39q-39 39-39 96t39 96q39 39 96 39t96-39Z',
    'Amerikansk fotboll': 'M482-482ZM371-185 184-372q-8 42-6 96.5t10 83.5q29 8 85 11.5t98-4.5Zm74-11q62-12 116.5-40t94.57-68.07Q695-343 722.5-395.5 750-448 764-515L515-764q-63 14-117.5 41.5T304-656q-39 39-65.5 93.5T196-445l249 249Zm-77-130-42-42 266-266 42 42-266 266Zm408-262q8-42 6-96.5T772-768q-29-8-85-11.5t-98 4.5l187 187ZM296-120q-54 0-96.5-7.5T146-145.52Q135-157 127.5-199.5T120-296q0-125 36-232.5T258-702q66-66 173.42-102Q538.85-840 664-840q54 0 96.5 7.5t53.5 18.02q11 11.48 18.5 53.98T840-664q0 125-36 232.5T702-258q-66 66-173.5 102T296-120Z',
    'Rugby': 'M299-100q-63 0-107-12t-58-26q-15-14-24.5-57T100-301q0-115 41-222t116-185q69-77 179-114.5T667-860q62 0 106.5 10.5T831-827q14 11 21.5 52t7.5 111q0 119-39.5 226T708-257q-75 78-184 117.5T299-100ZM157-278q32-88 85-168.5T367-599q57-60 136-108.5T687-804q-106-5-212.5 34T301-664q-66 69-106.5 173T157-278Zm122 121q119-5 221.5-43.5T665-301q66-69 103.5-173.5T804-688q-43 105-93.5 181.5T599-367q-56 60-133.5 108.5T279-157Zm-80-42q93-26 187-82.5T555-410q71-74 126.5-166.5T766-766q-97 29-190.5 85.5T410-555q-67 69-124.5 163.5T199-199Zm284-284Z',
    'Cricket': 'M579-390 479-290q-10 10-25.5 10T428-290L90-628q-10-10-10-23t10-23l100-100q10-10 25.5-13t25.5 7l338 338q10 10 10 26t-10 26Zm-125 41 66-66-302-302-66 66 302 302ZM749-84 573-260l44-44 176 176-44 44Zm-90.5-573.5Q621-695 621-750t37.5-92.5Q696-880 751-880t92.5 37.5Q881-805 881-750t-37.5 92.5Q806-620 751-620t-92.5-37.5Zm142-43Q821-721 821-750t-20.5-49.5Q780-820 751-820t-49.5 20.5Q681-779 681-750t20.5 49.5Q722-680 751-680t49.5-20.5ZM751-750ZM336-533Z',
    'Volleyboll': 'M806-579q-29-97-108.5-163.5T510-819v69l296 171ZM297-412l153-90v-317q-41 5-79.5 17T297-767v355Zm-126 75 66-39v-343q-47 48-72 110.5T140-480q0 39 8 73.5t23 69.5Zm153 160 313-181-157-92-280 165q24 33 55.5 61.5T324-177Zm156 37q86 0 159-38.5T760-285l-65-38-297 173q20 5 41 7.5t41 2.5Zm309-198q18-38 25-77t6-83L510-679v177l279 164ZM480-480Zm0 400q-83 0-156-31.5T197-197q-54-54-85.5-127T80-480q0-83 31.5-156T197-763q54-54 127-85.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 83-31.5 156T763-197q-54 54-127 85.5T480-80Z',
    'Baseboll': 'M215-264q51-37 79-95t28-121q0-63-28-121.5T215-697q-38 46-56.5 101.5T140-480q0 60 18.5 115T215-264Zm383.5 104.5Q655-179 703-220q-59-48-91.5-116.5T579-480q0-75 32.5-144T703-741q-48-40-104.5-59.5T480-820q-62 0-118.5 19.5T257-741q59 48 92 117t33 144q0 75-33 143.5T257-220q48 41 104.5 60.5T480-140q62 0 118.5-19.5ZM746-264q38-46 56-101t18-115q0-60-18-115.5T746-697q-51 37-79 95.5T639-480q0 63 28 121t79 95ZM480-480ZM325-111.5q-73-31.5-127.5-86t-86-127.5Q80-398 80-480.5t31.5-155q31.5-72.5 86-127t127.5-86Q398-880 480.5-880t155 31.5q72.5 31.5 127 86t86 127Q880-563 880-480.5T848.5-325q-31.5 73-86 127.5t-127 86Q563-80 480.5-80T325-111.5Z',
    'Simning': 'M80-120v-64q36-3 57.5-21t67.5-18q46 0 75 21.5t67 21.5q38 0 62.5-21.5T480-223q46 0 75 21.5t67 21.5q38 0 63-21.5t71-21.5q46 0 67 18t57 21v64q-35-3-60.5-22.5T756-162q-38 0-65 21t-69 21q-42 0-73-21t-69-21q-38 0-66.5 21T343-120q-42 0-71-21t-67-21q-38 0-64 19.5T80-120Zm0-188v-60q36-3 57.5-20.5T205-406q46 0 73 19t65 19q38 0 64.5-19t72.5-19q46 0 73 19t65 19q38 0 65-19t73-19q46 0 67 17.5t57 20.5v60q-35-3-60.5-22.5T756-350q-38 0-65 21t-69 21q-42 0-73-21t-69-21q-38 0-64.5 21T347-308q-42 0-73-21t-69-21q-38 0-64 19.5T80-308Zm208-208 135-135-54-54q-34-34-69-45.5T211-762v-79q72 0 118.5 18t90.5 62l253 253q-11 9-25.5 13t-29.5 4q-38 0-65.5-21T480-533q-45 0-72 21t-65 21q-18 0-32.5-7T288-516Zm447.5-293.5Q763-782 763-742t-27.5 67.5Q708-647 668-647t-67.5-27.5Q573-702 573-742t27.5-67.5Q628-837 668-837t67.5 27.5Z',
    'Friidrott': 'M535-40v-239l-108-99-42 188-265-55 11-56 199 40 73-369-100 47v134h-60v-175l164-69q32-14 45.5-17.5T480-714q20 0 35.5 8.5T542-680l42 67q26 42 71 73t105 31v60q-67 0-119.5-31T543-573l-39 158 91 84v291h-60Zm-46.5-735.5Q467-797 467-827t21.5-51.5Q510-900 540-900t51.5 21.5Q613-857 613-827t-21.5 51.5Q570-754 540-754t-51.5-21.5Z',
    'Gymnastik': 'm490-80-20-398-149-52H40v-60h243l275-197 39 46-149 107 97 34 340-200 35 42-346 251-24 427h-60ZM240.08-647q-30.08 0-51.58-21.42t-21.5-51.5q0-30.08 21.42-51.58t51.5-21.5q30.08 0 51.58 21.42t21.5 51.5q0 30.08-21.42 51.58t-51.5 21.5Z',
    'Kampsport': 'M320-120q-18 0-29-11t-11-29v-95h400v95q0 18-11 29t-29 11H320Zm440-525v127q0 7-1 9l-31 148q-4 17-16 27t-29 10H277q-17 0-29-10t-16-27l-31-148q-1-2-1-9v-262q0-26 17-43t43-17h370q26 0 43 17t17 43v135q0-16 9.5-25.5T725-680q16 0 25.5 9.5T760-645ZM289-384h382l29-147v-37h-70v-212H260v249l29 147Zm46-184h220v-134H335v134Zm145-14Z',
  };
  Object.keys(MORE_ICONS).forEach(function (k) { SPORT_ICON[k] = MORE_ICONS[k]; });
  SPORT_ICON.Vintersport = SPORT_ICON.skidor; SPORT_ICON['Dart och snooker'] = SPORT_ICON.dart; SPORT_ICON.Racketsport = SPORT_ICON.Tennis;
  SPORT_ICON['Australiensisk fotboll'] = SPORT_ICON['Amerikansk fotboll'];
  SPORT_ICON.Innebandy = SPORT_ICON.Bandy = SPORT_ICON.Ishockey;
  function sportIcon(name, cls) {
    return h('span', { class: 'sport-icon' + (cls ? ' ' + cls : ''), 'aria-hidden': 'true', html: '<svg viewBox="0 -960 960 960"><path d="' + (SPORT_ICON[name] || SPORT_ICON.Annat) + '"/></svg>' });
  }
  function openItem(t, list) {
    if (t.href) { location.hash = t.href; return; }
    if (t.resume) { return play(t.video, t.resume); }
    if (isPlayable(t)) {
      var i = list ? list.indexOf(t) : -1;
      return play(t.video, metaOf(t, list && list[i + 1]));
    }
    if (t.path) { location.hash = '#/titel' + t.path; }
  }
  function metaOf(t, next) {
    return { title: t.title, show: t.show || '', sub: t.sub || '', path: t.path, img: t.img, sn: t.sn, en: t.en,
             showPath: t.showPath, next: next && isPlayable(next) ? metaOf(next) : null, video: t.video, live: !!t.live };
  }
  function titleCard(t, wide) {  // a poster of its own: under the picture while it loads, or instead of it
    var hue = 0, k, title = t.title || '';
    for (k = 0; k < title.length; k++) { hue = (hue * 31 + title.charCodeAt(k)) % 360; }
    return h('div', { class: 'ph' + (wide ? ' ph-wide' : ''), 'aria-hidden': 'true',
      style: 'background:linear-gradient(160deg,hsl(' + hue + ',34%,30%),hsl(' + ((hue + 40) % 360) + ',40%,11%))' }, [
      h('span', { class: 'ph-title', text: title }), t.sub && !wide ? h('span', { class: 'ph-sub', text: t.sub }) : null]);
  }
  function keyOf(t) { return t.k || t.path || t.href || t.video || t.id || null; }  // the same title, wherever it is from
  /* Where a card is from, said only where it differs from what is around it: "IPTV" among SVT's programmes,
     "SVT Play" in a row of the IPTV list (a title SVT has too, which plays from SVT). */
  var SOURCES = { svt: 'SVT Play', iptv: 'IPTV', youtube: 'YouTube' };
  function sourceTag(t, ctx) { return t.src && t.src !== (ctx || 'svt') ? SOURCES[t.src] || '' : ''; }
  function posterWide(t) {  // an IPTV poster in a wide box: whole, on a blurred copy of itself
    var u = t.portrait || t.img;
    return h('div', { class: 'pw' }, [IS_TV ? null : picture(u, 400, 'portrait', '', t.alt), picture(u, 400, 'portrait', t.title, t.alt)]);  // (no blur on the TV: no copy)
  }
  function card(t, opts, list) {
    opts = opts || {};
    var portrait = !!opts.portrait, p = t.resume || progressOf(t.video), tag = t.badge || sourceTag(t, opts.ctx);
    var th = h('div', { class: 'thumb' }, [
      titleCard(t, !portrait),  // under the picture: shows while it loads, and if there is none
      portrait ? (t.portrait ? picture(t.portrait, 400, 'portrait', t.title, t.alt) : t.img ? picture(t.img, 640, 'wide', t.title) : null)
               : t.src === 'iptv' && (t.portrait || t.img) ? posterWide(t)
               : (t.img ? picture(t.img, opts.big ? 960 : 640, 'wide', t.title) : null),
      t.live ? h('span', { class: 'badge live', text: 'DIREKT' }) : (tag ? h('span', { class: 'badge', text: tag }) : null),
      t.duration && !portrait ? h('span', { class: 'dur', text: t.duration }) : null,
      t.rating && !t.live ? h('span', { class: 'rate', title: 'Betyg på TMDB', text: '★ ' + t.rating.toFixed(1) }) : null,
      IS_TV ? null : h('span', { class: 'playicon', html: ICON.play }),  // (a hover mark: the TV has no pointer)
      p && p.d && !p.done ? h('div', { class: 'prog' }, [h('i', { style: 'width:' + Math.min(100, 100 * p.t / p.d).toFixed(1) + '%' })]) : null
    ]);
    if (t.blur) { th.style.background = 'linear-gradient(135deg,#23262a,#2d3136)'; }
    var a = h('a', { class: 'card' + (portrait ? ' portrait' : ''), 'data-k': keyOf(t), href: t.href || (t.path && !isPlayable(t) ? '#/titel' + t.path : 'javascript:void 0'),
                    title: t.title + (t.sub ? ' – ' + t.sub : ''),
                    onclick: function (e) { e.preventDefault(); openItem(t, list); } }, [
      th,
      h('div', { class: 'card-title', text: t.title }),
      t.sub ? h('div', { class: 'card-sub', text: t.sub }) : null
    ]);
    if (/^vod-/.test(t.video || '') && !t.href) { restWarm(a, function () { warmVod(t.video); }, 500); }
    else if (t.resume || isPlayable(t) && !t.live) { restWarm(a, function () { prepEnglish(t.video, t.resume || metaOf(t)); aheadPlay(t.video); }, 500); }
    if (CAN_HOVER && !opts.still && !t.live && (t.path || t.video || t.preview)) {
      a.addEventListener('mouseenter', function () { hoverStart(a, t, list); });
      a.addEventListener('mouseleave', hoverEnd);
    }
    return a;
  }

  /* ---------------------------------------------------------------- eval: what was said, heard and shown */
  function clock(sec) {
    sec = Math.max(0, Math.floor(sec));
    var hh = Math.floor(sec / 3600), mm = Math.floor(sec / 60) % 60, ss = sec % 60;
    return (hh ? hh + ':' + (mm < 10 ? '0' : '') : '') + mm + ':' + (ss < 10 ? '0' : '') + ss;
  }
  var SOURCE_NAME = { whisper: 'Whisper', opensubtitles: 'OpenSubtitles', subdl: 'SubDL', subsource: 'SubSource', translated: 'SVT:s text, översatt' };
  function episodeName(j) {
    return [j.season && j.episode ? 'S' + j.season + ' A' + j.episode : '', j.episode_name || ''].filter(Boolean).join(' · ');
  }
  function evalListPage(root) {
    root.className = 'page-pad eval';
    root.appendChild(h('h1', { class: 'page-title', text: 'Granska undertexter' }));
    root.appendChild(h('p', { class: 'eval-lead', text: 'Jämför den engelska texten med SVT:s svenska text för det som har setts här. Välj ett program.' }));
    return api('/api/eval').then(function (list) {
      if (!list.length) { root.appendChild(h('p', { class: 'eval-lead', text: 'Inget att granska än: spela något med engelsk text först.' })); return; }
      var box = h('div', { class: 'eval-list' });
      list.forEach(function (j) {
        box.appendChild(h('a', { class: 'eval-item', href: '#/granska/' + j.id }, [
          j.thumbnail ? h('img', { src: j.thumbnail, alt: '', loading: 'lazy' }) : h('span', { class: 'eval-noimg' }),
          h('span', { class: 'eval-item-text' }, [
            h('b', { text: j.title || 'Okänt program' }),
            h('span', { text: episodeName(j) }),
            h('small', { text: (SOURCE_NAME[j.source] || 'ingen text') + (j.whisper_lines ? ' · ' + j.whisper_lines + ' rader från Whisper' : '') +
                               (j.sv_lines ? '' : ' · SVT har ingen svensk text') })
          ])
        ]));
      });
      root.appendChild(box);
    });
  }
  var FLAG = {
    missing: ['Saknas', 'Svenskt tal där Whisper har lyssnat men inte skrev något'],
    invented: ['Påhittat?', 'Engelsk rad där SVT inte har något tal: Whisper kan ha hört musik eller brus som ord'],
    differs: ['Skiljer sig', 'Den engelska raden säger något annat än SVT:s rad maskinöversatt']
  };
  function evalPage(root, id) {
    root.className = 'page-pad eval';
    var wait = h('p', { class: 'eval-lead', text: 'Hämtar texterna… Första gången översätts SVT:s svenska text också, det tar upp till en halv minut.' });
    root.appendChild(wait);
    return api('/api/eval/' + id).then(function (d) {
      wait.remove();
      var j = d.job, c = d.counts, rows = d.rows, hasFile = c.file > 0, hasWhisper = c.whisper > 0;
      document.title = 'Granska: ' + (j.title || '');
      root.appendChild(h('a', { class: 'eval-back', href: '#/granska', text: '← Alla program' }));
      root.appendChild(h('h1', { class: 'page-title', text: j.title || 'Okänt program' }));
      var facts = [episodeName(j), 'Engelska från ' + (SOURCE_NAME[j.source] || 'ingen källa'),
                   j.sync && j.sync.score ? 'synkad ' + Math.round(j.sync.score * 100) + ' %' : '',
                   c.agreement !== null ? 'stämmer med SVT:s text till ' + Math.round(c.agreement * 100) + ' %' : ''];
      root.appendChild(h('p', { class: 'eval-lead', text: facts.filter(Boolean).join(' · ') }));
      if (!c.sv) {
        root.appendChild(h('p', { class: 'eval-warn', text: 'SVT har ingen svensk text till det här programmet, så det finns inget att jämföra med. Du kan ändå läsa den engelska texten och låta Whisper lyssna.' }));
      } else if (!c.full_swedish) {
        root.appendChild(h('p', { class: 'eval-warn', text: 'SVT:s svenska text har bara de delar som inte talas på svenska, så "Saknas" och "Påhittat?" visas inte.' }));
      }
      var state = { flag: '', all: false };
      var chips = h('div', { class: 'eval-chips' });
      function chip(key, label, n, tip) {
        var b = h('button', { class: 'eval-chip' + (key ? ' f-' + key : ''), title: tip || '', onclick: function () { state.flag = key; draw(); } },
                  [label + ' ', h('b', { text: String(n) })]);
        b._key = key; chips.appendChild(b);
      }
      chip('', 'Alla rader', rows.length);
      Object.keys(FLAG).forEach(function (k) { if (c[k]) { chip(k, FLAG[k][0], c[k], FLAG[k][1]); } });
      var allBox = h('label', { class: 'eval-all' }, [h('input', { type: 'checkbox', onchange: function (e) { state.all = e.target.checked; draw(); } }),
                                                       ' Visa även där Whisper inte har lyssnat']);
      if (hasWhisper && !hasFile) { chips.appendChild(allBox); }
      root.appendChild(chips);
      var cols = ['Tid', 'SVT:s svenska text', 'SVT:s text maskinöversatt'].concat(hasWhisper ? ['Whisper'] : []).concat(hasFile ? [SOURCE_NAME[j.source] || 'Fil'] : []);
      var table = h('div', { class: 'eval-table', style: '--cols:' + cols.length });
      root.appendChild(table);
      root.appendChild(h('p', { class: 'tmdb-note', text: 'Raderna paras ihop efter tid. "Skiljer sig" jämför orden i Whispers eller filens rad med SVT:s rad maskinöversatt, så det är en ledtråd, inte ett facit. "Lyssna" låter Whisper skriva ner vad den hör på svenska under 30 sekunder, och vad den gör av det på engelska: då syns om felet är hörseln eller översättningen.' }));
      function inCovered(r) { return (j.covered || []).some(function (iv) { return iv[0] - 1 <= r.s && r.s <= iv[1] + 1; }); }
      function draw() {
        [].forEach.call(chips.children, function (b) { if (b._key !== undefined) { b.classList.toggle('on', b._key === state.flag); } });
        table.innerHTML = '';
        table.appendChild(h('div', { class: 'eval-row eval-head' }, cols.map(function (t) { return h('div', { text: t }); })));
        var shown = 0;
        rows.forEach(function (r) {
          if (state.flag && r.flags.indexOf(state.flag) < 0) { return; }
          if (!state.flag && hasWhisper && !hasFile && !state.all && !inCovered(r)) { return; }
          shown++;
          var cells = [
            h('div', { class: 'eval-time' }, [clock(r.s), j.can_listen ? h('button', { class: 'eval-listen', text: 'Lyssna', onclick: function () { listen(r, line); } }) : null]),
            h('div', { class: 'eval-sv' + (r.sound ? ' sound' : ''), text: r.sv || '—' }),
            h('div', { class: 'eval-mt', 'data-label': 'Maskinöversatt', text: r.mt || '' })
          ];
          if (hasWhisper) { cells.push(h('div', { class: 'eval-en', 'data-label': 'Whisper', text: r.whisper.join('\n') || '—' })); }
          if (hasFile) { cells.push(h('div', { class: 'eval-en', 'data-label': SOURCE_NAME[j.source] || 'Fil', text: r.file.join('\n') || '—' })); }
          var line = h('div', { class: 'eval-row' + r.flags.map(function (f) { return ' f-' + f; }).join('') }, cells);
          if (r.flags.length) {
            line.appendChild(h('div', { class: 'eval-flags' }, r.flags.map(function (f) { return h('span', { class: 'eval-flag f-' + f, title: FLAG[f][1], text: FLAG[f][0] }); })));
          }
          table.appendChild(line);
        });
        if (!shown) { table.appendChild(h('p', { class: 'eval-lead', text: 'Inga rader här.' })); }
      }
      function listen(r, line) {
        var box = line.querySelector('.eval-heard');
        if (box) { box.remove(); return; }
        box = h('div', { class: 'eval-heard', text: 'Whisper lyssnar på ' + clock(r.s - 3) + '–' + clock(r.s + 27) + '…' });
        line.appendChild(box);
        api('/api/eval/' + id + '/listen', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ start: Math.max(0, r.s - 3), seconds: 30 }) })
          .then(function (res) {
            box.innerHTML = '';
            box.appendChild(h('div', { class: 'eval-heard-col' }, [h('b', { text: 'Whisper hörde (svenska)' })].concat(
              res.heard.map(function (x) { return h('p', {}, [h('span', { class: 'eval-t', text: clock(x.s) }), x.t]); }))));
            box.appendChild(h('div', { class: 'eval-heard-col' }, [h('b', { text: 'Whisper översatte (engelska)' })].concat(
              res.english.map(function (x) { return h('p', {}, [h('span', { class: 'eval-t', text: clock(x.s) }), x.t]); }))));
            if (!res.heard.length && !res.english.length) { box.textContent = 'Whisper hörde inget tal här.'; }
          })
          .catch(function (e) { box.textContent = 'Det gick inte: ' + e.message; });
      }
      draw();
    });
  }

  /* ---------------------------------------------------------------- hover preview
     Rest the pointer on a card: it grows into a panel that plays a muted trailer, clip or excerpt. */
  // No hover previews or trailers behind banners on the TV: its one video decoder is for the player.
  var CAN_HOVER = !IS_TV && !!(window.matchMedia && window.matchMedia('(hover: hover)').matches);
  var PV = { el: null, hls: null, timer: null, info: {} };
  function previewInfo(t) {
    if (t.video && /^\/video\//.test(t.path || '') && t.type !== 'Single') {
      return Promise.resolve({ video: t.video, start: t.seconds > 600 ? Math.round(t.seconds * 0.2) : 0 });
    }
    var url = t.preview || (t.path ? '/api/browse/preview?path=' + encodeURIComponent(t.path) : '');
    if (!url) { return Promise.reject(new Error('none')); }
    var hit = PV.info[url];
    if (!hit || (hit.failed && Date.now() - hit.failed > 60000)) {  // a failed lookup is tried again after a minute
      hit = PV.info[url] = { p: api(url) };
      hit.p.catch(function (e) { if (!/404|Nothing|No /.test(String(e && e.message))) { hit.failed = Date.now(); } });
    }
    return hit.p;
  }
  /* A YouTube trailer, muted, through the embed's own messages (no extra script): it shows only once it
     really plays, so a video its owner won't let be embedded leaves the picture as it was. */
  /* A muted YouTube embed driven through its own messages (no extra script), without YouTube's captions.
     on: { play, end, error }. Returns { f, mute(bool), stop() }. */
  function ytEmbed(key, start, cls, on) {
    var origin = 'https://www.youtube-nocookie.com', played = false;
    var f = h('iframe', { class: cls, allow: 'autoplay; encrypted-media', tabindex: '-1', title: '', 'aria-hidden': 'true',
      src: origin + '/embed/' + key + '?autoplay=1&mute=1&controls=0&disablekb=1&fs=0&iv_load_policy=3&modestbranding=1&playsinline=1&rel=0' +
           '&cc_load_policy=0&enablejsapi=1' + (start ? '&start=' + start : '') + '&origin=' + encodeURIComponent(location.origin) });
    function send(o) { try { f.contentWindow.postMessage(JSON.stringify(o), origin); } catch (e) {} }
    function noCaptions() { send({ event: 'command', func: 'unloadModule', args: ['captions'] }); send({ event: 'command', func: 'unloadModule', args: ['cc'] }); }
    function onMsg(ev) {
      if (ev.source !== f.contentWindow) { return; }
      var d; try { d = typeof ev.data === 'string' ? JSON.parse(ev.data) : ev.data; } catch (e) { return; }
      if (!d) { return; }
      if (d.event === 'onApiChange') { noCaptions(); }  // the captions module loads after the player: take it away again
      var st = d.event === 'onStateChange' ? d.info : d.event === 'infoDelivery' && d.info ? d.info.playerState : null;
      if (st === 1) { noCaptions(); if (!played) { played = true; if (on.play) { on.play(); } } }
      if (st === 0 && on.end) { on.end(); }
      if (d.event === 'onError' && on.error) { on.error(); }
      if (on.time && d.event === 'infoDelivery' && d.info && typeof d.info.currentTime === 'number') { on.time(d.info.currentTime); }
    }
    window.addEventListener('message', onMsg);
    f.addEventListener('load', function () { send({ event: 'listening', id: 1, channel: 'widget' }); });
    return {
      f: f,
      mute: function (m) { send({ event: 'command', func: m ? 'mute' : 'unMute', args: [] }); if (!m) { send({ event: 'command', func: 'setVolume', args: [60] }); } },
      stop: function () { window.removeEventListener('message', onMsg); f.remove(); }
    };
  }
  function youtubePreview(el, media, key, start) {  // shows only once it really plays, so an unembeddable trailer leaves the picture
    var y = ytEmbed(key, start, 'pv-video pv-yt', {
      time: function (ct) { if (ct >= (start || 0) + 3.6 && PV.el === el) { el.classList.add('playing'); } },  // by then YouTube has hidden its pause sign and title
      error: function () { el.classList.remove('playing'); y.stop(); }
    });
    media.insertBefore(y.f, media.querySelector('.pv-shade') || media.querySelector('.pv-mute'));  // under the name and buttons
    return y;
  }
  /* What Spela asks SVT first (where the video lies) is asked while the title's page is read, and the list of
     its versions fetched once from where it lies, so the connection there is open: the picture starts a few
     tenths of a second sooner. (An old TV plays another way, and is spared the second step.) */
  var VOD_FORMATS = ['hls-cmaf-avc', 'hls', 'hls-ts-avc', 'hls-cmaf-full'];
  function aheadPlay(id) {
    if (!id || /^(vod|iptv|ch|yt)-/.test(id) || P.open || looking()) { return; }
    var path = VIDEO_API + id, p;
    ahead(path, 3 * 60000);
    p = PRE[path];
    if (IS_TV || !p || p.warmed || !p.raw) { return; }
    p.warmed = true;
    p.raw.then(function (r) { return r.clone().json(); }).then(function (j) {
      var refs = j.videoReferences || [], ref = null;
      if (j.live) { return; }
      VOD_FORMATS.forEach(function (f) { if (!ref) { ref = refs.filter(function (r) { return r.format === f; })[0]; } });
      if (ref && ref.url) { fetch(ref.url).catch(function () {}); }
    }).catch(function () {});
  }
  function streamOf(id) {
    return fetch(VIDEO_API + id).then(function (r) { return r.json(); }).then(function (j) {
      if (j.live) { throw new Error('live'); }  // a live broadcast: no preview of that
      var refs = j.videoReferences || [], ref = null;
      ['hls-cmaf-avc', 'hls', 'hls-ts-avc'].forEach(function (f) { if (!ref) { ref = refs.filter(function (r) { return r.format === f; })[0]; } });
      if (!ref) { throw new Error('no stream'); }
      return { url: ref.url || ref.resolve, secs: j.contentDuration || 0 };
    });
  }
  /* Muted video behind a banner or a title page: SVT's own clip (past the opening titles) or a YouTube trailer.
     The box gets the class "live" only once a picture really moves; until then, and if nothing can play, the
     picture stays. Returns { stop(), mute(bool) }. */
  /* A background video's box: stop() when it is scrolled out of view, the player opens or the page goes;
     resume() when it is back in view. */
  function watchBackdrop(box, stop, resume) {
    var off = false, io = null;
    function leave() {
      if (!document.body.contains(box)) { stop(); window.removeEventListener('hashchange', leave); if (io) { io.disconnect(); } }
      else if (location.hash.indexOf('#/spela') === 0) { stop(); off = true; }
    }
    window.addEventListener('hashchange', leave);
    if (window.IntersectionObserver) {
      io = new IntersectionObserver(function (es) {
        if (!es[es.length - 1].isIntersecting) { stop(); off = true; } else if (off && $('player').classList.contains('hidden')) { off = false; resume(); }
      }, { threshold: 0.25 });
      io.observe(box);
    }
  }
  function backdropVideo(box, inf, onEnd) {
    var stopped = false, hls = null, yt = null, vid = h('video', { muted: '', playsinline: '', class: 'bd-video' });
    vid.muted = true;
    function live() { if (!stopped) { box.classList.add('live'); } }
    function youtube() {
      if (stopped || !inf.youtube) { return; }
      if (hls) { try { hls.destroy(); } catch (e) {} hls = null; }
      vid.remove();
      var shown = 0, ro = null, y = ytEmbed(inf.youtube, 0, 'bd-video bd-yt', {
        play: function () { shown = setTimeout(live, 1800); },  // after YouTube's own title and pause glyph have faded
        end: function () { if (onEnd) { onEnd(); } },
        error: function () { box.classList.remove('live'); }
      }), f = y.f;
      function cover() {  // a 16:9 frame that covers the box, a little larger so YouTube's top strip is cut off
        var W = box.clientWidth, H = box.clientHeight, w = Math.max(W, H * 16 / 9) * 1.16;
        f.style.width = w + 'px'; f.style.height = (w * 9 / 16) + 'px';
      }
      box.appendChild(f); cover();
      if (window.ResizeObserver) { ro = new ResizeObserver(cover); ro.observe(box); }
      yt = { mute: y.mute, stop: function () { clearTimeout(shown); if (ro) { ro.disconnect(); } y.stop(); } };
    }
    if (inf.video && window.Hls && window.Hls.isSupported()) {
      box.appendChild(vid);
      vid.addEventListener('playing', live);
      vid.addEventListener('ended', function () { if (onEnd) { onEnd(); } });
      streamOf(inf.video).then(function (st) {
        if (stopped) { return; }
        var start = inf.start != null ? inf.start : st.secs > 300 ? Math.round(Math.min(900, Math.max(60, st.secs * 0.2))) : 0;
        hls = new window.Hls({ startPosition: start, maxBufferLength: 20, enableCEA708Captions: false, enableWebVTT: false, enableIMSC1: false, capLevelToPlayerSize: true, startLevel: -1, enableWorker: !IS_TV,
                               manifestLoadingMaxRetry: 1, levelLoadingMaxRetry: 2, fragLoadingMaxRetry: 2 });
        hls.on(window.Hls.Events.MANIFEST_PARSED, function () { hls.subtitleDisplay = false; vid.play().catch(youtube); });
        hls.on(window.Hls.Events.ERROR, function (ev, d) { if (d.fatal) { youtube(); } });
        hls.loadSource(st.url); hls.attachMedia(vid);
        if (start > 0) { setTimeout(function () { if (!stopped && vid.currentTime > 0 && onEnd) { onEnd(); } }, 40000); }  // an excerpt: 40 s of it
      }, youtube);
    } else { youtube(); }
    return {
      stop: function () {
        stopped = true; box.classList.remove('live');
        if (hls) { try { hls.destroy(); } catch (e) {} } vid.remove();
        if (yt) { yt.stop(); }
      },
      mute: function (m) {
        vid.muted = m;
        if (yt) { yt.mute(m); }
      }
    };
  }
  function muteButton(get) {
    var muted = true, b = h('button', { class: 'bd-mute', 'aria-label': 'Ljud på', html: ICON.muted });
    b.onclick = function (e) { e.stopPropagation(); muted = !muted; var p = get(); if (p) { p.mute(muted); } b.innerHTML = muted ? ICON.muted : ICON.sound; b.setAttribute('aria-label', muted ? 'Ljud på' : 'Ljud av'); };
    b.reset = function () { muted = true; b.innerHTML = ICON.muted; };
    return b;
  }

  /* Resting on a card: after 0.15 s its card is made, unseen, and its video starts loading; at 0.52 s it shows.
     Passing over cards makes nothing; leaving before it shows takes it away again. */
  function hoverStart(card, t, list) {
    clearTimeout(PV.timer); clearTimeout(PV.reveal);
    if (PV.el && PV.el._card === card) { return; }
    previewInfo(t).catch(function () {});  // asked now, so it's there when the panel opens
    PV.timer = setTimeout(function () { showPreview(card, t, list, true); }, 150);
    PV.reveal = setTimeout(function () { if (PV.el && PV.el._card === card) { PV.el.classList.add('on'); } }, 520);
  }
  function hoverEnd() {
    clearTimeout(PV.timer); clearTimeout(PV.reveal);
    if (PV.el && !PV.el.classList.contains('on')) { closePreview(); }
  }
  function closePreview() {
    clearTimeout(PV.timer); clearTimeout(PV.watch);  // (not PV.reveal: it checks its own card, and showPreview closes first)
    if (PV.hls) { try { PV.hls.destroy(); } catch (e) {} PV.hls = null; }
    if (PV.yt) { PV.yt.stop(); PV.yt = null; }
    if (PV.el) {
      var el = PV.el; PV.el = null;
      var v = el.querySelector('video'); if (v) { try { v.pause(); v.removeAttribute('src'); v.load(); } catch (e) {} }
      el.classList.remove('on'); setTimeout(function () { el.remove(); }, 160);
    }
  }
  /* Films come letterboxed inside a 16:9 picture: look at a frame and zoom in past black bars at top and
     bottom, so the card is filled as on Netflix. Leaves dark scenes alone (it needs a lit middle). */
  function fillBars(vid) {
    function look() {
      if (!vid.videoWidth || vid.paused) { return; }
      try {
        var W = 64, H = 36, cv = document.createElement('canvas'); cv.width = W; cv.height = H;
        var cx = cv.getContext('2d', { willReadFrequently: true }); cx.drawImage(vid, 0, 0, W, H);
        var d = cx.getImageData(0, 0, W, H).data;
        var lit = function (y) { var n = 0; for (var x = 0; x < W; x++) { var i = (y * W + x) * 4; if (d[i] + d[i + 1] + d[i + 2] > 75) { n++; } } return n / W; };  // share of the row that isn't black
        if (lit(H >> 1) < 0.3) { return false; }  // too dark to tell
        var top = 0; while (top < H * 0.3 && lit(top) < 0.12) { top++; }  // (a channel logo in the bar doesn't end it)
        var bot = 0; while (bot < H * 0.3 && lit(H - 1 - bot) < 0.12) { bot++; }
        var bar = Math.min(top, bot) / H;
        if (bar > 0.04) { vid.style.transform = 'scale(' + (1.03 / (1 - 2 * bar)).toFixed(3) + ')'; }
        return true;
      } catch (e) { return true; }  // a picture we may not read: leave it
    }
    var tries = 0;
    (function again() { setTimeout(function () { if (look() === false && ++tries < 6) { again(); } }, tries ? 1500 : 700); })();
  }
  function runtimeText(min) { return min >= 60 ? Math.floor(min / 60) + ' h ' + (min % 60 ? (min % 60) + ' min' : '') : min + ' min'; }
  function previewWords(box, t, inf) {  // the line under the buttons: Mörk · Spännande · Kriminal
    var tags = (inf && inf.tags) || [];
    box.innerHTML = '';
    if (!tags.length) { if (t.sub && !/^\d{4}$/.test(t.sub)) { box.appendChild(h('span', { class: 'pv-sub', text: t.sub })); } return; }
    tags.forEach(function (w, i) { if (i) { box.appendChild(h('span', { class: 'pv-dot', text: '•' })); } box.appendChild(h('span', { text: w })); });
  }
  function previewMeta(box, t, inf) {  // ★ 7.6  2019  3 säsonger  HD
    var year = (/(\d{4})/.exec(t.sub || '') || [])[1], bits = [];
    if (t.rating) { bits.push(h('span', { class: 'pv-rate', text: '★ ' + t.rating.toFixed(1) })); }
    if (year) { bits.push(h('span', { text: year })); }
    if (inf && inf.seasons > 1) { bits.push(h('span', { text: inf.seasons + ' säsonger' })); }
    else if (inf && inf.runtime && !inf.seasons) { bits.push(h('span', { text: runtimeText(inf.runtime) })); }
    else if (t.duration) { bits.push(h('span', { text: t.duration })); }
    box.innerHTML = ''; bits.forEach(function (b) { box.appendChild(b); });
  }
  function placePreview(el, r) {  // over its card, kept inside the window, growing from the card itself
    var w = el.offsetWidth, mh = el.offsetHeight || w * 9 / 16, vw = document.documentElement.clientWidth;
    var x = Math.max(16, Math.min(vw - w - 16, r.left + r.width / 2 - w / 2));
    var y = Math.max(window.scrollY + 72, r.top + window.scrollY + r.height / 2 - mh / 2);
    el.style.left = x + 'px'; el.style.top = y + 'px';
    el.style.transformOrigin = (r.left + r.width / 2 - x) + 'px ' + (r.top + window.scrollY + r.height / 2 - y) + 'px';
    return { x: x, y: y };
  }
  function showPreview(card, t, list, unseen) {
    closePreview();
    if (P.open || !document.body.contains(card)) { return; }
    var thumb = card.querySelector('.thumb'), r = thumb.getBoundingClientRect();
    var portrait = r.height > r.width;
    var w = Math.round(Math.min(Math.max(portrait ? r.width * 2.3 : r.width * 1.6, 400), 580, window.innerWidth - 32));
    var vid = h('video', { muted: '', playsinline: '', class: 'pv-video' });
    vid.muted = true;
    var muted = true;
    var mute = h('button', { class: 'pv-round pv-mute', 'aria-label': 'Ljud på', html: ICON.muted,
      onclick: function (e) { e.stopPropagation(); muted = !muted; vid.muted = muted; if (PV.yt) { PV.yt.mute(muted); } mute.innerHTML = muted ? ICON.muted : ICON.sound; } });
    var metaBox = h('div', { class: 'pv-meta' }), words = h('div', { class: 'pv-words' });
    previewMeta(metaBox, t, null); previewWords(words, t, null);
    var media = h('div', { class: 'pv-media' }, [t.preview ? titleCard(t) : null, picture(t.img, 960, 'wide', ''), vid,
      h('div', { class: 'pv-shade' }), h('div', { class: 'pv-text' }, [h('div', { class: 'pv-name', text: t.title }), metaBox, words]), mute]);
    var el = h('div', { class: 'pv' + (t.preview ? ' pv-poster' : ''), style: 'width:' + w + 'px', title: '' }, [media]);
    el._card = card;
    el.addEventListener('mouseleave', closePreview);
    el.addEventListener('click', function () { closePreview(); openItem(t, list); if (!isPlayable(t) && t.path) { location.hash = '#/titel' + t.path; } });
    el.style.setProperty('--from', (r.width / w).toFixed(3));
    document.body.appendChild(el);
    placePreview(el, r);
    PV.el = el;
    if (!unseen) { requestAnimationFrame(function () { requestAnimationFrame(function () { el.classList.add('on'); }); }); }
    previewInfo(t).then(function (inf) {
      if (PV.el !== el) { return; }
      previewMeta(metaBox, t, inf); previewWords(words, t, inf);
      if (inf.img && t.preview) {  // a film from an IPTV list: its wide picture instead of the cropped poster
        var wide = picture(inf.img, 960, 'wide', ''); wide.classList.add('pv-wide'); media.insertBefore(wide, vid);
      }
      var fellBack = false;
      function trailer() {  // SVT's own video couldn't play here: TMDB's trailer instead, if there is one
        if (fellBack || PV.el !== el) { return; }
        fellBack = true; clearTimeout(PV.watch);
        if (PV.hls) { try { PV.hls.destroy(); } catch (e) {} PV.hls = null; }
        el.classList.remove('playing'); vid.removeAttribute('src');
        if (inf.youtube) { PV.yt = youtubePreview(el, media, inf.youtube, 0); }
      }
      if (!inf.video) { return trailer(); }
      vid.addEventListener('playing', function () { if (PV.el === el && !fellBack) { el.classList.add('playing'); clearTimeout(PV.watch); fillBars(vid); } }, { once: true });
      PV.watch = setTimeout(trailer, 7000);  // nothing moving after 7 s: give up on it
      return streamOf(inf.video).then(function (st) {
        if (PV.el !== el || fellBack) { return; }
        var url = st.url;
        if (inf.start == null) { inf.start = st.secs > 300 ? Math.round(Math.min(900, Math.max(60, st.secs * 0.2))) : 0; }
        if (!window.Hls || !window.Hls.isSupported()) {
          if (vid.canPlayType('application/vnd.apple.mpegurl')) { vid.src = url + '#t=' + (inf.start || 0); vid.play().catch(trailer); return; }
          return trailer();
        }
        var hls = PV.hls = new window.Hls({ startPosition: inf.start || 0, maxBufferLength: 10, enableCEA708Captions: false, enableWebVTT: false, enableIMSC1: false, maxMaxBufferLength: 20, capLevelToPlayerSize: true,
                                            startLevel: 0, enableWorker: !IS_TV, manifestLoadingMaxRetry: 1, levelLoadingMaxRetry: 2, fragLoadingMaxRetry: 2 });
        hls.on(window.Hls.Events.MANIFEST_PARSED, function () { hls.subtitleDisplay = false; vid.play().catch(function () {}); });
        hls.on(window.Hls.Events.ERROR, function (ev, d) { if (d.fatal && PV.hls === hls) { trailer(); } });
        hls.loadSource(url);
        hls.attachMedia(vid);
      }, trailer);  // copy-protected, or no stream
    }).catch(function () {});  // nothing to show: the picture stays
  }
  /* Close on scrolling the person does; when the page moves by itself (rows loading in above, the browser
     keeping its place), the panel follows its card instead of vanishing. */
  function userScroll() { if (PV.el) { closePreview(); } }
  window.addEventListener('wheel', userScroll, { passive: true });
  window.addEventListener('touchmove', userScroll, { passive: true });
  window.addEventListener('keydown', function (e) { if (/^(PageUp|PageDown|ArrowUp|ArrowDown|Home|End| )$/.test(e.key)) { userScroll(); } });
  function followCard() {
    if (!PV.el) { return; }
    var card = PV.el._card, r = card && document.body.contains(card) && card.querySelector('.thumb').getBoundingClientRect();
    if (!r || r.bottom < 0 || r.top > window.innerHeight || r.right < 0 || r.left > window.innerWidth) { closePreview(); return; }
    placePreview(PV.el, r);
  }
  window.addEventListener('scroll', followCard, { passive: true });
  window.addEventListener('hashchange', closePreview);
  function row(r, opts) {
    var strip = h('div', { class: 'strip' + (r.big ? ' big' : '') }), portrait = r.style === 'portrait';
    var ctx = (opts && opts.ctx) || (r.badge === 'IPTV' ? 'iptv' : 'svt');
    // The TV (old and slow) draws a row's first tiles, and the next ones as the remote moves along it.
    var drawn = 0;
    r.items = listOf(r.items).filter(Boolean);  // (an empty entry costs its own tile, not the page)
    function draw(n) {
      r.items.slice(drawn, n).forEach(function (t) { strip.appendChild(opts && opts.card ? opts.card(t, r.items) : card(t, { portrait: portrait, ctx: ctx }, r.items)); });
      drawn = Math.min(n, r.items.length);
    }
    // Elsewhere: what fits across twice over, and the rest of the row once it is moved along or pointed at (a start
    // page of forty rows is 1 200 tiles, most of them never looked at).
    draw(IS_TV ? TV_TILES : window.innerWidth < 700 ? 6 : portrait ? 16 : 12);
    if (!IS_TV && drawn < r.items.length) {
      var rest = function () {
        strip.removeEventListener('scroll', rest); strip.removeEventListener('mouseenter', rest); strip.removeEventListener('touchstart', rest);
        draw(r.items.length);
      };
      strip.addEventListener('scroll', rest, { passive: true });
      strip.addEventListener('mouseenter', rest);
      strip.addEventListener('touchstart', rest, { passive: true });
    }
    if (IS_TV && drawn < r.items.length) {
      strip._more = function (el) {  // (static/lg/remote.js asks before it moves along the row)
        var after = 0, x = el;  // tiles still to come that are shown (one already in a row above is hidden: uniqueCards)
        while (after < 3 && (x = x.nextElementSibling)) { if (!x.classList.contains('dup')) { after++; } }
        if (drawn < r.items.length && after < 3) { var t0 = Date.now(); draw(drawn + 5); laid(strip, t0); }
      };
      strip.addEventListener('focusin', function (e) { strip._more(e.target); });
    }
    var l = h('button', { class: 'arrow l off', 'aria-label': 'Bakåt', html: ICON.left, onclick: function () { strip.scrollBy({ left: -strip.clientWidth * 0.9 }); } });
    var rr = h('button', { class: 'arrow r', 'aria-label': 'Framåt', html: ICON.right, onclick: function () { strip.scrollBy({ left: strip.clientWidth * 0.9 }); } });
    function arrows() {
      if (IS_TV) { return; }  // (hidden there: reading the row's size laid the whole page out, 0.23 s of the TV's start)
      l.classList.toggle('off', strip.scrollLeft < 10);
      rr.classList.toggle('off', strip.scrollLeft + strip.clientWidth >= strip.scrollWidth - 10);
    }
    strip.addEventListener('scroll', function () { arrows(); if (PV.el && strip.contains(PV.el._card)) { followCard(); } }, { passive: true });
    if (!IS_TV) { setTimeout(arrows, 50); }
    return h('section', { class: 'row' }, [
      h('div', { class: 'row-head' }, [h('h2', { class: 'row-title', text: r.title }),
        r.badge ? h('span', { class: 'row-badge', title: 'Från din IPTV-lista', text: r.badge }) : null,
        opts && opts.moreText ? h('a', { class: 'row-more', href: opts.more, text: opts.moreText + ' ›', onclick: opts.onMore || null }) :
        opts && opts.more ? h('a', { class: 'row-more', href: opts.more, text: 'Visa alla' + (r.count > r.items.length ? ' ' + r.count : '') + ' ›' }) : null]),
      h('div', { class: 'strip-wrap' }, [l, strip, rr])
    ]);
  }
  var TV_TILES = 8;  // (six fit the screen; five more each time the remote comes within three of the last)
  /* A page's rows, one after the other. On the TV only the first few, and the next ones as the page is moved towards
     them (20 rows at once take an old TV seconds); everywhere else all of them at once. */
  function inSteps(box, list, draw) {
    var n = 0;
    function more(k) { for (var end = Math.min(list.length, n + k); n < end; n++) { draw(list[n]); } }
    function all() { more(list.length); }
    if (!IS_TV) { all(); return all; }
    more(5);
    if (n >= list.length) { return all; }
    var away = 0, timer = 0;
    var check = function () {
      if (!document.body.contains(box)) {  // its page is left: kept for Back (ten minutes), so it goes on when it returns
        if (!away) { away = Date.now(); }
        if (Date.now() - away > 900000) { window.removeEventListener('scroll', check, true); clearInterval(timer); }
        return;
      }
      away = 0;
      var last = box.lastElementChild;
      if (!box.offsetWidth || !last || !mayDraw(last)) { return; }  // hidden, enough below, or the remote is busy
      var t0 = Date.now();
      more(1);
      laid(box, t0);
      if (n >= list.length) { window.removeEventListener('scroll', check, true); clearInterval(timer); }
    };
    window.addEventListener('scroll', check, true);
    timer = setInterval(check, 400);
    return all;
  }
  var TV_GRID = 36;
  function grid(items, portrait, ctx) {
    var g = h('div', { class: 'grid' + (portrait ? ' portrait-grid' : '') }), n = 0;
    function more() {  // the TV: some screens' worth, more as the page nears their end (250 tiles at once take it seconds)
      var end = IS_TV ? Math.min(items.length, n + (typing() ? 18 : TV_GRID)) : items.length;  // (a screen's worth while letters still come: the next letter waited for 36)
      for (; n < end; n++) { if (items[n]) { g.appendChild(card(items[n], { portrait: portrait, ctx: ctx }, items)); } }
    }
    more();
    var watching = false;
    function watch() {
      if (watching || n >= items.length) { return; }
      watching = true;
      var away = 0, timer = 0;
      var check = function () {
        if (!document.body.contains(g)) {  // (as in inSteps: its page comes back on Back)
          if (!away) { away = Date.now(); }
          if (Date.now() - away > 900000) { window.removeEventListener('scroll', check, true); clearInterval(timer); watching = false; }
          return;
        }
        away = 0;
        if (!g.offsetWidth || !mayDraw(g)) { return; }  // hidden, enough below, or the remote is busy
        var t0 = Date.now();
        more();
        laid(g, t0);
        if (n >= items.length) { window.removeEventListener('scroll', check, true); clearInterval(timer); watching = false; }
      };
      window.addEventListener('scroll', check, true);
      timer = setInterval(check, 1000);
    }
    watch();
    // The list changed (a search's later hits): the tiles drawn so far stay where they are, and what is new comes
    // after them, drawn as the rest is. False when a tile drawn is no longer in the list (a title now shown from
    // elsewhere): then the caller draws the grid anew, or the title would be there twice.
    g._rest = function (list) {
      var inList = {}, drawn = {}, i;
      for (i = 0; i < list.length; i++) { inList[keyOf(list[i])] = 1; }
      for (i = 0; i < n; i++) { if (!inList[keyOf(items[i])]) { return false; } drawn[keyOf(items[i])] = 1; }
      var all = n >= items.length;
      items.length = n;
      Array.prototype.push.apply(items, list.filter(function (t) { return !drawn[keyOf(t)]; }));
      if (all && (!IS_TV || n < TV_GRID)) { more(); }
      watch();
      return true;
    };
    return g;
  }
  /* The same title is never on screen twice: a row leaves out what is already further up the page (the banner,
     Fortsätt titta, a row above), and a row left with under a third of its own goes. In DOM order, so rows that come
     later from the server take their place too. Lists (grids) keep everything. */
  var uniqTimer = 0;
  function uniqueCards() {
    uniqTimer = 0;
    var seen = {}, view = $('view'), t0 = Date.now();
    [].forEach.call(view.querySelectorAll('[data-k]'), function (el) {
      var k = el.getAttribute('data-k');
      if (el.parentNode && el.parentNode.classList.contains('strip')) { el.classList.toggle('dup', !!seen[k]); }
      seen[k] = true;
    });
    [].forEach.call(view.querySelectorAll('.row'), function (r) {
      var all = r.querySelectorAll('.strip > [data-k]').length, left = all - r.querySelectorAll('.strip > .dup').length;
      r.classList.toggle('dup', all > 0 && (left === 0 || all >= 6 && left < Math.max(3, all * 0.3)));  // (mostly what was above)
    });
    spent('unique', t0);
  }
  if (window.MutationObserver) {
    new MutationObserver(function () { if (!uniqTimer) { uniqTimer = setTimeout(uniqueCards, IS_TV ? 250 : 60); } }).observe($('view'), { childList: true, subtree: true });
  }
  function skeletonRows(n) {
    var wrap = h('div', { class: 'page-pad' }), i, s;
    for (i = 0; i < (n || 3); i++) {
      s = h('div', { class: 'strip' });
      for (var j = 0; j < 7; j++) { s.appendChild(h('div', { class: 'card' }, [h('div', { class: 'thumb skeleton' })])); }
      wrap.appendChild(h('section', { class: 'row' }, [h('div', { class: 'row-head' }, [h('div', { class: 'skeleton', style: 'width:220px;height:24px' })]), s]));
    }
    return wrap;
  }
  function errorBox(msg, offline) {
    return h('div', { class: 'error' }, [h('strong', { text: offline ? 'Ingen kontakt med servern just nu. Försöker igen…' : 'Sidan kunde inte hämtas.' }), h('br'), msg || '',
      h('div', { class: 'btns', style: 'margin-top:16px' }, [h('button', { class: 'btn btn-ghost', text: 'Försök igen', onclick: function () { route(true); } })])]);
  }

  /* ================================================================ pages */
  function heroCarousel(items) {
    function single(t) { return !t.iptv && /^\/video\//.test(t.path || ''); }  // one clip or episode: news, a magazine
    items = items.filter(function (t) { return !single(t); }).concat(items.filter(single));  // whole programmes first
    if (IS_TV) { items = items.slice(0, 1); }  // the TV: one banner (ten full-screen pictures fill its memory, and it doesn't turn them)
    var hero = h('section', { class: 'hero' }), dots = h('div', { class: 'hero-dots' }), slides = [], cur = 0, timer, info = h('div', { class: 'hero-info' });
    var bd = null, bdTimer = null, hovering = false, mute = muteButton(function () { return bd; });
    function makeSlide(t) {
      return h('div', { class: 'hero-slide', 'data-k': keyOf(t) }, [picture(t.img, window.innerWidth * (window.devicePixelRatio || 1) > 1400 ? 1920 : 1280, 'wide', t.title)]);
    }
    function makeDots() {
      dots.innerHTML = '';
      if (items.length < 2) { return; }  // (one banner: nothing to choose between, and the TV's remote stopped on the lone dot)
      items.forEach(function (t, i) { dots.appendChild(h('button', { class: i === cur ? 'on' : '', 'aria-label': t.title, onclick: function () { show(i); restart(); } })); });
    }
    function fill(t) {
      info.innerHTML = '';
      info.appendChild(h('div', { class: 'hero-kicker' }, [t.iptv ? h('span', { class: 'row-badge', text: 'IPTV' }) : null,
        h('span', { text: t.byline || '' })]));
      info.appendChild(h('h1', { class: 'hero-title', text: t.title }));
      var meta = [t.rating ? h('span', { class: 'rate-meta', text: '★ ' + Number(t.rating).toFixed(1) }) : null, t.year ? h('span', { text: t.year }) : null]
        .concat((t.genres || []).map(function (g) { return h('span', { class: 'chip', text: g }); }));
      if (meta.filter(Boolean).length) { info.appendChild(h('div', { class: 'meta hero-meta' }, meta)); }
      info.appendChild(h('p', { class: 'hero-sub', text: t.iptv ? t.description : (t.sub || t.description || '') }));
      info.appendChild(h('div', { class: 'btns' }, [
        h('button', { class: 'btn btn-play', html: ICON.play + 'Spela', onclick: function () { if (t.iptv) { heroPlayIptv(t); } else { quickPlay(t); } } }),
        t.href ? h('a', { class: 'btn btn-ghost', href: t.href, html: ICON.info + 'Mer info' })
          : t.path && !/^\/video\//.test(t.path) ? h('a', { class: 'btn btn-ghost', href: '#/titel' + t.path, html: ICON.info + 'Mer info' }) : null
      ]));
    }
    function stopVideo() { clearTimeout(bdTimer); bdTimer = null; if (bd) { bd.stop(); bd = null; } hero.classList.remove('has-video'); mute.reset(); }
    function startVideo() {  // after a moment on a slide: its clip or trailer, muted, behind the text
      stopVideo();
      var t = items[cur], slide = slides[cur];
      if (!CAN_HOVER || matchMedia('(prefers-reduced-motion: reduce)').matches || single(t)) { return; }  // no news footage behind the banner
      if (hero.getBoundingClientRect().bottom < hero.offsetHeight * 0.25) { return; }  // scrolled past: the watcher starts it on the way back
      bdTimer = setTimeout(function () {
        if (!document.body.contains(hero) || !$('player').classList.contains('hidden')) { return; }
        previewInfo(t).then(function (inf) {
          if (slides[cur] !== slide) { return; }
          bd = backdropVideo(slide, inf, function () { if (slides[cur] === slide) { stopVideo(); if (!hovering) { show(cur + 1); restart(); } } });
          hero.classList.add('has-video');
        }).catch(function () {});
      }, 2500);
    }
    function show(i) {
      if (slides.length < 2) { return; }  // (one banner: it stays, and there are no dots)
      slides[cur].classList.remove('on'); dots.children[cur].classList.remove('on');
      cur = (i + slides.length) % slides.length;
      slides[cur].classList.add('on'); dots.children[cur].classList.add('on');
      fill(items[cur]); startVideo();
    }
    function restart() {  // the next slide after 9 s, or after its video when one plays
      clearInterval(timer);
      if (IS_TV) { return; }  // the TV: the banner stays (a new big picture every 9 s is a lot of drawing for it)
      timer = setInterval(function () {
        if (document.body.contains(hero) && $('player').classList.contains('hidden') && !(bd && slides[cur].classList.contains('live'))) { show(cur + 1); }
      }, 9000);
    }
    hero.addEventListener('mouseenter', function () { hovering = true; clearInterval(timer); });
    hero.addEventListener('mouseleave', function () { hovering = false; restart(); });
    watchBackdrop(hero, stopVideo, startVideo);
    hero.appendChild(info); hero.appendChild(dots); hero.appendChild(mute);
    items.forEach(function (t, i) { var s = makeSlide(t); if (!i) { s.classList.add('on'); } slides.push(s); hero.insertBefore(s, info); });
    makeDots();
    fill(items[0]); startVideo();
    restart();
    hero.addFeatured = function (extra) {  // IPTV films join the banner when they're known: after SVT's first two
      if (IS_TV) { return; }  // (the TV keeps its one banner)
      var now = items[cur], shows = items.filter(function (t) { return !single(t); }).length;  // the slide on screen, and its video, stay as they are
      extra.forEach(function (t, k) {  // between SVT's programmes, before its single clips
        var at = Math.min(items.length, 1 + k * 2, shows + k), s = makeSlide(t);
        items.splice(at, 0, t); slides.splice(at, 0, s);
        hero.insertBefore(s, slides[at + 1] || info);
      });
      cur = items.indexOf(now);
      makeDots();
    };
    return hero;
  }
  function heroPlayIptv(t) {  // a film plays at once (where it was left); a series opens its page
    if (/^#\/iptv\/film\//.test(t.href)) { return play(t.id, { title: t.title, show: t.title, img: t.img, path: t.href }); }
    location.hash = t.href;
  }
  // Play straight from a hero/showcase: a video plays, a show starts where you left off (or at SVT's suggestion).
  function quickPlay(t) {
    if (t.video && /^\/video\//.test(t.path || '')) { return play(t.video, metaOf(t)); }
    toast('Startar…', 1200);
    var from = location.hash;  // (an answer that comes after the viewer went elsewhere starts nothing)
    api('/api/browse/title?path=' + encodeURIComponent(t.path)).then(function (d) {
      if (location.hash !== from) { return; }
      var r = resumeFor(d);
      if (r) { play(r.video, r.meta); } else { location.hash = '#/titel' + t.path; }
    }).catch(function () { if (location.hash === from) { location.hash = '#/titel' + t.path; } });
  }

  /* "Fortsätt titta" on the web app's start page: the latest one large, with its wide picture, and the others as
     posters beside it. A film's note has its poster and an episode's a still: the other picture is asked for once. */
  function artOf(t, then) {
    var m = /^\/iptv\/(film|serie)\/([a-z0-9-]+)$/.exec((t.resume || {}).showPath || ''), kept = store('art') || {}, k = m && m[2];
    if (!m) { return; }
    if (kept[k]) { then(kept[k]); return; }
    api('/api/iptv/' + m[1] + '/' + k).then(function (d) {
      if (!d.backdrop && !d.poster) { return; }
      var all = store('art') || {}, keys = Object.keys(all);
      if (keys.length > 60) { delete all[keys[0]]; }
      all[k] = { wide: d.backdrop || '', tall: d.poster || '' }; store('art', all);
      then(all[k]);
    }).catch(function () {});
  }
  function goCard(t, list, big, look) {
    var p = t.resume, left = p && p.d && !p.done ? Math.round((p.d - p.t) / 60) : 0;
    var a = card(t, { portrait: !big, big: big, still: true }, list), th = a.firstChild;
    a.className += ' go' + (big ? ' go-big' : '');
    th.insertBefore(h('div', { class: 'go-name' }, [h('b', { text: t.title }),
      h('small', { text: [t.sub, left > 0 ? left + ' min kvar' : ''].filter(Boolean).join(' · ') })]), th.querySelector('.playicon'));
    th.addEventListener('load', function (e) { a.classList.toggle('flat', e.target.naturalWidth > e.target.naturalHeight); }, true);  // (a wide picture in a poster's place: its name is written on it)
    if (look) {
      artOf(t, function (art) {
        var u = big ? art.wide : art.tall, was = th.querySelector('img');
        if (!u || was && was.getAttribute('src') === u) { return; }
        if (was) { was.remove(); }
        th.insertBefore(picture(u, big ? 960 : 400, big ? 'wide' : 'portrait', t.title), th.querySelector('.go-name'));
      });
    }
    return a;
  }
  function goingRow(items) {
    var others = items.slice(1), sec = row({ title: 'Fortsätt titta', style: 'portrait', items: others }, { more: '#/min-lista', card: function (t) { return goCard(t, others, false, others.indexOf(t) < 6); } });
    var body = h('div', { class: 'go-body' }, [goCard(items[0], items, true, true)]);
    if (others.length) { body.appendChild(sec.lastChild); } else { sec.lastChild.remove(); }
    sec.appendChild(body);
    return sec;
  }

  function homePage(root) {
    root.appendChild(skeletonRows(4));
    // The TV reads 1 KB of an answer in about 15 ms: the whole page (350 KB) stopped it for five seconds. It asks
    // for the first rows only, and for the next ones two at a time as the page is moved towards them.
    return api(IS_TV ? '/api/browse/home?rows=3' : '/api/browse/home').then(function (d) {
      root.innerHTML = '';
      var heroEl = null, hero = d.hero && d.hero.length && (IS_TV || !continueItems().length);  // (the web app opens with what was being watched; with nothing begun, with the big pictures)
      if (hero) { root.appendChild(heroEl = heroCarousel(d.hero)); }
      if (heroEl) { api('/api/iptv/vod/featured').then(function (f) { if (f && f.length && document.body.contains(heroEl)) { heroEl.addFeatured(f); } }).catch(function () {}); }
      var rows = h('div', { class: hero ? 'rows' : 'rows page-pad' });
      topBar();
      var cont = h('div'), recs = h('div'), recsKey = null, vod = h('div'), vodVer = -1, sport = h('div'), mendDraw = 0;
      function dropped() { return !document.body.contains(root) && !(cache['/'] && cache['/'].node === root); }  // drawn anew since: this one's timers end
      var going = h('div'), goingKey = '';
      if (!IS_TV) { rows.appendChild(going); }
      rows.appendChild(sport);
      sport._onGone = function () { vodRows(vod); };
      if (IS_TV) { rows.appendChild(cont); }
      rows.appendChild(recs);
      if (!IS_TV) {
        rows.appendChild(cont);
        if (!hero && d.hero && d.hero.length) { rows.appendChild(row({ title: 'Aktuellt på SVT Play', style: 'wide', items: d.hero })); }
      }
      rows.appendChild(vod);
      var yt = h('div');
      rows.appendChild(yt);
      ytStatus().then(function (st) {
        if (st.search) { api('/api/youtube/films').then(function (items) { if (items.length) { yt.appendChild(row({ title: 'Hela filmer på YouTube', style: 'wide', items: items }, { ctx: 'youtube' })); } }).catch(function () {}); }
      });
      // The rows on screen at once; the other ~40 just after the first paint, a few at a time, so the page shows sooner.
      var rest = d.rows.slice(), got = d.rows.length, left = d.more || 0, asking = false, had = {};
      d.rows.forEach(function (r) { had[r.id || r.title] = 1; });
      function fetchRows() {
        if (asking || !left || rest.length > 1) { return; }
        asking = true;
        api('/api/browse/home?rows=2&start=' + got).then(function (m) {
          got += m.rows.length; left = m.rows.length ? m.more : 0; asking = false;
          m.rows.forEach(function (r) { if (!had[r.id || r.title]) { had[r.id || r.title] = 1; rest.push(r); } });  // (the page is built anew now and then: no row twice)
        }).catch(function () { setTimeout(function () { asking = false; }, 5000); });
      }
      function addRows(n) { rest.splice(0, n).forEach(function (r) { rows.appendChild(row(r, r.theme ? { more: '#/tema/' + r.theme } : r.more ? { more: r.more } : null)); }); }
      function more() { if (rest.length) { addRows(6); setTimeout(more, 30); } }
      addRows(5);
      if (IS_TV) {  // the TV: the next rows only as the page is scrolled towards them (an old TV has little to spare)
        var near = function () {
          if (!document.body.contains(rows) || !rows.offsetWidth) { return; }
          fetchRows();
          if (!rest.length) { return; }
          if (mayDraw(rows)) { var t0 = Date.now(); addRows(1); laid(rows, t0); }
        };
        window.addEventListener('scroll', near, true);
        var nearT = setInterval(function () {
          if (dropped()) { clearInterval(nearT); window.removeEventListener('scroll', near, true); return; }
          near();
        }, 400);
      } else { requestAnimationFrame(function () { setTimeout(more, 0); }); }
      root.appendChild(rows);
      var sportT = setInterval(function () {
        if (dropped()) { clearInterval(sportT); return; }
        if (document.body.contains(sport) && !P.open && !document.hidden) { sportRows(sport); }
      }, 60000);
      function drawGoing(again) {
        var c = continueItems(), key = JSON.stringify(c.slice(0, 20).map(function (t) { return [t.video, Math.round(100 * t.resume.t / t.resume.d)]; }));
        if (again && key === goingKey) { return c; }
        goingKey = key;
        var at = [].indexOf.call(going.querySelectorAll('a, button'), document.activeElement), els;
        going.innerHTML = '';
        if (c.length) { going.appendChild(!IS_TV ? goingRow(c.slice(0, 20)) : row({ title: 'Fortsätt titta', style: 'wide', items: c.slice(0, 20) }, { more: '#/min-lista' })); }
        if (at >= 0) { els = going.querySelectorAll('a, button'); if (els[at]) { if (IS_TV) { tvFocus(els[at]); } else { els[at].focus(); } } }  // (drawn again under the marker)
        return c;
      }
      root._onNotes = function () { drawGoing(true); };  // (something was watched on another device meanwhile)
      root._onShow = function () {     // "Fortsätt titta" is local, so refresh it whenever the page shows
        sportRows(sport);
        if (vodVer !== IPTV.ver) { vodVer = IPTV.ver; vodRows(vod); }  // films and series: again when the choice changed
        cont.innerHTML = '';
        if (IS_TV) { cont.appendChild(going); }
        var c = drawGoing();
        var again = function () { if (!mendDraw) { mendDraw = setTimeout(function () { mendDraw = 0; if (curKey === '/' && !P.open) { root._onShow(); } }, 600); } };
        mendNext(again);
        pullProgress(again);  // what was watched on the other devices since
        c.slice(0, 4).forEach(function (t) {  // the server reads these ahead (one at a time, never while anything plays)
          if (/^vod-/.test(t.video || '') && !looking()) { fetch('/api/iptv/warm/' + encodeURIComponent(t.video), { method: 'POST' }).catch(function () {}); }
          prepEnglish(t.video, t.resume);
        });
        readyAhead();
        var mine = myList();
        if (mine.length) { cont.appendChild(row({ title: 'Min lista', style: 'portrait', items: mine.slice(0, 30) }, { more: '#/min-lista' })); }
        var paths = watchedShows(4), key = paths.join(',');
        if (key && key !== recsKey) {
          recsKey = key;
          api('/api/browse/recommended?paths=' + encodeURIComponent(key)).then(function (rs) {
            if (recsKey !== key) { return; }
            recs.innerHTML = '';
            (rs || []).forEach(function (r) { recs.appendChild(row(r)); });
          }).catch(function () {});
        }
      };
      root._onShow();
    });
  }

  function resumeFor(d) {
    var all = [], best = null, clip = d.play && /^\/klipp\//.test(d.play.path || '') && d.play.video;  // (a clip's page lists other clips too: one of those seen isn't this one begun)
    d.groups.forEach(function (g) { if (g.type !== 'related' && g.type !== 'upcoming') { all = all.concat(g.items); } });
    all.forEach(function (t, i) {
      if (clip && t.video !== clip) { return; }
      var p = progressOf(t.video);
      if (p && (!best || p.at > best.p.at)) { best = { p: p, i: i }; }
    });
    if (best) {
      var t = all[best.i];
      if (best.p.done && !clip && all[best.i + 1] && isPlayable(all[best.i + 1])) { t = all[best.i + 1]; }
      return { video: t.video, label: (t === all[best.i] ? 'Fortsätt: ' : 'Spela nästa: ') + shortEp(t),
               meta: metaFor(t, all, d) };
    }
    if (d.play && d.play.video) {
      var same = all.filter(function (x) { return x.video === d.play.video; })[0];
      return { video: d.play.video, label: d.play.label || 'Spela',
               meta: same ? metaFor(same, all, d) : { title: d.play.title || d.title, show: d.show, path: d.play.path, img: d.img, sn: d.play.sn, en: d.play.en, showPath: d.path } };
    }
    return null;
  }
  function shortEp(t) { return t.en ? (t.sn > 1 ? 'säsong ' + t.sn + ', ' : '') + 'avsnitt ' + t.en : t.title; }
  function metaFor(t, list, d) {
    var m = metaOf(t, list[list.indexOf(t) + 1]);
    m.show = d.show || d.title; m.showPath = d.path;
    if (m.next) { m.next.show = m.show; m.next.showPath = d.path; }
    return m;
  }

  function titlePage(root, path) {
    root.appendChild(h('div', { class: 'center' }, [h('div', { class: 'spinner' })]));
    return api('/api/browse/title?path=' + encodeURIComponent(path)).then(function (d) {
      root.innerHTML = '';
      var r;
      var meta = h('div', { class: 'meta' }, [
        d.rating ? h('span', { class: 'rate-meta', title: 'Betyg på TMDB, ' + d.votes + ' röster', text: '★ ' + d.rating.toFixed(1) }) : null,
        d.year ? h('span', { text: d.year }) : null,
        d.byline && d.byline !== d.year ? h('span', { text: d.byline }) : null
      ].concat(d.categories.map(function (c) { return h('a', { class: 'chip', href: '#/kategori/' + c.id, text: c.title }); })));
      var playBtns = h('div', { class: 'btns' });
      function fillPlay() {      // redone each time the page shows: progress changes while you watch
        r = resumeFor(d);
        playBtns.innerHTML = '';
        var alt = d.iptv ? { id: d.iptv.id, meta: { show: d.title, title: d.title, sub: d.iptv.year ? String(d.iptv.year) : '', img: d.iptv.poster, showPath: '/iptv/film/' + d.iptv.id } } : null;
        if (r && alt) { r.meta.alt = alt; }  // (SVT has no stream for it after all: the player goes on to the list's copy)
        if (!r && alt) { r = { video: alt.id, label: 'Spela', meta: alt.meta }; }  // not out on SVT Play yet: the list's copy
        if (r) { playBtns.appendChild(h('button', { class: 'btn btn-play', html: ICON.play + escapeHtml(r.label), onclick: function () { play(r.video, r.meta); } })); prepEnglish(r.video, r.meta); aheadPlay(r.video); }
        var p = r && progressOf(r.video);
        if (p && !p.done) { playBtns.appendChild(h('button', { class: 'btn btn-ghost', text: 'Från början', onclick: function () { r.meta.fromStart = true; play(r.video, r.meta); } })); }
        playBtns.appendChild(listButton({ title: d.title, path: path, img: d.img, sub: d.byline || '', rating: d.rating || null }));
      }
      fillPlay();
      root.appendChild(h('section', { class: 'title-hero' }, [
        d.img ? h('img', { class: 'bg', src: img(d.img, 1920), alt: '' }) : null,
        h('div', { class: 'title-info' }, [
          h('h1', { text: d.title }), meta,
          d.description ? h('p', { class: 'desc', text: d.description, title: 'Visa hela', onclick: function () { this.classList.toggle('open'); } }) : null,
          playBtns,
          d.upcoming ? h('p', { class: 'ep-when', style: 'margin-top:18px', text: d.iptv ? 'På SVT Play först senare (' + (d.sub.split('•').pop().trim() || 'inte än') + '): spelas från IPTV-listan.' : d.sub || 'Kommer snart på SVT Play.' }) : null,
          d.availability && !(d.upcoming && d.iptv) ? h('p', { class: 'ep-when', style: 'margin-top:18px', text: d.availability }) : null
        ])
      ]));
      heroTrailer(root.lastChild, function () { return previewInfo({ path: path }); });
      var tabsData = d.groups.filter(function (g) { return g.type !== 'related'; });
      var related = d.groups.filter(function (g) { return g.type === 'related'; });
      var curGroup = null, list = h('div', { class: 'eps' });
      if (tabsData.length) {
        var tabs = h('div', { class: 'tabs' });
        var sel = 0;
        if (r) { tabsData.forEach(function (g, i) { if (g.items.some(function (x) { return x.video === r.video; })) { sel = i; } }); }
        tabsData.forEach(function (g, i) {
          tabs.appendChild(h('button', { class: 'tab' + (i === sel ? ' on' : ''), text: g.name, onclick: function () {
            [].forEach.call(tabs.children, function (b) { b.classList.remove('on'); });
            tabs.children[i].classList.add('on'); curGroup = g; episodes(list, g, d);
          } }));
        });
        if (tabsData.length > 1 || tabsData[0].items.length > 1 || tabsData[0].type !== 'season') {
          root.appendChild(tabs); root.appendChild(list); curGroup = tabsData[sel]; episodes(list, curGroup, d);
        }
      }
      var cast = h('div', { class: 'vod-more' }); root.appendChild(cast);
      titlePeople('path=' + encodeURIComponent(path), root.querySelector('.title-info'), cast);
      root._onShow = function () { fillPlay(); if (curGroup) { episodes(list, curGroup, d); } };
      related.forEach(function (g) { var rr = h('div', { style: 'margin-top:50px' }); rr.appendChild(row({ title: g.name, style: 'wide', items: g.items })); root.appendChild(rr); });
      document.title = d.title + ' – ' + BRAND;
    });
  }
  function escapeHtml(s) { return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function episodes(list, g, d) {
    list.innerHTML = '';
    var upcoming = g.type === 'upcoming';
    g.items.forEach(function (t, i) {
      var p = progressOf(t.video), playable = !upcoming && t.video;
      var num = t.en || (g.type === 'season' ? i + 1 : '');
      var row = h('div', { class: 'ep', style: playable ? '' : 'cursor:default', onclick: playable ? function () { play(t.video, metaFor(t, g.items, d)); } : null }, [
        h('div', { class: 'ep-num', text: String(num || '') }),
        h('div', { class: 'thumb' }, [picture(t.img, 640, 'wide', t.title), playable ? h('span', { class: 'playicon', html: ICON.play }) : null,
          t.duration ? h('span', { class: 'dur', text: t.duration }) : null,
          p && p.d ? h('div', { class: 'prog' }, [h('i', { style: 'width:' + (p.done ? 100 : Math.min(100, 100 * p.t / p.d)).toFixed(1) + '%' })]) : null]),
        h('div', {}, [
          h('h3', { class: 'ep-title' }, [document.createTextNode(t.title)]),
          t.description ? h('p', { class: 'ep-desc', text: t.description }) : null,
          t.sub ? h('p', { class: 'ep-when', text: t.sub }) : null
        ])
      ]);
      list.appendChild(playable ? restWarm(row, function () { prepEnglish(t.video, metaFor(t, g.items, d)); aheadPlay(t.video); }, 500) : row);
    });
  }

  var HUES = [200, 340, 20, 160, 270, 45, 300, 120, 0, 230, 180, 80];
  var GENRE_GROUPS = ['Kriminalare och deckare', 'Thrillers och skräck', 'Drama', 'Komedi', 'Kärlek och relationer', 'Historia och krig',
                      'Sci-fi, fantasy och action', 'Jul', 'Barn och familj', 'Dokumentärer'];
  function genreTile(c) {  // a very specific category: three of its posters side by side, its name and size under them
    var fan = h('div', { class: 'gt-fan' });
    (c.posters || []).slice(0, 3).forEach(function (p, i) { fan.appendChild(h('div', { class: 'gt-p gt-p' + i }, [picture(p, 200, 'portrait', '')])); });
    return h('a', { class: 'gtile', href: '#/smal/' + c.id, 'data-q': (c.title + ' ' + c.group).toLowerCase() }, [
      fan, h('div', { class: 'gt-text' }, [h('span', { class: 'gt-title', text: c.title }), h('span', { class: 'gt-count', text: c.count + ' titlar' })])]);
  }
  /* ---------------- People: actors, directors, producers … (app/people.py) */
  var JOBS = [['actor', 'Skådespelare'], ['director', 'Regissörer'], ['creator', 'Seriernas skapare'], ['writer', 'Manusförfattare'], ['producer', 'Producenter'], ['company', 'Produktionsbolag']];
  function personCard(p) {
    var firm = p.id.charAt(0) === 'c';
    var initials = p.name.split(' ').filter(Boolean).map(function (w) { return w[0]; });
    return h('a', { class: 'card portrait person' + (firm ? ' firm' : ''), href: '#/person/' + p.id, title: p.name + (p.sub ? ' · ' + p.sub : '') }, [
      h('div', { class: 'thumb' }, [h('span', { class: 'person-none', text: firm ? p.name : initials[0] + (initials.length > 1 ? initials[initials.length - 1] : '') }),
        p.photo ? picture(p.photo.replace('/w342/', '/w185/'), 185, 'portrait', '') : null]),
      h('div', { class: 'card-title', text: p.name }), p.sub ? h('div', { class: 'card-sub', text: p.sub }) : null]);
  }
  /* A title page's people: names to click in the text at the top (or `plain`, the list's own, when TMDB knows none),
     and everyone with photos in a row where `slot` is. */
  function titlePeople(query, info, slot, plain) {
    return api('/api/people/of?' + query).catch(function () { return []; }).then(function (all) {
      all = listOf(all);
      function names(jobs, n) { return all.filter(function (p) { return jobs.some(function (j) { return p.jobs.indexOf(j) >= 0; }); }).slice(0, n); }
      var rows = [['Skapare', names(['creator'], 3)], ['Regi', names(['director'], 2)], ['Medverkande', names(['actor'], 5)]].filter(function (r) { return r[1].length; });
      if (rows.length > 2) { rows.splice(1, 1); }  // a series: who made it says more than who directed some episodes
      if (!rows.length) { if (plain) { info.appendChild(plain); } return; }
      info.appendChild(h('dl', { class: 'vod-credits' }, [].concat.apply([], rows.map(function (r) {
        return [h('dt', { text: r[0] }), h('dd', {}, [].concat.apply([], r[1].map(function (p, i) { return [i ? ', ' : null, h('a', { href: '#/person/' + p.id, text: p.name })]; })))];
      }))));
      slot.appendChild(row({ title: 'Medverkande och team', items: all }, { card: personCard }));
    });
  }
  function peoplePage(root) {  // everyone, by what they do, with a search
    root.className = 'page-pad people-page';
    var st = { job: wordOf('peopleJob', 'actor'), q: '', n: 0, all: false, busy: false, ask: 0 }, timer;
    var find = h('input', { type: 'search', class: 'cats-find', placeholder: 'Sök namn', 'aria-label': 'Sök namn' });
    var tabs = h('div', { class: 'tabs' }), list = h('div', { class: 'grid faces-grid' }), none = h('p', { class: 'empty hidden' }), more = h('div', { class: 'iptv-more' });
    root.appendChild(h('div', { class: 'cats-head' }, [h('h1', { class: 'page-title', text: 'Personer' }), find]));
    JOBS.forEach(function (j) {
      tabs.appendChild(h('button', { class: 'tab' + (j[0] === st.job ? ' on' : ''), text: j[1], onclick: function () {
        [].forEach.call(tabs.children, function (b) { b.classList.remove('on'); }); this.classList.add('on'); st.job = j[0]; store('peopleJob', st.job); fresh();
      } }));
    });
    [tabs, list, none, more].forEach(function (x) { root.appendChild(x); });
    function fresh() { st.n = 0; st.all = false; st.busy = false; st.ask++; return add(true); }
    function add(first) {
      if (st.busy || st.all) { return Promise.resolve(); }
      st.busy = true;
      var ask = st.ask;
      return api('/api/people?job=' + st.job + '&q=' + encodeURIComponent(st.q) + '&offset=' + st.n).then(function (d) {
        if (ask !== st.ask) { return; }  // another tab or name since
        if (first) { list.innerHTML = ''; }
        d.items.forEach(function (p) { list.appendChild(personCard(p)); });
        st.n += d.items.length; st.all = st.n >= d.count || !d.items.length; st.busy = false;
        none.classList.toggle('hidden', !!st.n);
        none.textContent = st.q ? 'Ingen med det namnet.' : 'Här är tomt än: uppgifterna hämtas i lugn takt från TMDB.';
        if (!st.all && document.body.contains(more) && more.getBoundingClientRect().top < window.innerHeight + 800) { return add(); }
      });
    }
    find.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(function () { st.q = find.value.trim(); fresh().catch(function () {}); }, 250); });
    if (window.IntersectionObserver) { new IntersectionObserver(function (es) { if (es[es.length - 1].isIntersecting && st.n) { add().catch(function () {}); } }, { rootMargin: '800px' }).observe(more); }
    return fresh();
  }
  function personPage(root, id) {
    root.appendChild(skeletonRows(2));
    return api('/api/people/' + encodeURIComponent(id)).then(function (p) {
      root.innerHTML = '';
      function day(s) { return new Date(s + 'T12:00').toLocaleDateString('sv-SE', { day: 'numeric', month: 'long', year: 'numeric' }); }
      function age() {
        var b = new Date(p.born), e = p.died ? new Date(p.died) : new Date();
        return e.getFullYear() - b.getFullYear() - (e.getMonth() * 31 + e.getDate() < b.getMonth() * 31 + b.getDate() ? 1 : 0);
      }
      var facts = [p.groups.map(function (g) { return g.title; }).join(', '),
        p.born ? 'Född ' + day(p.born) + (p.died ? '' : ' (' + age() + ' år)') : '', p.died ? 'Död ' + day(p.died) + ' (' + age() + ' år)' : '', p.place || ''].filter(Boolean);
      root.appendChild(h('section', { class: 'page-pad person-head' + (id.charAt(0) === 'c' ? ' firm' : '') }, [
        p.photo ? h('div', { class: 'person-photo' }, [h('img', { src: p.photo, alt: p.name })]) : null,
        h('div', { class: 'person-text' }, [h('h1', { text: p.name }),
          h('div', { class: 'meta' }, facts.map(function (f) { return h('span', { text: f }); })),
          p.text ? h('p', { class: 'desc', text: p.text, title: 'Visa hela', onclick: function () { this.classList.toggle('open'); } }) : null])]));
      p.groups.forEach(function (g) {
        if (p.groups.length > 1) { root.appendChild(h('h2', { class: 'page-sub', text: g.title })); }
        root.appendChild(grid(g.items, true));
      });
      if (!p.groups.length) { root.appendChild(h('p', { class: 'empty', text: 'Inget att titta på just nu.' })); }
      root.appendChild(tmdbNote());
      document.title = p.name + ' – ' + BRAND;
    });
  }
  function categoriesPage(root) {
    root.className = 'page-pad cats-page';
    var head = h('div', { class: 'cats-head' }, [h('h1', { class: 'page-title', text: 'Kategorier' })]);
    root.appendChild(head);
    var themes = api(IS_TV ? '/api/browse/themes?lean=1' : '/api/browse/themes').catch(function () { return []; });
    var gen = api('/api/genres').catch(function () { return { categories: [] }; });
    var vod = api('/api/iptv/vod/rows?per=1').catch(function () { return []; });
    return Promise.all([api('/api/browse/categories'), themes, gen, vod]).then(function (res) {
      var cats = res[0], th = res[1], gs = res[2].categories || [], vr = res[3] || [];
      var tiles = {}, all = cats.map(function (c) { return { id: c.id, title: c.title, href: '#/kategori/' + c.id }; })
        .concat(vr.map(function (r) { return { title: r.title, href: '#/iptv/kategori/' + encodeURIComponent(r.key), img: (r.items[0] || {}).img }; }));
      var bar = row({ title: 'Alla kategorier', items: all }, { card: function (c) {
        var thumb = h('div', { class: 'thumb' }, [c.img ? picture(c.img, 480, 'wide', '') : null]);
        if (c.id) { tiles[c.id] = thumb; }
        return h('a', { class: 'card cat', href: c.href, 'data-q': c.title.toLowerCase() }, [thumb, h('div', { class: 'card-title', text: c.title })]);
      } });
      bar.removeChild(bar.firstChild);  // the page's own name is its heading
      root.appendChild(bar);
      api('/api/browse/category-pics').then(function (pics) {
        Object.keys(pics).forEach(function (id) { if (tiles[id]) { tiles[id].appendChild(picture(pics[id], 480, 'wide', '')); } });
      }).catch(function () {});  // the names still show
      var faces = h('div', { class: 'faces' });
      root.appendChild(faces);
      api('/api/people?job=actor&limit=24').then(function (d) {
        if (d.items.length) { faces.appendChild(row({ title: 'Skådespelare, regissörer och producenter', items: d.items }, { card: personCard, more: '#/personer' })); }
      }).catch(function () {});
      if (gs.length) {  // very specific categories, by kind of story, with a search over their names
        var find = h('input', { type: 'search', class: 'cats-find', placeholder: 'Sök bland ' + gs.length + ' kategorier: deckare, 80-talet, böcker …', 'aria-label': 'Sök kategori' });
        head.appendChild(find);
        var wrap = h('div', { class: 'genre-groups' }), none = h('p', { class: 'cats-none hidden', text: 'Ingen kategori med de orden.' });
        var groups = GENRE_GROUPS.concat(gs.map(function (c) { return c.group; })).filter(function (g, i, all) { return all.indexOf(g) === i; });
        var allGroups = inSteps(wrap, groups, function (g) {
          var mine = gs.filter(function (c) { return c.group === g; });
          if (mine.length) { wrap.appendChild(row({ title: g, items: mine }, { card: genreTile })); }
        });
        root.appendChild(wrap); root.appendChild(none);
        find.addEventListener('input', function () {
          var words = find.value.toLowerCase().split(/\s+/).filter(Boolean), any = false;
          allGroups();  // (the TV draws the groups a few at a time: the search is over all of them)
          faces.classList.toggle('hidden', !!words.length);
          root.classList.toggle('finding', !!words.length);  // hits are shown all at once instead of in rows to scroll
          [bar].concat([].slice.call(wrap.children)).forEach(function (sec) {
            var shown = 0;
            [].forEach.call(sec.querySelectorAll('[data-q]'), function (t) {
              var ok = words.every(function (w) { return t.getAttribute('data-q').indexOf(w) >= 0; });
              t.classList.toggle('hidden', !ok); if (ok) { shown++; }
            });
            sec.classList.toggle('hidden', !shown); if (shown) { any = true; }
          });
          none.classList.toggle('hidden', any);
        });
      }
      var rows = h('div', { class: 'cat-rows' });
      if (th.length) { rows.appendChild(h('h2', { class: 'cats-sub', text: 'Mest hyllat på SVT Play' })); }
      inSteps(rows, th, function (t) {
        var r = { title: t.title, style: 'wide', items: t.items || [] }, slot = h('div');
        rows.appendChild(slot);
        if (r.items.length) { slot.appendChild(row(r, { more: '#/tema/' + t.id })); return; }
        api('/api/browse/theme/' + encodeURIComponent(t.id) + '?n=24').then(function (d) {  // the TV, which asks for the names first (or a server from before rows came with the list)
          r.items = (d.items || []).slice(0, 24);
          if (r.items.length) { slot.appendChild(row(r, { more: '#/tema/' + t.id })); }
        }).catch(function () {});
      });
      root.appendChild(rows);
      if (th.length) { root.appendChild(tmdbNote()); }
    });
  }
  function tmdbNote() {
    return h('p', { class: 'tmdb-note', text: 'Betyg och teman från TMDB (themoviedb.org). Den här appen använder TMDB:s API men är inte godkänd eller certifierad av TMDB.' });
  }
  function pageHead(title, text) {  // the name and a line about it, small, so the pictures start high up
    return h('div', { class: 'page-pad page-head' }, [h('h1', { class: 'page-title', text: title }), text ? h('p', { class: 'page-lead', text: text, title: text }) : null]);
  }
  function genrePage(root, id) {  // one very specific category: everything in it, best first
    root.appendChild(skeletonRows(2));
    return Promise.all([api('/api/genres/' + encodeURIComponent(id)), api('/api/genres').catch(function () { return { categories: [] }; })]).then(function (res) {
      var d = res[0], all = res[1].categories || [];
      root.innerHTML = '';
      var body = h('div');
      root.appendChild(pageHead(d.title, d.count + ' titlar, bäst betyg först'));
      root.appendChild(body);
      body.appendChild(grid(d.items, true));
      var near = all.filter(function (c) { return c.group === d.group && c.id !== d.id; }).slice(0, 12);
      if (near.length) {
        body.appendChild(h('div', { class: 'vod-more' }, [row({ title: 'Fler kategorier: ' + d.group.toLowerCase(), items: near }, { card: genreTile })]));
      }
      body.appendChild(tmdbNote());
      document.title = d.title + ' – ' + BRAND;
    });
  }
  function themePage(root, id) {
    root.appendChild(skeletonRows(2));
    return api('/api/browse/theme/' + encodeURIComponent(id)).then(function (d) {
      root.innerHTML = '';
      root.appendChild(pageHead(d.title, d.count + ' program på SVT Play, bäst betyg först'));
      root.appendChild(grid(d.items, false));
      root.appendChild(tmdbNote());
      document.title = d.title + ' – ' + BRAND;
    });
  }
  function categoryPage(root, id) {
    root.appendChild(skeletonRows(3));
    return api('/api/browse/category/' + encodeURIComponent(id)).then(function (d) {
      root.innerHTML = '';
      root.appendChild(pageHead(d.title, d.description));
      inSteps(root, d.rows, function (r) {
        if (r.style === 'grid' || r.items.length > 60) {
          root.appendChild(h('div', { class: 'row-head', style: 'margin-top:20px' }, [h('h2', { class: 'row-title', text: r.title + ' (' + r.items.length + ')' })]));
          root.appendChild(grid(r.items, false));
        } else if (r.style === 'showcase') {
          root.appendChild(row({ title: r.title, style: 'wide', items: r.items, big: true }));
        } else {
          root.appendChild(row(r));
        }
      });
      document.title = d.title + ' – ' + BRAND;
    });
  }
  function searchPage(root, q) {
    root.className = 'page-pad';
    if ($('searchInput').value !== q && document.activeElement !== $('searchInput')) { $('searchInput').value = q; }
    root.appendChild(h('h1', { class: 'page-title', text: q ? 'Sökresultat för ”' + q + '”' : 'Sök' }));
    if (!q) { root.appendChild(h('p', { class: 'empty', text: 'Skriv i sökfältet uppe till höger.' })); return Promise.resolve(); }
    var missed = [];  // what gave no answer: that isn't the same as no hits
    function miss(e) { missed.push(e); return []; }
    var vod = api('/api/iptv/vod/search?q=' + encodeURIComponent(q)).catch(miss);
    var who = api('/api/people?limit=24&q=' + encodeURIComponent(q)).catch(function () { return { items: [] }; });
    var link = /youtu\.?be/i.test(q);
    // SVT's programmes by name, from what the server knows already (at once); SVT's own search is added below.
    // (On the TV too: it waited for SVT's own search, 0.2-1.4 s, and showed only its few hits, not the programmes
    //  whose names match: 3 for "dok" where a computer showed 38. What comes after keeps the marker where it is.)
    var svt = link ? Promise.resolve([]) : api('/api/browse/search?fast=1&q=' + encodeURIComponent(q)).catch(miss);
    var round = Promise.all([svt, vod, who]);
    searchRound(round);
    return round.then(function (res) {
      var items = listOf(res[0]), films = listOf(res[1]), people = listOf(res[2] && res[2].items);
      if (missed.length === 2) { throw missed[0]; }
      if (people.length) { root.appendChild(row({ title: 'Personer', items: people }, { card: personCard })); }
      // One list: SVT Play's hits, then the IPTV list's (a title SVT has too comes as SVT's, and only once), then YouTube's.
      var seen = {}, all = [], yts = [], from_ = 'all', seg = h('div', { class: 'seg search-src hidden' }), body = h('div'), note = h('p', { class: 'empty hidden' });
      var svtDone = link, ytDone = false;
      var names = {};
      // The same name and kind (film or series) from SVT and from an IPTV list is one title, shown once, from SVT:
      // unless TMDB knows both and says they are two (a remake).
      function nameOf(t) { return (t.title || '').toLowerCase().replace(/\s+/g, ' ').trim() + (/Series|Show|\/serie\//.test((t.type || '') + (t.href || '')) ? '|s' : '|f'); }
      function known(k) { return /^(movie|tv):/.test(k || ''); }
      function add(list) {
        list.forEach(function (t) {
          var k = keyOf(t), n = nameOf(t);
          if (seen[k]) { return; }
          if (t.src === 'svt') { names[n] = t.k || ''; } else if (t.src === 'iptv' && names.hasOwnProperty(n) && !(known(names[n]) && known(t.k))) { return; }
          seen[k] = true; all.push(t);
        });
      }
      function build() {
        seen = {}; all = []; names = {};
        items.forEach(function (t) { t.src = t.src || 'svt'; });
        add(items.concat(films.filter(function (t) { return t.src === 'svt'; }), films, yts));
      }
      build();
      var cur = null;
      function fill(onlyMore) {
        var shown = all.filter(function (t) { return from_ === 'all' || t.src === from_; });
        // (later hits: the tiles on the screen stay when they are the same, and only what comes after them changes)
        if (!(onlyMore && cur && body.contains(cur) && cur._rest(shown))) {
          body.innerHTML = ''; cur = null;
          if (shown.length) { body.appendChild(cur = grid(shown.slice(), false, from_ !== 'all' && from_ !== 'svt' ? from_ : null)); }
        }
        var srcs = ['svt', 'iptv', 'youtube'].filter(function (s) { return all.some(function (t) { return t.src === s; }); });
        seg.innerHTML = ''; seg.classList.toggle('hidden', srcs.length < 2);
        [['all', 'Allt']].concat(srcs.map(function (s) { return [s, SOURCES[s]]; })).forEach(function (f) {
          seg.appendChild(h('button', { class: f[0] === from_ ? 'on' : '', text: f[1], onclick: function () { from_ = f[0]; fill(); } }));
        });
      }
      root.appendChild(seg); root.appendChild(body); root.appendChild(note);
      fill();
      var refillT = 0;
      function refill() {  // more hits came: drawn again, with the TV's marker left on the tile it was on
        if (typing()) { clearTimeout(refillT); refillT = setTimeout(refill, 300); return; }  // (not between two letters)
        var a = document.activeElement, k = IS_TV && a && body.contains(a) ? a.getAttribute('data-k') : null, same = null;
        build(); fill(true);
        if (k) { [].forEach.call(body.querySelectorAll('[data-k]'), function (el) { if (!same && el.getAttribute('data-k') === k) { same = el; } }); }
        if (same) { tvFocus(same); }
      }
      function gone() {  // the page was left before its later hits came: not kept half made for Back
        if (document.body.contains(root)) { return false; }
        Object.keys(cache).forEach(function (key) { if (cache[key].node === root) { delete cache[key]; } });
        return true;
      }
      function none(text) {
        var empty = svtDone && ytDone && !all.length && !people.length;
        if (empty) { note.textContent = missed.length ? text.replace(/\.$/, '') + ', men en del av sökningen fick inget svar.' : text; }
        note.classList.toggle('hidden', !empty);
      }
      // SVT's own search finds single episodes too, and takes 0.3 s for each new word: asked once the typing has
      // stopped, and what it adds comes in after the programmes found by name.
      if (!svtDone) {
        setTimeout(function () {
          if (gone()) { return; }
          api('/api/browse/search?q=' + encodeURIComponent(q)).then(function (more) {
            if (gone()) { return; }
            var had = {};
            items.forEach(function (t) { had[keyOf(t)] = 1; });
            more = more.filter(function (t) { return !had[keyOf(t)]; });
            svtDone = true;
            if (more.length) { items = items.concat(more); refill(); }
            none('Inga träffar.');
          }).catch(function (e) { svtDone = true; miss(e); none('Inga träffar.'); });
        }, IS_TV ? 0 : 300);  // (the TV has already waited for the typing to stop)
      }
      return ytStatus().then(function (st) {
        if (!st.search && !link) { ytDone = true; none('Inga träffar.'); return; }
        // YouTube's searches are counted (about 100 a day): only once the typing has stopped.
        setTimeout(function () {
          if (gone()) { return; }
          api('/api/youtube/search?q=' + encodeURIComponent(q)).then(function (yt) {
            if (gone()) { return; }
            yts = yt; ytDone = true; refill(); none('Inga träffar.');
          }).catch(function (e) { ytDone = true; none(e && e.status === 503 ? 'Inga träffar här. YouTube: ' + e.message : 'Inga träffar.'); });
        }, link ? 0 : 900);
      });
    });
  }
  var ytOk = null;
  function ytStatus() { if (!ytOk) { ytOk = api('/api/youtube/status').catch(function () { return { search: false }; }); } return ytOk; }

  /* ---------------------------------------------------------------- YouTube: its own player, our English on top
     A full film its rights holder put up gets a real subtitle file (found through TMDB, as for any film), drawn
     over the picture; any other video gets YouTube's own captions, translated to English by YouTube. The player
     is driven through its own messages (no extra script). */
  function ytPage(root, vid) {
    root.className = 'yt-page';
    root._onShow = function () { root.innerHTML = ''; ytPage(root, vid); };  // (a cached page's player was unloaded)
    var origin = 'https://www.youtube-nocookie.com', S = { t: 0, at: 0, playing: false, cues: [], shift: 0, mode: '', job: null, version: '', tracks: null };
    var f = h('iframe', { class: 'yt-frame', allow: 'autoplay; encrypted-media; picture-in-picture', title: 'YouTube',
      src: origin + '/embed/' + vid + '?autoplay=1&controls=1&fs=0&rel=0&iv_load_policy=3&modestbranding=1&playsinline=1&enablejsapi=1&hl=en' +
           '&cc_load_policy=1&cc_lang_pref=en&origin=' + encodeURIComponent(location.origin) });
    var subs = h('div', { class: 'yt-subs' }), stage = h('div', { class: 'yt-stage' }, [f, subs]);
    var modeSeg = h('div', { class: 'seg yt-modes' }), shiftBox = h('div', { class: 'yt-shift hidden' }), status = h('span', { class: 'yt-note' });
    var shiftText = h('span', { class: 'yt-shift-v', text: '0,0 s' });
    shiftBox.appendChild(h('button', { text: '−0,5 s', title: 'Texten tidigare', onclick: function () { shift(-0.5); } }));
    shiftBox.appendChild(shiftText);
    shiftBox.appendChild(h('button', { text: '+0,5 s', title: 'Texten senare', onclick: function () { shift(0.5); } }));
    var info = h('div', { class: 'yt-info' });
    // On the TV the remote can't reach into YouTube's player: its own buttons for pausing and winding.
    function seek(d) { S.t = Math.max(0, now() + d); S.at = Date.now(); send({ event: 'command', func: 'seekTo', args: [S.t, true] }); }
    function playPause() { send({ event: 'command', func: S.playing ? 'pauseVideo' : 'playVideo', args: [] }); }
    var tvKeys = IS_TV ? h('div', { class: 'yt-shift' }, [
      h('button', { text: '−10 s', onclick: function () { seek(-10); } }),
      h('button', { class: 'yt-pp', text: 'Paus', onclick: playPause }),
      h('button', { text: '+10 s', onclick: function () { seek(10); } })]) : null;
    function onKey(e) {
      if (!alive()) { window.removeEventListener('keydown', onKey); return; }
      var k = e.key;
      if (k === 'MediaPlayPause' || k === 'MediaPlay' || k === 'MediaPause') { e.preventDefault(); playPause(); }
      else if (k === 'MediaRewind') { e.preventDefault(); seek(-10); }
      else if (k === 'MediaFastForward') { e.preventDefault(); seek(10); }
    }
    window.addEventListener('keydown', onKey);
    root.appendChild(stage);
    root.appendChild(h('div', { class: 'yt-bar' }, [tvKeys, modeSeg, shiftBox, status,
      h('button', { class: 'yt-fs', text: 'Helskärm', onclick: function () { if (fsEl()) { fsExit(); } else { fsEnter(stage); } } })]));
    root.appendChild(info);
    function send(o) { try { f.contentWindow.postMessage(JSON.stringify(o), origin); } catch (e) {} }
    function shift(d) { S.shift = Math.round((S.shift + d) * 10) / 10; shiftText.textContent = (S.shift > 0 ? '+' : '') + S.shift.toFixed(1).replace('.', ',') + ' s'; }
    function alive() { return document.body.contains(root); }
    // YouTube's captions in English: an English track of its own, else the video's track translated by YouTube.
    function ytEnglish() {
      var t = S.tracks || [], own = t.filter(function (x) { return x.languageCode === 'en' && x.kind !== 'asr'; })[0];
      send({ event: 'command', func: 'loadModule', args: ['captions'] });
      if (own) { send({ event: 'command', func: 'setOption', args: ['captions', 'track', { languageCode: 'en' }] }); return true; }
      var src = t.filter(function (x) { return x.kind !== 'asr'; })[0] || t[0];
      if (!src) { return false; }
      send({ event: 'command', func: 'setOption', args: ['captions', 'track', src.languageCode === 'en' ? { languageCode: 'en' }
        : { languageCode: src.languageCode, translationLanguage: { languageCode: 'en', languageName: 'English' } }] });
      return true;
    }
    function ytOff() { send({ event: 'command', func: 'unloadModule', args: ['captions'] }); }
    function setMode(m) {
      S.mode = m; subs.innerHTML = ''; S.last = null;
      if (m === 'yt') { if (!ytEnglish()) { status.textContent = S.tracks ? 'Videon har ingen text.' : ''; } else { status.textContent = 'YouTubes text, på engelska'; } }
      else { ytOff(); }
      if (m === 'file') { status.textContent = S.source ? 'Engelsk undertext från ' + (SOURCE_NAME[S.source] || S.source) : ''; }
      if (m === 'off') { status.textContent = ''; }
      shiftBox.classList.toggle('hidden', m !== 'file');
      drawModes();
    }
    function drawModes() {
      modeSeg.innerHTML = '';
      [['file', 'Engelsk undertext'], ['yt', 'YouTubes text'], ['off', 'Ingen text']].forEach(function (o) {
        if (o[0] === 'file' && !S.cues.length) { return; }
        modeSeg.appendChild(h('button', { class: S.mode === o[0] ? 'on' : '', text: o[1], onclick: function () { setMode(o[0]); } }));
      });
    }
    function onMsg(ev) {
      if (ev.source !== f.contentWindow) { return; }
      var d; try { d = typeof ev.data === 'string' ? JSON.parse(ev.data) : ev.data; } catch (e) { return; }
      if (!d || !d.info && d.event !== 'onError') { return; }
      if (d.event === 'onError') { status.textContent = 'YouTube låter inte videon spelas här (' + d.info + ').'; return; }
      if (d.event === 'apiInfoDelivery' && d.info.captions && d.info.captions.tracklist) {
        var first = S.tracks === null; S.tracks = d.info.captions.tracklist;
        if (first || S.mode === 'yt') { if (S.mode === 'file' || S.mode === 'off') { ytOff(); } else { setMode('yt'); } }
      }
      if (typeof d.info.currentTime === 'number') { S.t = d.info.currentTime; S.at = Date.now(); }
      if (typeof d.info.playerState === 'number') {
        S.playing = d.info.playerState === 1; S.at = Date.now();
        var pp = root.querySelector('.yt-pp'); if (pp) { pp.textContent = S.playing ? 'Paus' : 'Spela'; }
      }
    }
    window.addEventListener('message', onMsg);
    f.addEventListener('load', function () { send({ event: 'listening', id: 1, channel: 'widget' }); });
    function now() { return S.t + (S.playing ? (Date.now() - S.at) / 1000 : 0); }
    var tick = setInterval(function () {
      if (!alive()) { clearInterval(tick); window.removeEventListener('message', onMsg); return; }
      if (S.mode !== 'file') { return; }
      var t = now() - S.shift, c = null, i;
      for (i = 0; i < S.cues.length; i++) { if (S.cues[i].s <= t && t < S.cues[i].e) { c = S.cues[i]; break; } if (S.cues[i].s > t) { break; } }
      var key = c ? c.s + c.t : '';
      if (key !== S.last) { S.last = key; subs.innerHTML = ''; if (c) { c.t.split('\n').forEach(function (l, n) { if (n) { subs.appendChild(h('br')); } subs.appendChild(h('span', { text: l })); }); } }
    }, 100);
    function poll() {
      if (!alive() || !S.job) { return; }
      api('/api/jobs/' + S.job + '/cues?have=' + encodeURIComponent(S.version) + '&pos=' + now().toFixed(1)).then(function (d) {
        if (!alive()) { return; }
        if (d.cues && /^(opensubtitles|subdl|subsource)$/.test(d.source || '')) {
          var had = S.cues.length; S.cues = d.cues; S.version = d.version; S.source = d.source;
          if (!had) { setMode('file'); }
        }
        if (d.status === 'ready' && !S.cues.length) { return; }  // no file for it: YouTube's text stays
        setTimeout(poll, S.cues.length ? 15000 : 1500);
      }).catch(function () { setTimeout(poll, 5000); });
    }
    return api('/api/youtube/video/' + vid).then(function (d) {
      document.title = d.title + ' – ' + BRAND;
      info.appendChild(h('h1', { class: 'yt-title', text: d.title }));
      info.appendChild(h('div', { class: 'meta' }, [h('span', { text: d.channel }), d.duration ? h('span', { text: d.duration }) : null,
        d.published ? h('span', { text: d.published }) : null, d.film ? h('span', { class: 'chip', text: 'Hela filmen' }) : null]));
      if (d.svt) { info.appendChild(h('a', { class: 'svt-also', href: '#/titel' + d.svt, text: 'Finns på SVT Play, med bättre bild och SVT:s text ›' })); }
      if (d.description) { info.appendChild(h('p', { class: 'desc', text: d.description, title: 'Visa hela', onclick: function () { this.classList.toggle('open'); } })); }
      drawModes();
      if (d.film) {  // a real subtitle file, found like any film's
        status.textContent = 'Letar efter engelsk undertext…';
        api('/api/queue', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ svt_id: 'yt-' + vid, title: d.film.title, position: 0 }) })
          .then(function (job) { S.job = job.id; poll(); }).catch(function () {});
      }
    }).catch(function () { drawModes(); });
  }
  function livePage(root) {
    root.className = 'page-pad live-page';
    root.appendChild(h('h1', { class: 'page-title', text: 'Direkt' }));
    var g = h('div', { class: 'channels' });
    root.appendChild(g);
    function load() {
      return api('/api/browse/channels').then(function (chs) {
        g.innerHTML = '';
        chs.forEach(function (c) {
          g.appendChild(restWarm(h('div', { class: 'channel', onclick: function () { play(c.id, { live: true, channel: c.id, show: c.name, title: c.now, img: c.img }); } }, [
            h('div', { class: 'thumb' }, [picture(c.img, 960, 'wide', c.now), h('span', { class: 'ch-name', text: c.name }),
              h('span', { class: 'badge live', style: 'left:auto;right:10px', text: 'DIREKT' }),
              h('span', { class: 'playicon', html: ICON.play }),
              c.progress != null ? h('div', { class: 'prog' }, [h('i', { style: 'width:' + c.progress + '%' })]) : null]),
            h('div', { class: 'ch-now', text: c.now }),
            h('div', { class: 'ch-sub', text: c.sub || '' })
          ]), function () { ahead(VIDEO_API + c.id, 60000); }, 250));
        });
      });
    }
    var t = setInterval(function () { if (!document.body.contains(g)) { clearInterval(t); } else { load().catch(function () {}); } }, 60000);
    return load();
  }
  /* ---------------- IPTV: the user's own channels (playlists added under "Hantera listor") */
  var IPTV = { data: null, at: 0, ver: 0 };
  function iptvFavs() { return listOf(store('iptvFav')); }
  function iptvRecent() { return listOf(store('iptvRecent')); }
  function countryOf(g) { var i = g.indexOf(' - '); return i > 0 ? g.slice(0, i) : g; }
  var COUNTRY = { Sweden: 'Sverige', Norway: 'Norge', 'United Kingdom': 'Storbritannien', Denmark: 'Danmark', Finland: 'Finland' };
  function countryLabel(c) { return COUNTRY[c] || c; }
  function flagImg(code) { return h('img', { class: 'flag', src: '/api/iptv/flag/' + code, alt: '', width: '24', height: '16', onerror: function (e) { e.target.style.visibility = 'hidden'; } }); }
  function groupsOf(c) { return String(c.group || 'Övrigt').split(';').map(function (g) { return g.trim(); }).filter(Boolean); }
  function hhmm(t) { var d = new Date(t * 1000); return ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2); }
  function dayTime(t) { return (new Date(t * 1000).getDate() === new Date().getDate() ? '' : 'I morgon ') + hhmm(t); }
  if (IS_TV) {
    // The tabs' data, when nobody has pressed anything for a moment (not while one moves around: the TV is slow).
    var lastKey = Date.now(), MIN = 60000;
    window.addEventListener('keydown', function () { lastKey = Date.now(); }, true);
    var TABS = [['/api/browse/categories', 30 * MIN], ['/api/browse/themes?lean=1', 30 * MIN],
                ['/api/iptv/vod/rows?per=1', 30 * MIN], ['/api/browse/channels', MIN], ['/api/iptv/live-sport?per=6', MIN]];
    // (only answers of a few KB: the TV reads 1 KB in about 15 ms, with everything else stopped meanwhile. Its own
    // reports showed the channel list, read ahead here, stopping it for 8.8 s, and the Kategorier rows for 2 s.)
    var tabAt = 0;
    setInterval(function () {
      if (P.open || document.hidden || Date.now() - lastKey < 1500) { return; }
      if (!window.Hls && !hlsWait && Date.now() - lastKey > 2500) { needHls(); return; }  // (the video library: read now, not at the first Play)
      var t = TABS[tabAt % TABS.length]; tabAt++;
      ahead(t[0], t[1]);
    }, 1200);
    // A page's data, while the focus rests on the tile that opens it (static/lg/remote.js tells where the focus
    // is). Not while one steps past tiles.
    window.TV_ONFOCUS = function (el) { restOn(el, 200); };
  } else {
    // With a mouse: while the pointer rests on the tile. (A finger gives no warning.)
    document.addEventListener('mouseover', function (e) {
      var a = e.target && e.target.closest ? e.target.closest('a[href^="#/"]') : null;
      if (a !== restEl) { restOn(a, 120); }
    }, true);
  }
  // Not a series from the IPTV list: that asks the list's server each time.
  var AHEAD = [[/^\/titel(\/.+)$/, '/api/browse/title?path='], [/^\/kategori\/(.+)$/, '/api/browse/category/'],
               [/^\/tema\/([a-z0-9-]+)$/, '/api/browse/theme/'], [/^\/smal\/([a-z0-9-]+)$/, '/api/genres/'],
               [/^\/person\/([pc][^\/]+)$/, '/api/people/'], [/^\/iptv\/kategori\/(.+)$/, '/api/iptv/vod/cat?key='],
               [/^\/iptv\/film\/(vod-[0-9a-f]+-m\d+)$/, '/api/iptv/film/']];
  var restTimer = 0, restEl = null;
  function restOn(el, wait) {
    clearTimeout(restTimer); restEl = el;
    var href = (el && el.getAttribute && el.getAttribute('href')) || '';
    if (href.charAt(0) !== '#') { return; }
    restTimer = setTimeout(function () {
      try {
        if (P.open) { return; }
        var hsh = decodeURIComponent(href.slice(1)), i, m;
        for (i = 0; i < AHEAD.length; i++) {
          if ((m = AHEAD[i][0].exec(hsh))) { ahead(AHEAD[i][1] + (i === 6 ? m[1] : encodeURIComponent(m[1])), 300000); return; }
        }
      } catch (e) {}
    }, wait);
  }
  function iptvChanged() {  // the selection changed: Kanaler is read anew (under the page, if that is where the viewer went meanwhile)
    IPTV.ver++;
    var c = cache['/kanaler'];
    if (curKey === '/kanaler' && c && c.node._again) { c.node._again(); return; }
    IPTV.data = null; delete cache['/kanaler'];
  }
  function iptvLoad(force) {
    if (!force && IPTV.data && Date.now() - IPTV.at < 60000) { return Promise.resolve(IPTV.data); }
    var also = iptvFavs().concat(iptvRecent()).join(',');
    return api('/api/iptv/channels?pick=1&also=' + encodeURIComponent(also)).then(function (d) {
      var mv = d.moved || {};
      if (Object.keys(mv).length) {  // saved before copies of a channel were shown as one: keep them, as that channel
        ['iptvFav', 'iptvRecent'].forEach(function (k) {
          var seen = {};
          store(k, (store(k) || []).map(function (x) { return mv[x] || x; }).filter(function (x) { return seen[x] ? false : (seen[x] = true); }));
        });
      }
      IPTV.data = d; IPTV.at = Date.now(); return d;
    });
  }
  function iptvPicks() { return objectOf(store('iptvPick')); }  // per channel: the copy (stream) that last worked
  /* Pointer resting on it for 0.25 s (or `ms`), or focus: `fn` fetches its start ahead (at most every 8 s). */
  /* Likely to be played soon: the server finds its English ahead (searches the subtitle sites, translates
     SVT's own lines), so the English shows from the first second. At most once a minute for each. */
  var prepped = {};
  function readyAhead() {  // films and episodes to go on with: their first 30 s are made while nothing plays
    if (looking()) { return; }
    var all = progressAll(), items = Object.keys(all).filter(function (k) { return /^vod-/.test(k); })
      .sort(function (a, b) { return all[b].at - all[a].at; }).slice(0, 6).map(function (k) {
        var p = all[k]; return { id: k, at: goesOn(k, { t: p.t }), done: !!p.done };
      });
    fetch('/api/iptv/ready', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(items) }).catch(function () {});
  }
  /* tools/browser_check.py opens pages to look at them: with this set in its browser, nothing is made ready for
     playing on its account (no subtitles prepared, no film read ahead, no video asked for). */
  function looking() { return store('quiet') === true; }
  function prepEnglish(id, m) {
    if (!id || /^(ch|iptv)-/.test(id) || (m && m.live) || Date.now() - (prepped[id] || 0) < 60000 || looking()) { return; }
    prepped[id] = Date.now(); m = m || {};
    fetch('/api/prepare', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: m.path ? SITE + m.path : '', svt_id: id, title: m.show || m.title || '', season: m.sn || null, episode: m.en || null }) })
      .catch(function () {});
  }
  function restWarm(el, fn, ms) {
    var t = null, last = 0;
    function go() {
      if (Date.now() - last > 8000) { last = Date.now(); fn(); }
      if (IS_TV && !window.Hls) { setTimeout(function () { if (!P.open) { needHls(); } }, 50); }  // (what plays it: 1.9 s of the TV's first start)
    }
    el.addEventListener('mouseenter', function () { clearTimeout(t); t = setTimeout(go, ms || 250); });
    el.addEventListener('mouseleave', function () { clearTimeout(t); });
    // (the TV's remote gives every tile it passes the focus: only one it rests on)
    el.addEventListener('focus', function () { if (!IS_TV) { go(); return; } clearTimeout(t); t = setTimeout(go, Math.max(ms || 250, 400)); });
    el.addEventListener('blur', function () { clearTimeout(t); });
    return el;
  }
  /* The list a channel is opened from, for channel up and down. Kept here, and written down (for a page that
     starts again in the player) only when it is another list than last time: it can be 3 000 channels, and the TV
     takes its time to write and to read that at every channel change. */
  var zapFrom = null, zapIds = null;
  function zapList(list) {
    if (list === zapFrom && zapIds) { return; }
    zapFrom = list; zapIds = [];
    list.forEach(function (x) { if (zapIds.indexOf(x.id) < 0) { zapIds.push(x.id); } });  // (a channel that is in it twice: once, or the button stays on it)
    try { sessionStorage.setItem('sg.iptvList', JSON.stringify(zapIds)); } catch (e) {}
  }
  /* What the marker or pointer rested on, when the server said that nothing stands in the way of playing it: a press
     then begins the stream at once, not first when the server has answered once more (0.05-0.1 s on the TV). */
  var rested = {};
  function resting(url, id) {
    fetch(url, { method: 'POST' }).then(function (r) { return r.json(); }).then(function (j) { if (j && j.go) { rested[id] = Date.now(); } }).catch(function () {});
  }
  function atOnce(id) { var t = rested[id] || 0; delete rested[id]; return !IS_TV && Date.now() - t < (/^vod-/.test(id) ? 60000 : 12000); }
  function warmChannel(id) { resting('/api/iptv/warm-channel/' + encodeURIComponent(id) + (IS_TV ? '?mp4=1' : ''), id); }
  function playChannel(c, list) {
    var rec = iptvRecent().filter(function (x) { return x !== c.id; });
    rec.unshift(c.id); store('iptvRecent', rec.slice(0, 30));
    zapList(list || [c]);
    play(iptvPicks()[c.id] || c.id, { live: true, iptv: true, show: c.name, title: c.now ? c.now.title : '', img: c.logo, family: c.id });
  }
  function chLogo(c) {
    var initials = c.name.replace(/[^A-Za-zÅÄÖåäö0-9 ]/g, '').split(' ').filter(Boolean).slice(0, 2).map(function (w) { return w[0]; }).join('').toUpperCase();
    var box = h('div', { class: 'iptv-logo' }, [h('span', { text: initials || '?' })]);
    if (c.logo) {
      var i = h('img', { alt: '', loading: 'lazy', decoding: 'async', src: c.logo });
      i.addEventListener('load', function () { if (i.naturalWidth) { box.classList.add('has-img'); } });
      i.addEventListener('error', function () { i.remove(); });
      box.appendChild(i);
    }
    return box;
  }
  function iptvGuide(c, list) {  // a channel's schedule, in a panel at the side
    var old = document.querySelector('.iptv-drawer'); if (old) { old.remove(); }
    var body = h('div', { class: 'iptv-drawer-body' }, [h('p', { class: 'dim', text: 'Hämtar tablån…' })]);
    var d = h('div', { class: 'iptv-drawer', onclick: function (e) { if (e.target === d) { d.remove(); } } }, [
      h('div', { class: 'iptv-drawer-panel' }, [
        h('div', { class: 'iptv-drawer-head' }, [chLogo(c), h('div', { class: 'iptv-drawer-name', text: c.name }),
          h('button', { class: 'pill', text: 'Titta', onclick: function () { d.remove(); playChannel(c, list); } }),
          h('button', { class: 'iptv-x', title: 'Stäng', text: '✕', onclick: function () { d.remove(); } })]),
        body])]);
    document.body.appendChild(d);
    api('/api/iptv/channel/' + c.id).then(function (x) {
      body.innerHTML = '';
      if (!x.guide.length) { body.appendChild(h('p', { class: 'dim', text: 'Ingen tablå för den här kanalen.' })); return; }
      var now = Date.now() / 1000, day = '';
      x.guide.forEach(function (p) {
        var dd = new Date(p.s * 1000).toLocaleDateString('sv-SE', { weekday: 'long', day: 'numeric', month: 'long' });
        if (dd !== day) { day = dd; body.appendChild(h('h3', { class: 'iptv-day', text: dd })); }
        var on = p.s <= now && now < p.e;
        body.appendChild(h('div', { class: 'iptv-prog-row' + (on ? ' on' : '') + (p.e < now ? ' past' : '') }, [
          h('div', { class: 'iptv-prog-time', text: hhmm(p.s) }),
          h('div', {}, [h('div', { class: 'iptv-prog-title', text: p.title }), p.desc ? h('div', { class: 'iptv-prog-desc', text: p.desc }) : null,
            on ? h('div', { class: 'iptv-prog' }, [h('i', { style: 'width:' + Math.round((now - p.s) / (p.e - p.s) * 100) + '%' })]) : null])]));
      });
      var cur = body.querySelector('.on'); if (cur) { cur.scrollIntoView({ block: 'center' }); }
    }).catch(function (e) { body.innerHTML = ''; body.appendChild(h('p', { class: 'dim', text: e.message })); });
  }
  function iptvPage(root) {
    root.className = 'page-pad iptv';
    var tl = Date.now();
    return iptvLoad(true).then(function (d) {
      spent('kanaler read', tl);
      if (!d.sources.length) { return iptvSetup(root, true); }
      var st = { view: wordOf('iptvView', 'all'), q: '', shown: 0, list: [] };
      var input = h('input', { type: 'search', class: 'iptv-search', placeholder: 'Sök bland alla kanaler', 'aria-label': 'Sök kanal' });
      var searchTimer, found = [];
      input.addEventListener('input', function () {  // a search covers every channel in the lists, chosen or not
        clearTimeout(searchTimer);
        var q = input.value.trim().toLowerCase();
        if (q.length < 2) { st.q = ''; drawList(); return; }
        searchTimer = setTimeout(function () {
          api('/api/iptv/channels?limit=400&q=' + encodeURIComponent(q)).then(function (r) {
            if (input.value.trim().toLowerCase() !== q) { return; }
            found = r.channels; st.q = q; drawList();
          }).catch(function () {});
        }, 250);
      });
      root.appendChild(h('div', { class: 'iptv-head' }, [h('h1', { class: 'page-title', text: 'Kanaler' }), input,
        h('a', { class: 'iptv-manage', href: '#/kanaler/urval', text: 'Välj kanaler' }),
        h('a', { class: 'iptv-manage', href: '#/kanaler/listor', text: 'Hantera listor' })]));
      var side = h('aside', { class: 'iptv-side' }), list = h('div', { class: 'iptv-list' });
      root.appendChild(h('div', { class: 'iptv-body' }, [side, list]));
      tvSide = side;
      function all() { return (IPTV.data || sideFor || { channels: [] }).channels; }  // (IPTV.data is null for a moment after the selection was changed)
      function chosen() {
        var cs = all(), v = st.view;
        if (st.q) { return found; }  // a search covers every channel, whichever list is open
        if (v === 'fav') { var f = iptvFavs(); cs = f.map(function (id) { return cs.filter(function (c) { return c.id === id; })[0]; }).filter(Boolean); }
        else if (v === 'recent') { var r = iptvRecent(); cs = r.map(function (id) { return cs.filter(function (c) { return c.id === id; })[0]; }).filter(Boolean); }
        else if (v.slice(0, 2) === 'g:') { cs = cs.filter(function (c) { return groupsOf(c).indexOf(v.slice(2)) >= 0; }); }
        else if (v.slice(0, 2) === 's:') { cs = cs.filter(function (c) { return c.source === v.slice(2); }); }
        else if (v.slice(0, 2) === 'c:') { cs = cs.filter(function (c) { return groupsOf(c).some(function (g) { return countryOf(g) === v.slice(2); }); }); }
        return cs;
      }
      /* The list of groups on the left: counted once for each time the channels are read (3 000 of them), built once,
         one element an entry (its number is drawn by the style sheet from data-n). Choosing a group or coming back to
         the page changes a class and two numbers, nothing more: on the TV every element costs close to a millisecond. */
      var sideEls = {}, sideFor = null;
      function pick(v) {
        var was = sideEls[st.view];
        st.view = v; store('iptvView', v);
        if (was) { was.classList.remove('on'); }
        if (sideEls[v]) { sideEls[v].classList.add('on'); }
        drawSub();
        window.scrollTo(0, 0); drawList(true);
      }
      /* On a phone the list is a few buttons across (the countries), and the groups of the country that is open are
         a list to choose from underneath: not a row of sixty buttons to swipe through. */
      var subPick = IS_TV ? null : h('select', { class: 'iptv-sub hidden', 'aria-label': 'Grupp', onchange: function () { pick(subPick.value); } });
      var subFor = null;
      function drawSub() {
        if (!subPick) { return; }
        var v = st.view, k = v.slice(0, 2) === 'c:' ? v.slice(2) : v.slice(0, 2) === 'g:' ? countryOf(v.slice(2)) : '';
        var x = sideStats(), gs = (k && x.byCountry[k]) || [];
        var show = gs.length > 1 || (gs.length === 1 && gs[0] !== k);
        subPick.classList.toggle('hidden', !show);
        if (sideEls['c:' + k] && v !== 'c:' + k) { sideEls['c:' + k].classList.add('in'); }
        if (subFor && subFor !== sideEls['c:' + k]) { subFor.classList.remove('in'); }
        subFor = sideEls['c:' + k] || null;
        if (!show) { return; }
        if (subPick._k !== k || subPick._d !== IPTV.data) {
          var n = 0; gs.forEach(function (g) { n += x.counts[g]; });
          subPick.innerHTML = '';
          subPick.appendChild(h('option', { value: 'c:' + k, text: 'Alla i ' + countryLabel(k) + ' (' + n + ')' }));
          gs.forEach(function (g) { subPick.appendChild(h('option', { value: 'g:' + g, text: (g.indexOf(' - ') > 0 ? g.slice(g.indexOf(' - ') + 3) : g) + ' (' + x.counts[g] + ')' })); });
          subPick._k = k; subPick._d = IPTV.data;
        }
        subPick.value = v;
      }
      function item(v, label, n) {
        var b = h('button', { class: 'iptv-side-item' + (st.view === v ? ' on' : ''), 'data-n': n != null ? String(n) : null, text: label, onclick: function () { pick(v); } });
        b._v = v; sideEls[v] = b;
        return b;
      }
      function sideStats() {
        var d = IPTV.data || sideFor || { channels: [] };
        if (d._side) { return d._side; }
        var counts = {}, order = [], ids = {}, byCountry = {}, countries = [];
        d.channels.forEach(function (c) { ids[c.id] = 1; groupsOf(c).forEach(function (g) { if (!counts[g]) { counts[g] = 0; order.push(g); } counts[g]++; }); });
        order.forEach(function (g) { var k = countryOf(g); if (!byCountry[k]) { byCountry[k] = []; countries.push(k); } byCountry[k].push(g); });
        return (d._side = { counts: counts, ids: ids, byCountry: byCountry, countries: countries });
      }
      function sideCounts() {  // the two numbers that change without the channels being read again
        var ids = sideStats().ids;
        if (sideEls.fav) { sideEls.fav.setAttribute('data-n', String(iptvFavs().length)); }
        if (sideEls.recent) { sideEls.recent.setAttribute('data-n', String(iptvRecent().filter(function (id) { return ids[id]; }).length)); }
      }
      function drawSide() {
        if (sideFor === IPTV.data) { sideCounts(); return; }
        var key = JSON.stringify([sideStats().counts, 0, all().length, IPTV.data.custom, IPTV.data.flags]);
        if (key === side._key) { sideFor = IPTV.data; sideCounts(); return; }  // (read again, the same groups: nothing to draw)
        side._key = key;
        var a = document.activeElement, back = a && side.contains(a) ? a._v : null, had = !!side.firstChild;
        var keptTop = had ? side.scrollTop : 0, keptLeft = had ? side.scrollLeft : 0;  // (read only when there is something to keep: reading lays the page out)
        sideFor = IPTV.data; sideEls = {};
        side.innerHTML = '';
        var x = sideStats(), counts = x.counts, byCountry = x.byCountry;
        side.appendChild(item('fav', '★ Favoriter', 0));
        side.appendChild(item('recent', 'Senast sedda', 0));
        side.appendChild(item('all', IPTV.data.custom ? 'Mitt urval' : 'Sverige, Norge och UK-sport', all().length));
        x.countries.forEach(function (k) {
          var n = 0; byCountry[k].forEach(function (g) { n += counts[g]; });
          var head = item('c:' + k, countryLabel(k), n); head.classList.add('iptv-side-country');
          if ((IPTV.data.flags || {})[k]) { head.insertBefore(flagImg(IPTV.data.flags[k]), head.firstChild); }
          side.appendChild(head);
          if (byCountry[k].length > 1 || byCountry[k][0] !== k) {
            byCountry[k].forEach(function (g) { var b = item('g:' + g, g.indexOf(' - ') > 0 ? g.slice(g.indexOf(' - ') + 3) : g, counts[g]); b.classList.add('iptv-side-sub'); side.appendChild(b); });
          }
        });
        side.appendChild(h('a', { class: 'iptv-side-item iptv-side-more', href: '#/kanaler/urval', text: 'Fler länder och grupper…' }));
        side.classList.toggle('many', x.countries.length > 12);
        if (subPick) {  // (under the strip of countries, not at its far end: with many countries the strip is one long line)
          if (!subPick.parentNode) { side.parentNode.insertBefore(subPick, list); }
          subFor = null; drawSub();
        }
        // (read again every two minutes: it stays where it was scrolled to. Only then: setting it lays the whole page out
        //  at once, which on the TV's first opening of Kanaler was a second of its 1.6 s.)
        if (keptTop || keptLeft) { side.scrollTop = keptTop; side.scrollLeft = keptLeft; }
        sideCounts();
        if (back && sideEls[back]) { tvFocus(sideEls[back]); }  // (drawn again under the remote's marker: it stays where it was)
      }
      var favs = null;  // (read once for a batch of rows, not once a row)
      function row(c) {
        var now = Date.now() / 1000, fav = (favs || iptvFavs()).indexOf(c.id) >= 0;
        var pct = c.now ? Math.max(0, Math.min(100, (now - c.now.s) / (c.now.e - c.now.s) * 100)) : null;
        var star = h('button', { class: 'iptv-star' + (fav ? ' on' : ''), title: fav ? 'Ta bort från favoriter' : 'Lägg till i favoriter', text: '★',
          onclick: function (e) {
            e.stopPropagation();
            var f = iptvFavs(), i = f.indexOf(c.id);
            if (i >= 0) { f.splice(i, 1); } else { f.push(c.id); }
            store('iptvFav', f); star.classList.toggle('on', i < 0); sideCounts();
            if (st.view === 'fav') { drawList(); }
          } });
        return restWarm(h('div', { class: 'iptv-row' + (c.drm ? ' drm' : '') + (pct === null ? ' bare' : ''), role: 'button', tabindex: '0', onclick: function () { playChannel(c, st.list); } }, [
          chLogo(c),
          h('div', { class: 'iptv-num', text: c.num != null ? String(c.num) : '' }),
          h('div', { class: 'iptv-main' }, [
            h('div', { class: 'iptv-name', text: c.name }),
            c.now ? h('div', { class: 'iptv-now', text: hhmm(c.now.s) + '  ' + c.now.title }) : h('div', { class: 'iptv-now dim', text: groupsOf(c).map(function (g) { return g.indexOf(' - ') > 0 ? g.slice(g.indexOf(' - ') + 3) : g; }).join(' · ') + (c.copies > 1 ? '  ·  ' + c.copies + ' strömmar' : '') }),
            pct !== null ? h('div', { class: 'iptv-prog' }, [h('i', { style: 'width:' + pct + '%' })]) : null]),
          h('div', { class: 'iptv-next', text: c.next ? hhmm(c.next.s) + '  ' + c.next.title : '' }),
          c.has_guide ? h('button', { class: 'iptv-btn', text: 'Tablå', onclick: function (e) { e.stopPropagation(); iptvGuide(c, st.list); } }) : h('span'),
          star]), function () { if (!c.drm) { warmChannel(iptvPicks()[c.id] || c.id); } });
      }
      var more = h('div', { class: 'iptv-more' });
      function drawMore() {
        var n = Math.min(st.list.length, st.shown + 120);
        favs = iptvFavs();
        for (var i = st.shown; i < n; i++) { list.insertBefore(row(st.list[i]), more); }
        favs = null;
        st.shown = n;
      }
      /* The TV lays out a hundred rows in about a second, and again each time the page is shown. There only the rows
         on the screen and a few on each side exist: every row is PITCH high (static/lg/tv.css), and the room of the
         rows not drawn is kept by an empty box above and one below. */
      var WIN = IS_TV, PITCH = 87, win = { a: 0, b: 0, rows: {} }, padTop = h('div', { class: 'iptv-pad' }), padEnd = h('div', { class: 'iptv-pad' });
      function winDraw(around, top) {  // top: the list is known to start at the top of the page (not measured: that lays the page out at once)
        var n = st.list.length, per = Math.ceil((window.innerHeight || 1080) / PITCH);
        var first = !top && document.body.contains(list) ? Math.max(0, Math.floor(-list.getBoundingClientRect().top / PITCH)) : 0;
        if (around != null && (around < first - 2 || around > first + per + 2)) { first = Math.max(0, around - 3); }  // (the marker is elsewhere: around it)
        var a = Math.max(0, Math.min(first, n - 1) - 3), b = Math.min(n, first + per + 3), i, el, prev;
        for (i in win.rows) { if (i < a || i >= b) { list.removeChild(win.rows[i]); delete win.rows[i]; } }
        favs = iptvFavs();
        for (i = a, prev = padTop; i < b; i++) {
          el = win.rows[i];
          if (!el) { el = win.rows[i] = row(st.list[i]); el._i = i; }
          if (prev.nextSibling !== el) { list.insertBefore(el, prev.nextSibling); }
          prev = el;
        }
        favs = null;
        win.a = a; win.b = b;
        padTop.style.height = a * PITCH + 'px';
        padEnd.style.height = Math.min(n - b, 200) * PITCH + 'px';  // (room to go on downwards, not 3 000 rows of it)
      }
      function drawList(top) {
        st.list = chosen(); st.shown = 0;
        list.innerHTML = '';
        if (WIN) { win.rows = {}; win.a = win.b = 0; padTop.style.height = padEnd.style.height = '0px'; list.appendChild(padTop); list.appendChild(padEnd); }
        else { list.appendChild(more); }
        if (!st.list.length) {
          list.insertBefore(h('p', { class: 'iptv-empty', text: st.q ? 'Ingen kanal i listorna matchar sökningen.' : st.view === 'fav' ? 'Inga favoriter än: tryck på ★ vid en kanal.' : st.view === 'recent' ? 'Inget sett än.' : 'Inga kanaler.' }), WIN ? padEnd : more);
          return;
        }
        if (WIN) { winDraw(null, top); } else { drawMore(); }
      }
      /* The rows drawn again with what is on now, where they are: the page stays where it was, and so does the
         remote's marker (on its channel, even when that has moved in the list). */
      function redraw() {
        var y = pageY(), n = st.shown, a = document.activeElement, r = a && a.closest ? a.closest('.iptv-row') : null, id = null, k = -1;
        if (r && list.contains(r)) { k = a === r ? -1 : [].indexOf.call(r.querySelectorAll('button'), a); id = WIN ? (st.list[r._i] || {}).id : null; }
        drawList();
        while (!WIN && st.shown < n && st.shown < st.list.length) { drawMore(); }
        window.scrollTo(0, y);
        if (WIN && id) {
          for (var i = 0; i < st.list.length && st.list[i].id !== id; i++) {}
          if (i < st.list.length) { winDraw(i); var el = win.rows[i]; if (el) { tvFocus(k >= 0 && el.querySelectorAll('button')[k] || el); } }
        }
      }
      if (WIN) {
        list.className += ' win';
        var onMove = function () {
          if (!(cache['/kanaler'] && cache['/kanaler'].node === root)) { window.removeEventListener('scroll', onMove, true); return; }  // drawn anew since
          if (document.body.contains(list) && st.list.length) { winDraw(); }
        };
        window.addEventListener('scroll', onMove, true);
        list.addEventListener('focusin', function (e) {  // the remote moves row by row: the next ones are there before it asks
          var r = e.target.closest ? e.target.closest('.iptv-row') : null;
          if (r && r._i != null && (r._i < win.a + 2 || r._i > win.b - 3)) { winDraw(r._i); }
        });
      } else if (window.IntersectionObserver) {
        new IntersectionObserver(function (es) { if (es[0].isIntersecting && st.shown < st.list.length) { drawMore(); } }, { rootMargin: '800px' }).observe(more);
      }
      if (st.view !== 'all' && st.view !== 'fav' && st.view !== 'recent' && !chosen().length) { st.view = 'all'; }
      if (st.q === '' && input.value) { input.value = ''; }
      var tk = Date.now(); drawSide(); spent('kanaler side', tk);  // (timed apart for the TV's report)
      tk = Date.now(); drawList(true); laid(root, tk);
      root._onShow = function () { sideCounts(); if (st.view === 'recent' || st.view === 'fav') { drawList(); } else if (WIN) { setTimeout(function () { if (document.body.contains(list)) { winDraw(); } }, 0); } };
      root._again = function () { return iptvLoad(true).then(function () { drawSide(); redraw(); }).catch(function () {}); };
      var t = setInterval(function () {  // keep "now" and "next" current
        if (!document.body.contains(root)) { if (!(cache['/kanaler'] && cache['/kanaler'].node === root)) { clearInterval(t); } return; }  // (drawn anew since: this one ends)
        root._again();
      }, IS_TV ? 900000 : 120000);  // (the TV takes nine seconds to read the list: seldom there)
    });
  }
  /* Matches on now or soon, and programmes usually watched (app/iptv_sport.py finds both). */
  function sportRows(slot) {
    return api('/api/iptv/matches').then(function (d) {
      var gone = (d.away || []).join();
      if (slot._gone !== undefined && slot._gone !== gone && slot._onGone) { slot._onGone(); }  // (a list went away or came back: the film rows follow)
      slot._gone = gone;
      var key = JSON.stringify([d, Math.floor(Date.now() / 300000)]);  // drawn again only when something changed (or for the progress bars)
      if (slot._key === key) { return; }
      var strip = slot.querySelector('.strip'), TP = window.TVPAGE, x = strip ? (TP ? TP.stripX(strip) : strip.scrollLeft) : 0;
      slot._key = key; slot.innerHTML = '';
      var any = d.matches.some(function (m) { return m.live; });
      if (d.matches.length) {
        slot.appendChild(row({ title: any ? 'Stora matcher just nu' : 'Stora matcher snart', items: d.matches },
          { card: matchCard, more: '#/sport', moreText: 'All sport just nu' }));
        if (TP) { TP.stripTo(slot.querySelector('.strip'), x); } else { slot.querySelector('.strip').scrollLeft = x; }
      }
      else if (d.others) {
        slot.appendChild(h('section', { class: 'row row-none' }, [h('div', { class: 'row-head' }, [h('h2', { class: 'row-title', text: 'Stora matcher' })]),
          h('p', { class: 'page-lead' }, [h('span', { text: 'Dina ligor och lag spelar inte det närmaste dygnet. ' + (d.others === 1 ? 'En annan match' : d.others + ' andra matcher') + ' går nu eller snart. ' }),
            h('a', { href: '#/kanaler/urval', text: 'Välj sport', onclick: function () { store('prefsTab', 'sport'); } })])]));
      }
      if (d.usual.length) { slot.appendChild(row({ title: 'Du brukar se', items: d.usual }, { card: usualCard })); }
    }).catch(function () {});
  }
  function onTime(t, kids, cls, sub, list, label) {  // a card for something sent at a set time on a channel
    var now = Date.now() / 1000;
    var a = h('a', { class: 'card ' + cls, href: 'javascript:void 0', title: label, onclick: function (e) {
      e.preventDefault();
      if (t.start - Date.now() / 1000 > 20 * 60) { return toast('Börjar ' + dayTime(t.start).toLowerCase() + ' på ' + t.where, 2500); }  // an event channel is empty until then
      zapList(list);
      play(t.id, { live: true, iptv: true, show: t.title, title: t.where, img: t.logo || '', family: t.id, match: cls === 'match' });
    } }, [
      h('div', { class: 'thumb' }, kids.concat([
        cls === 'match' ? null : h('span', { class: 'badge', text: t.live ? 'Nu' : hhmm(t.start) }),
        h('span', { class: 'playicon', html: ICON.play }),
        t.live ? h('div', { class: 'prog' }, [h('i', { style: 'width:' + Math.min(100, 100 * (now - t.start) / (t.stop - t.start)).toFixed(1) + '%' })]) : null])),
      h('div', { class: 'card-title', text: t.title }),
      h('div', { class: 'card-sub' }, [cls !== 'match' ? null : h('b', { class: t.live ? 'match-live' : '', text: t.live ? (t.soon ? 'Börjar ' + hhmm(t.kickoff || t.start) : t.sure === false ? 'Pågår' : 'Direkt') : dayTime(t.start) }), h('span', { text: sub })])]);
    return t.live ? restWarm(a, function () { warmChannel(t.id); }) : a;
  }
  function iconOf(slug) {  // (the sport whose icon it is: "amerikansk-fotboll" is "Amerikansk fotboll")
    var k = Object.keys(SPORT_ICON).filter(function (n) { return n.toLowerCase().replace(/ /g, '-').replace(/ö/g, 'o').replace(/ä/g, 'a').replace(/å/g, 'a') === slug; })[0];
    return k || 'Annat';
  }
  function matchCard(m, list) {  // (a sport with no photo: a colour and the league's name)
    var plain = !m.photo && !m.badges.length;
    var face = h('div', { class: 'match-face' + (m.slug ? ' sp-' + m.slug : '') }, [m.photo ? fadeIn(IS_TV ? m.photo + '?w=352' : m.photo) : plain ? sportIcon(iconOf(m.slug), 'sp-icon') : null,
      plain ? h('span', { class: 'sp-name', text: m.league }) : null,
      m.badges.length ? h('div', { class: 'match-badges' }, m.badges.map(function (b, i) { return b ? fadeIn(b) : h('span', { text: letters(m.title.split(' – ')[i]) }); })) : null]);
    return onTime(m, [face], 'match', m.league + ' · ' + m.where, list, m.title + ' · ' + m.league);
  }
  function letters(team) {  // ("Red Arrows FC" is RAF, "Cracovia" CRA: a team without a logo)
    var w = (team || '').replace(/^.*:\s*/, '').split(/[\s.\-]+/).filter(Boolean);
    return (w.length > 1 ? w.slice(0, 3).map(function (x) { return x.charAt(0); }).join('') : (w[0] || '').slice(0, 3)).toUpperCase();
  }
  function fadeIn(src) {
    var img = h('img', { alt: '', decoding: 'async' });
    img.addEventListener('load', function () { img.classList.add('ok'); });
    img.addEventListener('error', function () { img.remove(); });
    img.src = src;
    return img;
  }
  function usualCard(t, list) {
    return onTime(t, [h('div', { class: 'usual-face' }, [chLogo({ name: t.where, logo: t.logo })])],
      'usual', hhmm(t.start) + '–' + hhmm(t.stop) + ' · ' + t.where, list, t.title);
  }
  /* Everything that is on now, in every sport and league (app/sport_live.py): Sport in the top bar. All the sports as a
     row each; one sport (Sport/Motorsport) as a row for each of its leagues. */
  function sportPage(root, slug) {
    root.className = 'page-pad iptv sport-page';
    var chips = h('div', { class: 'seg sport-chips' }), body = h('div', { class: 'sport-body' }), note = h('span', { class: 'vod-count' }), shown = '';
    root.appendChild(h('div', { class: 'iptv-head' }, [h('h1', { class: 'page-title', text: 'Sport just nu' }), note,
      h('a', { class: 'iptv-manage', href: '#/kanaler/urval', text: 'Välj ligor', onclick: function () { store('prefsTab', 'sport'); } })]));
    root.appendChild(chips); root.appendChild(body);
    function chip(text, n, href, on) {
      return h('button', { class: on ? 'on' : '', text: text + ' ' + n, onclick: function () { if (location.hash !== href) { location.hash = href; } } });
    }
    function draw(d) {
      var sel = null, groups = [], by = {}, items = d.items.map(function (m) {  // (the answer is kept for a while: not changed, a copy is)
        return { id: m.id, title: m.title, slug: m.slug, league: m.league, key: m.key, start: m.start, stop: m.stop, sure: m.sure, where: m.where, badges: m.badges, soon: m.soon, kickoff: m.kickoff,
                 live: true, photo: m.photo ? '/api/iptv/photo/' + m.photo : null };
      });
      d.sports.forEach(function (s) { if (s.slug === slug) { sel = s; } });
      var key = JSON.stringify([d.items.map(function (m) { return m.id + (m.sure ? '+' : '') + (m.soon ? 's' : '') + m.photo + m.badges; }), d.sports, Math.floor(Date.now() / 300000)]);  // (again only when something changed, or for the bars)
      if (key === shown) { return; }
      shown = key;
      chips.innerHTML = '';
      chips.appendChild(chip('Alla', d.total, '#/sport', !sel));
      d.sports.forEach(function (s) { if (s.count || sel === s) { chips.appendChild(chip(s.name, s.count, '#/sport/' + s.slug, sel && sel.slug === s.slug)); } });
      note.textContent = d.total ? d.total + ' pågår nu' : '';
      body.innerHTML = '';
      var maybe = items.filter(function (m) { return m.sure === false; }).slice(0, IS_TV ? 12 : 40);
      items = items.filter(function (m) { return m.sure !== false; });
      if (!d.total || (slug && !(sel && sel.count))) {
        body.appendChild(h('p', { class: 'page-lead', text: slug && d.total ? 'Det pågår ingen ' + slug.replace(/-/g, ' ') + ' just nu.' : 'Ingen direktsänd sport på dina kanaler just nu.' }));
        if ((d.next || []).length) {
          body.appendChild(h('p', { class: 'page-lead', text: 'Härnäst' }));
          d.next.forEach(function (n) {
            var at = new Date(n.start * 1000), mm = at.getMinutes();
            body.appendChild(h('p', { class: 'page-lead', text: at.getHours() + '.' + (mm < 10 ? '0' : '') + mm + '  ' + n.title + ', ' + n.where }));
          });
        }
      } else if (sel) {
        items.forEach(function (m) { (by[m.key] = by[m.key] || []).push(m); });
        d.leagues.forEach(function (l) { if (l.sport === sel.name && by[l.key]) { groups.push({ title: l.league + ' · ' + l.count, items: by[l.key] }); } });
      } else {
        d.sports.forEach(function (s) {
          var mine = items.filter(function (m) { return m.slug === s.slug; });
          if (!mine.length) { return; }
          groups.push({ title: s.name + ' · ' + s.count, items: mine, more: mine.length < s.count ? '#/sport/' + s.slug : '', count: s.count });
        });
      }
      if (maybe.length) { groups.push({ title: 'Kan vara repris', items: maybe }); }  // (no scoreboard, listing or guide says these are live)
      inSteps(body, groups, function (g) {
        body.appendChild(row({ title: g.title, items: g.items }, g.more ? { card: matchCard, more: g.more, moreText: 'Alla ' + g.count } : { card: matchCard }));
      });
    }
    function load() { return api('/api/iptv/live-sport' + (slug ? '?sport=' + encodeURIComponent(slug) : IS_TV ? '?per=6' : '')).then(draw); }
    root._onShow = function () { load().catch(function () {}); };
    var t = setInterval(function () {
      if (!document.body.contains(root)) { if (!(cache[curKey] && cache[curKey].node === root)) { clearInterval(t); } return; }
      load().catch(function () {});
    }, IS_TV ? 180000 : 60000);
    return load();
  }
  function vodRows(slot) {  // the chosen film and series categories of the IPTV lists, on the start page
    return api(IS_TV ? '/api/iptv/vod/rows?per=12' : '/api/iptv/vod/rows').then(function (rs) {
      slot.innerHTML = '';
      rs.forEach(function (r) { slot.appendChild(row(r, { more: '#/iptv/kategori/' + encodeURIComponent(r.key) })); });
      if (rs.length) {
        slot.appendChild(h('p', { class: 'vod-choose' }, [h('a', { href: '#/kanaler/urval', text: 'Välj vilka filmer och serier som visas här ›' })]));
      }
    }).catch(function () {});
  }
  function vodCatPage(root, key) {
    root.className = 'page-pad';
    return api('/api/iptv/vod/cat?key=' + encodeURIComponent(key)).then(function (d) {
      var order = wordOf('vodSort', 'new'), q = '', list = d.items, shown = 0;
      var g = grid([], true), more = h('div', { class: 'iptv-more' }), count = h('span', { class: 'vod-count' });
      var sorts = h('div', { class: 'seg vod-sorts' }), input = h('input', { type: 'search', class: 'iptv-search', placeholder: 'Filtrera ' + d.title.toLowerCase(), 'aria-label': 'Filtrera' });
      [['new', 'Nyast'], ['az', 'A–Ö'], ['rating', 'Betyg'], ['year', 'År']].forEach(function (o) {
        sorts.appendChild(h('button', { class: order === o[0] ? 'on' : '', 'data-k': o[0], text: o[1], onclick: function () { order = o[0]; store('vodSort', order); apply(); } }));
      });
      input.addEventListener('input', function () { q = input.value.trim().toLowerCase(); apply(); });
      root.appendChild(h('div', { class: 'iptv-head' }, [h('h1', { class: 'page-title', text: d.title }), count, input, sorts]));
      root.appendChild(g); root.appendChild(more);
      function apply() {
        [].forEach.call(sorts.children, function (b) { b.classList.toggle('on', b.getAttribute('data-k') === order); });
        list = d.items.filter(function (t) { return !q || t.title.toLowerCase().indexOf(q) >= 0; });
        if (order === 'az') { list = list.slice().sort(function (a, b) { return bySv(a.title, b.title); }); }
        else if (order === 'rating') { list = list.slice().sort(function (a, b) { return (b.rating || 0) - (a.rating || 0); }); }
        else if (order === 'year') { list = list.slice().sort(function (a, b) { return (Number(b.year || b.sub) || 0) - (Number(a.year || a.sub) || 0); }); }
        count.textContent = list.length + (list.length === 1 ? ' titel' : ' titlar');
        g.innerHTML = ''; shown = 0; draw();
      }
      function draw() { list.slice(shown, shown + 120).forEach(function (t) { g.appendChild(card(t, { portrait: true, ctx: 'iptv' }, list)); }); shown += 120; }
      apply();
      if (window.IntersectionObserver) { new IntersectionObserver(function (es) { if (es[0].isIntersecting && shown < list.length) { draw(); } }, { rootMargin: '800px' }).observe(more); }
      document.title = d.title + ' – ' + BRAND;
    });
  }
  /* One film or series, however many copies the lists have of it ("… (SUB)", dubbed, another country's): its
     versions under the buttons, the nearest first (Swedish, Nordic, as it was made). Another is opened in place of
     this one, and what was watched of a film goes along. */
  function versionRow(d, id, btns, base) {
    if (!d.versions || d.versions.length < 2) { return; }
    var vers = h('div', { class: 'vod-versions' }, [h('span', { text: 'Version' })]), hidden = [];
    d.versions.forEach(function (v, i) {
      var bad = v.down || v.refused, why = v.full ? 'används någon annanstans' : 'svarar inte';
      var b = h('button', { class: 'vod-ver' + (v.id === id ? ' on' : '') + (bad ? ' off' : ''),
        title: !bad ? '' : v.full ? 'Listan används någon annanstans just nu' : 'Listan lämnar inte ut den just nu', text: v.label + (v.list ? ' · ' + v.list : '') + (bad ? ' (' + why + ')' : ''),
        onclick: function () { if (v.id === id) { return; } if (base === '#/iptv/film/') { carryProgress(id, v.id); } location.replace(base + v.id); } });
      if (i >= 6 && v.id !== id && d.versions.length > 7) { b.classList.add('hidden'); hidden.push(b); }
      vers.appendChild(b);
    });
    if (hidden.length) {
      vers.appendChild(h('button', { class: 'vod-ver', text: 'Fler (' + hidden.length + ')', onclick: function () {
        hidden.forEach(function (b) { b.classList.remove('hidden'); }); this.remove(); if (hidden[0]) { hidden[0].focus(); } } }));
    }
    btns.parentNode.insertBefore(vers, btns.nextSibling);
  }
  function vodHero(root, d, btns) {
    var mins = d.duration ? Math.round(d.duration / 60) : 0;
    var poster = d.poster ? h('div', { class: 'vod-poster' }, [titleCard({ title: d.title, sub: d.year ? String(d.year) : '' }),
      h('img', { src: d.poster, alt: '', onload: function () { this.classList.add('ok'); }, onerror: function () { this.remove(); } })]) : null;
    root.appendChild(h('section', { class: 'title-hero vod-hero' }, [
      d.backdrop ? h('img', { class: 'bg', src: d.backdrop, alt: '' }) : null,
      poster,
      h('div', { class: 'title-info' }, [
        h('a', { class: 'vod-kicker', href: '#/iptv/kategori/' + encodeURIComponent((d.seasons ? 's:' : 'm:') + d.category), text: d.category_label || '' }),
        h('h1', { text: d.title }),
        d.tagline ? h('p', { class: 'vod-tagline', text: d.tagline }) : null,
        h('div', { class: 'meta' }, [
          d.rating ? h('span', { class: 'rate-meta', title: 'Betyg på TMDB', text: '★ ' + Number(d.rating).toFixed(1) }) : null,
          d.year ? h('span', { text: String(d.year) }) : null,
          mins ? h('span', { text: mins >= 60 ? Math.floor(mins / 60) + ' h ' + (mins % 60) + ' min' : mins + ' min' }) : null,
          d.seasons && d.seasons.length ? h('span', { text: d.seasons.length === 1 ? countEps(d) + ' avsnitt' : d.seasons.length + ' säsonger' }) : null]
          .concat((d.genre || '').split(',').filter(function (g) { return g.trim(); }).map(function (g) { return h('span', { class: 'chip', text: g.trim() }); }))),
        d.plot ? h('p', { class: 'desc', text: d.plot, title: 'Visa hela', onclick: function () { this.classList.toggle('open'); } }) : null,
        btns,
        d.svt ? h('a', { class: 'svt-also', href: '#/titel' + d.svt, text: 'Finns också på SVT Play, med bättre bild och SVT:s text ›' }) : null])]));
    document.title = d.title + ' – ' + BRAND;
  }
  /* A title page's trailer (or SVT clip) plays muted behind its title after a moment. info: a function giving
     a promise of { video, start, youtube }. */
  function heroTrailer(sec, info) {
    if (!sec || !CAN_HOVER || matchMedia('(prefers-reduced-motion: reduce)').matches) { return; }
    var bd = null, mute = muteButton(function () { return bd; }), timer, ended = false;
    function stop() { clearTimeout(timer); if (bd) { bd.stop(); bd = null; } mute.reset(); }
    function start() {
      stop();
      if (ended) { return; }  // played to its end once: the picture stays
      timer = setTimeout(function () {
        if (!document.body.contains(sec) || !$('player').classList.contains('hidden')) { return; }
        info().then(function (inf) {
          if (document.body.contains(sec) && !bd && (inf.video || inf.youtube)) { bd = backdropVideo(sec, inf, function () { ended = true; stop(); }); }
        }).catch(function () {});
      }, 2500);
    }
    sec.appendChild(mute);
    watchBackdrop(sec, stop, start);
    start();
  }
  function warmVod(id) {  // the server reads it ahead and begins its first pieces where Spela would start
    if (looking()) { return; }
    var at = goesOn(id, progressOf(id));
    resting('/api/iptv/warm/' + encodeURIComponent(id) + '?at=' + at + (IS_TV ? '&mp4=1' : ''), id);
    prepEnglish(id, {});
  }
  function countEps(d) { var n = 0; d.seasons.forEach(function (s) { n += s.episodes.length; }); return n; }
  function credits(d) {
    var rows = [['Regi', d.director], ['Medverkande', d.cast]].filter(function (r) { return r[1] && r[1].trim(); });
    return rows.length ? h('dl', { class: 'vod-credits' }, [].concat.apply([], rows.map(function (r) {
      return [h('dt', { text: r[0] }), h('dd', { text: r[1].split(',').slice(0, 6).map(function (x) { return x.trim(); }).join(', ') })];
    }))) : null;
  }
  function moreRow(root, d) {
    if (!d.more || !d.more.length) { return; }
    var rr = h('div', { class: 'vod-more' });
    rr.appendChild(row({ title: 'Mer som det här', style: 'portrait', items: d.more }, { ctx: 'iptv' }));
    root.appendChild(rr);
  }
  /* A film's or series' page shows at once what the lists say already (name, poster, year; a film's Spela works),
     while its details are fetched: the first opening takes the list and TMDB half a second. Not on the TV: it
     asks ahead while the marker rests on a tile, and drawing a page twice costs it more than it gives. */
  function briefFirst(url, show) {
    var got = false, full = api(url);
    full.then(function () { got = true; }, function () { got = true; });
    if (!IS_TV) {
      api(url + '?brief=1').then(function (b) { if (!got && b && b.brief) { show(b); } }).catch(function () {});
    }
    return full;
  }
  /* A film whose file lacks long stretches says so under its buttons. The server sees it in the film's index, which it
     reads as this page opens: asked again a few times until it has. */
  function holesNote(id, btns, n) {
    api('/api/iptv/vod/' + encodeURIComponent(id) + '/holes', { once: true }).then(function (g) {
      if (!document.body.contains(btns)) { return; }
      if (!g.known) { if (n < 4) { setTimeout(function () { holesNote(id, btns, n + 1); }, 2000 * (n + 1)); } return; }
      if (g.missing < 60) { return; }
      var lost = Math.round(g.missing / 60), all = Math.round(g.duration / 60);
      btns.parentNode.insertBefore(h('p', { class: 'vod-holes', text: 'Den här filen saknar ' + lost + (all > lost ? ' av ' + all : '') +
        ' minuter, på ' + g.count + (g.count === 1 ? ' ställe' : ' ställen') + '. Spelaren hoppar över dem.' }), btns);
    }).catch(function () {});
  }
  function filmPage(root, id) {
    root.appendChild(h('div', { class: 'center' }, [h('div', { class: 'spinner' })]));
    warmVod(id);  // the server reads the film ahead, so Spela starts sooner
    function draw(d) {
      if (d.id && d.id !== id) { carryProgress(id, d.id); id = d.id; }  // (the other list's copy: this one's list isn't answering)
      noteTwin(id, d.twin);  // (what was watched of the other list's copy counts here too)
      root.innerHTML = '';
      var btns = h('div', { class: 'btns' });
      var meta = function () { return { show: d.title, title: d.title, sub: d.year ? String(d.year) : '', img: d.poster, showPath: '/iptv/film/' + id }; };
      function fill() {
        var p = progressOf(id); btns.innerHTML = '';
        var resume = p && !p.done && p.t > 20;
        btns.appendChild(h('button', { class: 'btn btn-play', html: ICON.play + (resume ? 'Fortsätt titta' : 'Spela'), onclick: function () { play(id, meta()); } }));
        if (resume) { btns.appendChild(h('button', { class: 'btn btn-ghost', text: 'Från början', onclick: function () { var m = meta(); m.fromStart = true; play(id, m); } })); }
        btns.appendChild(listButton({ id: id, title: d.title, sub: d.year ? String(d.year) : '', portrait: d.poster, img: d.backdrop || d.poster,
                                      href: '#/iptv/film/' + id, rating: d.rating || null, kind: 'film', preview: '/api/iptv/preview/' + id }));
      }
      fill();
      vodHero(root, d, btns);
      root._onShow = fill;
      if (d.brief) { return; }
      holesNote(id, btns, 0);
      versionRow(d, id, btns, '#/iptv/film/');
      var cast = h('div', { class: 'vod-more' });
      titlePeople('id=' + id, root.querySelector('.title-info'), cast, credits(d));
      if (d.trailer) { heroTrailer(root.querySelector('.vod-hero'), function () { return Promise.resolve({ youtube: d.trailer }); }); }
      root.appendChild(cast);
      moreRow(root, d);
    }
    return briefFirst('/api/iptv/film/' + id, draw).then(draw);
  }
  function seriesPage(root, id) {
    root.appendChild(h('div', { class: 'center' }, [h('div', { class: 'spinner' })]));
    return briefFirst('/api/iptv/serie/' + id, function (b) {
      root.innerHTML = '';
      vodHero(root, b, h('div', { class: 'btns' }));
      root.appendChild(h('div', { class: 'center' }, [h('div', { class: 'spinner' })]));
    }).then(function (d) {
      if (d.id && d.id !== id) { id = d.id; }  // (the other list's copy: this one's list isn't answering)
      root.innerHTML = '';
      var all = [];
      d.seasons.forEach(function (s) { s.episodes.forEach(function (e) { all.push(e); }); });
      function metaOf(e) {
        var i = all.indexOf(e), n = all[i + 1];
        return { show: d.title, title: 'S' + e.sn + ' E' + e.en + ' · ' + e.title, img: e.img || d.poster, showPath: '/iptv/serie/' + id, sn: e.sn, en: e.en,
                 next: n ? { video: n.video, show: d.title, title: 'S' + n.sn + ' E' + n.en + ' · ' + n.title, img: n.img || d.poster, sn: n.sn, en: n.en, showPath: '/iptv/serie/' + id } : null };
      }
      /* The other list's copy of the series: an episode watched there is watched here (by season and number).
         Playing it here moves what was watched to this copy, so "Fortsätt titta" has the series once. */
      var theirs = {};
      function readTheirs() {
        var saved = progressAll(); theirs = {};
        if (!d.twin) { return; }
        Object.keys(saved).forEach(function (k) {
          var q = saved[k];
          if (q.showPath === '/iptv/serie/' + d.twin && q.sn != null) { q.video = k; theirs[q.sn + ':' + q.en] = q; }
        });
      }
      function prog(e) { var p = progressOf(e.video), q = theirs[e.sn + ':' + e.en]; return q && (!p || q.at > p.at) ? q : p; }
      function start(e) {
        // Every episode noted on the other copy comes along, not only the one being started: an earlier one left
        // there ("E3 watched, E4 is next") put the series in "Fortsätt titta" a second time.
        readTheirs();
        all.forEach(function (x) {
          var q = theirs[x.sn + ':' + x.en], saved, mx, c;
          if (!q) { return; }
          saved = progressAll(); mx = metaOf(x);
          c = JSON.parse(JSON.stringify(q)); delete c.video; c.showPath = mx.showPath; c.next = mx.next;
          delete saved[q.video]; store('progress', saved); dropShared(q.video);
          if (prog(x) === q) { saveProgress(x.video, c); }  // (the newer of the two notes counts)
        });
        theirs = {};
        play(e.video, metaOf(e));
      }
      function current() {  // the episode to go on with: the last one watched, or the one after it
        var best = null, at = 0;
        readTheirs();
        all.forEach(function (e, i) { var p = prog(e); if (p && p.at > at) { at = p.at; best = p.done ? all[i + 1] || e : e; } });
        return best || all[0];
      }
      var btns = h('div', { class: 'btns' }), list = h('div', { class: 'eps' }), tabs = h('div', { class: 'tabs' }), sel = 0;
      var warmed = null;
      function fill() {
        var e = current(); btns.innerHTML = '';
        if (!e) { return; }
        if (warmed !== e.video) { warmed = e.video; warmVod(e.video); }  // the episode Spela would start, read ahead
        var p = prog(e);
        btns.appendChild(h('button', { class: 'btn btn-play', html: ICON.play + escapeHtml((p && !p.done ? 'Fortsätt: ' : 'Spela: ') + 'S' + e.sn + ' E' + e.en), onclick: function () { start(e); } }));
        btns.appendChild(listButton({ id: id, title: d.title, sub: d.year ? String(d.year) : '', portrait: d.poster, img: d.backdrop || d.poster,
                                      href: '#/iptv/serie/' + id, rating: d.rating || null, kind: 'serie', preview: '/api/iptv/preview/' + id }));
      }
      function eps(s) {
        list.innerHTML = '';
        s.episodes.forEach(function (e) {
          var p = prog(e);
          list.appendChild(restWarm(h('div', { class: 'ep', onclick: function () { start(e); } }, [
            h('div', { class: 'ep-num', text: String(e.en) }),
            h('div', { class: 'thumb' }, [e.img || d.backdrop ? picture(e.img || d.backdrop, 640, 'wide', e.title) : h('div', { class: 'thumb-blank' }), h('span', { class: 'playicon', html: ICON.play }),
              e.duration ? h('span', { class: 'dur', text: Math.round(e.duration / 60) + ' min' }) : null,
              p && p.d ? h('div', { class: 'prog' }, [h('i', { style: 'width:' + (p.done ? 100 : Math.min(100, 100 * p.t / p.d)).toFixed(1) + '%' })]) : null]),
            h('div', {}, [h('h3', { class: 'ep-title', text: e.title }), e.plot ? h('p', { class: 'ep-desc', text: e.plot }) : null])]),
            function () { warmVod(e.video); }, 500));  // the server begins it, so a click starts at once
        });
      }
      fill();
      vodHero(root, d, btns);
      versionRow(d, id, btns, '#/iptv/serie/');
      var cast = h('div', { class: 'vod-more' });
      titlePeople('id=' + id, root.querySelector('.title-info'), cast, credits(d));
      if (d.trailer) { heroTrailer(root.querySelector('.vod-hero'), function () { return Promise.resolve({ youtube: d.trailer }); }); }
      if (!d.seasons.length) { root.appendChild(h('p', { class: 'empty', text: 'Listan har inga avsnitt av serien.' })); return; }
      var cur = current();
      d.seasons.forEach(function (s, i) { if (cur && s.episodes.indexOf(cur) >= 0) { sel = i; } });
      d.seasons.forEach(function (s, i) {
        tabs.appendChild(h('button', { class: 'tab' + (i === sel ? ' on' : ''), text: s.name, onclick: function () {
          [].forEach.call(tabs.children, function (b) { b.classList.remove('on'); }); tabs.children[i].classList.add('on'); sel = i; eps(s);
        } }));
      });
      if (d.seasons.length > 1) { root.appendChild(tabs); } else { root.appendChild(h('h2', { class: 'vod-eps-title', text: 'Avsnitt' })); }
      root.appendChild(list); eps(d.seasons[sel]);
      root.appendChild(cast);
      moreRow(root, d);
      root._onShow = function () { fill(); eps(d.seasons[sel]); };
    });
  }
  function sportPrefs(root, msg) {  // which matches count as big: leagues, your teams, and what has been watched
    function put(body) {
      msg.textContent = 'Sparar…';
      return api('/api/iptv/sport', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
        .then(function (d) { msg.textContent = 'Sparat.'; draw(d); }).catch(function (e) { msg.textContent = 'Kunde inte spara (' + e.message + ').'; });
    }
    function tick(on, label, fn, small, icon) {
      var b = h('input', { type: 'checkbox' }); b.checked = on; b.onchange = function () { fn(b.checked); };
      return h('label', { class: 'prefs-group' }, [b, icon ? sportIcon(icon) : null, h('span', { class: 'prefs-name', text: label }), small ? h('small', { text: small }) : null]);
    }
    function chip(text, fn) { return h('span', { class: 'prefs-chip' }, [text, h('button', { 'aria-label': 'Ta bort ' + text, title: 'Ta bort', text: '✕', onclick: fn })]); }
    function draw(d) {
      root.innerHTML = '';
      root.appendChild(h('p', { class: 'page-lead', text: 'Startsidan visar stora matcher som pågår eller börjar snart på dina kanaler. Du behöver inte ställa in något: de största ligorna är med från början, och det du tittar på läggs till.' }));
      root.appendChild(h('div', { class: 'prefs-switches' }, [
        tick(d.show, 'Visa matcher och program på startsidan', function (v) { put({ show: v }); }),
        tick(d.learn, 'Lär av det som ses på kanalerna', function (v) { put({ learn: v }); })]));

      root.appendChild(h('h3', { class: 'prefs-h3', text: 'Dina lag' }));
      root.appendChild(h('p', { class: 'prefs-note', text: 'De här lagen visas alltid, först på raden, oavsett liga.' }));
      var input = h('input', { type: 'text', class: 'prefs-team', placeholder: 'Till exempel Frölunda', 'aria-label': 'Lägg till lag', maxlength: '60' });
      root.appendChild(h('form', { class: 'prefs-teams', onsubmit: function (e) {
        e.preventDefault(); var t = input.value.trim();
        if (t) { put({ teams: d.teams.concat([t]) }).then(function () { var i = root.querySelector('.prefs-team'); if (i) { i.focus(); } }); }
      } }, d.teams.map(function (t) { return chip(t, function () { put({ teams: d.teams.filter(function (x) { return x !== t; }) }); }); })
        .concat([input, h('button', { class: 'btn btn-ghost', type: 'submit', text: 'Lägg till' })])));

      root.appendChild(h('div', { class: 'prefs-h3row' }, [h('h3', { class: 'prefs-h3', text: 'Sporter och ligor' }),
        d.custom ? h('button', { class: 'prefs-open', text: 'Välj automatiskt igen', onclick: function () { put({ reset_leagues: true }); } }) : h('small', { text: 'Väljs automatiskt tills du ändrar något här' })]));
      var box = h('div', { class: 'prefs-countries' });
      d.sports.forEach(function (s) {
        var keys = s.leagues.map(function (l) { return l.key; }), on = keys.filter(function (k) { return d.leagues.indexOf(k) >= 0; });
        function set(ks, v) { put({ leagues: d.leagues.filter(function (k) { return ks.indexOf(k) < 0; }).concat(v ? ks : []) }); }
        var all = h('input', { type: 'checkbox' });
        all.checked = on.length === keys.length; all.indeterminate = on.length > 0 && on.length < keys.length;
        all.onchange = function () { set(keys, all.checked); };
        box.appendChild(h('div', { class: 'prefs-country' + (on.length ? ' on' : '') }, [
          h('div', { class: 'prefs-country-head' }, [h('label', {}, [all, sportIcon(s.name), h('span', { text: s.name })])]),
          h('div', { class: 'prefs-groups' }, s.leagues.map(function (l) {
            return tick(d.leagues.indexOf(l.key) >= 0, l.label, function (v) { set([l.key], v); }, l.count ? l.count + ' närmaste dygnet' : '', s.name === 'Annat' ? l.key : null);
          }))]));
      });
      root.appendChild(box);

      if (d.learn && d.learned.length) {
        root.appendChild(h('div', { class: 'prefs-h3row' }, [h('h3', { class: 'prefs-h3', text: 'Lärt av det ni sett' }),
          h('button', { class: 'prefs-open', text: 'Glöm allt', onclick: function () { put({ forget: ['all'] }); } })]));
        root.appendChild(h('div', { class: 'prefs-teams' }, d.learned.map(function (x) { return chip(x.name, function () { put({ forget: [x.kind, x.key] }); }); })));
      }
    }
    return api('/api/iptv/sport').then(draw).catch(function (e) { root.appendChild(h('p', { class: 'page-lead', text: 'Kunde inte hämta sportvalen (' + e.message + ').' })); });
  }
  function iptvPrefsPage(root) {  // which channels show on Kanaler, and which films and series on the start page
    root.className = 'page-pad iptv prefs';
    return api('/api/iptv/prefs').then(function (d) {
      var groups = {}; d.groups.forEach(function (g) { groups[g] = true; });
      var vod = d.vod.slice(), msg = h('span', { class: 'prefs-msg' }), saving = null;
      function save(body) {
        msg.textContent = 'Sparar…';
        clearTimeout(saving);
        saving = setTimeout(function () {
          api('/api/iptv/prefs', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body()) }).then(function () {
            msg.textContent = 'Sparat.'; iptvChanged();
          }).catch(function (e) { msg.textContent = 'Kunde inte spara (' + e.message + ').'; });
        }, 400);
      }
      function saveGroups() { save(function () { return { groups: Object.keys(groups).filter(function (g) { return groups[g]; }), kinds: Object.keys(kinds), skip: Object.keys(skip) }; }); }
      function saveVod() { save(function () { return { vod: vod }; }); }
      root.appendChild(h('div', { class: 'iptv-head' }, [h('h1', { class: 'page-title', text: 'Välj kanaler, sport, filmer och serier' }), msg]));
      var paneCh = h('div'), paneSport = h('div'), paneVod = h('div'), tabs = h('div', { class: 'tabs prefs-tabs' });
      function show(which) {
        store('prefsTab', which);
        paneCh.classList.toggle('hidden', which !== 'ch'); paneVod.classList.toggle('hidden', which !== 'vod');
        paneSport.classList.toggle('hidden', which !== 'sport');
        [].forEach.call(tabs.children, function (b) { b.classList.toggle('on', b.getAttribute('data-k') === which); });
      }
      tabs.appendChild(h('button', { class: 'tab', 'data-k': 'ch', text: 'Kanaler', onclick: function () { show('ch'); } }));
      tabs.appendChild(h('button', { class: 'tab', 'data-k': 'sport', text: 'Sport', onclick: function () { show('sport'); } }));
      if (d.vod_cats.length) { tabs.appendChild(h('button', { class: 'tab', 'data-k': 'vod', text: 'Filmer och serier', onclick: function () { show('vod'); } })); }
      root.appendChild(tabs); root.appendChild(paneCh); root.appendChild(paneSport); root.appendChild(paneVod);
      sportPrefs(paneSport, msg);
      var root0 = root; root = paneCh;
      root.appendChild(h('p', { class: 'page-lead', text: 'Välj land och kategori. En kategori samlar gruppnamnen från alla dina listor, också dem som kommer till senare. Sökningen på Kanaler letar ändå bland alla.' }));
      var countries = h('div', { class: 'prefs-countries' });
      /* The same choice kept as whole categories (what isn't chosen in one is left out by name): nothing on
         Kanaler changes now, and a group a list adds to a chosen category later comes along by itself. */
      var followBtn = h('button', { class: 'btn btn-ghost', text: 'Följ kategorierna', onclick: function () {
        d.countries.forEach(function (c) {
          c.kindKeys.forEach(function (k) {
            var gs = c.byKind[k], on = gs.filter(function (g) { return isOn(c, g); });
            if (!on.length || kinds[c.name + '|' + k]) { return; }
            kinds[c.name + '|' + k] = true;
            gs.forEach(function (g) { delete groups[g.name]; if (on.indexOf(g) < 0) { skip[g.name] = true; } else { delete skip[g.name]; } });
          });
        });
        drawCountries(); saveGroups();
        toast('Samma kanaler som förut. Nya grupper i dina kategorier kommer nu med av sig själva.', 5000);
      } });
      root.appendChild(h('div', { class: 'btns prefs-btns' }, [followBtn,
        h('button', { class: 'btn btn-ghost', text: 'Sverige, Norge och UK-sport', onclick: function () {
          api('/api/iptv/prefs', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reset_groups: true }) }).then(function (x) {
            groups = {}; kinds = {}; skip = {}; x.groups.forEach(function (g) { groups[g] = true; }); drawCountries(); msg.textContent = 'Sparat.'; iptvChanged();
          });
        } })]));
      root.appendChild(countries);
      var open = {}, lists = {}, kinds = {}, skip = {}, kindLabel = {}, els = {}, several = (d.lists || []).length > 1;
      (d.kinds || []).forEach(function (k) { kinds[k] = true; });
      (d.skip || []).forEach(function (g) { skip[g] = true; });
      (d.kind_names || []).forEach(function (k) { kindLabel[k.key] = k.label; });
      d.countries.forEach(function (c) {  // each country's groups by category, whichever list they come from
        c.byKind = {}; c.kindKeys = [];
        (d.kind_names || []).forEach(function (k) {
          var gs = c.groups.filter(function (g) { return g.kind === k.key; });
          if (gs.length) { c.byKind[k.key] = gs; c.kindKeys.push(k.key); }
        });
      });
      function isOn(c, g) { return !skip[g.name] && (!!groups[g.name] || !!kinds[c.name + '|' + g.kind]); }
      function setKind(c, k, on) {  // a whole category: its groups now, and any a list adds to it later
        if (on) { kinds[c.name + '|' + k] = true; } else { delete kinds[c.name + '|' + k]; }
        c.byKind[k].forEach(function (g) { delete groups[g.name]; delete skip[g.name]; });
      }
      function setGroup(c, g, on) {
        if (kinds[c.name + '|' + g.kind]) { if (on) { delete skip[g.name]; } else { skip[g.name] = true; } }
        else if (on) { groups[g.name] = true; } else { delete groups[g.name]; }
      }
      function keyed(k, el) { el.setAttribute('data-k', k); els[k] = el; return el; }
      function drawCountries() {
        var a = document.activeElement, back = a && countries.contains(a) ? a.getAttribute('data-k') : null;
        countries.innerHTML = ''; els = {};
        followBtn.classList.toggle('hidden', !Object.keys(groups).some(function (g) { return groups[g]; }));  // (only for groups picked one by one)
        d.countries.forEach(function (c) {
          var on = c.groups.filter(function (g) { return isOn(c, g); }).length;
          if (open[c.name] == null) { open[c.name] = on > 0; }
          var box = keyed('c:' + c.name, h('input', { type: 'checkbox' }));
          box.checked = on === c.groups.length; box.indeterminate = on > 0 && on < c.groups.length;
          box.onchange = function () { c.kindKeys.forEach(function (k) { setKind(c, k, box.checked); }); drawCountries(); saveGroups(); };
          var kids = [h('div', { class: 'prefs-country-head' }, [
            h('label', {}, [box, c.flag ? flagImg(c.flag) : h('span', { class: 'flag none' }), h('span', { text: c.label }),
              h('small', { text: (on ? on + ' av ' : '') + c.groups.length + ' grupper · ' + c.count + ' kanaler' })]),
            keyed('o:' + c.name, h('button', { class: 'prefs-open', text: open[c.name] ? 'Dölj' : 'Visa', onclick: function () { open[c.name] = !open[c.name]; drawCountries(); } }))])];
          if (open[c.name]) {
            var chips = h('div', { class: 'prefs-kinds' });
            c.kindKeys.forEach(function (k) {
              var gs = c.byKind[k], n = gs.filter(function (g) { return isOn(c, g); }).length, chans = 0;
              gs.forEach(function (g) { chans += g.count; });
              chips.appendChild(keyed('k:' + c.name + '|' + k, h('button', { class: 'prefs-kind' + (n === gs.length ? ' on' : n ? ' part' : ''),
                'aria-pressed': n === gs.length ? 'true' : n ? 'mixed' : 'false',
                onclick: function () { setKind(c, k, n !== gs.length); drawCountries(); saveGroups(); } },
                [h('span', { text: kindLabel[k] || k }), h('small', { text: n && n < gs.length ? n + ' av ' + gs.length + ' grupper' : String(chans) })])));
            });
            kids.push(chips);
            kids.push(keyed('l:' + c.name, h('button', { class: 'prefs-lists', text: lists[c.name] ? 'Dölj listornas grupper' : 'Visa listornas ' + c.groups.length + ' grupper',
              onclick: function () { lists[c.name] = !lists[c.name]; drawCountries(); } })));
            if (lists[c.name]) {
              c.kindKeys.forEach(function (k) {
                var body = h('div', { class: 'prefs-groups' });
                c.byKind[k].forEach(function (g) {
                  var b = keyed('g:' + g.name, h('input', { type: 'checkbox' })); b.checked = isOn(c, g);
                  b.onchange = function () { setGroup(c, g, b.checked); drawCountries(); saveGroups(); };
                  body.appendChild(h('label', { class: 'prefs-group' }, [b, h('span', { text: g.name.indexOf(' - ') > 0 ? g.name.slice(g.name.indexOf(' - ') + 3) : g.name }),
                    several && g.lists && g.lists.length < d.lists.length ? h('small', { class: 'prefs-from', text: g.lists.map(function (i) { return d.lists[i] || ''; }).join(', ') }) : null,
                    h('small', { text: String(g.count) })]));
                });
                kids.push(h('div', { class: 'prefs-kind-title', text: kindLabel[k] || k }));
                kids.push(body);
              });
            }
          }
          countries.appendChild(h('div', { class: 'prefs-country' + (on ? ' on' : '') }, kids));
        });
        if (back && els[back]) { if (IS_TV) { tvFocus(els[back]); } else { els[back].focus(); } }  // (drawn again under the marker: it stays where it was)
      }
      drawCountries();

      root = paneVod;
      if (d.vod_cats.length) {
        root.appendChild(h('p', { class: 'page-lead', text: 'Varje vald kategori blir en rad på startsidan, nyast först. Sökningen på startsidan hittar filmer och serier i alla kategorier.' }));
        var vbox = h('div', { class: 'prefs-vod' });
        root.appendChild(vbox);
        var nordic = /^(Svenska|Norska|Nordiska|Danska|Finska|Julkalendrar)/;
        [['m', 'Filmer'], ['s', 'Serier']].forEach(function (k) {
          var col = h('div', { class: 'prefs-vod-col' }, [h('h3', { text: k[1] })]);
          d.vod_cats.filter(function (c) { return c.kind === k[0]; }).sort(function (a, b) {
            return (nordic.test(b.label) - nordic.test(a.label)) || bySv(a.label, b.label);
          }).forEach(function (c) {
            var b = h('input', { type: 'checkbox' }); b.checked = vod.indexOf(c.key) >= 0;
            b.onchange = function () { var i = vod.indexOf(c.key); if (b.checked && i < 0) { vod.push(c.key); } if (!b.checked && i >= 0) { vod.splice(i, 1); } saveVod(); };
            col.appendChild(h('label', { class: 'prefs-group' }, [b, h('span', { text: c.label }), h('small', { text: String(c.count) })]));
          });
          vbox.appendChild(col);
        });
      }
      root = root0;
      show(store('prefsTab') === 'sport' ? 'sport' : store('prefsTab') === 'vod' && d.vod_cats.length ? 'vod' : 'ch');
    });
  }
  function iptvSetup(root, first) {
    root.className = 'page-pad iptv';
    root.innerHTML = '';
    root.appendChild(h('h1', { class: 'page-title', text: first ? 'Kanaler' : 'Hantera listor' }));
    root.appendChild(h('p', { class: 'page-lead', text: first
      ? 'Lägg till en IPTV-spellista (en M3U-länk eller fil, eller ett Xtream-konto) så visas kanalerna här, med tablå och engelsk textning från Whisper.'
      : 'Spellistor och tablåer läses om var tolfte respektive var sjätte timme. Kanalerna strömmas via datorn. Med flera listor visas en kanal som finns på mer än en bara en gång, och strömmen byts till en annan lista när en inte svarar.' }));
    var wrap = h('div', { class: 'iptv-setup' });
    root.appendChild(wrap);
    function ago(t) { if (!t) { return 'aldrig'; } var m = Math.round((Date.now() / 1000 - t) / 60); return m < 1 ? 'nyss' : m < 60 ? m + ' min sedan' : Math.round(m / 60) + ' tim sedan'; }
    function drawSources() {
      return api('/api/iptv/sources').then(function (ss) {
        var box = wrap.querySelector('.iptv-sources'); if (box) { box.remove(); }
        if (!ss.length) { return; }
        box = h('div', { class: 'iptv-sources' });
        ss.forEach(function (s) {
          box.appendChild(h('div', { class: 'iptv-source' }, [
            h('div', { class: 'iptv-source-name', text: s.name }),
            h('div', { class: 'dim', text: (s.kind === 'xtream' ? 'Xtream · ' : s.kind === 'file' ? 'Fil · ' : 'Länk · ') + s.where }),
            h('div', { text: (s.count || 0) + ' kanaler · läst ' + ago(s.refreshed) + (s.busy ? ' · läser…' : '') }),
            h('div', { class: s.guide_error ? 'err' : 'dim', text: s.guide_error ? 'Tablån: ' + s.guide_error
              : s.has_guide ? 'Tablå för ' + (s.guide_count || 0) + ' kanaler · ' + (s.guide_refreshed ? 'läst ' + ago(s.guide_refreshed) : 'hämtas…') : 'Ingen tablå (lägg till en XMLTV-länk)' }),
            s.error ? h('div', { class: 'err', text: s.error }) : null,
            s.shared ? h('div', { class: 'dim', text: s.shared + ' kanaler finns även på en annan lista' }) : null,
            s.full ? h('div', { class: 'err', text: 'Används någon annanstans just nu – listan tillåter inte fler skärmar samtidigt' }) : null,
            s.down ? h('div', { class: 'err', text: 'Svarar inte just nu – kanalerna spelas från en annan lista där det går' }) : null,
            h('div', { class: 'btns' }, [
              h('button', { class: 'iptv-btn', text: 'Läs om', onclick: function (e) { e.target.disabled = true; api('/api/iptv/sources/' + s.id + '/refresh', { method: 'POST' }).then(function () { toast('Läser om ' + s.name + '…', 2500); setTimeout(drawSources, 4000); }); } }),
              h('button', { class: 'iptv-btn danger', text: 'Ta bort', onclick: function () {
                if (!window.confirm('Ta bort ' + s.name + '?')) { return; }
                api('/api/iptv/sources/' + s.id, { method: 'DELETE' }).then(function () { iptvChanged(); drawSources(); });
              } })])]));
        });
        wrap.insertBefore(box, wrap.firstChild);
      });
    }
    var kind = 'url', msg = h('div', { class: 'iptv-form-msg' });
    var f = {
      name: h('input', { placeholder: 'Namn (valfritt)' }),
      url: h('input', { type: 'url', placeholder: 'https://…/playlist.m3u' }),
      file: h('input', { type: 'file', accept: '.m3u,.m3u8,audio/x-mpegurl,application/vnd.apple.mpegurl,text/plain' }),
      server: h('input', { placeholder: 'http://server:port' }),
      username: h('input', { placeholder: 'Användarnamn', autocomplete: 'off' }),
      password: h('input', { type: 'password', placeholder: 'Lösenord', autocomplete: 'new-password' }),
      epg: h('input', { type: 'url', placeholder: 'XMLTV-länk för tablån (valfritt)' })
    };
    var panes = {
      url: h('div', {}, [h('label', {}, ['M3U-länk', f.url])]),
      file: h('div', {}, [h('label', {}, ['M3U-fil', f.file])]),
      xtream: h('div', {}, [h('label', {}, ['Server', f.server]), h('label', {}, ['Användarnamn', f.username]), h('label', {}, ['Lösenord', f.password])])
    };
    var tabs = h('div', { class: 'seg iptv-tabs' });
    function show(k) {
      kind = k;
      [].forEach.call(tabs.children, function (b) { b.classList.toggle('on', b.getAttribute('data-k') === k); });
      Object.keys(panes).forEach(function (p) { panes[p].style.display = p === k ? '' : 'none'; });
    }
    [['url', 'Länk'], ['file', 'Fil'], ['xtream', 'Xtream']].forEach(function (x) { tabs.appendChild(h('button', { 'data-k': x[0], text: x[1], onclick: function () { show(x[0]); } })); });
    var add = h('button', { class: 'pill', text: 'Lägg till' });
    add.onclick = function () {
      var body = { kind: kind, name: f.name.value, epg_url: f.epg.value };
      var go = function () {
        add.disabled = true; msg.textContent = 'Läser spellistan…'; msg.className = 'iptv-form-msg';
        api('/api/iptv/sources', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
          .then(function (s) {
            f.password.value = '';
            iptvChanged();
            msg.textContent = s.name + ': ' + s.count + ' kanaler.' + (s.has_guide ? ' Tablån hämtas i bakgrunden.' : '');
            if (first) { location.hash = '#/kanaler'; route(true); } else { drawSources(); }
          })
          .catch(function (e) { msg.textContent = e.message; msg.className = 'iptv-form-msg err'; })
          .then(function () { add.disabled = false; });
      };
      if (kind === 'url') { body.url = f.url.value; go(); }
      else if (kind === 'xtream') { body.server = f.server.value; body.username = f.username.value; body.password = f.password.value; go(); }
      else {
        var file = f.file.files && f.file.files[0];
        if (!file) { msg.textContent = 'Välj en fil.'; return; }
        var rd = new FileReader();
        rd.onload = function () { body.content = String(rd.result || ''); if (!body.name) { body.name = file.name.replace(/\.m3u8?$/i, ''); } go(); };
        rd.readAsText(file);
      }
    };
    wrap.appendChild(h('div', { class: 'iptv-form' }, [h('h2', { text: 'Lägg till spellista' }), tabs, panes.url, panes.file, panes.xtream,
      h('label', {}, ['Namn', f.name]), h('label', {}, ['Tablå (XMLTV)', f.epg]),
      h('p', { class: 'dim small', text: 'Lösenordet sparas bara på den här datorn (i data\\iptv) och visas aldrig i appen.' }),
      h('div', { class: 'btns' }, [add, first ? null : h('a', { class: 'iptv-btn', href: '#/kanaler', text: 'Till kanalerna' })]), msg]));
    show('url');
    if (!first) { lockBox(wrap); }
    return drawSources();
  }

  // The parental lock: what a list marks as for adults is hidden on every device until the code is entered on it.
  function lockBox(wrap) {
    var box = h('div', { class: 'iptv-form lock-box' });
    wrap.appendChild(box);
    function code(label) { return h('input', { type: 'password', inputmode: 'numeric', pattern: '[0-9]*', maxlength: '8', autocomplete: 'off', placeholder: label, 'aria-label': label }); }
    function send(path, body, msg, btn) {
      btn.disabled = true; msg.textContent = ''; msg.className = 'iptv-form-msg';
      api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
        .then(function () { location.reload(); })  // (everything listed so far was fetched for the other state)
        .catch(function (e) { btn.disabled = false; msg.textContent = e.message; msg.className = 'iptv-form-msg err'; });
    }
    function onEnter(input, btn) { input.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.keyCode === 13) { btn.click(); } }); }
    function draw(st, changing) {
      var msg = h('div', { class: 'iptv-form-msg' }), kids = [h('h2', { text: 'Föräldralås' })], a, b, go;
      if (!st.set || changing) {
        a = st.set ? code('Nuvarande kod') : null; b = code(st.set ? 'Ny kod (4–8 siffror)' : 'Kod (4–8 siffror)');
        go = h('button', { class: 'pill', text: st.set ? 'Byt kod' : 'Spara kod' });
        go.onclick = function () {
          if (!/^[0-9]{4,8}$/.test(b.value)) { msg.textContent = 'Koden ska vara fyra till åtta siffror.'; msg.className = 'iptv-form-msg err'; return; }
          send('/api/lock/pin', { old: a ? a.value : '', 'new': b.value }, msg, go);
        };
        onEnter(b, go);
        kids.push(h('p', { class: 'dim', text: st.set ? 'Efter bytet är alla enheter låsta igen.'
          : 'Kanaler och filmer som listorna märker som vuxeninnehåll visas inte, och går inte att spela, på någon enhet. Välj en kod för att kunna låsa upp dem på en enhet i taget.' }));
        if (a) { kids.push(h('label', {}, ['Nuvarande kod', a])); }
        kids.push(h('label', {}, [st.set ? 'Ny kod' : 'Kod', b]));
        kids.push(h('div', { class: 'btns' }, [go, st.set ? h('button', { class: 'iptv-btn', text: 'Avbryt', onclick: function () { draw(st, false); } }) : null]));
      } else if (st.open) {
        go = h('button', { class: 'pill', text: 'Lås nu' });
        go.onclick = function () { send('/api/lock/close', {}, msg, go); };
        kids.push(h('p', { class: 'dim', text: 'Upplåst på den här enheten. Den låses av sig själv efter fyra timmar.' }));
        kids.push(h('div', { class: 'btns' }, [go, h('button', { class: 'iptv-btn', text: 'Byt kod', onclick: function () { draw(st, true); } })]));
        var ages = h('div', { class: 'prefs-kinds lock-ages' });
        [[0, 'Ingen'], [7, '7 år'], [11, '11 år'], [15, '15 år']].forEach(function (x) {
          ages.appendChild(h('button', { class: 'prefs-kind' + (st.age === x[0] ? ' on' : ''), 'aria-pressed': st.age === x[0] ? 'true' : 'false', text: x[1], onclick: function () {
            api('/api/lock/age', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ age: x[0] }) })
              .then(function (now) { draw(now, false); })
              .catch(function (e) { msg.textContent = e.message; msg.className = 'iptv-form-msg err'; });
          } }));
        });
        kids.push(h('h3', { text: 'Åldersgräns på låsta enheter' }));
        kids.push(h('p', { class: 'dim', text: 'Filmer och serier från listorna med högre åldersgräns visas inte och kan inte spelas på en låst enhet. Åldersgränserna hämtas från TMDB efter hand; en titel utan känd gräns visas. SVT Play berörs inte.' }));
        kids.push(ages);
      } else {
        a = code('Kod');
        go = h('button', { class: 'pill', text: 'Lås upp' });
        go.onclick = function () { send('/api/lock/open', { pin: a.value }, msg, go); };
        onEnter(a, go);
        kids.push(h('p', { class: 'dim', text: 'Vuxeninnehåll är dolt' + (st.age ? ', och filmer och serier från listorna med högre åldersgräns än ' + st.age + ' år' : '') + '. Ange koden för att visa det på den här enheten i fyra timmar.' }));
        kids.push(h('label', {}, ['Kod', a]));
        kids.push(h('div', { class: 'btns' }, [go, h('button', { class: 'iptv-btn', text: 'Byt kod', onclick: function () { draw(st, true); } })]));
      }
      kids.push(msg);
      box.innerHTML = '';
      kids.forEach(function (k) { if (k) { box.appendChild(k); } });
    }
    api('/api/lock').then(function (st) { draw(st, false); }).catch(function () { box.remove(); });
  }
  /* The TV: one letter at a time, asked for when it is chosen. The two whole lists are 1.7 MB, which it takes
     half a minute to read; a letter is at most 30 KB. Rows are [title, link, 1 for IPTV, 1 for a series]. */
  function aoTvPage(root) {
    root.className = 'page-pad';
    root.appendChild(h('h1', { class: 'page-title', text: 'Alla program A–Ö' }));
    var lead = h('p', { class: 'page-lead', text: 'Allt på SVT Play.' });
    root.appendChild(lead);
    return api('/api/browse/ao').then(function (letters) {
      var iptv = letters.some(function (g) { return g.n[2] + g.n[3] > 0; });
      if (iptv) { lead.textContent = 'Allt på SVT Play, och filmerna och serierna i de kategorier du valt ur din IPTV-lista.'; }
      var filter = wordOf('aoFilter', 'all'), from_ = iptv ? wordOf('aoSource', 'all') : 'all', letter = 0, asked = 0;
      var bar = h('div', { class: 'letters' }), body = h('div');
      function count(g) {  // how many of a letter's titles the two choices leave
        var n = 0;
        [0, 1, 2, 3].forEach(function (k) {
          if ((from_ === 'all' || (from_ === 'iptv') === (k > 1)) && (filter === 'all' || (filter === 'series') === (k % 2 === 0))) { n += g.n[k]; }
        });
        return n;
      }
      letters.forEach(function (g, i) { bar.appendChild(h('a', { href: 'javascript:void 0', text: g.letter, onclick: function () { letter = i; fill(); } })); });
      function segs(choices, cur, set) {
        var seg = h('div', { class: 'seg' });
        choices.forEach(function (f) {
          seg.appendChild(h('button', { class: f[0] === cur ? 'on' : '', text: f[1], onclick: function () {
            [].forEach.call(seg.children, function (b) { b.classList.remove('on'); });
            this.classList.add('on'); set(f[0]); fill();
          } }));
        });
        bar.appendChild(seg);
      }
      segs([['all', 'Alla'], ['series', 'Serier'], ['single', 'Filmer & enstaka']], filter, function (v) { filter = v; store('aoFilter', v); });
      if (iptv) { segs([['all', 'Allt'], ['svt', 'SVT Play'], ['iptv', 'IPTV']], from_, function (v) { from_ = v; store('aoSource', v); }); }
      function fill() {
        var has = letters.map(function (g) { return count(g) > 0; });
        if (!has[letter]) { letter = Math.max(0, has.indexOf(true)); }
        [].forEach.call(bar.querySelectorAll('a'), function (a, k) { a.classList.toggle('on', k === letter); a.classList.toggle('none', !has[k]); });
        var g = letters[letter], mine = ++asked;
        if (!g) { body.innerHTML = ''; return; }
        api('/api/browse/ao?letter=' + encodeURIComponent(g.letter)).then(function (d) {
          if (mine !== asked) { return; }
          var list = h('div', { class: 'ao-list' });
          d.items.forEach(function (t) {
            if ((from_ !== 'all' && (from_ === 'iptv') !== !!t[2]) || (filter !== 'all' && (filter === 'series') !== !!t[3])) { return; }
            list.appendChild(h('a', { href: t[1] }, [t[0], t[2] && from_ !== 'iptv' ? h('span', { class: 'ao-src', text: 'IPTV' }) : null]));
          });
          body.innerHTML = '';
          body.appendChild(h('section', { class: 'ao-group' }, [h('h2', { text: g.letter }), list]));
        }).catch(function () {});
      }
      root.appendChild(bar); root.appendChild(body);
      fill();
    });
  }
  function aoPage(root) {
    if (IS_TV) { return aoTvPage(root); }
    root.className = 'page-pad';
    root.appendChild(h('h1', { class: 'page-title', text: 'Alla program A–Ö' }));
    var lead = h('p', { class: 'page-lead', text: 'Allt på SVT Play.' });
    root.appendChild(lead);
    var vod = api('/api/iptv/vod/ao').catch(function () { return []; });
    var shown = new Promise(function (r) { setTimeout(r, 30); });  // (the page's name and the menu are on the screen before the long list is drawn)
    return Promise.all([api('/api/browse/programs'), vod, shown]).then(function (res) {
      var groups = res[0].map(function (g) { return { letter: g.letter, items: g.items.slice() }; }), extra = res[1] || [];  // copies: the answer is kept, and IPTV's titles were added to it once more at every opening
      groups.forEach(function (g) { g.items.forEach(function (t) { t.src = t.src || 'svt'; }); });
      if (extra.length) {  // the chosen IPTV categories' films and series that SVT doesn't have, under their letters
        lead.textContent = 'Allt på SVT Play, och filmerna och serierna i de kategorier du valt ur din IPTV-lista. Det som finns på båda ställena visas från SVT Play.';
        var at = {};
        groups.forEach(function (g) { at[g.letter] = g; });
        extra.forEach(function (t) {
          var c = (t.title || '#').charAt(0).toUpperCase().replace(/[ÉÈÊ]/, 'E').replace(/[ÜÚ]/, 'U').replace(/Æ/, 'Ä').replace(/Ø/, 'Ö');
          if (!/[A-ZÅÄÖ]/.test(c)) { c = '#'; }
          (at[c] || (at[c] = { letter: c, items: [] })).items.push(t);
        });
        var order = 'ABCDEFGHIJKLMNOPQRSTUVWXYZÅÄÖ#';
        groups = Object.keys(at).sort(function (a, b) { return order.indexOf(a) - order.indexOf(b); }).map(function (l) {
          at[l].items.sort(function (a, b) { return bySv(a.title, b.title); });
          return at[l];
        });
      }
      var filter = wordOf('aoFilter', 'all'), from_ = extra.length ? wordOf('aoSource', 'all') : 'all';
      var bar = h('div', { class: 'letters' }), body = h('div');
      var pics = !IS_TV && groups.some(function (g) { return g.items.some(function (t) { return t.img; }); });
      groups.forEach(function (g, i) {
        bar.appendChild(h('a', { href: 'javascript:void 0', text: g.letter, onclick: function () {
          if (IS_TV) { letter = i; fill(); return; }  // the TV: one letter at a time (thousands of links at once is too much for it)
          if (pics) { from(i); window.scrollTo(0, 0); return; }
          var t = $('ao-' + i); if (t) { t.scrollIntoView({ behavior: 'smooth' }); }
        } }));
      });
      /* With pictures: from the chosen letter on, more letters as you near the end (4,000 cards at once is heavy). */
      var next = 0, more = h('div', { class: 'iptv-more' });
      function from(i) { body.innerHTML = ''; next = i; add(); }
      function add() {
        while (next < groups.length) {
          var g = groups[next], items = g.items.filter(keep);
          next++;
          if (!items.length) { continue; }
          body.appendChild(h('section', { class: 'ao-group ao-pics' }, [h('h2', { text: g.letter }), grid(items, false, from_ === 'iptv' ? 'iptv' : null)]));
          [].forEach.call(bar.querySelectorAll('a'), function (a, k) { if (body.children.length === 1) { a.classList.toggle('on', k === next - 1); } });
          if (!document.body.contains(more) || more.getBoundingClientRect().top > window.innerHeight + 1200) { return; }
        }
      }
      if (pics && window.IntersectionObserver) { new IntersectionObserver(function (es) { if (es[es.length - 1].isIntersecting && body.children.length) { add(); } }, { rootMargin: '1200px' }).observe(more); }
      var seg = h('div', { class: 'seg' });
      [['all', 'Alla'], ['series', 'Serier'], ['single', 'Filmer & enstaka']].forEach(function (f) {
        seg.appendChild(h('button', { class: f[0] === filter ? 'on' : '', text: f[1], onclick: function () { filter = f[0]; store('aoFilter', filter); [].forEach.call(seg.children, function (b) { b.classList.remove('on'); }); this.classList.add('on'); fill(); } }));
      });
      bar.appendChild(seg);
      if (extra.length) {
        var srcSeg = h('div', { class: 'seg' });
        [['all', 'Allt'], ['svt', 'SVT Play'], ['iptv', 'IPTV']].forEach(function (f) {
          srcSeg.appendChild(h('button', { class: f[0] === from_ ? 'on' : '', text: f[1], onclick: function () { from_ = f[0]; store('aoSource', from_); [].forEach.call(srcSeg.children, function (b) { b.classList.remove('on'); }); this.classList.add('on'); fill(); } }));
        });
        bar.appendChild(srcSeg);
      }
      function keep(t) {
        return (from_ === 'all' || t.src === from_) &&
          (filter === 'all' || (filter === 'series' ? /Series|Show/.test(t.type || '') : !/Series|Show/.test(t.type || '')));
      }
      var letter = 0;
      function fill() {
        if (pics) { from(0); return; }
        body.innerHTML = '';
        if (IS_TV) {
          var has = groups.map(function (g) { return g.items.some(keep); });
          if (!has[letter]) { letter = Math.max(0, has.indexOf(true)); }
          [].forEach.call(bar.querySelectorAll('a'), function (a, k) { a.classList.toggle('on', k === letter); a.classList.toggle('none', !has[k]); });
        }
        groups.forEach(function (g, i) {
          if (IS_TV && i !== letter) { return; }
          var items = g.items.filter(keep);
          if (!items.length) { return; }
          var list = h('div', { class: 'ao-list' });
          items.forEach(function (t) {
            list.appendChild(h('a', { href: t.href || '#/titel' + t.path }, [t.title, t.src === 'iptv' && from_ !== 'iptv' ? h('span', { class: 'ao-src', text: 'IPTV' }) : null]));
          });
          body.appendChild(h('section', { class: 'ao-group', id: 'ao-' + i }, [h('h2', { text: g.letter }), list]));
        });
      }
      root.appendChild(bar); root.appendChild(body); root.appendChild(more);
      fill();
    });
  }
  function continuePage(root) {
    root.className = 'page-pad';
    root.appendChild(h('h1', { class: 'page-title', text: 'Min lista' }));
    var mine = myList();
    if (!mine.length) { root.appendChild(h('p', { class: 'empty', text: 'Tryck på + på en film eller serie för att spara den här.' })); }
    else { root.appendChild(grid(mine, true)); }
    root.appendChild(h('h2', { class: 'page-sub', text: 'Fortsätt titta' }));
    var items = continueItems();
    if (!items.length) { root.appendChild(h('p', { class: 'empty', text: 'Här hamnar det du börjat titta på.' })); }
    else { root.appendChild(grid(items, false)); }
    var on = shares();
    root.appendChild(h('p', { class: 'share-note' }, [
      on ? 'Fortsätt titta delas med dina andra enheter. ' : 'Fortsätt titta sparas bara på den här enheten. ',
      h('button', { class: 'btn btn-ghost btn-small', text: on ? 'Dela inte härifrån' : 'Dela med mina enheter', onclick: function () {
        store('share', !on);
        if (on) { SYNC.dirty = {}; } else { store('progSince', 0); SYNC.pulled = 0; }
        root._onShow();
      } })]));
    pullProgress(function () { if (curKey === '/min-lista' && !P.open) { root._onShow(); } });
    root._onShow = function () { root.innerHTML = ''; continuePage(root); };
    return Promise.resolve();
  }

  /* ================================================================ router */
  var cache = {}, curKey = null;
  function remotePage(root) {  // what plays on a screen, seen from the phone (link.js, which may not have arrived yet)
    if (window.LINK) { window.LINK.page(root); }
    else { window.LINK_PAGE = root; root.appendChild(h('div', { class: 'page-pad' }, [h('p', { class: 'empty', text: 'Det här finns när sidan öppnas på en telefon.' })])); }
    return Promise.resolve();
  }
  function parse() {
    var hsh = location.hash.replace(/^#/, '') || '/';
    try { hsh = decodeURIComponent(hsh); } catch (e) {}  // ("#/sok/100%", typed by hand)
    var m;
    if ((m = /^\/spela\/([^/?]+)/.exec(hsh))) { return { play: m[1] }; }
    if ((m = /^\/titel(\/.+)$/.exec(hsh))) { return { key: hsh, page: titlePage, arg: m[1], nav: '' }; }
    if ((m = /^\/kategori\/(.+)$/.exec(hsh))) { return { key: hsh, page: categoryPage, arg: m[1], nav: 'categories' }; }
    if (hsh === '/kategorier') { return { key: hsh, page: categoriesPage, nav: 'categories' }; }
    if ((m = /^\/smal\/([a-z0-9-]+)$/.exec(hsh))) { return { key: hsh, page: genrePage, arg: m[1], nav: 'categories' }; }
    if ((m = /^\/tema\/([a-z0-9-]+)$/.exec(hsh))) { return { key: hsh, page: themePage, arg: m[1], nav: 'categories' }; }
    if ((m = /^\/sok\/?(.*)$/.exec(hsh))) { return { key: hsh, page: searchPage, arg: m[1], nav: '' }; }
    if (hsh === '/fjarr') { return { key: hsh, page: remotePage, nav: '' }; }
    if (hsh === '/direkt') { return { key: hsh, page: livePage, nav: 'live' }; }
    if ((m = /^\/sport(?:\/([a-z-]+))?$/.exec(hsh))) { return { key: hsh, page: sportPage, arg: m[1] || '', nav: 'sport' }; }
    if (hsh === '/kanaler') { return { key: hsh, page: iptvPage, nav: 'iptv' }; }
    if (hsh === '/kanaler/listor') { return { key: hsh, page: function (root) { return iptvSetup(root, false); }, nav: 'iptv' }; }
    if (hsh === '/kanaler/urval') { return { key: hsh, page: iptvPrefsPage, nav: 'iptv' }; }
    if ((m = /^\/iptv\/film\/(vod-[0-9a-f]+-m\d+)$/.exec(hsh))) { return { key: hsh, page: filmPage, arg: m[1], nav: '' }; }
    if ((m = /^\/iptv\/serie\/(ser-[0-9a-f]+-\d+)$/.exec(hsh))) { return { key: hsh, page: seriesPage, arg: m[1], nav: '' }; }
    if ((m = /^\/iptv\/kategori\/(.+)$/.exec(hsh))) { return { key: hsh, page: vodCatPage, arg: m[1], nav: '' }; }
    if ((m = /^\/youtube\/([A-Za-z0-9_-]{11})$/.exec(hsh))) { return { key: hsh, page: ytPage, arg: m[1], nav: '' }; }
    if (hsh === '/personer') { return { key: hsh, page: peoplePage, nav: 'categories' }; }
    if ((m = /^\/person\/([pc][^\/]+)$/.exec(hsh))) { return { key: hsh, page: personPage, arg: m[1], nav: 'categories' }; }
    if (hsh === '/a-o') { return { key: hsh, page: aoPage, nav: 'ao' }; }
    if (hsh === '/min-lista') { return { key: hsh, page: continuePage, nav: 'continue' }; }
    if (hsh === '/granska') { return { key: hsh, page: evalListPage, nav: '' }; }
    if ((m = /^\/granska\/([a-z0-9]+)$/.exec(hsh))) { return { key: hsh, page: evalPage, arg: m[1], nav: '' }; }
    return { key: '/', page: homePage, nav: 'home' };
  }
  function route(force) {
    var r = parse();
    if (r.play) {
      if (!curKey) { showPage({ key: '/', page: homePage, nav: 'home' }); }
      return openPlayer(r.play);
    }
    if (!$('player').classList.contains('hidden')) { closePlayer(); }
    if (force) { delete cache[r.key]; }
    if (r.key !== curKey || force) { showPage(r); }
  }
  var PAIRS = [[['/kategorier', 'Kategorier'], ['/a-o', 'A–Ö']], [['/kanaler', 'IPTV-kanaler'], ['/direkt', 'SVT direkt']]];  // (pages that share a place in the web app's menu)
  function showPage(r) {
    var view = $('view'), old = curKey && cache[curKey];
    if (old) { old.scrollY = pageY(); cull(false); }  // (left tidy: what was far stays out of the layout when it is shown again)
    var c = cache[r.key];
    if (c && Date.now() - c.at > 10 * 60 * 1000) { c = null; }
    view.innerHTML = '';
    if (!c) {
      var root = h('div');
      c = cache[r.key] = { node: root, at: Date.now(), scrollY: 0 };
      var failed = function (e) {
        var net = e && !e.status && (navigator.onLine === false || /fetch|network|load failed|ingen kontakt/i.test(e.message));
        root.innerHTML = ''; root.appendChild(errorBox(net ? '' : e && e.message, net)); delete cache[r.key];
        if (window.console) { console.error(e); }
      };
      var tp = Date.now();
      try { r.page(root, r.arg).then(function () { spent('page ready', tp); }).catch(failed); } catch (e) { failed(e); }
      document.title = BRAND;
    } else if (c.node._onShow) { c.node._onShow(); }
    var pair = !IS_TV && PAIRS.filter(function (x) { return x.some(function (y) { return y[0] === r.key; }); })[0];
    if (pair) {
      view.appendChild(h('nav', { class: 'subtabs', 'aria-label': 'Välj sida' }, pair.map(function (x) {
        return h('a', { href: '#' + x[0], class: x[0] === r.key ? 'on' : '', text: x[1] });
      })));
    }
    view.appendChild(c.node);
    curKey = r.key;
    document.body.classList.toggle('searching', /^\/sok/.test(r.key));
    document.body.classList.toggle('home', r.key === '/');
    // Back (or forward) returns to where you were on the page; following a link starts at the top.
    var back = history.state && history.state.page === r.key;
    try { history.replaceState({ page: r.key }, ''); } catch (e) {}
    window.scrollTo(0, back ? c.scrollY || 0 : 0);
    cull(false);
    if (window.TVPAGE) { sideStay(); }  // (shown again where the page already was: no move tells it)
    [].forEach.call(document.querySelectorAll('#nav a'), function (a) { a.classList.toggle('on', a.getAttribute('data-nav') === (!IS_TV && { ao: 'categories', live: 'iptv' }[r.nav] || r.nav)); });
    var keys = Object.keys(cache);
    if (keys.length > (IS_TV ? 4 : 8)) { delete cache[keys[0] === curKey ? keys[1] : keys[0]]; }  // (pages kept for Back; the TV has room for fewer)
    topBar();
  }
  // Pages that open with a big picture keep a see-through bar until you scroll.
  function topBar() { $('top').classList.toggle('solid', pageY() > 40 || !/^\/($|titel\/)/.test(curKey || '/') || !IS_TV && curKey === '/' && !document.querySelector('#view .hero')); }
  window.addEventListener('scroll', topBar, { passive: true });
  window.addEventListener('hashchange', function () { route(false); });
  try { history.scrollRestoration = 'manual'; } catch (e) {}  // showPage puts each page back where it was

  /* An app left open (the Xbox keeps Edge's tab for days) would go on running old files after an update:
     look for a new version now and then, and reload when nothing is playing. */
  var appVersion = null, lastLook = 0, reloadWaiting = false;
  function playing() { return /^#\/spela\//.test(location.hash); }
  function lookForUpdate() {
    if (Date.now() - lastLook < 60000) { return; }
    lastLook = Date.now();
    // index.html changes with every update (its ?v= numbers), and the server fingerprints it (ETag).
    // (the TV's page is made of more files, remote.js and tv.css among them: the server fingerprints them all)
    var ask = IS_TV ? fetch('/api/lg/version', { cache: 'no-store' }).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) { return j && j.v; })
                    : fetch('/', { method: 'HEAD', cache: 'no-store' }).then(function (r) { return r.ok && (r.headers.get('etag') || r.headers.get('last-modified')); });
    ask.then(function (v) {
      if (!v) { return; }
      if (appVersion === null) { appVersion = v; return; }
      if (v !== appVersion) { reloadWaiting = true; reloadIfIdle(); }
    }).catch(function () {});
  }
  /* The connection comes and goes (Wi-Fi, the PC restarting the server): say so, and when it's back, load
     again whatever page couldn't load, and restart the player if it stopped. */
  function retryPage() { if (!playing() && document.querySelector('#view .error')) { route(true); } }
  window.addEventListener('offline', function () { toast('Ingen internetanslutning – fortsätter när den är tillbaka', 6000); });
  window.addEventListener('online', function () {
    toast('Ansluten igen', 2000);
    retryPage();
    if (P.open && P.url && (P.offline || P.fails)) { P.fails = 0; reconnect(); }
  });
  setInterval(function () { if (!document.hidden && navigator.onLine !== false) { retryPage(); } }, 15000);
  function reloadIfIdle() { if (reloadWaiting && !playing()) { location.reload(); } }
  lookForUpdate();
  setInterval(function () { lookForUpdate(); }, 10 * 60000);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) { lookForUpdate(); } });
  window.addEventListener('hashchange', function () { reloadIfIdle(); lookForUpdate(); });

  /* Searching while typing: one round of questions at a time. A letter typed while the round before is still
     out waits for it, and then the newest word is asked (not each letter in between). Asked for every letter at
     once, a word typed fast made thirty questions that queued up, and its hits came seconds late. */
  var searchTimer, searchOut = 0, searchLate = false;
  function searchRound(p) {
    var id = searchOut = Date.now() + Math.random();
    function done() {
      if (searchOut !== id) { return; }
      searchOut = 0;
      if (searchLate) { searchLate = false; if (/^#\/sok/.test(location.hash)) { searchNow(); } }  // (not once a hit was opened: it would bring the search back)
    }
    p.then(done, done); setTimeout(done, 1500);
  }
  function searchNow() {
    var q = $('searchInput').value.trim(), target = '#/sok/' + encodeURIComponent(q);
    if (searchOut) { searchLate = true; return; }
    if (/^#\/sok/.test(location.hash)) {
      if (curKey === '/sok/' + q) { return; }
      if (/^\/sok/.test(curKey || '')) { delete cache[curKey]; }  // (each word typed made a page kept for Back: they pushed out the page the search began on)
      history.replaceState(null, '', target); route(false);
    } else if (q) { location.hash = target; }
  }
  $('searchInput').addEventListener('input', function () {
    lastTypeAt = Date.now();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(searchNow, IS_TV ? 350 : 40);  // (everything a search first shows is found on the server in a few ms; an old TV draws slowly)
  });
  if ($('findBtn')) {  // a phone: the field takes the top bar's place while one searches
    $('findBtn').onclick = function () { document.body.classList.add('searching'); $('searchInput').focus(); };
    $('searchInput').addEventListener('blur', function () { if (!this.value.trim() && !/^#\/sok/.test(location.hash)) { document.body.classList.remove('searching'); } });
  }
  $('searchForm').addEventListener('submit', function (e) { e.preventDefault(); this.querySelector('input').blur(); });

  /* ================================================================ player */
  var P = {
    open: false, id: null, meta: null, hls: null, live: false, tracks: [], cur: -1, timers: [], saveAt: 0,
    en: null, subsLast: '', nextTimer: null, idleTimer: null, dragging: false
  };
  var video = $('video'), playerEl = $('player');
  var metaStash = {};

  function play(id, meta) {  // (a phone connected to a screen plays there: link.js)
    if (window.LINK && window.LINK.play(id, meta || {}, zapIds)) { return; }
    openHere(id, meta);
  }
  function openHere(id, meta) {
    metaStash[id] = meta || {};
    try { sessionStorage.setItem('sg.meta.' + id, JSON.stringify(meta || {})); } catch (e) {}
    if (IS_XBOX) { fsEnter(document.documentElement); }
    if (P.open) { location.replace('#/spela/' + id); } else { location.hash = '#/spela/' + id; }
  }

  function openPlayer(id) {
    if (P.open && P.id === id) { return; }
    var t0 = Date.now();
    if (P.open) { stopPlayback(); spent('stop', t0); t0 = Date.now(); }
    var meta = metaStash[id];
    if (!meta) { try { meta = JSON.parse(sessionStorage.getItem('sg.meta.' + id)) || {}; } catch (e) { meta = {}; } }
    P.t0 = Date.now(); if (IS_TV) { window.TV_START = {}; needHls(); }  // (the library: read while the address is asked for)
    P.savedId = null; P.theirs = false;
    P.open = true; P.id = id; P.meta = meta; P.live = !!meta.live || /^(ch|iptv)-/.test(id); P.iptv = /^iptv-/.test(id); P.over = null;
    if (IS_TV && noMp4 !== P.id) { window.TV_MP4 = ''; }
    if (meta.next && !nextIn(meta)) { delete meta.next; }
    if (!P.live && !meta.next && meta.showPath) {  // the episode after this one: "Nästa avsnitt", and "Fortsätt titta" afterwards
      nextOf(id, meta.showPath).then(function (n) { if (n && P.id === id && P.meta === meta && !meta.next) { meta.next = n; } });
    }
    // The next episode's English is made while this one plays: with the 8 s of the countdown alone it wasn't there in time.
    P.timers.push(setTimeout(function () { var n = P.id === id && meta.next; if (n && !/^vod-/.test(n.video || '')) { prepEnglish(n.video, n); } }, 180000));
    P.tracks = []; P.cur = -1; P.subsLast = ''; P.shift = 0;
    playerEl.classList.remove('hidden'); playerEl.setAttribute('aria-hidden', 'false');
    if (!IS_TV) {  // the page behind is out of reach: a link still marked there had its address shown in the picture's corner
      var on = document.activeElement;
      if (on && on !== document.body && !playerEl.contains(on)) { P.from = on; on.blur(); }
      document.body.classList.add('watching');
    }
    playerEl.classList.remove('playing');
    if (!IS_TV) { document.body.style.overflow = 'hidden'; }  // (the TV: never a box of its own, see tv.css)
    $('pShow').textContent = meta.show || meta.title || '';
    $('pEp').textContent = meta.show && meta.title !== meta.show ? meta.title || '' : (meta.sub || '');
    $('pLive').classList.toggle('hidden', !P.live);
    $('pTime').classList.toggle('hidden', P.live);
    $('pNext').classList.add('hidden');
    $('pMsg').classList.add('hidden'); $('subs').innerHTML = '';
    applySubSize();
    wait('Startar…');
    wake();
    $('pChPrev').classList.toggle('hidden', !P.iptv); $('pChNext').classList.toggle('hidden', !P.iptv);
    $('pAlt').classList.add('hidden'); $('pCopiesBox').classList.add('hidden'); P.copies = []; P.family = null; P.drm = false; P.vodAgain = false;
    laid(playerEl, t0);
    if (P.iptv) { return openChannel(id, meta); }
    if (/^vod-/.test(id)) { var sure = !!meta.sure; meta.sure = false; return openVod(id, meta, sure); }
    api(VIDEO_API + id).then(function (j) {
      if (P.id !== id) { return; }
      if (P.live && !meta.title) {  // opened from the address bar: SVT's own titles here are "Kanaler" / "ch-svt1"
        api('/api/browse/channels').then(function (chs) {
          var c = (chs || []).filter(function (x) { return x.id === id; })[0];
          if (c && P.id === id) { meta.title = meta.show = c.name; $('pShow').textContent = c.name; $('pEp').textContent = c.now || ''; }
        }).catch(function () {});
      } else if (!meta.title && j.episodeTitle) { $('pShow').textContent = j.programTitle || j.episodeTitle; $('pEp').textContent = j.programTitle ? j.episodeTitle : ''; meta.title = j.episodeTitle; meta.show = j.programTitle; }
      /* Copy-protected titles: SVT's HLS versions are encrypted with standard HLS AES-128, and the playlist names
         the key on SVT's own key server (license.cdn.svt.se), which serves it to any web player, as on svtplay.se.
         hls.js fetches it from there; nothing is bypassed. If SVT refuses, the message says so. */
      P.drm = !!(j.rights && j.rights.drmCopyProtection);
      var refs = j.videoReferences || [], pref = P.live ? ['hls-cmaf-live', 'hls', 'hls-cmaf-avc'] : VOD_FORMATS;
      var ref = null;
      pref.forEach(function (f) { if (!ref) { ref = refs.filter(function (r) { return r.format === f; })[0]; } });
      if (!ref) { ref = refs.filter(function (r) { return /hls/.test(r.format); })[0]; }
      if (!ref && meta.alt && meta.alt.id) {  // not out yet on SVT Play, or gone: the same film from a list, in its place
        var alt = meta.alt;
        metaStash[alt.id] = alt.meta;
        try { sessionStorage.setItem('sg.meta.' + alt.id, JSON.stringify(alt.meta)); } catch (e) {}
        location.replace('#/spela/' + alt.id);
        return;
      }
      if (!ref) { return message('SVT har ingen ström som går att spela här.'); }
      startStream(ref.url || ref.resolve, j);
    }).catch(function (e) { if (P.id === id && P.open) { message('Kunde inte hämta videon från SVT (' + e.message + ').'); } });
  }

  function letGo() { if (P.hls) { try { P.hls.destroy(); } catch (e) {} P.hls = null; } P.url = null; }
  function openChannel(id, meta) {  // an IPTV channel: the stream comes through this PC
    function titles(c) {
      meta.match = !!c.match;
      if (c.match) { meta.show = c.match.title; $('pShow').textContent = c.match.title; $('pEp').textContent = c.match.where; return; }
      meta.show = c.name; $('pShow').textContent = c.name;
      $('pEp').textContent = c.now ? hhmm(c.now.s) + '–' + hhmm(c.now.e) + '  ' + c.now.title + (c.next ? '   ·   Sedan ' + c.next.title : '') : '';
    }
    P.family = meta.family || id; P.copies = [];
    P.timers.push(setTimeout(function () {  // (most are here in one second; one shown only at a match takes its list 12 to 14)
      if (P.id === id && !(video.currentTime > 0) && $('pWaitText').textContent === 'Startar…') { wait('Kanalen startas hos leverantören…'); }
    }, 3500));
    meta.tried = (meta.tried || []).concat([id]);
    /* (play=1: the server begins asking the list for the channel now, while this builds the player) */
    var early = !meta.sure && !meta.chosen && atOnce(id), asked = api('/api/iptv/channel/' + id + '?play=1' + (IS_TV ? '&mp4=1' : ''));
    if (early) { startStream(forTv('/iptv/' + id + '/index.m3u8'), { subtitleReferences: [] }); }
    asked.then(function (c) {
      if (P.id !== id) { return; }
      titles(c);
      if (early && (c.instead || c.drm || c.busy || c.full)) { early = false; letGo(); }  // (something came between since it rested there)
      P.family = meta.family = c.family || id;
      P.copies = (c.copies || []).filter(function (x) { return !x.drm || x.id === id; });
      drawCopies();
      if (c.instead && !meta.chosen && meta.tried.indexOf(c.instead) < 0) {  // this copy's list isn't answering, and another list has the channel
        var other = P.copies.filter(function (x) { return x.id === c.instead; })[0];
        if (other) {
          meta.detour = true;
          switchCopy(other, true, insteadWhy(c) + other.label);
          return;
        }
      }
      if (c.drm) { if (!nextCopy(true)) { message('Kanalen är kopieringsskyddad och kan inte spelas här.'); } return; }
      if (c.full && !meta.sure) { listFull(id); return; }
      if (c.busy && !meta.sure) {
        askBusy(c.busy, function () {
          meta.sure = true; wait('Startar…');
          fetchIn('/api/iptv/take/' + encodeURIComponent(id), { method: 'POST' }, 4000).catch(function () {}).then(function () {  // this screen's turn on the list
            if (P.id === id && P.open) { startStream(forTv(c.stream), { subtitleReferences: [] }); watchStream(id); }
          });
        });
      }
      else { if (!early) { startStream(forTv(c.stream), { subtitleReferences: [] }); } watchStream(id); }
      P.timers.push(setInterval(function () {  // what is watched decides what the start page suggests
        if (P.id === id && !document.hidden && !video.paused && ready(3)) { fetch('/api/iptv/watched/' + encodeURIComponent(id), { method: 'POST' }).catch(function () {}); }
      }, 60000));
      P.timers.push(setInterval(function () { api('/api/iptv/channel/' + id).then(function (x) { if (P.id === id) { titles(x); } }).catch(function () {}); }, 60000));
    }).catch(function (e) {
      if (P.id !== id) { return; }
      if (meta.family && meta.family !== id) {  // a remembered copy that the list no longer has
        var p = iptvPicks(); delete p[meta.family]; store('iptvPick', p);
        metaStash[meta.family] = meta; location.replace('#/spela/' + meta.family); return;
      }
      message('Kunde inte öppna kanalen (' + e.message + ').');
    });
  }
  /* A channel's copies: big lists carry each channel several times (FHD, HD, spares). When the stream
     fails or stands still, the next copy not yet tried is opened; the one that plays is remembered. */
  function drawCopies() {
    var cs = P.copies || [], i = cs.map(function (x) { return x.id; }).indexOf(P.id), b = $('pAlt');
    b.classList.toggle('hidden', cs.length < 2);
    $('pCopiesBox').classList.toggle('hidden', cs.length < 2);
    if (cs.length < 2) { return; }
    b.textContent = 'Ström ' + (i + 1) + '/' + cs.length + (i >= 0 ? ' · ' + cs[i].label : '');
    var box = $('pCopies'); box.innerHTML = '';
    cs.forEach(function (x, k) {
      box.appendChild(h('button', { class: x.id === P.id ? 'on' : '', onclick: function () { if (x.id !== P.id) { switchCopy(x, false); } } },
        ['Ström ' + (k + 1), h('small', { text: x.label })]));
    });
  }
  function nextCopy(auto) {
    var cs = P.copies || [], i = cs.map(function (x) { return x.id; }).indexOf(P.id), tried = P.meta.tried || [];
    for (var k = 1; k <= cs.length; k++) {
      var n = cs[(i + k + cs.length) % cs.length];
      if (n.id === P.id || (auto && (tried.indexOf(n.id) >= 0 || n.drm))) { continue; }
      switchCopy(n, auto);
      return true;
    }
    return false;
  }
  function switchCopy(n, auto, why) {
    var m = {}, k;
    for (k in P.meta) { if (Object.prototype.hasOwnProperty.call(P.meta, k)) { m[k] = P.meta[k]; } }
    m.family = P.family; m.tried = auto ? (P.meta.tried || []) : [];
    m.chosen = !auto;                 // picked by hand: played even if its list is said to be down
    if (!auto) { m.detour = false; }  // (a detour round a list that is down isn't remembered as the copy to start with)
    metaStash[n.id] = m;
    toast(why || (auto ? 'Strömmen fungerar inte – provar ' + n.label : 'Ström: ' + n.label), 2500);
    location.replace('#/spela/' + n.id);
  }
  /* The TV unpacks MPEG-TS in script, far slower than the stream plays (24 s for each 12 s piece of a 1080p
     channel: the picture stopped again and again). So it asks this PC for the pieces as MP4, which it passes
     straight to its decoder (app/iptv.py, "MP4 pieces"). */
  /* Given up for the one title that gave no picture as MP4, not for all of them: a copy the list refused (it gave
     nothing at all) left every film after it as MPEG-TS, which the TV unpacked slower than it played. */
  var noMp4 = null, mp4Ok = null;  // (mp4Ok: the title that has played as MP4. A stop later on isn't the format's fault: as MPEG-TS a 4K channel took the TV 39 s a piece)
  function forTv(url) {
    if (!IS_TV && /^\/iptv\/v\//.test(url || '')) { return url + '?soon=1'; }  // (each piece as it is being made)
    if (!IS_TV || noMp4 === P.id || !/^\/iptv\//.test(url || '')) { return url; }
    window.TV_MP4 = 'mp4';  // (goes into the TV's report)
    /* (2: the first pieces in parts, a quarter of a second in the first. The TV shows nothing of a piece before it has all of
       it, and a channel's are 10 s, 5 to 9 MB: 2 to 4 s over its Wi-Fi) */
    return url + (url.indexOf('?') < 0 ? '?' : '&') + 'mp4=1';  // (NOT 2 before the real TV has shown it: 22 Dec two channels of two gave no picture in parts, 13 and 36 s)
  }
  function dropMp4(why) {  // MP4 pieces that gave no picture at all: this title as it is
    if (!IS_TV || noMp4 === P.id || mp4Ok === P.id || !/[?&]mp4=\d/.test(P.url || '') || (video.videoWidth > 0 && video.currentTime > 0)) { return false; }
    noMp4 = P.id; window.TV_MP4 = 'no mp4: ' + String(why || '').slice(0, 40);  // (goes into the TV's report)
    P.url = P.url.replace(/[?&]mp4=\d(&at=[\d.]+)?/, '');
    P.fails = 0; reconnect(why);
    return true;
  }
  function watchStream(id) {  // a stream that stands still for 20 s (not paused, not waiting for English) is given up
    var last = video.currentTime, moved = 0, still = 0, tick = Date.now(), blind = 0;
    function onTime() {
      if (P.id !== id) { video.removeEventListener('timeupdate', onTime); return; }
      if (video.currentTime === last) { return; }
      last = video.currentTime; still = 0;
      if (moved === 39 && /[?&]mp4=\d/.test(P.url || '')) { mp4Ok = id; }
      if (++moved === 40 && P.family && !P.meta.match && !P.meta.detour) {  // about 10 s of picture: this copy works, so start with it next time (a match's other channels show something else tomorrow)
        var p = iptvPicks(); if (P.family === id) { delete p[id]; } else { p[P.family] = id; } store('iptvPick', p);
      }
    }
    video.addEventListener('timeupdate', onTime);
    P.timers.push(setInterval(function () {
      var now = Date.now(), gap = now - tick; tick = now;
      if (P.id !== id) { return; }
      // Only time that was watched counts: not while hidden, paused, waiting for the English, or when the
      // browser held back this timer (a background page).
      // (The TV is never a background page: a late timer there is a busy TV, and the picture standing still counts.)
      if (document.hidden || !$('pMsg').classList.contains('hidden') || (gap > 4000 && !IS_TV) || (P.en && P.en.held) || (video.paused && ready(3))) { still = 0; return; }
      if (video.currentTime === last) { still += Math.min(gap, 2000); } else { last = video.currentTime; still = 0; if (blind >= 0) { blind = video.videoWidth > 0 ? -1 : blind + 1; } }
      if (blind >= 8 && P.live && !/radio/i.test(P.meta.group || '')) {  // sound without a picture, for 8 s
        blind = -1;
        if (!nextCopy(true)) { toast('Kanalen sänder bara ljud just nu', 4000); }
        return;
      }
      if (still > 20000) { still = 0; if (!dropMp4('stod still')) { takenAsk(function (away) { if (away) { reconnectNow('servern svarar inte'); } else if (!nextCopy(true)) { reconnectNow('stod still'); } }); } }  // (no other copy: this one again. One stood still for over an hour)
    }, 1000));
    watchRepeats(id);
  }
  /* A list can send the same seconds twice, again and again: the picture jumps back, and nothing in the stream tells.
     The server hears it in the pieces (app/iptv_repeats.py), usually before they are shown, and names another copy.
     A copy left for this and then chosen again by hand is left alone for three hours. */
  var jumpy = {};
  function watchRepeats(id) {
    var asking = false;
    P.timers.push(setInterval(function () {
      if (P.id !== id || asking || document.hidden || video.paused || (P.copies || []).length < 2 || Date.now() - (jumpy[id] || 0) < 3 * 3600000) { return; }
      asking = true;
      api('/api/iptv/repeats/' + encodeURIComponent(id) + '?tried=' + encodeURIComponent((P.meta.tried || []).join(',')), { once: true }).then(function (r) {
        asking = false;
        if (P.id !== id || !P.open || !r.to) { return; }
        jumpy[id] = Date.now();
        switchCopy(r.to, true, 'Strömmen hoppar bakåt – byter till ' + r.to.label);
      }).catch(function () { asking = false; });
    }, 8000));
  }
  $('pAlt').onclick = function (e) { e.stopPropagation(); nextCopy(false); };
  /* Its list has one connection, and another screen is playing from it (`what`): playing here ends that there. */
  /* A list has one connection. When another screen took it ("Spela här" there), the server answers this one's
     pieces with 409. Trying again would only cut the other screen off, and then that one this one, on and on:
     so the player asks who has the list, and if it is another screen it begins anew: with the other list's copy
     when there is one, or with the question "Listan används på en annan skärm". */
  var takenThen = {}, takenAsking = {}, takenAt = {};
  function takenAsk(no) {
    var id = P.id;
    if (!/^(iptv|vod)-/.test(id || '')) { if (no) { no(); } return; }
    if (no) { takenThen[id] = no; }
    if (takenAsking[id]) { return; }
    takenAsking[id] = true;
    // (No answer at all: this PC's server is away, being started again. `then` is told, so a channel waits for it
    // and goes on as it was, where before it moved to another copy of itself and remembered that one.)
    fetchIn('/api/iptv/taken/' + encodeURIComponent(id), null, 4000).then(function (r) { return r.ok ? r.json() : {}; }).catch(function () { return { away: true }; }).then(function (t) {
      var then = takenThen[id];
      delete takenThen[id]; delete takenAsking[id];
      if (P.id !== id || !P.open) { return; }
      if (!t.taken) { if (then) { then(!!t.away); } return; }
      var meta = P.meta || {}, again = Date.now() - (takenAt[id] || 0) < 30000;
      takenAt[id] = Date.now();
      function anew(sure) {  // (without telling the server "stopped": that word could come after the new start, and end it)
        meta.sure = sure; meta.tried = [];
        stopPlayback(true); P.open = false;
        metaStash[id] = meta;
        openPlayer(id);
      }
      if (!again) { anew(false); return; }
      // Begun anew a moment ago and told the same again: the question, here and now, and not a third beginning.
      if (P.hls) { try { P.hls.destroy(); } catch (e) {} P.hls = null; }
      clearTimeout(P.retryTimer);
      askBusy(t.by || 'något annat', function () {
        wait('Startar…');
        if (/^vod-/.test(id)) { anew(true); return; }  // (asked for with "force": the server gives it the list)
        fetchIn('/api/iptv/take/' + encodeURIComponent(id), { method: 'POST' }, 4000).catch(function () {}).then(function () { if (P.id === id && P.open) { anew(true); } });
      });
    });
  }
  function insteadWhy(c) {  // why another copy of the channel is shown than the one pressed
    return c.same ? 'Spelas redan på en annan skärm – visar ' : c.taken ? 'Listan används på en annan skärm – visar '
      : c.elsewhere ? 'Listan används någon annanstans – visar ' : 'Spellistan svarar inte – visar ';
  }
  /* A channel's list is in use where this server doesn't see it (429): the other list's copy when there is one, or it
     is said as it is. (A film's: openVod.) */
  function listFull(id) {
    if (P.hls) { try { P.hls.destroy(); } catch (e) {} P.hls = null; }
    clearTimeout(P.retryTimer);
    message('Listan används redan någon annanstans, och den tillåter bara en skärm i taget. Kanalen går att se när den är ledig.<div class="btns"><button class="btn btn-play" id="msgRetry">Försök igen</button><button class="btn btn-ghost" id="msgBack">Tillbaka</button></div>');
    $('msgRetry').onclick = function () {
      $('pMsg').classList.add('hidden'); wait('Startar…');
      fetchIn('/api/iptv/take/' + encodeURIComponent(id), { method: 'POST' }, 4000).catch(function () {}).then(function () {
        if (P.id !== id || !P.open) { return; }
        var meta = P.meta || {};
        meta.tried = []; stopPlayback(true); P.open = false; metaStash[id] = meta;
        openPlayer(id);
      });
    };
    $('msgBack').onclick = function () { history.back(); };
  }
  function channelFull() {
    var id = P.id, meta = P.meta || {};
    if (P.hls) { try { P.hls.destroy(); } catch (e) {} P.hls = null; }
    api('/api/iptv/channel/' + encodeURIComponent(id), { once: true }).catch(function () { return {}; }).then(function (c) {
      if (P.id !== id || !P.open) { return; }
      var other = c.instead && !meta.chosen && (meta.tried || []).indexOf(c.instead) < 0 && (c.copies || []).filter(function (x) { return x.id === c.instead; })[0];
      if (other) { meta.detour = true; switchCopy(other, true, insteadWhy(c) + other.label); } else { listFull(id); }
    });
  }
  function askBusy(what, yes) {
    message('Listan används på en annan skärm (' + escapeHtml(what) + '). Spelar du här avbryts det som spelas där.'
      + '<div class="btns"><button class="btn btn-ghost" id="msgBack">Tillbaka</button><button class="btn btn-play" id="msgHere">Spela här</button></div>');
    $('msgHere').onclick = function () { $('pMsg').classList.add('hidden'); yes(); };
    $('msgBack').onclick = function () { history.back(); };
    try { if (IS_TV) { tvFocus($('msgBack')); } else { $('msgBack').focus(); } } catch (e) {}
  }
  function openVod(id, meta, sure) {  // a film or an episode from an IPTV list: made playable on this PC
    // ("Spela här" is asked once: asked again seconds later, it would take the list from whatever was started since.)
    var early = !sure && !P.vodAgain && atOnce(id);
    var asked = api('/api/iptv/vod/' + id + '?at=' + Math.max(0, resumeAt()) + (sure ? '&force=1' : ''), sure ? { once: true } : undefined);  // the server begins the pieces from there at once
    if (early) { startStream(forTv('/iptv/v/' + id + '/index.m3u8'), { subtitleReferences: [] }); }
    asked.then(function (v) {
      if (P.id !== id) { return; }
      if (early && (v.busy || v.instead || v.full)) { early = false; letGo(); }
      if (v.busy) { askBusy(v.busy, function () { wait('Startar…'); openVod(id, meta, true); }); return; }
      if (v.full) {
        message('Listan används redan någon annanstans, och den tillåter bara en skärm i taget. Filmen går att spela när den är ledig.<div class="btns"><button class="btn btn-play" id="msgRetry">Försök igen</button><button class="btn btn-ghost" id="msgBack">Tillbaka</button></div>');
        $('msgRetry').onclick = function () { $('pMsg').classList.add('hidden'); wait('Startar…'); openVod(id, meta, true); };
        $('msgBack').onclick = function () { history.back(); };
        return;
      }
      if (v.instead) {  // its list isn't answering: the same film or episode from the other list
        carryProgress(id, v.instead); metaStash[v.instead] = meta;
        try { sessionStorage.setItem('sg.meta.' + v.instead, JSON.stringify(meta || {})); } catch (e) {}
        location.replace('#/spela/' + v.instead); return;
      }
      if (!meta.show) { meta.show = v.show; meta.title = v.is_series ? v.title : v.show; meta.img = v.img; }
      if (v.is_series) { meta.sn = v.season; meta.en = v.episode; }
      $('pShow').textContent = meta.show || v.show; $('pEp').textContent = v.is_series ? v.title : (v.year || '');
      if (!early) { startStream(forTv(v.stream), { subtitleReferences: [] }); }
    }).catch(function (e) { if (P.id === id && P.open) { message('Kunde inte öppna filmen (' + e.message + ').'); } });
  }
  /* A film that has given nothing at all: its list may refuse this copy ("403", the server notes it). Asked once
     more, the server then names another copy of the film (api_play: "instead"), which is opened in its place. */
  function vodAgain() {
    if (!/^vod-/.test(P.id || '') || video.currentTime > 0 || P.vodAgain) { return false; }
    P.vodAgain = true;
    if (P.hls) { try { P.hls.destroy(); } catch (e) {} P.hls = null; }
    wait('Provar en annan version…');
    openVod(P.id, P.meta);
    return true;
  }
  function zap(d) {  // the next or previous channel in the list it was opened from
    var ids = zapIds || [];
    if (!zapIds) { try { ids = zapIds = listOf(JSON.parse(sessionStorage.getItem('sg.iptvList'))); } catch (e) {} }
    var i = ids.indexOf(P.family || P.id);
    if (!P.iptv || ids.length < 2) { return; }
    var id = ids[((i < 0 ? 0 : i + d) % ids.length + ids.length) % ids.length];
    var c = IPTV.data && IPTV.data.channels.filter(function (x) { return x.id === id; })[0];
    var open = iptvPicks()[id] || id;
    metaStash[open] = c ? { live: true, iptv: true, show: c.name, title: c.now ? c.now.title : '', img: c.logo, family: id } : { live: true, iptv: true, family: id };
    var rec = iptvRecent().filter(function (x) { return x !== id; }); rec.unshift(id); store('iptvRecent', rec.slice(0, 30));
    toast(c ? (c.num != null ? c.num + '  ' : '') + c.name : 'Byter kanal…', 1500);
    location.replace('#/spela/' + open);
  }
  $('pChPrev').onclick = function (e) { e.stopPropagation(); zap(-1); };
  $('pChNext').onclick = function (e) { e.stopPropagation(); zap(1); };
  function resumeAt() {  // where playback starts: -1 is the beginning
    return (!P.live && !P.meta.fromStart && goesOn(P.id, progressOf(P.id))) || -1;
  }
  // The TV fetches the video library (hls.js, 0.6 MB) when something is first played, not at every start.
  var hlsWait = null;
  function needHls() {
    if (window.Hls || !window.LG_HLS) { return Promise.resolve(); }
    if (!hlsWait) {
      var load = function (src) {
        return new Promise(function (ok) {
          var s = document.createElement('script');
          s.src = src; s.onload = s.onerror = function () { ok(); };
          document.head.appendChild(s);
        });
      };
      /* core-js first (what hls.js uses that the TV's browser lacks). It puts a JSON reader of its own in place of
         the browser's, which read 11 KB in 251 ms on the TV where the browser's own takes 2 ms: the browser's is kept. */
      var json = [JSON.parse, JSON.stringify];
      hlsWait = (window.LG_CORE ? load(window.LG_CORE) : Promise.resolve()).then(function () {
        JSON.parse = json[0]; JSON.stringify = json[1];
        return load(window.LG_HLS);
      });
    }
    return hlsWait;
  }
  /* ...or already while a page that plays has been still for a moment (a programme's page is read before Spela is
     pressed): compiling it held the first picture back ~1.5 s on the simulated TV, and no key waits for it then. */
  if (IS_TV && window.LG_HLS) {
    var warmT = setInterval(function () {
      if (window.Hls || hlsWait) { clearInterval(warmT); return; }
      if (P.open || document.hidden || Date.now() - lastKeyAt < 1500) { return; }
      if (/^#\/(titel|iptv\/film|iptv\/serie|direkt|kanaler$)/.test(location.hash)) { needHls(); }
    }, 500);
  }
  /* The TV says how a start went (its report, static/lg/remote.js): ms from opening the player to the stream's
     address being known, its list of pieces read, the first piece fetched, put in the buffer, and the picture moving. */
  function startMark(name) {
    if (!IS_TV || !P.t0) { return; }
    var s = window.TV_START = window.TV_START || {};
    if (s[name] == null) { s[name] = Date.now() - P.t0; }
  }
  video.addEventListener('timeupdate', function () { if (IS_TV && P.open && video.currentTime > 0) { startMark('pic'); } });
  [['loadedmetadata', 'meta'], ['loadeddata', 'data'], ['playing', 'play']].forEach(function (x) {  // (which part of it is the TV's own decoder)
    video.addEventListener(x[0], function () { if (P.open) { startMark(x[1]); } });
  });
  function startStream(url, j) {
    startMark('addr');
    P.url = url; P.fails = 0; P.refused = false; P.mediaRetry = 0; P.offline = false; P.at = 0;
    function go() {
      attach(url, resumeAt());
      setupTracks(j);
      if (!P.iptv) { watchStill(P.id); }  // (a channel has its own watcher, which moves to another copy)
    }
    if (window.Hls || !window.LG_HLS) { go(); return; }
    var id = P.id;
    needHls().then(function () { if (P.open && P.id === id && P.url === url) { go(); } });
  }
  function attach(url, start) {
    if (window.Hls && window.Hls.isSupported()) {
      /* The TV: the library's worker is given the functions its old browser lacks (app/lgtv.py: hls_worker), so
         unpacking the video leaves the page's own thread, where it stopped everything for seconds at a time and a
         1080p channel never caught up. If the worker fails all the same, the library goes on without one, and that
         is remembered until the files change. */
      /* Only for the lists' streams: SVT Play's come as video and audio apart, in pieces made for playing (CMAF),
         which the page passes on as they are in a few ms. A worker for each costs more than that: each compiles the
         library (0.9 MB) on its own, and the TV did both at once, 8 s before the first picture. */
      var wk = IS_TV ? window.LG_HLS_WORKER || '' : '', heavy = P.iptv || /^vod-/.test(P.id || '');
      /* MP4 pieces too: without it the real TV gave no picture at all on 22 Dec (with parts, mp4=2); with it, and whole
         pieces, it always has. The simulated TV gains 2.3 s without it: to be tried on the real one first. */
      var useWk = !IS_TV || (heavy && !!wk && store('tvWorkerBad') !== wk);
      var conf = { enableWorker: useWk, maxBufferLength: 40, startPosition: start, liveSyncDurationCount: P.live ? 5 : 3, progressive: heavy && !IS_TV,
                   renderTextTracksNatively: true, startFragPrefetch: !IS_TV };  // (the first piece is asked for at once, not when the video element is ready for it. Not on the TV, nor atOnce: 22 Dec its first piece was refused, mediaSourceRequiresReset, and the picture took 13 s)
      if (IS_TV && useWk) { conf.workerPath = wk; }
      if (!heavy && !P.live) {  // SVT's programmes: begin at once in the quality the connection gave last time, and not with a piece fetched only to time it
        conf.testBandwidth = false;
        conf.abrEwmaDefaultEstimate = Math.max(1500000, Math.min(5000000, 0.7 * (numberOf('bw', 0) || 4000000)));
      }
      if (IS_TV) {
        /* Parts of the library that nothing played here uses (adverts put in between, copy protection, reports to
           a CDN, other servers to move to, dropped-frame counting, captions inside the picture data): each is set up
           at every start, and the captions one builds tens of thousands of small objects at the first piece. */
        conf.interstitialsController = conf.emeController = conf.cmcdController = conf.contentSteeringController = conf.fpsController = undefined;
        conf.enableCEA708Captions = false; conf.enableIMSC1 = false; conf.enableEmsgMetadataCues = false; conf.enableID3MetadataCues = false; conf.enableDateRangeMetadataCues = false;
        /* The TV has little memory, and closes the app ("restarting to free memory") when the video kept ahead
           and behind grows: an IPTV channel is 0.7–1 MB a second, and the library's own limits (60 MB ahead, and
           everything already seen kept) are made for computers. So: little ahead, and what was seen is let go. */
        /* ("progressive" is off there too: it gains nothing without fetch streams, and with it the library copies
           every piece with Uint8Array.slice, which the TV's browser doesn't have: core-js then copies 8 MB byte by
           byte in script, 2–5 s a piece, and the original stays behind as waste in the worker, 8 MB every 12 s.
           That is what filled the memory.) */
        conf.backBufferLength = P.live ? 8 : 20;
        conf.maxBufferLength = P.iptv || /^vod-/.test(P.id) ? 16 : 30;
        conf.maxMaxBufferLength = conf.maxBufferLength + 8;
        conf.maxBufferSize = (P.iptv || /^vod-/.test(P.id) ? 12 : 24) * 1000 * 1000;
      }
      if (IS_TV) { window.TV_HLS = useWk ? 'worker' : !heavy ? 'no worker (SVT)' : /[?&]mp4=\d/.test(url) ? 'no worker (mp4)' : wk ? 'no worker: it failed before' : 'no worker'; }
      var tn = Date.now();
      var hls = P.hls = new window.Hls(conf);
      spent('hls new', tn);
      hls.on(window.Hls.Events.ERROR, function (ev, d) {
        if (IS_TV && d.event === 'demuxerWorker') {
          store('tvWorkerBad', wk);
          window.TV_HLS = 'worker failed: ' + String(d.error && d.error.message || d.error).slice(0, 140);
        }
        if (P.hls === hls && d.response && d.response.code === 409) {  // (see takenAsk)
          takenAsk(d.fatal ? function () { reconnectNow(d.details); } : null); return;
        }
        /* A channel its list refuses outright, before anything of it has played (this PC passes the list's own
           answer on as a 502): asking again and again changes nothing, and a TV sat a third of a minute on
           "Återansluter…". Another copy of the channel is tried, once each, and then it is said as it is. */
        if (P.hls === hls && P.iptv && d.response && d.response.code === 502 && /^(manifest|level)Load/.test(d.details || '') && !(video.currentTime > 0) && !P.refused) {
          P.refused = true;
          takenAsk(function (away) {
            if (P.hls !== hls) { return; }
            if (away) { P.refused = false; reconnectNow(d.details); return; }
            if (nextCopy(true)) { return; }
            try { hls.destroy(); } catch (e9) {}
            P.hls = null;
            message('Kanalen sänder inte just nu.<div class="btns"><button class="btn btn-play" id="msgRetry">Försök igen</button><button class="btn btn-ghost" id="msgBack">Tillbaka</button></div>');
            $('msgRetry').onclick = function () { $('pMsg').classList.add('hidden'); P.fails = 0; P.refused = false; P.meta.tried = []; reconnect(); };
            $('msgBack').onclick = function () { history.back(); };
          });
          return;
        }
        if (P.hls === hls && P.iptv && d.type === 'networkError' && d.response && d.response.code === 429) { channelFull(); return; }
        // Its list is in use in another home: the server is asked for the other list's copy, or it is said (openVod).
        if (P.hls === hls && d.type === 'networkError' && d.response && d.response.code === 429 && /^vod-/.test(P.id || '')) {
          hls.destroy(); P.hls = null;
          openVod(P.id, P.meta);
          return;
        }
        // A film whose copy its list won't give: the server says so at once (502), and another version is opened then,
        // not after the player's own tries of the same piece.
        if (P.hls === hls && d.type === 'networkError' && d.response && d.response.code === 502 && /^vod-/.test(P.id || '') && vodAgain()) { return; }
        if (P.hls === hls && d.type === 'networkError' && d.response && d.response.code === 410 && /^vod-/.test(P.id || '')) {  // refused time after time: said, not tried for minutes
          if (video.currentTime > 1) { P.at = video.currentTime; }
          hls.destroy(); P.hls = null;
          message('Listans server lämnar inte ut filen.<div class="btns"><button class="btn btn-play" id="msgRetry">Försök igen</button><button class="btn btn-ghost" id="msgBack">Tillbaka</button></div>');
          $('msgRetry').onclick = function () { $('pMsg').classList.add('hidden'); P.fails = 0; reconnect(); };
          $('msgBack').onclick = function () { history.back(); };
          return;
        }
        if (!d.fatal || P.hls !== hls) { return; }
        if (P.refused) { return; }
        if (d.type === 'networkError' && d.response && d.response.code >= 500 && vodAgain()) { return; }  // (a copy its list won't give)
        if (P.drm && /key/i.test(d.details)) { return drmMessage(); }
        if (d.type === 'mediaError' && P.mediaRetry < 2) {  // the decoder choked: hls.js can usually carry on, once with the sound swapped
          if (++P.mediaRetry === 2) { hls.swapAudioCodec(); }
          hls.recoverMediaError(); return;
        }
        if (d.type === 'networkError' && !P.fails) { P.fails = 1; hls.startLoad(); return; }  // a blip: go on loading, keeping what's buffered
        // (a list that refuses the channel says nothing about MP4 pieces: they are kept for the next channel)
        if (!(d.response && d.response.code >= 400) && dropMp4(d.details)) { return; }
        takenAsk(function (away) {
          if (P.hls !== hls) { return; }
          if (!away && P.iptv && nextCopy(true)) { return; }  // a channel: another copy of it
          reconnectNow(d.details);
        });
      });
      hls.on(window.Hls.Events.FRAG_BUFFERED, function () { if (P.hls === hls && P.fails) { P.fails = 0; wait(''); } });
      if (IS_TV) {
        /* The TV: when the library works out how fast the connection is, it counts the time it spends unpacking
           each piece as if it were download time. On the TV's processor that is most of a second for every piece,
           so a fast connection looked like a slow one, and a film sank from 1080p to 540p and stayed there. Only
           the download is counted here. What the last piece took goes into the TV's report (static/lg/remote.js):
           quality level, kB, ms to download, to unpack and to put in the buffer, the speed believed in kbit/s. */
        var unpack = 0;
        window.TV_FRAG = null;
        hls.on(window.Hls.Events.FRAG_PARSED, function (ev, d) {
          var st = d && d.frag && d.frag.stats;
          if (!st || d.frag.type !== 'main' || d.frag.sn === 'initSegment' || !st.loading.end) { return; }
          unpack = Math.round(st.parsing.end - st.loading.end);
          // (not for a locked film: unlocking is real work for the TV, and a quality it can't unlock in time must give way to a lower one)
          if (st.parsing.end > st.loading.end && !P.drm) { st.parsing.end = st.loading.end; }
        });
        hls.on(window.Hls.Events.LEVEL_LOADED, function () { startMark('list'); });
        hls.on(window.Hls.Events.FRAG_LOADED, function (ev, d) { if (d && d.frag && d.frag.sn !== 'initSegment') { startMark('piece'); } });
        hls.on(window.Hls.Events.FRAG_BUFFERED, function (ev, d) {
          var st = d && d.stats;
          if (!st || !d.frag || d.frag.type !== 'main' || d.frag.sn === 'initSegment') { return; }
          startMark('fed');
          window.TV_FRAG = [d.frag.level, Math.round(st.loaded / 1024), Math.round(st.loading.end - st.loading.start), unpack,
                            Math.round(st.buffering.end - st.buffering.start), Math.round(hls.bandwidthEstimate / 1000)];
        });
      }
      if (conf.progressive) {
        /* A piece is put in the buffer as it arrives, but the library goes to where playback starts only when the whole
           piece is there: 1.2 s after there was something to show, for a channel's 12 s pieces. So it is done here. */
        var jump = function () {
          var at = hls.startPosition, b = video.buffered;
          if (P.hls !== hls || video.currentTime > 0) { hls.off(window.Hls.Events.BUFFER_APPENDED, jump); return; }
          if (!(at > 0) || !b.length || b.start(0) - at > 0.5) { return; }
          at = Math.max(at, b.start(0));
          if (b.end(0) > at + 0.25) { hls.off(window.Hls.Events.BUFFER_APPENDED, jump); video.currentTime = at; }
        };
        hls.on(window.Hls.Events.BUFFER_APPENDED, jump);
      }
      hls.on(window.Hls.Events.MANIFEST_PARSED, function () {
        hls.subtitleDisplay = false;
        if (P.live) { liveSwedishTracks(); }
        safePlay();
      });
      hls.on(window.Hls.Events.SUBTITLE_TRACKS_UPDATED, function () { if (P.live) { liveSwedishTracks(); } });
      tn = Date.now();
      hls.loadSource(url);
      hls.attachMedia(video);
      spent('hls attach', tn);
    } else {  // Safari's own player (older iPhones)
      video.src = url;
      if (start > 0) { video.addEventListener('loadedmetadata', function once() { video.currentTime = start; video.removeEventListener('loadedmetadata', once); }); }
      safePlay();
    }
  }
  /* The stream broke off: the Wi-Fi dropped, SVT's servers or this PC's (restarting) didn't answer. Start it
     again where it was, after 1, 2, 4, 8 then every 10 s, for about two minutes; offline, when the
     connection is back. Then say so, with a button to try again. */
  function reconnect(why) { takenAsk(function () { reconnectNow(why); }); }
  function reconnectNow(why) {
    var id = P.id;
    if (video.currentTime > 1 && (P.hls || video.getAttribute('src'))) { P.at = video.currentTime; }  // (0 once the stream is let go)
    var at = P.live ? -1 : P.at || resumeAt();
    P.fails = (P.fails || 0) + 1;
    if (P.fails > 14) {
      if (P.hls) { try { P.hls.destroy(); } catch (e) {} P.hls = null; }
      message('Videon kunde inte spelas' + (why ? ' (' + why + ')' : '') + '.<div class="btns"><button class="btn btn-play" id="msgRetry">Försök igen</button><button class="btn btn-ghost" id="msgBack">Tillbaka</button></div>');
      $('msgRetry').onclick = function () { $('pMsg').classList.add('hidden'); P.fails = 0; reconnect(); };
      $('msgBack').onclick = function () { history.back(); };
      return;
    }
    if (P.hls) { try { P.hls.destroy(); } catch (e) {} P.hls = null; }
    wait(navigator.onLine === false ? 'Ingen internetanslutning…' : 'Återansluter…');
    clearTimeout(P.retryTimer);
    P.offline = navigator.onLine === false;
    if (P.offline) { return; }  // the 'online' event starts it
    // (the pieces in parts are the ones where it goes on)
    if (/^vod-/.test(id) && P.url) { at = at > 0 ? Math.floor(at / 6) * 6 : at; P.url = P.url.replace(/([?&]at=)[\d.]+/, '$1' + Math.max(0, at)); }
    P.retryTimer = setTimeout(function () {
      if (P.id !== id || !P.open) { return; }
      if (navigator.onLine === false) { P.offline = true; wait('Ingen internetanslutning…'); return; }
      if (!window.Hls || !window.Hls.isSupported()) { video.removeAttribute('src'); try { video.load(); } catch (e) {} }
      attach(P.url, at);
    }, P.fails <= 1 ? 300 : Math.min(10000, 1000 * Math.pow(2, P.fails - 2)));
  }
  video.addEventListener('error', function () {  // Safari's own player gives up without hls.js's events
    if (P.open && !P.hls && video.getAttribute('src')) { reconnect('kod ' + (video.error && video.error.code)); }
  });
  /* A film's file can lack a stretch (one lacked ten minutes): the server finds it while it is still ahead, and the
     player jumps over it as it gets there. */
  function askGap(id) {
    if (P.gapAsk) { return; }
    P.gapAsk = true;
    api('/api/iptv/vod/' + encodeURIComponent(id) + '/gap?t=' + video.currentTime.toFixed(2), { once: true }).then(function (g) {
      if (P.id === id) { P.gapAsk = false; P.gap = g.from === undefined ? null : g; overGap(); }
    }).catch(function () { if (P.id === id) { P.gapAsk = false; } });
  }
  function overGap() {  // true while the film stands in a gap whose end isn't known yet
    var g = P.gap, t = video.currentTime;
    if (!g || t < g.from - 0.4 || (g.to && t >= g.to)) { return false; }
    if (!g.to) { return t > g.from - 0.1; }
    P.gap = null;
    toast('Filmen saknar ' + fmt(g.to - t) + ' här. Hoppar vidare.', 5000);
    wait(''); video.currentTime = g.to; if (!video.paused) { safePlay(); }
    return false;
  }
  video.addEventListener('timeupdate', function () { if (P.gap) { overGap(); } });
  function watchStill(id) {  // a picture that stands still for 30 s while it should play: start the stream again
    var last = -1, still = 0, tick = Date.now();
    var film = /^vod-/.test(id), asked = 0;
    P.gapAsk = false; P.gap = null;
    P.timers.push(setInterval(function () {
      var now = Date.now(), gap = now - tick; tick = now;
      if (P.id !== id) { return; }
      if (film && !video.paused && now - asked > (still > 500 || (P.gap && !P.gap.to) ? 1000 : 15000)) { asked = now; askGap(id); }
      if (film && overGap()) { wait('Filmen saknar en bit här. Letar upp fortsättningen…'); still = 0; return; }  // (not started again meanwhile)
      if (document.hidden || gap > 4000 || (P.en && P.en.held) || video.paused || P.retryTimer && P.fails || !$('pMsg').classList.contains('hidden')) { still = 0; last = video.currentTime; return; }
      if (video.currentTime !== last) { last = video.currentTime; still = 0; if (!atEnd()) { P.over = null; } return; }
      if (atEnd()) { if ((still += gap) > 3000) { still = 0; finished(); } return; }
      if ((still += gap) > 30000) { still = 0; if (!vodAgain() && !dropMp4('stod still')) { reconnect('stod still'); } }
    }, 1000));
  }
  function safePlay() {
    var pr = video.play();
    if (pr && pr.catch) {
      pr.catch(function (e) {
        if (e && e.name === 'NotAllowedError' && window.SG.onRefused) { window.SG.onRefused(); }
        if (P.en && P.en.held) { return; }  // paused on purpose, to wait for the English: keep saying so
        wait(''); playerEl.classList.remove('playing'); wake();
      });
    }
  }
  function drmMessage() {
    var here = 'https://www.svtplay.se/video/' + encodeURIComponent(P.id);
    message('Det här programmet är kopieringsskyddat, och SVT:s nyckelserver lämnade inte ut nyckeln just nu.<br>Prova igen om en stund, eller se det på SVT Play.' +
            '<div class="btns"><button class="btn btn-play" id="msgRetry">Försök igen</button><a class="btn btn-ghost" href="' + here + '" target="_blank" rel="noopener">Öppna på svtplay.se</a><button class="btn btn-ghost" id="msgBack">Tillbaka</button></div>');
    $('msgRetry').onclick = function () { location.reload(); };
    $('msgBack').onclick = function () { history.back(); };
  }
  function message(html) { wait(''); $('pMsg').innerHTML = html; $('pMsg').classList.remove('hidden'); playerEl.classList.remove('idle'); }
  function wait(text) {
    $('pWait').classList.toggle('hidden', !text);
    playerEl.classList.toggle('waiting', !!text);
    $('pWaitText').textContent = text || '';
  }

  /* later: the player is being closed. Taking the library apart cost the TV up to 0.56 s, all of it before the page
     it goes back to was drawn: now the picture stops at once, the page is drawn, and the rest is done after. (Something
     opened meanwhile is left alone: the library lets go of the video only while it still has its own source.) */
  function stopPlayback(quiet, later) {
    var ts = Date.now();  // (the TV takes 0.3 s over this when changing channel: which part, its report says)
    saveNow(); spent('stop save', ts);
    if (P.hls && !/^(iptv|vod)-/.test(P.id || '') && video.currentTime > 5) { store('bw', Math.round(P.hls.bandwidthEstimate) || null); }
    // Tell the server at once, so the film's encoder or the channel's transcriber lets go of the IPTV
    // connection and the GPU for whatever is opened next (it would otherwise wait a minute or more).
    if (P.id && navigator.sendBeacon && !quiet) {
      if (/^vod-/.test(P.id)) { navigator.sendBeacon('/api/iptv/vod/' + encodeURIComponent(P.id) + '/stop'); }
      else if (P.live) { navigator.sendBeacon('/api/live/' + encodeURIComponent(P.id) + '/leave'); }
    }
    P.timers.forEach(clearInterval); P.timers = [];
    clearTimeout(P.nextTimer); P.nextTimer = null;
    ts = Date.now(); stopEnglish(); spent('stop english', ts);
    ts = Date.now();
    if (later) {
      var old = P.hls; P.hls = null;
      video.pause();
      var ended = false, end = function () {
        if (ended) { return; }
        ended = true;
        var tl = Date.now();
        if (old) { try { old.destroy(); } catch (e) {} }
        if (!P.open) { video.removeAttribute('src'); try { video.load(); } catch (e2) {} }
        spent('stop after', tl);
      };
      (window.requestAnimationFrame || function (f) { setTimeout(f, 16); })(function () { setTimeout(end, 0); });  // (after the page is drawn)
      setTimeout(end, 700);  // (a hidden page is never drawn: a channel left there went on reading its list, and cut off the film opened next)
    } else {
      if (P.hls) { try { P.hls.destroy(); } catch (e) {} P.hls = null; }
      spent('stop hls', ts); ts = Date.now();
      video.pause(); video.removeAttribute('src'); try { video.load(); } catch (e2) {}
      spent('stop video', ts);
    }
    clearTimeout(P.retryTimer); P.retryTimer = null; P.fails = 0; P.refused = false; P.mediaRetry = 0; P.offline = false; P.url = null;
  }
  if (!(playerEl.requestFullscreen || playerEl.webkitRequestFullscreen)) { $('pFull').classList.add('hidden'); }
  /* A phone's lock screen, a headset's buttons and a keyboard's media keys: what is playing, and play, pause,
     10 s back and on, the next channel or episode. (Not on the TV: its browser has none of this.) */
  var MS = !IS_TV && navigator.mediaSession && window.MediaMetadata ? navigator.mediaSession : null;
  function msShow() {
    if (!MS) { return; }
    try {
      if (!P.open) { MS.metadata = null; return; }
      var img = P.meta && P.meta.img;
      MS.metadata = new window.MediaMetadata({ title: $('pShow').textContent || BRAND, artist: $('pEp').textContent || '', album: BRAND,
        artwork: img ? [{ src: new window.URL(img, location.href).href }] : [] });
    } catch (e) {}
  }
  function msAct(name, fn) { try { MS.setActionHandler(name, fn); } catch (e) {} }  // (an action a browser doesn't know of throws)
  if (MS) {
    msAct('play', function () { if (P.open && video.paused) { togglePlay(); } });
    msAct('pause', function () { if (P.open && !video.paused) { togglePlay(); } });
    msAct('seekbackward', function () { if (P.open) { skip(-10); } });
    msAct('seekforward', function () { if (P.open) { skip(10); } });
    msAct('previoustrack', function () { if (P.open && P.iptv) { zap(-1); } });
    msAct('nexttrack', function () { if (P.open && P.iptv) { zap(1); } else if (P.open && P.meta && P.meta.next) { goNext(); } });
    if (window.MutationObserver) { new window.MutationObserver(msShow).observe($('pTitle'), { childList: true, subtree: true, characterData: true }); }
  }
  function closePlayer() {
    stopPlayback(false, true);
    pushNow();  // (where it was left: to the other devices)
    P.open = false; P.id = null;
    msShow();
    playerEl.classList.add('hidden'); playerEl.setAttribute('aria-hidden', 'true');
    $('pMenu').classList.add('hidden');
    document.body.style.overflow = '';
    document.body.classList.remove('watching');
    if (!window.FS_KEEP) { fsExit(); }  // (asked for from the phone: it stays for the next film, the browser wouldn't give it again)
    if (P.from && document.body.contains(P.from)) { try { P.from.focus({ preventScroll: true }); } catch (e) {} }
    P.from = null;
    var c = cache[curKey];
    if (c && c.node._onShow) { c.node._onShow(); }
  }
  function leave() { if (/^#\/spela/.test(location.hash)) { history.back(); } else { closePlayer(); } }

  function saveNow() {
    if (!P.id || P.live || !isFinite(video.duration) || !video.duration || video.currentTime < 5) { return; }
    var m = P.meta, d = video.duration, t = video.currentTime;
    /* The same place again is no news. Written every 5 s with a new time, a paused TV's old place wrote over what
       the phone had watched since. */
    if (P.theirs && video.paused) { return; }
    P.theirs = false;
    if (P.savedId === P.id && Math.abs(t - P.savedT) < 0.5) { return; }
    P.savedId = P.id; P.savedT = t;
    saveProgress(P.id, { t: t, d: d, at: Date.now(), done: t > d - Math.min(90, d * 0.05), title: m.title, show: m.show, sub: m.sub,
                         img: m.img, path: m.path, showPath: m.showPath, sn: m.sn, en: m.en, next: m.next });
  }

  /* ---------------- controls */
  function wake() {
    playerEl.classList.remove('idle');
    clearTimeout(P.idleTimer);
    P.idleTimer = setTimeout(function () {
      if (!video.paused && $('pMenu').classList.contains('hidden') && !P.dragging) { playerEl.classList.add('idle'); }
    }, 3200);
  }
  // Touch: a tap while the controls are hidden only brings them back (nothing else can). A mouse click always pauses.
  playerEl.addEventListener('pointerdown', function (e) { P.wasIdle = e.pointerType === 'touch' && playerEl.classList.contains('idle'); }, true);
  playerEl.addEventListener('mousemove', wake);
  playerEl.addEventListener('mousedown', wake);
  function togglePlay() {
    // Play pressed while waiting for Whisper: the viewer would rather watch now, so don't wait again for a minute.
    if (video.paused) { if (P.en && P.en.held) { P.en.held = false; P.en.noHoldUntil = Date.now() + 60000; wait(''); } safePlay(); } else { video.pause(); }
    wake();
  }
  function skip(d) {
    if (P.live) {
      var s = video.seekable;
      if (s.length) { video.currentTime = Math.min(s.end(s.length - 1) - 2, Math.max(s.start(0), video.currentTime + d)); }
    } else { video.currentTime = Math.max(0, Math.min((video.duration || 0) - 1, video.currentTime + d)); }
    wake();
  }
  video.addEventListener('click', function () { if (P.wasIdle) { P.wasIdle = false; return; } if (!$('pMenu').classList.contains('hidden')) { $('pMenu').classList.add('hidden'); return; } togglePlay(); });
  video.addEventListener('dblclick', toggleFull);
  $('pBig').onclick = togglePlay; $('pPlay').onclick = togglePlay;
  $('pRew').onclick = function () { skip(-10); }; $('pFwd').onclick = function () { skip(10); };
  $('pBack').onclick = leave;
  $('pFull').onclick = toggleFull;
  function toggleFull() {
    if (fsEl()) { fsExit(); } else { fsEnter(document.documentElement); }
  }
  /* The sound, where there is a pointer (a computer): a phone and a TV have buttons of their own for it. */
  var volBtn = null, volBar = null;
  function volShow() {
    var off = video.muted || video.volume === 0;
    volBtn.innerHTML = off ? ICON.muted : ICON.sound;
    volBtn.title = off ? 'Ljud på (M)' : 'Ljud av (M)';
    volBar.value = String(off ? 0 : video.volume);
  }
  function setVol(v) {
    v = Math.max(0, Math.min(1, Math.round(v * 20) / 20));
    video.volume = v; video.muted = v === 0;
    if (v > 0) { store('vol', v); }  // (the loudness chosen last, for the next film too)
    volShow(); wake();
  }
  function toggleMute() {
    if (video.muted || video.volume === 0) { video.muted = false; if (video.volume === 0) { video.volume = Math.min(1, Math.max(0, numberOf('vol', 0))) || 0.5; } }
    else { video.muted = true; }
    volShow(); wake();
  }
  if (CAN_HOVER) {
    volBtn = h('button', { id: 'pMute', class: 'icon', onclick: toggleMute });
    volBar = h('input', { id: 'pVol', type: 'range', min: '0', max: '1', step: '0.05', 'aria-label': 'Volym' });
    volBar.oninput = function () { setVol(parseFloat(volBar.value)); };
    volBar.onchange = function () { volBar.blur(); };  // (the arrow keys go on skipping 10 s, not moving this)
    $('pBar').insertBefore(volBar, $('pTime')); $('pBar').insertBefore(volBtn, volBar);
    var vol0 = store('vol');
    if (typeof vol0 === 'number' && vol0 > 0 && vol0 <= 1) { video.volume = vol0; }
    volShow();
  }
  video.addEventListener('playing', function () { wait(P.en && P.en.held ? $('pWaitText').textContent : ''); playerEl.classList.add('playing'); setIcons(); wake(); });
  video.addEventListener('pause', function () { playerEl.classList.remove('playing'); setIcons(); wake(); if (P.open && P.savedId === P.id) { handOver(); } });
  video.addEventListener('waiting', function () { if (!(P.en && P.en.held)) { wait('Laddar…'); } });
  video.addEventListener('canplay', function () { if (!(P.en && P.en.held) && $('pWaitText').textContent === 'Laddar…') { wait(''); } });
  video.addEventListener('ended', finished);
  /* The programme is over. The TV's browser doesn't always say so (no 'ended', and it doesn't pause): there the
     picture standing still at the end says it (watchStill), or the stream was started again and again for ever. */
  function atEnd() { return !P.live && (video.ended || (isFinite(video.duration) && video.duration > 60 && video.currentTime > video.duration - 4)); }
  function finished() {
    if (P.over === P.id) { return; }
    P.over = P.id;
    saveNow();
    if (P.meta && P.meta.next) { countdownNext(); }
    else if (IS_TV) { wake(); try { video.pause(); } catch (e) {} }  // (stops there, with the buttons shown: Back leaves)
  }
  function setIcons() {
    var d = video.paused ? ICON.playPath : ICON.pause;
    $('pPlayIcon').setAttribute('d', d); $('pBigIcon').setAttribute('d', ICON.playPath);
  }

  function range() {
    if (P.live) {
      var s = video.seekable;
      return s.length ? [s.start(0), s.end(s.length - 1)] : [0, video.currentTime || 1];
    }
    return [0, video.duration || 0];
  }
  function updateBar() {
    if (!P.open) { return; }
    var r = range(), span = Math.max(1, r[1] - r[0]), t = video.currentTime, pct = Math.max(0, Math.min(100, 100 * (t - r[0]) / span));
    if (!P.dragging) { $('pDone').style.width = pct + '%'; $('pKnob').style.left = pct + '%'; }
    var b = video.buffered, end = 0, i;
    for (i = 0; i < b.length; i++) { if (b.start(i) <= t + 1) { end = Math.max(end, b.end(i)); } }
    $('pBuf').style.width = Math.max(0, Math.min(100, 100 * (end - r[0]) / span)) + '%';
    if (P.live) {
      var behind = r[1] - t;
      $('pLive').textContent = behind > 45 ? '● ' + fmt(behind) + ' efter direkt' : '● DIREKT';
    } else {
      $('pTime').textContent = fmt(t) + ' / ' + fmt(video.duration);
      if (P.meta.next && video.duration && t > video.duration - 45) { showNext(); }
    }
    if (Date.now() - P.saveAt > 5000) { P.saveAt = Date.now(); saveNow(); }
  }
  setInterval(updateBar, 250);

  var seekEl = $('pSeek');
  function seekPos(e) {
    var rect = seekEl.getBoundingClientRect(), x = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width)), r = range();
    return { x: x, t: r[0] + x * (r[1] - r[0]) };
  }
  seekEl.addEventListener('mousemove', function (e) {
    var p = seekPos(e), ht = $('pHoverTime');
    ht.classList.remove('hidden'); ht.style.left = (p.x * 100) + '%';
    ht.textContent = P.live ? '−' + fmt(range()[1] - p.t) : fmt(p.t);
  });
  seekEl.addEventListener('mouseleave', function () { $('pHoverTime').classList.add('hidden'); });
  seekEl.addEventListener('mousedown', function (e) {
    P.dragging = true;
    function move(ev) { var p = seekPos(ev); $('pDone').style.width = p.x * 100 + '%'; $('pKnob').style.left = p.x * 100 + '%'; }
    function up(ev) {
      document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up);
      P.dragging = false; video.currentTime = seekPos(ev).t; wake();
    }
    move(e);
    document.addEventListener('mousemove', move); document.addEventListener('mouseup', up);
  });

  function showNext() {
    var b = $('pNext');
    if (!b.classList.contains('hidden')) { return; }
    b.textContent = 'Nästa avsnitt ›'; b.classList.remove('hidden');
  }
  function countdownNext() {
    var n = 8, b = $('pNext');
    if (/^vod-/.test(P.meta.next.video || '')) { warmVod(P.meta.next.video); }  // ready when the countdown ends
    else { prepEnglish(P.meta.next.video, P.meta.next); }
    b.classList.remove('hidden'); playerEl.classList.remove('idle');
    (function tick() {
      b.textContent = 'Nästa avsnitt om ' + n + ' s ›';
      if (n-- <= 0) { return goNext(); }
      P.nextTimer = setTimeout(tick, 1000);
    })();
  }
  function goNext() {
    var n = P.meta.next;
    if (!n) { return; }
    clearTimeout(P.nextTimer);
    n.show = n.show || P.meta.show; n.showPath = n.showPath || P.meta.showPath;
    metaStash[n.video] = n;
    try { sessionStorage.setItem('sg.meta.' + n.video, JSON.stringify(n)); } catch (e) {}
    history.replaceState(null, '', '#/spela/' + n.video);
    openPlayer(n.video);
  }
  $('pNext').onclick = goNext;

  document.addEventListener('keydown', function (e) {
    if (!P.open) {
      if (e.key === '/' && document.activeElement !== $('searchInput')) { e.preventDefault(); $('searchInput').focus(); }
      return;
    }
    var k = e.key;
    if (k === ' ' || k === 'k' || k === 'Enter' && e.target === document.body) { e.preventDefault(); togglePlay(); }
    else if (k === 'ArrowLeft' || k === 'j') { e.preventDefault(); skip(-10); }
    else if (k === 'ArrowRight' || k === 'l') { e.preventDefault(); skip(10); }
    else if (k === 'f') { toggleFull(); }
    else if (k === 'c') { cycleTrack(); }
    else if (k === 'm' && volBtn) { toggleMute(); }
    else if (volBtn && (k === 'ArrowUp' || k === 'ArrowDown') && e.target !== volBar) { e.preventDefault(); setVol((video.muted ? 0 : video.volume) + (k === 'ArrowUp' ? 0.1 : -0.1)); }
    else if (k === 's' && P.iptv) { nextCopy(false); }
    else if (k === 'Escape' || k === 'Backspace' || k === 'GoBack' || k === 'BrowserBack') {
      if (!$('pMenu').classList.contains('hidden')) { $('pMenu').classList.add('hidden'); }
      else if (!fsEl()) { e.preventDefault(); leave(); }
    }
    else if (k === 'MediaPlayPause') { togglePlay(); }
    // (On the TV, channel up is the next channel in the list, the higher number, as the user asked: the remote
    //  sends Page Up, key code 33, for it. On a computer Page Up is the channel above.)
    else if (P.iptv && (k === 'PageUp' || k === 'ChannelUp' || k === 'MediaTrackPrevious')) { e.preventDefault(); zap(IS_TV && k === 'PageUp' ? 1 : -1); }
    else if (P.iptv && (k === 'PageDown' || k === 'ChannelDown' || k === 'MediaTrackNext')) { e.preventDefault(); zap(IS_TV && k === 'PageDown' ? -1 : 1); }
    else { wake(); }
  });

  /* ---------------- subtitle tracks */
  // track: { key: 'en'|'sv'|'off', label, note, cues: [{s,e,t}], url?, hlsIndex? }
  function setupTracks(j) {
    P.tracks = [{ key: 'en', label: 'Engelska', note: 'hämtas…', cues: [] }];
    if (!P.live) {
      (j.subtitleReferences || []).forEach(function (r) {
        if (!r.url || !/^sv/.test(r.language || 'sv') || !/vtt/i.test(r.format || r.url)) { return; }
        var sdh = /sdh|hörsel|allt tal/i.test((r.type || '') + ' ' + (r.label || ''));
        P.tracks.push({ key: 'sv', label: r.label || (sdh ? 'Svenska (allt tal)' : 'Svenska'), url: r.url, cues: null });
      });
      // No Swedish from SVT (an IPTV film, or a programme without text): the server finds or makes it when it is wanted.
      if (P.tracks.length < 2) { P.tracks.push({ key: 'sv', label: 'Svenska', note: '', cues: [], site: true }); }
    } else if (P.iptv) { P.tracks.push({ key: 'sv', label: 'Svenska', note: '', cues: [], made: true }); }  // (what is said, written down in Swedish)
    // The language chosen last is the one wanted everywhere: Swedish where there is any, else English.
    var want = store('subs') || 'en', pick = 0;
    P.svWant = P.byHand = false;
    if (want === 'off') { pick = -1; }
    else { P.tracks.forEach(function (t, i) { if (t.key === want && pick === 0 && want !== 'en' && !t.site) { pick = i; } }); }
    selectTrack(pick, true);
    startEnglish();
    if (want === 'sv' && pick === 0) { wantSwedish(); }
    P.timers.push(setInterval(renderSubs, 150));
  }
  function liveSwedishTracks() {  // the stream's own text: SVT's Swedish, or an IPTV channel's subtitles and captions
    var hl = P.hls; if (!hl) { return; }
    var chosen = P.cur >= 0 ? P.tracks[P.cur] : null;
    P.tracks = P.tracks.filter(function (t) { return t.hlsIndex === undefined && !t.tt; });
    (hl.subtitleTracks || []).forEach(function (t, i) {
      P.tracks.push(P.iptv ? { key: 'ch', label: (t.name || t.lang || 'Text') + ' (kanalens)', hlsIndex: i } : { key: 'sv', label: t.name || 'Svenska', hlsIndex: i });
    });
    if (P.iptv) {
      [].forEach.call(video.textTracks, function (tt) {
        if (tt.kind === 'captions') { P.tracks.push({ key: 'ch', label: (tt.label || 'CC') + ' (kanalens)', tt: tt }); }
      });
    }
    if (chosen && P.tracks.indexOf(chosen) < 0) {  // rebuilt: keep the same track chosen
      P.cur = P.tracks.findIndex(function (t) { return t.label === chosen.label; });
      if (P.cur >= 0) { selectTrack(P.cur, true); return; }
    }
    var want = store('subs');
    if ((want === 'sv' || want === 'ch') && !P.byHand && (P.cur <= 0 || P.tracks[P.cur].made)) {
      var k = P.tracks.findIndex(function (t) { return t.key === want && !t.made; });
      // (Swedish wanted, on a channel with text of its own: its Swedish, if it has any)
      if (k < 0 && want === 'sv') { k = P.tracks.findIndex(function (t) { return t.key === 'ch' && /^(sv|swe)|svensk/i.test(t.label); }); }
      if (k > 0) { selectTrack(k, true); return; }
    }
    menuTracks();
  }
  video.textTracks.addEventListener('addtrack', function (e) { if (P.iptv && e.track && e.track.kind === 'captions') { liveSwedishTracks(); } });
  function readText(t, n) {  // (asked again when it doesn't come: one lost answer left the programme without text)
    t.cues = [];
    fetch(t.url).then(function (r) { if (!r.ok) { throw new Error('HTTP ' + r.status); } return r.text(); }).then(function (txt) { t.cues = parseVtt(txt); P.subsLast = null; }).catch(function () {
      if (n > 5) { t.cues = null; return; }  // (chosen again: asked again)
      setTimeout(function () { if (P.open && P.tracks.indexOf(t) >= 0) { readText(t, n + 1); } else { t.cues = null; } }, 1500 * n);
    });
  }
  function selectTrack(i, quiet) {
    var t = i >= 0 ? P.tracks[i] : null;
    if (!quiet) { P.byHand = true; }
    if (t && t.site && !t.ready) {  // not found yet: remembered and looked for, and English stays until it is there
      if (!quiet) { store('subs', 'sv'); }
      wantSwedish();
      if (!quiet) { toast(t.state === 'nothing' ? 'Ingen svensk text hittades – engelska visas' : 'Svensk text söks – engelska visas så länge', 2500); }
      if (P.cur !== 0) { selectTrack(0, true); } else { menuTracks(); }
      return;
    }
    if (!quiet) { P.svWant = false; }
    P.cur = i;
    if (!quiet) { store('subs', t ? t.key : 'off'); }
    if (P.hls) { try { P.hls.subtitleTrack = t && t.hlsIndex !== undefined ? t.hlsIndex : -1; P.hls.subtitleDisplay = false; } catch (e) {} }
    [].forEach.call(video.textTracks, function (tt) { if (tt.kind === 'captions') { tt.mode = t && t.tt === tt ? 'hidden' : 'disabled'; } });
    if (t && t.url && !t.cues) {
      readText(t, 1);
    }
    if (P.en) {
      P.en.selected = !!(t && (t.key === 'en' || t.made)); P.en.svShown = !!(t && t.site);
      if (P.en.made !== !!(t && t.made)) {  // a live channel's other language: its lines come from the start again
        P.en.made = !!(t && t.made); P.en.version = ''; P.en.covered = []; P.en.source = null; P.en.graceUntil = Date.now() + 30000; P.en.turn++;
        if (P.live && P.en.again) { P.en.again(); }
      }
    }
    P.subsLast = null;
    if (t && t.site) { wantSwedish(); }  // (more of its lines may come)
    menuTracks();
  }
  /* Swedish for what has none from SVT: from the film's own file, a subtitle site, or made on the server (main.py,
     swedish_for). English is shown until there are lines. The position is sent along: what is watched is made first. */
  function wantSwedish() {
    var en = P.en, t = P.tracks.filter(function (x) { return x.site; })[0];
    if (!en || !t) { return; }
    P.svWant = !t.ready;
    if (en.svOn || (t.ready && en.svFinal)) { return; }
    en.svOn = true;
    var gen = en.gen, have = t.ready ? t.have : '';
    t.state = '';
    function note(n) { if (n !== t.note) { t.note = n; if (!$('pMenu').classList.contains('hidden')) { menuTracks(); } } }
    function poll() {
      if (en.gen !== gen) { return; }
      if (!P.svWant && !en.svShown) { en.svOn = false; return; }  // (another text was chosen: asked again when this one is)
      if (!en.jobId) { en.svTimer = setTimeout(poll, 500); return; }
      var pos = (P.svWant || en.svShown) && ready(2) && !seekingNow() ? '&pos=' + video.currentTime.toFixed(1) : '';
      api('/api/jobs/' + en.jobId + '/swedish?have=' + encodeURIComponent(have) + pos).then(function (d) {
        if (en.gen !== gen) { return; }
        t.state = d.state;
        if (d.cues) { t.cues = d.cues; have = t.have = d.version; t.ready = true; P.subsLast = null; }
        else if (!d.has && t.ready) {  // (a file that turned out not to fit: English until there is another)
          t.ready = false; t.cues = []; have = '';
          if (P.tracks[P.cur] === t) { P.svWant = true; selectTrack(0, true); }
        }
        en.svFinal = !!d.final; en.svOwn = !!d.own;
        note(t.ready ? d.made === 'heard' ? 'Whisper, direkt' : d.made ? 'översatt från engelska' : SUB_SITES[d.source] || '' : d.state === 'checking' ? 'jämförs med talet…' : d.final ? 'hittades inte' : 'hämtas…');
        if (t.ready && P.svWant) {
          P.svWant = false;
          var k = P.tracks.indexOf(t);
          if (k >= 0 && P.cur === 0) { selectTrack(k, true); }
        }
        if (!d.has && d.final) { en.svOn = false; if (P.svWant) { P.svWant = false; menuTracks(); } return; }  // (asked again by choosing it)
        if (!d.final) { en.svTimer = setTimeout(poll, !t.ready ? 1500 : d.made || d.own ? 3000 : 10000); }
      }).catch(function () { if (en.gen === gen) { en.svTimer = setTimeout(poll, 5000); } });
    }
    if (!t.ready) { note('hämtas…'); }
    poll();
  }
  var SUB_SITES = { opensubtitles: 'OpenSubtitles', subdl: 'SubDL', subsource: 'SubSource', film: 'filmens egen', svt: 'SVT' };
  function cycleTrack() {
    var n = P.tracks.length + 1, i = ((P.cur + 1 + 1) % n + n) % n - 1;
    selectTrack(i);
    var t = i >= 0 ? P.tracks[i] : null;
    toast('Textning: ' + (t ? t.label : 'av'), 1500);
  }
  function parseVtt(txt) {
    var out = [], blocks = txt.replace(/\r/g, '').split(/\n\n+/), m;
    blocks.forEach(function (b) {
      var lines = b.split('\n'), i;
      for (i = 0; i < lines.length; i++) {
        if ((m = /(\d+:)?(\d+):(\d+)[.,](\d+)\s+-->\s+(\d+:)?(\d+):(\d+)[.,](\d+)/.exec(lines[i]))) {
          var s = (m[1] ? +m[1].slice(0, -1) * 3600 : 0) + +m[2] * 60 + +m[3] + +m[4] / 1000;
          var e = (m[5] ? +m[5].slice(0, -1) * 3600 : 0) + +m[6] * 60 + +m[7] + +m[8] / 1000;
          var text = lines.slice(i + 1).join('\n').replace(/<[^>]+>/g, '').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').trim();
          if (text) { out.push({ s: s, e: e, t: text }); }
          break;
        }
      }
    });
    return out;
  }
  function renderSubs() {
    var t = P.cur >= 0 ? P.tracks[P.cur] : null, lines = [], now = video.currentTime, i, c, k;
    // The browser never draws the stream's own text itself (an old TV did, under ours: Swedish with English over it).
    for (k = 0; k < video.textTracks.length; k++) { if (video.textTracks[k].mode === 'showing') { video.textTracks[k].mode = 'hidden'; } }
    if (t && t.tt) {
      for (i = 0; t.tt.activeCues && i < t.tt.activeCues.length; i++) { lines.push(t.tt.activeCues[i].text.replace(/<[^>]+>/g, '')); }
    } else if (t && t.hlsIndex !== undefined) {
      // Chosen before hls.js made the text track (e.g. when opening): switch it on now that it exists.
      var want = P.hls && P.hls.subtitleTracks && P.hls.subtitleTracks[t.hlsIndex];
      for (k = 0; want && k < video.textTracks.length; k++) {
        if (video.textTracks[k].kind === 'subtitles' && video.textTracks[k].label === want.name && video.textTracks[k].mode === 'disabled') { video.textTracks[k].mode = 'hidden'; }
      }
      for (k = 0; k < video.textTracks.length; k++) {
        var tt = video.textTracks[k];
        if (tt.kind !== 'captions' && tt.mode !== 'disabled' && tt.activeCues) { for (i = 0; i < tt.activeCues.length; i++) { lines.push(tt.activeCues[i].text.replace(/<[^>]+>/g, '')); } }
      }
    } else if (t && t.cues) {
      var shift = t.key === 'en' || t.made ? P.en && P.en.base || 0 : P.en && P.en.user || 0;  // (the remote's −0,5 / +0,5 s moves Swedish text too)
      for (i = 0; i < t.cues.length; i++) {
        c = t.cues[i];
        if (c.s + shift > now) { break; }
        if (c.e + shift > now) { lines.push(c.t); }
      }
    }
    var txt = lines.join('\n').replace(/​/g, '');
    if (txt === P.subsLast) { return; }
    P.subsLast = txt;
    var box = $('subs');
    box.innerHTML = '';
    txt.split('\n').forEach(function (line, n) {
      if (!line.trim()) { return; }
      if (box.children.length) { box.appendChild(h('br')); }
      box.appendChild(h('span', { text: line.trim() }));
    });
  }
  function menuTracks() {  // (Swedish that is waited for is marked as chosen: a press that only showed English still marked looked dead)
    var box = $('pTracks'), at = [].indexOf.call(box.children, document.activeElement);
    box.innerHTML = '';
    P.tracks.forEach(function (t, i) {
      box.appendChild(h('button', { class: (P.svWant ? t.site : i === P.cur) ? 'on' : '', onclick: function () { selectTrack(i); } }, [t.label, t.note ? h('small', { text: t.note }) : null]));
    });
    box.appendChild(h('button', { class: P.cur < 0 ? 'on' : '', onclick: function () { selectTrack(-1); } }, ['Av']));
    if (P.en && P.en.jobId && CAN_HOVER) {  // with a mouse: a computer, where the comparison is readable
      box.appendChild(h('a', { class: 'menu-link', href: '#/granska/' + P.en.jobId, text: 'Granska texterna →' }));
    }
    if (at >= 0 && box.children[at]) { if (window.TV_FOCUS) { window.TV_FOCUS(box.children[at]); } else { box.children[at].focus(); } }  // (the remote's marker stays where it was)
  }
  $('pSubsBtn').onclick = function (e) { e.stopPropagation(); menuTracks(); $('pMenu').classList.toggle('hidden'); wake(); };
  $('pMenu').addEventListener('mousemove', function (e) { e.stopPropagation(); playerEl.classList.remove('idle'); });
  function applySubSize() {
    var s = wordOf('subsize', 'm');
    playerEl.classList.remove('sub-s', 'sub-l');
    if (s !== 'm') { playerEl.classList.add('sub-' + s); }
    [].forEach.call($('pSizes').children, function (b) { b.classList.toggle('on', b.getAttribute('data-size') === s); });
  }
  $('pSizes').addEventListener('click', function (e) { var s = e.target.getAttribute('data-size'); if (s) { store('subsize', s); applySubSize(); } });
  function shiftEnglish(d) {
    if (!P.en) { return; }
    P.en.user = Math.round(((P.en.user || 0) + d) * 10) / 10;
    P.en.base = P.en.user - (P.live ? P.en.clock || 0 : 0);
    $('pShift').textContent = (P.en.user > 0 ? '+' : '') + P.en.user.toFixed(1).replace('.', ',') + ' s';
    store('subShift', P.en.user);
    P.subsLast = null;
  }
  $('pEarlier').onclick = function () { shiftEnglish(-0.5); };
  $('pLater').onclick = function () { shiftEnglish(0.5); };

  /* ---------------- English: OpenSubtitles / Whisper via this PC */
  if (IS_TV) {  // for the TV's reports: [held, readyState, seeking, s since the server last answered, position sent, clock known, s of English ahead]
    window.TV_EN = function () {
      var en = P.en, t = video.currentTime, k, i, ahead = -1;
      if (!en) { return null; }
      k = P.live ? (en.clock === null ? NaN : en.clock) : 0;
      for (i = 0; i < (en.covered || []).length; i++) { if (en.covered[i][0] - k <= t + 1 && en.covered[i][1] - k > t) { ahead = Math.round(en.covered[i][1] - k - t); } }
      return [en.held ? 1 : 0, video.readyState, video.seeking ? 1 : 0, en.polled ? Math.round((Date.now() - en.polled) / 1000) : -1, en.steered ? 1 : 0, en.clock === null ? 0 : 1, ahead];
    };
  }
  /* The TV's video element says "seeking, nothing ready" (readyState 1) even while the picture plays. There a
     position counts once the picture has a size and the time has left 0. */
  function ready(n) { return video.readyState >= n || (IS_TV && video.videoWidth > 0 && video.currentTime > 0); }
  function seekingNow() { return video.seeking && !IS_TV; }
  function stopEnglish() { if (P.en) { P.en.gen = -1; clearTimeout(P.en.timer); clearTimeout(P.en.svTimer); } P.en = null; }
  function startEnglish() {
    stopEnglish();
    // The first seconds play without waiting for Whisper (live: the first 30 s): the picture comes first, the text catches up.
    // (The shift last chosen on this device stays: a TV that shows its picture late shows every text early by as much.
    //  The LG TV did: lines measured on the PC within 0.3 s of the speech came 1.5 s early there, so it starts at that.)
    var kept = store('subShift');
    kept = kept === null ? (IS_TV ? 1.5 : 0) : +kept || 0;
    var en = P.en = { gen: Math.random(), t0: Date.now(), version: '', source: null, covered: [], complete: false, held: false, user: kept, base: P.live ? 0 : kept, clock: null,
                      graceTo: P.live ? 0 : Math.max(0, resumeAt()) + 8, graceUntil: P.live ? Date.now() + 30000 : 0,
                      selected: P.cur >= 0 && (P.tracks[P.cur].key === 'en' || !!P.tracks[P.cur].made), made: P.cur >= 0 && !!P.tracks[P.cur].made, turn: 0, job: null, status: 'pending' };
    $('pShift').textContent = (kept > 0 ? '+' : '') + kept.toFixed(1).replace('.', ',') + ' s';
    var english = P.tracks[0], gen = en.gen;
    if (P.live) {
      en.path = '/api/live/' + P.id + '/cues';
      en.again = function () { clearTimeout(en.timer); en.t0 = Date.now(); poll(); };
      poll();
    } else {
      ask(0);
    }
    function ask(n) {
      var m = P.meta, pos = video.currentTime > 1 ? video.currentTime : Math.max(0, resumeAt());
      api('/api/queue', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: m.path ? SITE + m.path : '', svt_id: P.id, title: m.show || m.title || '', season: m.sn || null, episode: m.en || null,
                               position: pos }) })
        .then(function (job) {
          if (en.gen !== gen) { return; }
          if (!m.img && job.thumbnail) { m.img = job.thumbnail; }  // opened by a link: "Fortsätt titta" still gets a picture
          en.jobId = job.id; en.version = '';
          en.path = '/api/jobs/' + job.id + '/cues'; poll();
        })
        .catch(function () {
          if (en.gen !== gen) { return; }
          english.note = 'servern svarar inte – försöker igen'; if (!$('pMenu').classList.contains('hidden')) { menuTracks(); }
          en.timer = setTimeout(function () { ask(n + 1); }, Math.min(15000, 2000 * (n + 1)));
        });
    }
    function liveClock() {
      try { if (P.hls && P.hls.playingDate) { return P.hls.playingDate.getTime() / 1000 - video.currentTime; } } catch (e) {}
      return null;
    }
    function poll() {
      if (en.gen !== gen) { return; }
      var pos = video.currentTime, made = en.made, turn = en.turn, track = made ? P.tracks.filter(function (t) { return t.made; })[0] || english : english;
      if (P.live) {
        var c = ready(2) ? liveClock() : null;
        if (c !== null && (en.clock === null || Math.abs(c - en.clock) > 0.25)) { en.clock = c; en.base = en.user - c; P.subsLast = null; }
        pos = en.clock === null ? NaN : pos + en.clock;
      }
      // (Swedish from a site, still being placed by ear, or waited for: the server must hear along as for English)
      // (While the picture is held to wait for the English, the position is sent whatever state the video is in:
      //  the server follows a channel only while it is told where the viewer is, and without that the wait never ends.)
      // (Swedish that needs no English, the film's own or heard: then only Swedish is made, see wantSwedish.)
      var steer = ((en.selected && !(P.svWant && en.svOwn)) || (en.svShown && !en.svFinal && !en.svOwn)) && isFinite(pos) && (en.held || (ready(2) && !seekingNow())), lost = false;
      en.steered = steer;
      api(en.path + '?have=' + encodeURIComponent(en.version) + (made ? '&to=sv' : '') + (steer ? '&pos=' + pos.toFixed(1) : '')).then(function (d) {
        if (en.gen !== gen || en.turn !== turn) { return; }
        if (made && d.no_model) {  // another language is spoken, and this server can't put it into Swedish
          track.note = 'går inte för det språk som talas';
          selectTrack(0, true);
          toast('Kanalen talar inte svenska, och kan inte översättas till svenska här – engelska visas', 4000);
          return;
        }
        en.polled = Date.now();
        en.source = d.source; en.status = d.status; en.covered = d.covered || []; en.complete = !!d.complete; en.error = d.error || null;
        if (P.live && d.real && d.real.programme && P.meta.show) { $('pEp').textContent = d.real.programme; }  // keeps up when the programme changes
        if (d.cues) { track.cues = d.cues; en.version = d.version; P.subsLast = null; }
        var note = d.status === 'error' ? 'fel på servern' : d.source === 'opensubtitles' ? 'OpenSubtitles' : d.source === 'subdl' ? 'SubDL' : d.source === 'subsource' ? 'SubSource' : d.source === 'translated' ? 'SVT:s text, översatt'
          : d.source === 'whisper' ? 'Whisper, direkt' : d.status === 'ready' ? 'hittades inte' : 'hämtas…';
        if (note !== track.note) { track.note = note; if (!$('pMenu').classList.contains('hidden')) { menuTracks(); } }
      }).catch(function (e) {
        if (e && e.status === 404 && !P.live) { lost = true; }  // the server restarted without it: ask again
      }).then(function () {  // often while nothing has come yet: it is usually there within a second
        var quick = !(track.cues && track.cues.length) && Date.now() - en.t0 < 20000;
        if (en.gen !== gen || en.turn !== turn) { return; }
        if (lost) { en.timer = setTimeout(function () { ask(0); }, 1000); } else { en.timer = setTimeout(poll, quick ? 350 : 1500); }
      });
    }
  }
  // Whisper runs ahead of playback; after a jump (or at the start), wait a moment rather than play without text.
  function covered(t, ahead) {
    var en = P.en;
    if (en.complete) { return true; }
    var k = P.live ? (en.clock === null ? NaN : en.clock) : 0, d = isFinite(video.duration) ? video.duration : 0, i, a, b;
    for (i = 0; i < en.covered.length; i++) {
      a = en.covered[i][0] - k; b = en.covered[i][1] - k;
      if (a - 0.5 <= t && (t + ahead <= b || (d && b >= d - 2))) { return true; }
    }
    return false;
  }
  // Live: the start of English text later than `t` that the stream still has, as a video time.
  function firstCoveredAfter(t) {
    var en = P.en, s = video.seekable, best = null, i, a, b;
    if (en.clock === null || !s.length) { return null; }
    for (i = 0; i < en.covered.length; i++) {
      a = en.covered[i][0] - en.clock + 0.3; b = en.covered[i][1] - en.clock;
      if (a > t + 0.5 && b - a > 3 && a < s.end(s.length - 1) - 1 && (best === null || a < best)) { best = a; }
    }
    return best;
  }
  setInterval(function () {
    var en = P.en;
    if (!P.open || !en) { return; }
    function release() { en.held = false; wait(''); safePlay(); }
    // (Live: where the picture is on the broadcast's clock has to be known first. Without it nothing counts as covered and
    //  the server isn't told where to listen: holding the picture then only stops it. The TV learns the clock late.)
    if (!en.selected || en.source !== 'whisper' || en.status === 'error' || en.error || (P.live && en.clock === null)) { if (en.held) { release(); } return; }
    var t = video.currentTime, now = Date.now();
    // (A live picture is held for its lines only while it starts. Stopped in the middle of a programme it is a
    //  hiccup, and worse than a line that comes late or not at all.)
    var may = !P.live || now - en.t0 < 30000;
    if (may && !video.paused && !covered(t, 1) && !(en.noHoldUntil > now) && !(t < en.graceTo) && !(now < en.graceUntil)) { en.held = true; en.heldAt = now; video.pause(); wait(en.made ? 'Hämtar svensk text…' : 'Översätter till engelska…'); }
    else if (en.held && covered(t, 6)) { release(); }
    else if (en.held) {
      var ahead = P.live ? firstCoveredAfter(t) : null;
      if (ahead !== null) { video.currentTime = ahead; }  // live: the English starts later than the picture, so go there
      else if (now - en.heldAt > (P.live ? 12000 : 45000)) { en.noHoldUntil = now + (P.live ? 180000 : 60000); release(); }  // never freeze the picture for long, least of all a live one
    }
  }, 250);

  /* What link.js (from one screen to the next) needs of this. */
  window.SG = {
    P: P, video: video, CAN_HOVER: CAN_HOVER, h: h, img: img, fmt: fmt, store: store, toast: toast, progressOf: progressOf, saveProgress: saveProgress,
    togglePlay: togglePlay, skip: skip, goNext: goNext, zap: zap, selectTrack: selectTrack, setVol: function (v) { if (volBtn) { setVol(v); } }, leave: leave, openHere: openHere, saveNow: saveNow, goesOn: goesOn,
    zapList: function () { return zapIds; }, fsEl: fsEl, fsExit: fsExit,
    subSize: function (s) { if (/^[sml]$/.test(s || '')) { store('subsize', s); applySubSize(); } return wordOf('subsize', 'm'); },
    shiftSubs: shiftEnglish,
    channels: function (ids) {  // what channel up and down go through, from the phone's list
      zapFrom = null; zapIds = ids.filter(function (x) { return typeof x === 'string'; });
      try { sessionStorage.setItem('sg.iptvList', JSON.stringify(zapIds)); } catch (e) {}
    }
  };

  /* ================================================================ start */
  route(false);
})();

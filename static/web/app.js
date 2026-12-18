/* sven play – web app.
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
  function img(ref, w, kind) {
    if (typeof ref === 'string') { return ref; }  // a whole address (e.g. from the server)
    return ref ? 'https://www.svtstatic.se/image/' + (kind || 'wide') + '/' + w + '/' + ref[0] + '/' + ref[1] : '';
  }
  function picture(ref, w, kind, alt, fallback) {  // fallback: a second address to try when the first doesn't load
    // On the TV the row pictures wait (data-src) until remote.js sees them near the screen: it has no lazy loading.
    var later = IS_TV && w < 1280;
    var i = h('img', { alt: alt || '', loading: w >= 1280 ? 'eager' : 'lazy', decoding: 'async', src: later ? null : img(ref, w, kind), 'data-src': later ? img(ref, w, kind) : null });
    i.addEventListener('load', function () { i.classList.add('ok'); });
    i.addEventListener('error', function () { if (fallback) { i.src = img(fallback, w, kind); fallback = null; } else { i.remove(); } });
    return i;
  }
  function api(path, opts) {
    var early = !opts && window.EARLY && window.EARLY[path];  // asked by index.html before this file arrived
    if (early) { delete window.EARLY[path]; }
    var read = !opts || !opts.method || opts.method === 'GET', tries = 0;
    function once() {
      var f = early || fetchIn(path, opts, read ? 20000 : 45000); early = null;
      return f.then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (j) {
          if (!r.ok) { var e = new Error(j.detail || ('HTTP ' + r.status)); e.status = r.status; throw e; }
          return j;
        });
      });
    }
    // A read that got no answer at all (Wi-Fi dropped, the server restarting) is tried twice more. An answer,
    // even an error, is final: the server says what went wrong.
    function attempt() {
      return once().catch(function (e) {
        if (!read || e.status || tries >= 2) { throw e; }
        tries++;
        return new Promise(function (ok) { setTimeout(ok, tries * 1500); }).then(attempt);
      });
    }
    return attempt();
  }
  function fetchIn(path, opts, ms) {  // fetch, given up after ms: a lost connection can otherwise leave it hanging
    if (!window.AbortController) { return fetch(path, opts); }
    var c = new AbortController(), o = {}, k, t = setTimeout(function () { c.abort(); }, ms);
    for (k in opts || {}) { o[k] = opts[k]; }
    o.signal = c.signal;
    return fetch(path, o).then(function (r) { clearTimeout(t); return r; },
      function (e) { clearTimeout(t); throw e && e.name === 'AbortError' ? new Error('ingen kontakt med servern') : e; });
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
  function store(k, v) {
    try {
      if (v === undefined) { return JSON.parse(localStorage.getItem('sg.' + k)); }
      localStorage.setItem('sg.' + k, JSON.stringify(v));
    } catch (e) { return null; }
  }

  /* ================================================================ watch progress */
  function progressAll() { return store('progress') || {}; }
  function progressOf(id) { return id ? progressAll()[id] : null; }
  function saveProgress(id, data) {
    var all = progressAll(), keys;
    all[id] = data;
    keys = Object.keys(all).sort(function (a, b) { return all[b].at - all[a].at; });
    keys.slice(200).forEach(function (k) { delete all[k]; });
    store('progress', all);
  }
  function watchedShows(n) {  // programmes watched most recently, newest first (finished ones too)
    var all = progressAll(), out = [];
    Object.keys(all).map(function (k) { return all[k]; }).sort(function (a, b) { return b.at - a.at; }).forEach(function (p) {
      var s = p.showPath || (p.path && !/^\/video\//.test(p.path) ? p.path : null);
      if (s && out.indexOf(s) < 0 && (p.done || p.t > 120)) { out.push(s); }
    });
    return out.slice(0, n);
  }
  /* "Min lista": titles saved with + on a title page, kept in this browser. */
  var MYLIST = 'svengustav.minlista';
  function listKey(t) { return t.path || t.href || t.id || t.title; }
  function myList() { try { return JSON.parse(localStorage.getItem(MYLIST) || '[]'); } catch (e) { return []; } }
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
  function continueItems() {
    var all = progressAll(), seen = {}, out = [];
    Object.keys(all).map(function (k) { all[k].video = k; return all[k]; })
      .sort(function (a, b) { return b.at - a.at; })
      .forEach(function (p) {
        var key = p.showPath || p.video;
        if (p.done || seen[key] || !p.d) { return; }
        seen[key] = true;
        out.push({ title: p.show || p.title, sub: p.show && p.title !== p.show ? p.title : (p.sub || ''), img: p.img, video: p.video,
                   path: p.path, type: 'Episode', resume: p });
      });
    return out;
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
  function sourceTag(t, ctx) { return t.src && t.src !== (ctx || 'svt') ? (t.src === 'iptv' ? 'IPTV' : 'SVT Play') : ''; }
  function posterWide(t) {  // an IPTV poster in a wide box: whole, on a blurred copy of itself
    var u = t.portrait || t.img;
    return h('div', { class: 'pw' }, [picture(u, 400, 'portrait', '', t.alt), picture(u, 400, 'portrait', t.title, t.alt)]);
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
      h('span', { class: 'playicon', html: ICON.play }),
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
    else if (t.resume || isPlayable(t) && !t.live) { restWarm(a, function () { prepEnglish(t.video, t.resume || metaOf(t)); }, 500); }
    if (CAN_HOVER && !t.live && (t.path || t.video || t.preview)) {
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
        hls = new window.Hls({ startPosition: start, maxBufferLength: 20, enableCEA708Captions: false, enableWebVTT: false, enableIMSC1: false, capLevelToPlayerSize: true, startLevel: -1, enableWorker: true,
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
                                            startLevel: 0, enableWorker: true, manifestLoadingMaxRetry: 1, levelLoadingMaxRetry: 2, fragLoadingMaxRetry: 2 });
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
    r.items.forEach(function (t) { strip.appendChild(opts && opts.card ? opts.card(t, r.items) : card(t, { portrait: portrait, ctx: ctx }, r.items)); });
    var l = h('button', { class: 'arrow l off', 'aria-label': 'Bakåt', html: ICON.left, onclick: function () { strip.scrollBy({ left: -strip.clientWidth * 0.9 }); } });
    var rr = h('button', { class: 'arrow r', 'aria-label': 'Framåt', html: ICON.right, onclick: function () { strip.scrollBy({ left: strip.clientWidth * 0.9 }); } });
    function arrows() {
      l.classList.toggle('off', strip.scrollLeft < 10);
      rr.classList.toggle('off', strip.scrollLeft + strip.clientWidth >= strip.scrollWidth - 10);
    }
    strip.addEventListener('scroll', function () { arrows(); if (PV.el && strip.contains(PV.el._card)) { followCard(); } }, { passive: true });
    setTimeout(arrows, 50);
    return h('section', { class: 'row' }, [
      h('div', { class: 'row-head' }, [h('h2', { class: 'row-title', text: r.title }),
        r.badge ? h('span', { class: 'row-badge', title: 'Från din IPTV-lista', text: r.badge }) : null,
        opts && opts.moreText ? h('a', { class: 'row-more', href: opts.more, text: opts.moreText + ' ›', onclick: opts.onMore || null }) :
        opts && opts.more ? h('a', { class: 'row-more', href: opts.more, text: 'Visa alla' + (r.count > r.items.length ? ' ' + r.count : '') + ' ›' }) : null]),
      h('div', { class: 'strip-wrap' }, [l, strip, rr])
    ]);
  }
  function grid(items, portrait, ctx) {
    var g = h('div', { class: 'grid' + (portrait ? ' portrait-grid' : '') });
    items.forEach(function (t) { g.appendChild(card(t, { portrait: portrait, ctx: ctx }, items)); });
    return g;
  }
  /* The same title is never on screen twice: a row leaves out what is already further up the page (the banner,
     Fortsätt titta, a row above), and a row left with under a third of its own goes. In DOM order, so rows that come
     later from the server take their place too. Lists (grids) keep everything. */
  var uniqTimer = 0;
  function uniqueCards() {
    uniqTimer = 0;
    var seen = {}, view = $('view');
    [].forEach.call(view.querySelectorAll('[data-k]'), function (el) {
      var k = el.getAttribute('data-k');
      if (el.parentNode && el.parentNode.classList.contains('strip')) { el.classList.toggle('dup', !!seen[k]); }
      seen[k] = true;
    });
    [].forEach.call(view.querySelectorAll('.row'), function (r) {
      var all = r.querySelectorAll('.strip > [data-k]').length, left = all - r.querySelectorAll('.strip > .dup').length;
      r.classList.toggle('dup', all > 0 && (left === 0 || all >= 6 && left < Math.max(3, all * 0.3)));  // (mostly what was above)
    });
  }
  if (window.MutationObserver) {
    new MutationObserver(function () { if (!uniqTimer) { uniqTimer = setTimeout(uniqueCards, 60); } }).observe($('view'), { childList: true, subtree: true });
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
    return h('div', { class: 'error' }, [h('strong', { text: offline ? 'Ingen kontakt med servern just nu. Försöker igen…' : 'Det gick inte att hämta från SVT Play.' }), h('br'), msg || '',
      h('div', { class: 'btns', style: 'margin-top:16px' }, [h('button', { class: 'btn btn-ghost', text: 'Försök igen', onclick: function () { route(true); } })])]);
  }

  /* ================================================================ pages */
  function heroCarousel(items) {
    function single(t) { return !t.iptv && /^\/video\//.test(t.path || ''); }  // one clip or episode: news, a magazine
    items = items.filter(function (t) { return !single(t); }).concat(items.filter(single));  // whole programmes first
    var hero = h('section', { class: 'hero' }), dots = h('div', { class: 'hero-dots' }), slides = [], cur = 0, timer, info = h('div', { class: 'hero-info' });
    var bd = null, bdTimer = null, hovering = false, mute = muteButton(function () { return bd; });
    function makeSlide(t) {
      return h('div', { class: 'hero-slide', 'data-k': keyOf(t) }, [picture(t.img, window.innerWidth * (window.devicePixelRatio || 1) > 1400 ? 1920 : 1280, 'wide', t.title)]);
    }
    function makeDots() {
      dots.innerHTML = '';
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
      slides[cur].classList.remove('on'); dots.children[cur].classList.remove('on');
      cur = (i + slides.length) % slides.length;
      slides[cur].classList.add('on'); dots.children[cur].classList.add('on');
      fill(items[cur]); startVideo();
    }
    function restart() {  // the next slide after 9 s, or after its video when one plays
      clearInterval(timer);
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
    api('/api/browse/title?path=' + encodeURIComponent(t.path)).then(function (d) {
      var r = resumeFor(d);
      if (r) { play(r.video, r.meta); } else { location.hash = '#/titel' + t.path; }
    }).catch(function () { location.hash = '#/titel' + t.path; });
  }

  function homePage(root) {
    root.appendChild(skeletonRows(4));
    return api('/api/browse/home').then(function (d) {
      root.innerHTML = '';
      var heroEl = null;
      if (d.hero && d.hero.length) { root.appendChild(heroEl = heroCarousel(d.hero)); }
      if (heroEl) { api('/api/iptv/vod/featured').then(function (f) { if (f && f.length && document.body.contains(heroEl)) { heroEl.addFeatured(f); } }).catch(function () {}); }
      var rows = h('div', { class: d.hero && d.hero.length ? 'rows' : 'rows page-pad' });
      var cont = h('div'), recs = h('div'), recsKey = null, vod = h('div'), vodVer = -1, sport = h('div');
      rows.appendChild(sport);
      rows.appendChild(cont);
      rows.appendChild(recs);
      rows.appendChild(vod);
      // The rows on screen at once; the other ~40 just after the first paint, a few at a time, so the page shows sooner.
      var rest = d.rows.slice();
      function addRows(n) { rest.splice(0, n).forEach(function (r) { rows.appendChild(row(r, r.theme ? { more: '#/tema/' + r.theme } : r.more ? { more: r.more } : null)); }); }
      function more() { if (rest.length) { addRows(6); setTimeout(more, 30); } }
      addRows(5);
      requestAnimationFrame(function () { setTimeout(more, 0); });
      root.appendChild(rows);
      setInterval(function () { if (document.body.contains(sport) && !P.open && !document.hidden) { sportRows(sport); } }, 60000);
      root._onShow = function () {     // "Fortsätt titta" is local, so refresh it whenever the page shows
        sportRows(sport);
        if (vodVer !== IPTV.ver) { vodVer = IPTV.ver; vodRows(vod); }  // films and series: again when the choice changed
        cont.innerHTML = '';
        var c = continueItems();
        if (c.length) { cont.appendChild(row({ title: 'Fortsätt titta', style: 'wide', items: c.slice(0, 20) }, { more: '#/min-lista' })); }
        c.slice(0, 4).forEach(function (t) {  // the server reads these ahead (one at a time, never while anything plays)
          if (/^vod-/.test(t.video || '')) { fetch('/api/iptv/warm/' + encodeURIComponent(t.video), { method: 'POST' }).catch(function () {}); }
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
    var all = [], best = null;
    d.groups.forEach(function (g) { if (g.type !== 'related' && g.type !== 'upcoming') { all = all.concat(g.items); } });
    all.forEach(function (t, i) {
      var p = progressOf(t.video);
      if (p && (!best || p.at > best.p.at)) { best = { p: p, i: i }; }
    });
    if (best) {
      var t = all[best.i];
      if (best.p.done && all[best.i + 1] && isPlayable(all[best.i + 1])) { t = all[best.i + 1]; }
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
        if (r) { playBtns.appendChild(h('button', { class: 'btn btn-play', html: ICON.play + escapeHtml(r.label), onclick: function () { play(r.video, r.meta); } })); prepEnglish(r.video, r.meta); }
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
          d.availability ? h('p', { class: 'ep-when', style: 'margin-top:18px', text: d.availability }) : null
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
      document.title = d.title + ' – sven play';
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
      list.appendChild(playable ? restWarm(row, function () { prepEnglish(t.video, metaFor(t, g.items, d)); }, 500) : row);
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
    var st = { job: store('peopleJob') || 'actor', q: '', n: 0, all: false, busy: false, ask: 0 }, timer;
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
      document.title = p.name + ' – sven play';
    });
  }
  function categoriesPage(root) {
    root.className = 'page-pad cats-page';
    var head = h('div', { class: 'cats-head' }, [h('h1', { class: 'page-title', text: 'Kategorier' })]);
    root.appendChild(head);
    var themes = api('/api/browse/themes').catch(function () { return []; });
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
        GENRE_GROUPS.concat(gs.map(function (c) { return c.group; })).forEach(function (g, i, all) {
          if (all.indexOf(g) !== i) { return; }
          var mine = gs.filter(function (c) { return c.group === g; });
          if (!mine.length) { return; }
          wrap.appendChild(row({ title: g, items: mine }, { card: genreTile }));
        });
        root.appendChild(wrap); root.appendChild(none);
        find.addEventListener('input', function () {
          var words = find.value.toLowerCase().split(/\s+/).filter(Boolean), any = false;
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
      th.forEach(function (t) {
        var r = { title: t.title, style: 'wide', items: t.items || [] }, slot = h('div');
        rows.appendChild(slot);
        if (r.items.length) { slot.appendChild(row(r, { more: '#/tema/' + t.id })); return; }
        api('/api/browse/theme/' + encodeURIComponent(t.id)).then(function (d) {  // a server from before rows came with the list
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
      document.title = d.title + ' – sven play';
    });
  }
  function themePage(root, id) {
    root.appendChild(skeletonRows(2));
    return api('/api/browse/theme/' + encodeURIComponent(id)).then(function (d) {
      root.innerHTML = '';
      root.appendChild(pageHead(d.title, d.count + ' program på SVT Play, bäst betyg först'));
      root.appendChild(grid(d.items, false));
      root.appendChild(tmdbNote());
      document.title = d.title + ' – sven play';
    });
  }
  function categoryPage(root, id) {
    root.appendChild(skeletonRows(3));
    return api('/api/browse/category/' + encodeURIComponent(id)).then(function (d) {
      root.innerHTML = '';
      root.appendChild(pageHead(d.title, d.description));
      d.rows.forEach(function (r) {
        if (r.style === 'grid' || r.items.length > 60) {
          root.appendChild(h('div', { class: 'row-head', style: 'margin-top:20px' }, [h('h2', { class: 'row-title', text: r.title + ' (' + r.items.length + ')' })]));
          root.appendChild(grid(r.items, false));
        } else if (r.style === 'showcase') {
          root.appendChild(row({ title: r.title, style: 'wide', items: r.items, big: true }));
        } else {
          root.appendChild(row(r));
        }
      });
      document.title = d.title + ' – sven play';
    });
  }
  function searchPage(root, q) {
    root.className = 'page-pad';
    if ($('searchInput').value !== q && document.activeElement !== $('searchInput')) { $('searchInput').value = q; }
    root.appendChild(h('h1', { class: 'page-title', text: q ? 'Sökresultat för ”' + q + '”' : 'Sök' }));
    if (!q) { root.appendChild(h('p', { class: 'empty', text: 'Skriv i sökfältet uppe till höger.' })); return Promise.resolve(); }
    var vod = api('/api/iptv/vod/search?q=' + encodeURIComponent(q)).catch(function () { return []; });
    var who = api('/api/people?limit=24&q=' + encodeURIComponent(q)).catch(function () { return { items: [] }; });
    return Promise.all([api('/api/browse/search?q=' + encodeURIComponent(q)), vod, who]).then(function (res) {
      var items = res[0], films = res[1] || [], people = res[2].items;
      if (people.length) { root.appendChild(row({ title: 'Personer', items: people }, { card: personCard })); }
      if (!items.length && !films.length && !people.length) { root.appendChild(h('p', { class: 'empty', text: 'Inga träffar.' })); return; }
      // One list: SVT Play's hits, then the IPTV list's (a title SVT has too comes as SVT's, and only once).
      var seen = {}, all = [];
      items.forEach(function (t) { t.src = t.src || 'svt'; });
      items.concat(films.filter(function (t) { return t.src === 'svt'; }), films).forEach(function (t) { var k = keyOf(t); if (!seen[k]) { seen[k] = true; all.push(t); } });
      var from_ = 'all', body = h('div');
      function fill() { body.innerHTML = ''; body.appendChild(grid(all.filter(function (t) { return from_ === 'all' || t.src === from_; }), false, from_ === 'iptv' ? 'iptv' : null)); }
      if (all.some(function (t) { return t.src === 'iptv'; }) && all.some(function (t) { return t.src === 'svt'; })) {
        var seg = h('div', { class: 'seg search-src' });
        [['all', 'Allt'], ['svt', 'SVT Play'], ['iptv', 'IPTV']].forEach(function (f) {
          seg.appendChild(h('button', { class: f[0] === from_ ? 'on' : '', text: f[1], onclick: function () { from_ = f[0]; [].forEach.call(seg.children, function (b) { b.classList.remove('on'); }); this.classList.add('on'); fill(); } }));
        });
        root.appendChild(seg);
      }
      root.appendChild(body);
      fill();
    });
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
          g.appendChild(h('div', { class: 'channel', onclick: function () { play(c.id, { live: true, channel: c.id, show: c.name, title: c.now, img: c.img }); } }, [
            h('div', { class: 'thumb' }, [picture(c.img, 960, 'wide', c.now), h('span', { class: 'ch-name', text: c.name }),
              h('span', { class: 'badge live', style: 'left:auto;right:10px', text: 'DIREKT' }),
              h('span', { class: 'playicon', html: ICON.play }),
              c.progress != null ? h('div', { class: 'prog' }, [h('i', { style: 'width:' + c.progress + '%' })]) : null]),
            h('div', { class: 'ch-now', text: c.now }),
            h('div', { class: 'ch-sub', text: c.sub || '' })
          ]));
        });
      });
    }
    var t = setInterval(function () { if (!document.body.contains(g)) { clearInterval(t); } else { load().catch(function () {}); } }, 60000);
    return load();
  }
  /* ---------------- IPTV: the user's own channels (playlists added under "Hantera listor") */
  var IPTV = { data: null, at: 0, ver: 0 };
  function iptvFavs() { return store('iptvFav') || []; }
  function iptvRecent() { return store('iptvRecent') || []; }
  function countryOf(g) { var i = g.indexOf(' - '); return i > 0 ? g.slice(0, i) : g; }
  var COUNTRY = { Sweden: 'Sverige', Norway: 'Norge', 'United Kingdom': 'Storbritannien', Denmark: 'Danmark', Finland: 'Finland' };
  function countryLabel(c) { return COUNTRY[c] || c; }
  function groupsOf(c) { return String(c.group || 'Övrigt').split(';').map(function (g) { return g.trim(); }).filter(Boolean); }
  function hhmm(t) { var d = new Date(t * 1000); return ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2); }
  function dayTime(t) { return (new Date(t * 1000).getDate() === new Date().getDate() ? '' : 'I morgon ') + hhmm(t); }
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
  function iptvPicks() { return store('iptvPick') || {}; }  // per channel: the copy (stream) that last worked
  /* Pointer resting on it for 0.25 s (or `ms`), or focus: `fn` fetches its start ahead (at most every 8 s). */
  /* Likely to be played soon: the server finds its English ahead (searches the subtitle sites, translates
     SVT's own lines), so the English shows from the first second. At most once a minute for each. */
  var prepped = {};
  function readyAhead() {  // films and episodes to go on with: their first 30 s are made while nothing plays
    var all = progressAll(), items = Object.keys(all).filter(function (k) { return /^vod-/.test(k); })
      .sort(function (a, b) { return all[b].at - all[a].at; }).slice(0, 6).map(function (k) {
        var p = all[k]; return { id: k, at: p.t > 20 ? Math.max(0, p.t - 3) : 0, done: !!p.done };
      });
    fetch('/api/iptv/ready', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(items) }).catch(function () {});
  }
  function prepEnglish(id, m) {
    if (!id || /^(ch|iptv)-/.test(id) || (m && m.live) || Date.now() - (prepped[id] || 0) < 60000) { return; }
    prepped[id] = Date.now(); m = m || {};
    fetch('/api/prepare', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: m.path ? SITE + m.path : '', svt_id: id, title: m.show || m.title || '', season: m.sn || null, episode: m.en || null }) })
      .catch(function () {});
  }
  function restWarm(el, fn, ms) {
    var t = null, last = 0;
    function go() { if (Date.now() - last > 8000) { last = Date.now(); fn(); } }
    el.addEventListener('mouseenter', function () { clearTimeout(t); t = setTimeout(go, ms || 250); });
    el.addEventListener('mouseleave', function () { clearTimeout(t); });
    el.addEventListener('focus', go);
    return el;
  }
  function warmChannel(id) { fetch('/api/iptv/warm-channel/' + encodeURIComponent(id), { method: 'POST' }).catch(function () {}); }
  function playChannel(c, list) {
    var rec = iptvRecent().filter(function (x) { return x !== c.id; });
    rec.unshift(c.id); store('iptvRecent', rec.slice(0, 30));
    try { sessionStorage.setItem('sg.iptvList', JSON.stringify((list || [c]).map(function (x) { return x.id; }))); } catch (e) {}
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
    return iptvLoad(true).then(function (d) {
      if (!d.sources.length) { return iptvSetup(root, true); }
      var st = { view: store('iptvView') || 'all', q: '', shown: 0, list: [] };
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
      function all() { return IPTV.data.channels; }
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
      function pick(v) { st.view = v; store('iptvView', v); drawSide(); drawList(); window.scrollTo(0, 0); }
      function item(v, label, n) {
        return h('button', { class: 'iptv-side-item' + (st.view === v ? ' on' : ''), onclick: function () { pick(v); } }, [h('span', { text: label }), n != null ? h('small', { text: String(n) }) : null]);
      }
      function drawSide() {
        side.innerHTML = '';
        var cs = all(), counts = {}, order = [];
        cs.forEach(function (c) { groupsOf(c).forEach(function (g) { if (!counts[g]) { counts[g] = 0; order.push(g); } counts[g]++; }); });
        side.appendChild(item('fav', '★ Favoriter', iptvFavs().length));
        side.appendChild(item('recent', 'Senast sedda', iptvRecent().filter(function (id) { return cs.some(function (c) { return c.id === id; }); }).length));
        side.appendChild(item('all', IPTV.data.custom ? 'Mitt urval' : 'Sverige, Norge och UK-sport', cs.length));
        if (IPTV.data.sources.length > 1) {
          side.appendChild(h('div', { class: 'iptv-side-title', text: 'Listor' }));
          IPTV.data.sources.forEach(function (s) { side.appendChild(item('s:' + s.id, s.name, s.count)); });
        }
        var byCountry = {}, countries = [];
        order.forEach(function (g) { var k = countryOf(g); if (!byCountry[k]) { byCountry[k] = []; countries.push(k); } byCountry[k].push(g); });
        countries.forEach(function (k) {
          var n = 0; byCountry[k].forEach(function (g) { n += counts[g]; });
          var head = item('c:' + k, countryLabel(k), n); head.classList.add('iptv-side-country');
          side.appendChild(head);
          if (byCountry[k].length > 1 || byCountry[k][0] !== k) {
            byCountry[k].forEach(function (g) { var b = item('g:' + g, g.indexOf(' - ') > 0 ? g.slice(g.indexOf(' - ') + 3) : g, counts[g]); b.classList.add('iptv-side-sub'); side.appendChild(b); });
          }
        });
        side.appendChild(h('a', { class: 'iptv-side-item iptv-side-more', href: '#/kanaler/urval' }, [h('span', { text: 'Fler länder och grupper…' })]));
      }
      function row(c) {
        var now = Date.now() / 1000, fav = iptvFavs().indexOf(c.id) >= 0;
        var pct = c.now ? Math.max(0, Math.min(100, (now - c.now.s) / (c.now.e - c.now.s) * 100)) : null;
        var star = h('button', { class: 'iptv-star' + (fav ? ' on' : ''), title: fav ? 'Ta bort från favoriter' : 'Lägg till i favoriter', text: '★',
          onclick: function (e) {
            e.stopPropagation();
            var f = iptvFavs(), i = f.indexOf(c.id);
            if (i >= 0) { f.splice(i, 1); } else { f.push(c.id); }
            store('iptvFav', f); star.classList.toggle('on', i < 0); drawSide();
            if (st.view === 'fav') { drawList(); }
          } });
        return restWarm(h('div', { class: 'iptv-row' + (c.drm ? ' drm' : ''), role: 'button', tabindex: '0', onclick: function () { playChannel(c, st.list); } }, [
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
        for (var i = st.shown; i < n; i++) { list.insertBefore(row(st.list[i]), more); }
        st.shown = n;
      }
      function drawList() {
        st.list = chosen(); st.shown = 0;
        list.innerHTML = ''; list.appendChild(more);
        if (!st.list.length) {
          list.insertBefore(h('p', { class: 'iptv-empty', text: st.q ? 'Ingen kanal i listorna matchar sökningen.' : st.view === 'fav' ? 'Inga favoriter än: tryck på ★ vid en kanal.' : st.view === 'recent' ? 'Inget sett än.' : 'Inga kanaler.' }), more);
          return;
        }
        drawMore();
      }
      if (window.IntersectionObserver) {
        new IntersectionObserver(function (es) { if (es[0].isIntersecting && st.shown < st.list.length) { drawMore(); } }, { rootMargin: '800px' }).observe(more);
      }
      if (st.view !== 'all' && st.view !== 'fav' && st.view !== 'recent' && !chosen().length) { st.view = 'all'; }
      if (st.q === '' && input.value) { input.value = ''; }
      drawSide(); drawList();
      root._onShow = function () { drawSide(); if (st.view === 'recent' || st.view === 'fav') { drawList(); } };
      var t = setInterval(function () {  // keep "now" and "next" current
        if (!document.body.contains(root)) { if (!cache['/kanaler']) { clearInterval(t); } return; }
        iptvLoad(true).then(function () { var y = window.scrollY, n = st.shown; drawList(); while (st.shown < n && st.shown < st.list.length) { drawMore(); } window.scrollTo(0, y); }).catch(function () {});
      }, 120000);
    });
  }
  /* Matches on now or soon, and programmes usually watched (app/iptv_sport.py finds both). */
  function sportRows(slot) {
    return api('/api/iptv/matches').then(function (d) {
      var key = JSON.stringify([d, Math.floor(Date.now() / 300000)]);  // drawn again only when something changed (or for the progress bars)
      if (slot._key === key) { return; }
      var strip = slot.querySelector('.strip'), x = strip ? strip.scrollLeft : 0;
      slot._key = key; slot.innerHTML = '';
      var any = d.matches.some(function (m) { return m.live; });
      if (d.matches.length) {
        slot.appendChild(row({ title: any ? 'Stora matcher just nu' : 'Stora matcher snart', items: d.matches },
          { card: matchCard, more: '#/kanaler/urval', moreText: 'Välj sport', onMore: function () { store('prefsTab', 'sport'); } }));
        slot.querySelector('.strip').scrollLeft = x;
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
      try { sessionStorage.setItem('sg.iptvList', JSON.stringify(list.map(function (x) { return x.id; }))); } catch (er) {}
      play(t.id, { live: true, iptv: true, show: t.title, title: t.where, img: t.logo || '', family: t.id, match: cls === 'match' });
    } }, [
      h('div', { class: 'thumb' }, kids.concat([
        cls === 'match' ? null : h('span', { class: 'badge', text: t.live ? 'Nu' : hhmm(t.start) }),
        h('span', { class: 'playicon', html: ICON.play }),
        t.live ? h('div', { class: 'prog' }, [h('i', { style: 'width:' + Math.min(100, 100 * (now - t.start) / (t.stop - t.start)).toFixed(1) + '%' })]) : null])),
      h('div', { class: 'card-title', text: t.title }),
      h('div', { class: 'card-sub' }, [cls !== 'match' ? null : h('b', { class: t.live ? 'match-live' : '', text: t.live ? 'Direkt' : dayTime(t.start) }), h('span', { text: sub })])]);
    return t.live ? restWarm(a, function () { warmChannel(t.id); }) : a;
  }
  function matchCard(m, list) {
    var face = h('div', { class: 'match-face' }, [m.photo ? fadeIn(m.photo) : null,
      m.badges.length ? h('div', { class: 'match-badges' }, m.badges.map(function (b) { return fadeIn(b); })) : null]);
    return onTime(m, [face], 'match', m.league + ' · ' + m.where, list, m.title + ' · ' + m.league);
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
  function vodRows(slot) {  // the chosen film and series categories of the IPTV lists, on the start page
    return api('/api/iptv/vod/rows').then(function (rs) {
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
      var order = store('vodSort') || 'new', q = '', list = d.items, shown = 0;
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
        if (order === 'az') { list = list.slice().sort(function (a, b) { return a.title.localeCompare(b.title, 'sv'); }); }
        else if (order === 'rating') { list = list.slice().sort(function (a, b) { return (b.rating || 0) - (a.rating || 0); }); }
        else if (order === 'year') { list = list.slice().sort(function (a, b) { return (Number(b.year || b.sub) || 0) - (Number(a.year || a.sub) || 0); }); }
        count.textContent = list.length + (list.length === 1 ? ' titel' : ' titlar');
        g.innerHTML = ''; shown = 0; draw();
      }
      function draw() { list.slice(shown, shown + 120).forEach(function (t) { g.appendChild(card(t, { portrait: true, ctx: 'iptv' }, list)); }); shown += 120; }
      apply();
      if (window.IntersectionObserver) { new IntersectionObserver(function (es) { if (es[0].isIntersecting && shown < list.length) { draw(); } }, { rootMargin: '800px' }).observe(more); }
      document.title = d.title + ' – sven play';
    });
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
    document.title = d.title + ' – sven play';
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
    var p = progressOf(id), at = p && !p.done && p.t > 20 ? Math.max(0, p.t - 3) : 0;
    fetch('/api/iptv/warm/' + encodeURIComponent(id) + '?at=' + at, { method: 'POST' }).catch(function () {});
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
  function filmPage(root, id) {
    root.appendChild(h('div', { class: 'center' }, [h('div', { class: 'spinner' })]));
    warmVod(id);  // the server reads the film ahead, so Spela starts sooner
    return api('/api/iptv/film/' + id).then(function (d) {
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
      var cast = h('div', { class: 'vod-more' });
      titlePeople('id=' + id, root.querySelector('.title-info'), cast, credits(d));
      if (d.trailer) { heroTrailer(root.querySelector('.vod-hero'), function () { return Promise.resolve({ youtube: d.trailer }); }); }
      root.appendChild(cast);
      moreRow(root, d);
      root._onShow = fill;
    });
  }
  function seriesPage(root, id) {
    root.appendChild(h('div', { class: 'center' }, [h('div', { class: 'spinner' })]));
    return api('/api/iptv/serie/' + id).then(function (d) {
      root.innerHTML = '';
      var all = [];
      d.seasons.forEach(function (s) { s.episodes.forEach(function (e) { all.push(e); }); });
      function metaOf(e) {
        var i = all.indexOf(e), n = all[i + 1];
        return { show: d.title, title: 'S' + e.sn + ' E' + e.en + ' · ' + e.title, img: e.img || d.poster, showPath: '/iptv/serie/' + id, sn: e.sn, en: e.en,
                 next: n ? { video: n.video, show: d.title, title: 'S' + n.sn + ' E' + n.en + ' · ' + n.title, img: n.img || d.poster, sn: n.sn, en: n.en } : null };
      }
      function current() {  // the episode to go on with: the last one watched, or the one after it
        var best = null, at = 0;
        all.forEach(function (e, i) { var p = progressOf(e.video); if (p && p.at > at) { at = p.at; best = p.done ? all[i + 1] || e : e; } });
        return best || all[0];
      }
      var btns = h('div', { class: 'btns' }), list = h('div', { class: 'eps' }), tabs = h('div', { class: 'tabs' }), sel = 0;
      var warmed = null;
      function fill() {
        var e = current(); btns.innerHTML = '';
        if (!e) { return; }
        if (warmed !== e.video) { warmed = e.video; warmVod(e.video); }  // the episode Spela would start, read ahead
        var p = progressOf(e.video);
        btns.appendChild(h('button', { class: 'btn btn-play', html: ICON.play + escapeHtml((p && !p.done ? 'Fortsätt: ' : 'Spela: ') + 'S' + e.sn + ' E' + e.en), onclick: function () { play(e.video, metaOf(e)); } }));
        btns.appendChild(listButton({ id: id, title: d.title, sub: d.year ? String(d.year) : '', portrait: d.poster, img: d.backdrop || d.poster,
                                      href: '#/iptv/serie/' + id, rating: d.rating || null, kind: 'serie', preview: '/api/iptv/preview/' + id }));
      }
      function eps(s) {
        list.innerHTML = '';
        s.episodes.forEach(function (e) {
          var p = progressOf(e.video);
          list.appendChild(restWarm(h('div', { class: 'ep', onclick: function () { play(e.video, metaOf(e)); } }, [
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
            msg.textContent = 'Sparat.'; IPTV.data = null; IPTV.ver++; delete cache['/kanaler'];
          }).catch(function (e) { msg.textContent = 'Kunde inte spara (' + e.message + ').'; });
        }, 400);
      }
      function saveGroups() { save(function () { return { groups: Object.keys(groups).filter(function (g) { return groups[g]; }) }; }); }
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
      root.appendChild(h('p', { class: 'page-lead', text: 'Kanaler visar grupperna du väljer här. Sökningen på Kanaler letar ändå bland alla.' }));
      var countries = h('div', { class: 'prefs-countries' });
      root.appendChild(h('div', { class: 'btns prefs-btns' }, [
        h('button', { class: 'btn btn-ghost', text: 'Sverige, Norge och UK-sport', onclick: function () {
          api('/api/iptv/prefs', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reset_groups: true }) }).then(function (x) {
            groups = {}; x.groups.forEach(function (g) { groups[g] = true; }); drawCountries(); msg.textContent = 'Sparat.'; IPTV.data = null; IPTV.ver++; delete cache['/kanaler'];
          });
        } })]));
      root.appendChild(countries);
      var open = {};
      function drawCountries() {
        countries.innerHTML = '';
        d.countries.forEach(function (c) {
          var on = c.groups.filter(function (g) { return groups[g.name]; }).length;
          var box = h('input', { type: 'checkbox' });
          box.checked = on === c.groups.length; box.indeterminate = on > 0 && on < c.groups.length;
          box.onchange = function () { c.groups.forEach(function (g) { groups[g.name] = box.checked; }); drawCountries(); saveGroups(); };
          var body = h('div', { class: 'prefs-groups' + (open[c.name] ? '' : ' hidden') });
          c.groups.forEach(function (g) {
            var b = h('input', { type: 'checkbox' }); b.checked = !!groups[g.name];
            b.onchange = function () { groups[g.name] = b.checked; drawCountries(); saveGroups(); };
            body.appendChild(h('label', { class: 'prefs-group' }, [b, h('span', { text: g.name.indexOf(' - ') > 0 ? g.name.slice(g.name.indexOf(' - ') + 3) : g.name }), h('small', { text: String(g.count) })]));
          });
          countries.appendChild(h('div', { class: 'prefs-country' + (on ? ' on' : '') }, [
            h('div', { class: 'prefs-country-head' }, [
              h('label', {}, [box, h('span', { text: c.label }), h('small', { text: (on ? on + ' av ' : '') + c.groups.length + ' grupper · ' + c.count + ' kanaler' })]),
              h('button', { class: 'prefs-open', text: open[c.name] ? 'Dölj grupper' : 'Visa grupper', onclick: function () { open[c.name] = !open[c.name]; drawCountries(); } })]),
            body]));
        });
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
            return (nordic.test(b.label) - nordic.test(a.label)) || a.label.localeCompare(b.label, 'sv');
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
      : 'Spellistor och tablåer läses om var tolfte respektive var sjätte timme. Kanalerna strömmas via datorn.' }));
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
            h('div', { class: 'btns' }, [
              h('button', { class: 'iptv-btn', text: 'Läs om', onclick: function (e) { e.target.disabled = true; api('/api/iptv/sources/' + s.id + '/refresh', { method: 'POST' }).then(function () { toast('Läser om ' + s.name + '…', 2500); setTimeout(drawSources, 4000); }); } }),
              h('button', { class: 'iptv-btn danger', text: 'Ta bort', onclick: function () {
                if (!window.confirm('Ta bort ' + s.name + '?')) { return; }
                api('/api/iptv/sources/' + s.id, { method: 'DELETE' }).then(function () { IPTV.data = null; delete cache['/kanaler']; drawSources(); });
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
            IPTV.data = null; delete cache['/kanaler'];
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
    return drawSources();
  }
  function aoPage(root) {
    root.className = 'page-pad';
    root.appendChild(h('h1', { class: 'page-title', text: 'Alla program A–Ö' }));
    var lead = h('p', { class: 'page-lead', text: 'Allt på SVT Play.' });
    root.appendChild(lead);
    var vod = api('/api/iptv/vod/ao').catch(function () { return []; });
    return Promise.all([api('/api/browse/programs'), vod]).then(function (res) {
      var groups = res[0], extra = res[1] || [];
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
          at[l].items.sort(function (a, b) { return a.title.localeCompare(b.title, 'sv'); });
          return at[l];
        });
      }
      var filter = store('aoFilter') || 'all', from_ = extra.length ? store('aoSource') || 'all' : 'all';
      var bar = h('div', { class: 'letters' }), body = h('div');
      var pics = !IS_TV && groups.some(function (g) { return g.items.some(function (t) { return t.img; }); });
      groups.forEach(function (g, i) {
        bar.appendChild(h('a', { href: 'javascript:void 0', text: g.letter, onclick: function () {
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
      function fill() {
        if (pics) { from(0); return; }
        body.innerHTML = '';
        groups.forEach(function (g, i) {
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
    root._onShow = function () { root.innerHTML = ''; continuePage(root); };
    return Promise.resolve();
  }

  /* ================================================================ router */
  var cache = {}, curKey = null;
  function parse() {
    var hsh = decodeURIComponent(location.hash.replace(/^#/, '')) || '/';
    var m;
    if ((m = /^\/spela\/([^/?]+)/.exec(hsh))) { return { play: m[1] }; }
    if ((m = /^\/titel(\/.+)$/.exec(hsh))) { return { key: hsh, page: titlePage, arg: m[1], nav: '' }; }
    if ((m = /^\/kategori\/(.+)$/.exec(hsh))) { return { key: hsh, page: categoryPage, arg: m[1], nav: 'categories' }; }
    if (hsh === '/kategorier') { return { key: hsh, page: categoriesPage, nav: 'categories' }; }
    if ((m = /^\/smal\/([a-z0-9-]+)$/.exec(hsh))) { return { key: hsh, page: genrePage, arg: m[1], nav: 'categories' }; }
    if ((m = /^\/tema\/([a-z0-9-]+)$/.exec(hsh))) { return { key: hsh, page: themePage, arg: m[1], nav: 'categories' }; }
    if ((m = /^\/sok\/?(.*)$/.exec(hsh))) { return { key: hsh, page: searchPage, arg: m[1], nav: '' }; }
    if (hsh === '/direkt') { return { key: hsh, page: livePage, nav: 'live' }; }
    if (hsh === '/kanaler') { return { key: hsh, page: iptvPage, nav: 'iptv' }; }
    if (hsh === '/kanaler/listor') { return { key: hsh, page: function (root) { return iptvSetup(root, false); }, nav: 'iptv' }; }
    if (hsh === '/kanaler/urval') { return { key: hsh, page: iptvPrefsPage, nav: 'iptv' }; }
    if ((m = /^\/iptv\/film\/(vod-[0-9a-f]+-m\d+)$/.exec(hsh))) { return { key: hsh, page: filmPage, arg: m[1], nav: '' }; }
    if ((m = /^\/iptv\/serie\/(ser-[0-9a-f]+-\d+)$/.exec(hsh))) { return { key: hsh, page: seriesPage, arg: m[1], nav: '' }; }
    if ((m = /^\/iptv\/kategori\/(.+)$/.exec(hsh))) { return { key: hsh, page: vodCatPage, arg: m[1], nav: '' }; }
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
  function showPage(r) {
    var view = $('view'), old = curKey && cache[curKey];
    if (old) { old.scrollY = window.scrollY; }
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
      try { r.page(root, r.arg).catch(failed); } catch (e) { failed(e); }
      document.title = 'sven play';
    } else if (c.node._onShow) { c.node._onShow(); }
    view.appendChild(c.node);
    curKey = r.key;
    document.body.classList.toggle('home', r.key === '/');
    // Back (or forward) returns to where you were on the page; following a link starts at the top.
    var back = history.state && history.state.page === r.key;
    try { history.replaceState({ page: r.key }, ''); } catch (e) {}
    window.scrollTo(0, back ? c.scrollY || 0 : 0);
    [].forEach.call(document.querySelectorAll('#nav a'), function (a) { a.classList.toggle('on', a.getAttribute('data-nav') === r.nav); });
    var keys = Object.keys(cache);
    if (keys.length > 8) { delete cache[keys[0] === curKey ? keys[1] : keys[0]]; }
    topBar();
  }
  // Pages that open with a big picture keep a see-through bar until you scroll.
  function topBar() { $('top').classList.toggle('solid', window.scrollY > 40 || !/^\/($|titel\/)/.test(curKey || '/')); }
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
    fetch('/', { method: 'HEAD', cache: 'no-store' }).then(function (r) {
      var v = r.ok && (r.headers.get('etag') || r.headers.get('last-modified'));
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

  var searchTimer;
  $('searchInput').addEventListener('input', function () {
    var q = this.value.trim();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(function () {
      var target = '#/sok/' + encodeURIComponent(q);
      if (/^#\/sok/.test(location.hash)) { history.replaceState(null, '', target); route(false); } else if (q) { location.hash = target; }
    }, 350);
  });
  $('searchForm').addEventListener('submit', function (e) { e.preventDefault(); this.querySelector('input').blur(); });

  /* ================================================================ player */
  var P = {
    open: false, id: null, meta: null, hls: null, live: false, tracks: [], cur: -1, timers: [], saveAt: 0,
    en: null, subsLast: '', nextTimer: null, idleTimer: null, dragging: false
  };
  var video = $('video'), playerEl = $('player');
  var metaStash = {};

  function play(id, meta) {
    metaStash[id] = meta || {};
    try { sessionStorage.setItem('sg.meta.' + id, JSON.stringify(meta || {})); } catch (e) {}
    if (IS_XBOX) { fsEnter(playerEl); }
    location.hash = '#/spela/' + id;
  }

  function openPlayer(id) {
    if (P.open && P.id === id) { return; }
    if (P.open) { stopPlayback(); }
    var meta = metaStash[id];
    if (!meta) { try { meta = JSON.parse(sessionStorage.getItem('sg.meta.' + id)) || {}; } catch (e) { meta = {}; } }
    P.open = true; P.id = id; P.meta = meta; P.live = !!meta.live || /^(ch|iptv)-/.test(id); P.iptv = /^iptv-/.test(id);
    P.tracks = []; P.cur = -1; P.subsLast = ''; P.shift = 0;
    playerEl.classList.remove('hidden'); playerEl.setAttribute('aria-hidden', 'false');
    playerEl.classList.remove('playing');
    document.body.style.overflow = 'hidden';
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
    $('pAlt').classList.add('hidden'); $('pCopiesBox').classList.add('hidden'); P.copies = []; P.family = null; P.drm = false;
    if (P.iptv) { return openChannel(id, meta); }
    if (/^vod-/.test(id)) { return openVod(id, meta); }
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
      var refs = j.videoReferences || [], pref = P.live ? ['hls-cmaf-live', 'hls', 'hls-cmaf-avc'] : ['hls-cmaf-avc', 'hls', 'hls-ts-avc', 'hls-cmaf-full'];
      var ref = null;
      pref.forEach(function (f) { if (!ref) { ref = refs.filter(function (r) { return r.format === f; })[0]; } });
      if (!ref) { ref = refs.filter(function (r) { return /hls/.test(r.format); })[0]; }
      if (!ref) { return message('SVT har ingen ström som går att spela här.'); }
      startStream(ref.url || ref.resolve, j);
    }).catch(function (e) { message('Kunde inte hämta videon från SVT (' + e.message + ').'); });
  }

  function openChannel(id, meta) {  // an IPTV channel: the stream comes through this PC
    function titles(c) {
      meta.match = !!c.match;
      if (c.match) { meta.show = c.match.title; $('pShow').textContent = c.match.title; $('pEp').textContent = c.match.where; return; }
      meta.show = c.name; $('pShow').textContent = c.name;
      $('pEp').textContent = c.now ? hhmm(c.now.s) + '–' + hhmm(c.now.e) + '  ' + c.now.title + (c.next ? '   ·   Sedan ' + c.next.title : '') : '';
    }
    P.family = meta.family || id; P.copies = [];
    meta.tried = (meta.tried || []).concat([id]);
    api('/api/iptv/channel/' + id).then(function (c) {
      if (P.id !== id) { return; }
      titles(c);
      P.family = meta.family = c.family || id;
      P.copies = (c.copies || []).filter(function (x) { return !x.drm || x.id === id; });
      drawCopies();
      if (c.drm) { if (!nextCopy(true)) { message('Kanalen är kopieringsskyddad och kan inte spelas här.'); } return; }
      startStream(c.stream, { subtitleReferences: [] });
      watchStream(id);
      P.timers.push(setInterval(function () {  // what is watched decides what the start page suggests
        if (P.id === id && !document.hidden && !video.paused && video.readyState >= 3) { fetch('/api/iptv/watched/' + encodeURIComponent(id), { method: 'POST' }).catch(function () {}); }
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
  function switchCopy(n, auto) {
    var m = {}, k;
    for (k in P.meta) { if (Object.prototype.hasOwnProperty.call(P.meta, k)) { m[k] = P.meta[k]; } }
    m.family = P.family; m.tried = auto ? (P.meta.tried || []) : [];
    metaStash[n.id] = m;
    toast(auto ? 'Strömmen fungerar inte – provar ' + n.label : 'Ström: ' + n.label, 2500);
    location.replace('#/spela/' + n.id);
  }
  function watchStream(id) {  // a stream that stands still for 20 s (not paused, not waiting for English) is given up
    var last = video.currentTime, moved = 0, still = 0, tick = Date.now();
    function onTime() {
      if (P.id !== id) { video.removeEventListener('timeupdate', onTime); return; }
      if (video.currentTime === last) { return; }
      last = video.currentTime; still = 0;
      if (++moved === 40 && P.family && !P.meta.match) {  // about 10 s of picture: this copy works, so start with it next time (a match's other channels show something else tomorrow)
        var p = iptvPicks(); if (P.family === id) { delete p[id]; } else { p[P.family] = id; } store('iptvPick', p);
      }
    }
    video.addEventListener('timeupdate', onTime);
    P.timers.push(setInterval(function () {
      var now = Date.now(), gap = now - tick; tick = now;
      if (P.id !== id) { return; }
      // Only time that was watched counts: not while hidden, paused, waiting for the English, or when the
      // browser held back this timer (a background page).
      if (document.hidden || gap > 4000 || (P.en && P.en.held) || (video.paused && video.readyState >= 3)) { still = 0; return; }
      if (video.currentTime === last) { still += gap; } else { last = video.currentTime; still = 0; }
      if (still > 20000) { still = 0; nextCopy(true); }
    }, 1000));
  }
  $('pAlt').onclick = function (e) { e.stopPropagation(); nextCopy(false); };
  function openVod(id, meta) {  // a film or an episode from an IPTV list: made playable on this PC
    api('/api/iptv/vod/' + id + '?at=' + Math.max(0, resumeAt())).then(function (v) {  // the server begins the pieces from there at once
      if (P.id !== id) { return; }
      if (!meta.show) { meta.show = v.show; meta.title = v.is_series ? v.title : v.show; meta.img = v.img; }
      if (v.is_series) { meta.sn = v.season; meta.en = v.episode; }
      $('pShow').textContent = meta.show || v.show; $('pEp').textContent = v.is_series ? v.title : (v.year || '');
      startStream(v.stream, { subtitleReferences: [] });
    }).catch(function (e) { message('Kunde inte öppna filmen (' + e.message + ').'); });
  }
  function zap(d) {  // the next or previous channel in the list it was opened from
    var ids = []; try { ids = JSON.parse(sessionStorage.getItem('sg.iptvList')) || []; } catch (e) {}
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
    var p = progressOf(P.id);
    return !P.live && p && !p.done && !P.meta.fromStart && p.t > 20 ? Math.max(0, p.t - 3) : -1;
  }
  function startStream(url, j) {
    P.url = url; P.fails = 0; P.mediaRetry = 0; P.offline = false; P.at = 0;
    attach(url, resumeAt());
    setupTracks(j);
    if (!P.iptv) { watchStill(P.id); }  // (a channel has its own watcher, which moves to another copy)
  }
  function attach(url, start) {
    if (window.Hls && window.Hls.isSupported()) {
      var hls = P.hls = new window.Hls({ enableWorker: true, maxBufferLength: 40, startPosition: start, liveSyncDurationCount: P.live ? 5 : 3, progressive: !!P.iptv,
                                          renderTextTracksNatively: true });
      hls.on(window.Hls.Events.ERROR, function (ev, d) {
        if (!d.fatal || P.hls !== hls) { return; }
        if (P.drm && /key/i.test(d.details)) { return drmMessage(); }
        if (d.type === 'mediaError' && P.mediaRetry < 2) {  // the decoder choked: hls.js can usually carry on, once with the sound swapped
          if (++P.mediaRetry === 2) { hls.swapAudioCodec(); }
          hls.recoverMediaError(); return;
        }
        if (d.type === 'networkError' && !P.fails) { P.fails = 1; hls.startLoad(); return; }  // a blip: go on loading, keeping what's buffered
        if (P.iptv && nextCopy(true)) { return; }  // a channel: another copy of it
        reconnect(d.details);
      });
      hls.on(window.Hls.Events.FRAG_BUFFERED, function () { if (P.hls === hls && P.fails) { P.fails = 0; wait(''); } });
      hls.on(window.Hls.Events.MANIFEST_PARSED, function () {
        hls.subtitleDisplay = false;
        if (P.live) { liveSwedishTracks(); }
        safePlay();
      });
      hls.on(window.Hls.Events.SUBTITLE_TRACKS_UPDATED, function () { if (P.live) { liveSwedishTracks(); } });
      hls.loadSource(url);
      hls.attachMedia(video);
    } else {  // Safari's own player (older iPhones)
      video.src = url;
      if (start > 0) { video.addEventListener('loadedmetadata', function once() { video.currentTime = start; video.removeEventListener('loadedmetadata', once); }); }
      safePlay();
    }
  }
  /* The stream broke off: the Wi-Fi dropped, SVT's servers or this PC's (restarting) didn't answer. Start it
     again where it was, after 1, 2, 4, 8 then every 10 s, for about two minutes; offline, when the
     connection is back. Then say so, with a button to try again. */
  function reconnect(why) {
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
  function watchStill(id) {  // a picture that stands still for 30 s while it should play: start the stream again
    var last = -1, still = 0, tick = Date.now();
    P.timers.push(setInterval(function () {
      var now = Date.now(), gap = now - tick; tick = now;
      if (P.id !== id) { return; }
      if (document.hidden || gap > 4000 || (P.en && P.en.held) || video.paused || P.retryTimer && P.fails || !$('pMsg').classList.contains('hidden')) { still = 0; last = video.currentTime; return; }
      if (video.currentTime !== last) { last = video.currentTime; still = 0; return; }
      if ((still += gap) > 30000) { still = 0; reconnect('stod still'); }
    }, 1000));
  }
  function safePlay() {
    var pr = video.play();
    if (pr && pr.catch) {
      pr.catch(function () {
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

  function stopPlayback() {
    saveNow();
    // Tell the server at once, so the film's encoder or the channel's transcriber lets go of the IPTV
    // connection and the GPU for whatever is opened next (it would otherwise wait a minute or more).
    if (P.id && navigator.sendBeacon) {
      if (/^vod-/.test(P.id)) { navigator.sendBeacon('/api/iptv/vod/' + encodeURIComponent(P.id) + '/stop'); }
      else if (P.live) { navigator.sendBeacon('/api/live/' + encodeURIComponent(P.id) + '/leave'); }
    }
    P.timers.forEach(clearInterval); P.timers = [];
    clearTimeout(P.nextTimer); P.nextTimer = null;
    stopEnglish();
    if (P.hls) { try { P.hls.destroy(); } catch (e) {} P.hls = null; }
    video.pause(); video.removeAttribute('src'); try { video.load(); } catch (e2) {}
    clearTimeout(P.retryTimer); P.retryTimer = null; P.fails = 0; P.mediaRetry = 0; P.offline = false; P.url = null;
  }
  if (!(playerEl.requestFullscreen || playerEl.webkitRequestFullscreen)) { $('pFull').classList.add('hidden'); }
  function closePlayer() {
    stopPlayback();
    P.open = false; P.id = null;
    playerEl.classList.add('hidden'); playerEl.setAttribute('aria-hidden', 'true');
    $('pMenu').classList.add('hidden');
    document.body.style.overflow = '';
    fsExit();
    var c = cache[curKey];
    if (c && c.node._onShow) { c.node._onShow(); }
  }
  function leave() { if (/^#\/spela/.test(location.hash)) { history.back(); } else { closePlayer(); } }

  function saveNow() {
    if (!P.id || P.live || !isFinite(video.duration) || !video.duration || video.currentTime < 5) { return; }
    var m = P.meta, d = video.duration, t = video.currentTime;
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
    if (fsEl()) { fsExit(); } else { fsEnter(playerEl); }
  }
  video.addEventListener('playing', function () { wait(P.en && P.en.held ? $('pWaitText').textContent : ''); playerEl.classList.add('playing'); setIcons(); wake(); });
  video.addEventListener('pause', function () { playerEl.classList.remove('playing'); setIcons(); wake(); });
  video.addEventListener('waiting', function () { if (!(P.en && P.en.held)) { wait('Laddar…'); } });
  video.addEventListener('canplay', function () { if (!(P.en && P.en.held) && $('pWaitText').textContent === 'Laddar…') { wait(''); } });
  video.addEventListener('ended', function () { saveNow(); if (P.meta && P.meta.next) { countdownNext(); } });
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
    else if (k === 's' && P.iptv) { nextCopy(false); }
    else if (k === 'Escape' || k === 'Backspace' || k === 'GoBack' || k === 'BrowserBack') {
      if (!$('pMenu').classList.contains('hidden')) { $('pMenu').classList.add('hidden'); }
      else if (!fsEl()) { e.preventDefault(); leave(); }
    }
    else if (k === 'MediaPlayPause') { togglePlay(); }
    else if (P.iptv && (k === 'PageUp' || k === 'ChannelUp' || k === 'MediaTrackPrevious')) { e.preventDefault(); zap(-1); }
    else if (P.iptv && (k === 'PageDown' || k === 'ChannelDown' || k === 'MediaTrackNext')) { e.preventDefault(); zap(1); }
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
    }
    var want = store('subs') || 'en', pick = 0;
    if (want === 'off') { pick = -1; }
    else { P.tracks.forEach(function (t, i) { if (t.key === want && pick === 0 && want !== 'en') { pick = i; } }); }
    selectTrack(pick, true);
    startEnglish();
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
    if ((want === 'sv' || want === 'ch') && P.cur <= 0) { var k = P.tracks.findIndex(function (t) { return t.key === want; }); if (k > 0) { selectTrack(k, true); return; } }
    menuTracks();
  }
  video.textTracks.addEventListener('addtrack', function (e) { if (P.iptv && e.track && e.track.kind === 'captions') { liveSwedishTracks(); } });
  function selectTrack(i, quiet) {
    P.cur = i;
    var t = i >= 0 ? P.tracks[i] : null;
    if (!quiet) { store('subs', t ? t.key : 'off'); }
    if (P.hls) { try { P.hls.subtitleTrack = t && t.hlsIndex !== undefined ? t.hlsIndex : -1; P.hls.subtitleDisplay = false; } catch (e) {} }
    [].forEach.call(video.textTracks, function (tt) { if (tt.kind === 'captions') { tt.mode = t && t.tt === tt ? 'hidden' : 'disabled'; } });
    if (t && t.url && !t.cues) {
      t.cues = [];
      fetch(t.url).then(function (r) { return r.text(); }).then(function (txt) { t.cues = parseVtt(txt); }).catch(function () {});
    }
    if (P.en) { P.en.selected = !!(t && t.key === 'en'); }
    P.subsLast = null;
    menuTracks();
  }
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
      var shift = t.key === 'en' ? P.en && P.en.base || 0 : 0;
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
  function menuTracks() {
    var box = $('pTracks');
    box.innerHTML = '';
    P.tracks.forEach(function (t, i) {
      box.appendChild(h('button', { class: i === P.cur ? 'on' : '', onclick: function () { selectTrack(i); } }, [t.label, t.note ? h('small', { text: t.note }) : null]));
    });
    box.appendChild(h('button', { class: P.cur < 0 ? 'on' : '', onclick: function () { selectTrack(-1); } }, ['Av']));
    if (P.en && P.en.jobId && CAN_HOVER) {  // with a mouse: a computer, where the comparison is readable
      box.appendChild(h('a', { class: 'menu-link', href: '#/granska/' + P.en.jobId, text: 'Granska texterna →' }));
    }
  }
  $('pSubsBtn').onclick = function (e) { e.stopPropagation(); menuTracks(); $('pMenu').classList.toggle('hidden'); wake(); };
  $('pMenu').addEventListener('mousemove', function (e) { e.stopPropagation(); playerEl.classList.remove('idle'); });
  function applySubSize() {
    var s = store('subsize') || 'm';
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
    P.subsLast = null;
  }
  $('pEarlier').onclick = function () { shiftEnglish(-0.5); };
  $('pLater').onclick = function () { shiftEnglish(0.5); };

  /* ---------------- English: OpenSubtitles / Whisper via this PC */
  function stopEnglish() { if (P.en) { P.en.gen = -1; clearTimeout(P.en.timer); } P.en = null; }
  function startEnglish() {
    stopEnglish();
    // The first seconds play without waiting for Whisper (live: the first 30 s): the picture comes first, the text catches up.
    var en = P.en = { gen: Math.random(), t0: Date.now(), version: '', source: null, covered: [], complete: false, held: false, user: 0, base: 0, clock: null,
                      graceTo: P.live ? 0 : Math.max(0, resumeAt()) + 8, graceUntil: P.live ? Date.now() + 30000 : 0,
                      selected: P.cur >= 0 && P.tracks[P.cur].key === 'en', job: null, status: 'pending' };
    $('pShift').textContent = '0,0 s';
    var track = P.tracks[0], gen = en.gen;
    if (P.live) {
      en.path = '/api/live/' + P.id + '/cues';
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
          track.note = 'servern svarar inte – försöker igen'; if (!$('pMenu').classList.contains('hidden')) { menuTracks(); }
          en.timer = setTimeout(function () { ask(n + 1); }, Math.min(15000, 2000 * (n + 1)));
        });
    }
    function liveClock() {
      try { if (P.hls && P.hls.playingDate) { return P.hls.playingDate.getTime() / 1000 - video.currentTime; } } catch (e) {}
      return null;
    }
    function poll() {
      if (en.gen !== gen) { return; }
      var pos = video.currentTime;
      if (P.live) {
        var c = video.readyState >= 2 ? liveClock() : null;
        if (c !== null && (en.clock === null || Math.abs(c - en.clock) > 0.25)) { en.clock = c; en.base = en.user - c; P.subsLast = null; }
        pos = en.clock === null ? NaN : pos + en.clock;
      }
      var steer = en.selected && video.readyState >= 2 && !video.seeking && isFinite(pos), lost = false;
      api(en.path + '?have=' + encodeURIComponent(en.version) + (steer ? '&pos=' + pos.toFixed(1) : '')).then(function (d) {
        if (en.gen !== gen) { return; }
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
        if (en.gen !== gen) { return; }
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
    if (!en.selected || en.source !== 'whisper' || en.status === 'error' || en.error) { if (en.held) { release(); } return; }
    var t = video.currentTime, now = Date.now();
    if (!video.paused && !covered(t, 1) && !(en.noHoldUntil > now) && !(t < en.graceTo) && !(now < en.graceUntil)) { en.held = true; en.heldAt = now; video.pause(); wait('Översätter till engelska…'); }
    else if (en.held && covered(t, 6)) { release(); }
    else if (en.held) {
      var ahead = P.live ? firstCoveredAfter(t) : null;
      if (ahead !== null) { video.currentTime = ahead; }  // live: the English starts later than the picture, so go there
      else if (now - en.heldAt > 45000) { en.noHoldUntil = now + 60000; release(); }  // never freeze the picture for long
    }
  }, 250);

  /* ================================================================ start */
  route(false);
})();

/* undertext – from one screen to the next. The same file on every device: a screen (TV, Xbox, computer) says what it
 * shows and does what a phone asks. A phone is used as the app it is: connected to a screen, what is chosen in it
 * plays there, and #/fjarr has pause, the place in the film and the subtitles. What a screen plays can be gone on with
 * on the phone, and the other way round.
 * app/link.py passes it on. ES5 only (the TV's browser is Chromium 38). */
(function () {
  'use strict';
  var A = window.SG, W = window;
  if (!A || !W.WebSocket) { return; }
  var h = A.h, $ = function (id) { return document.getElementById(id); };
  var IS_TV = !!W.LG_TV, IS_XBOX = /Xbox/i.test(navigator.userAgent);
  var PHONE = !IS_TV && !IS_XBOX && !!(W.matchMedia && W.matchMedia('(hover: none) and (pointer: coarse)').matches);
  var ws = null, tries = 0, timer = null;

  function about(m) {  // what the other device needs to know of a title
    var o = {};
    ['title', 'show', 'sub', 'img', 'path', 'showPath', 'sn', 'en', 'live', 'video'].forEach(function (k) { if (m && m[k] != null) { o[k] = m[k]; } });
    return o;
  }
  function send(o) { if (ws && ws.readyState === 1) { ws.send(JSON.stringify(o)); return true; } return false; }
  function connect() {
    clearTimeout(timer);
    if (ws && ws.readyState < 2) { return; }
    var me;
    try { me = ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/api/link'); } catch (e) { return; }
    me.onopen = function () { tries = 0; hello(); };
    me.onmessage = function (e) { var m; try { m = JSON.parse(e.data); } catch (x) { return; } if (me === ws) { take(m); } };
    me.onclose = function () {
      if (me !== ws) { return; }
      ws = null; gone();
      clearTimeout(timer); timer = setTimeout(connect, Math.min(30000, 1000 * Math.pow(2, tries++)));
    };
  }
  document.addEventListener('visibilitychange', function () { if (!document.hidden) { tries = 0; connect(); } });
  W.addEventListener('online', function () { tries = 0; connect(); });

  var hello, take, gone;
  if (PHONE) { phone(); } else { screenSide(); }
  if (document.readyState === 'complete') { connect(); } else { W.addEventListener('load', connect); }  // (the page's own data first)

  /* ================================================================ a screen */
  function screenSide() {
    var P = A.P, video = A.video, listened = 0, last = '', lastT = 0, lastAt = 0, watch = null;
    var id = '';  // (one for each window: kept through a reload, not shared by two windows of one browser)
    try { id = sessionStorage.getItem('sg.linkId') || ''; } catch (e) {}
    if (!id) { id = Math.random().toString(36).slice(2, 12); try { sessionStorage.setItem('sg.linkId', id); } catch (e) {} }
    hello = function () {
      last = '';
      send({ role: 'screen', id: id, name: IS_TV ? 'TV:n' : IS_XBOX ? 'Xbox' : 'Datorn' });
      look();
    };
    gone = function () { listened = 0; };
    take = function (m) {
      if (typeof m.phones === 'number') { listened = m.phones; last = ''; look(); return; }
      if (typeof m['do'] === 'string') { act(m); setTimeout(look, 30); setTimeout(look, 250); }
    };
    function now() {
      var s = { play: P.open ? P.id : '' }, r;
      if (!P.open) { return s; }
      s.paused = video.paused; s.live = !!P.live; s.ch = !!P.iptv;
      s.show = $('pShow').textContent; s.ep = $('pEp').textContent;
      s.img = P.meta && P.meta.img ? A.img(P.meta.img, 640, 'wide') : '';
      s.wait = $('pWait').classList.contains('hidden') ? '' : $('pWaitText').textContent || 'Laddar…';
      s.next = !!(P.meta && P.meta.next);
      s.meta = about(P.meta); if (s.next) { s.meta.next = about(P.meta.next); }
      s.tracks = P.tracks.map(function (t) { return t.label; });
      s.on = P.cur; s.want = -1;
      if (P.svWant) { P.tracks.forEach(function (t, i) { if (t.site) { s.want = i; } }); }
      s.size = A.subSize();
      if (P.en && P.en.selected && P.cur >= 0) { s.shift = P.en.user || 0; }
      if (canFull) { s.full = !!A.fsEl(); }
      if (A.CAN_HOVER) { s.vol = video.muted ? 0 : video.volume; }
      r = isFinite(video.duration) ? Math.round(video.duration) : 0;
      s.d = P.live ? 0 : r;
      return s;
    }
    /* What is shown, when it has changed. The place in a film is sent now and then, and at once after a jump:
       the phone counts on by itself between. */
    function look() {
      if (!ws || ws.readyState !== 1) { return; }
      var s = now(), key, t = video.currentTime || 0, due = Date.now() - lastAt;
      if (!listened) { s = { play: s.play, paused: s.paused, show: s.show }; }
      key = JSON.stringify(s);
      var should = lastT + (s.paused || s.wait ? 0 : due / 1000);
      if (key === last && (!listened || !s.play || (Math.abs(t - should) < 1.5 && due < 15000))) { return; }
      last = key; lastT = t; lastAt = Date.now();
      s.t = Math.round(t * 10) / 10;
      send({ state: s });
    }
    setInterval(function () { if (listened) { look(); } }, 500);
    setInterval(look, 5000);

    /* Full screen, asked for from the phone. A browser gives it only for a press on its own device: tried, and when it
       is refused the screen asks for that one press. It then stays, also when the next film is chosen. */
    var root = document.documentElement, asking = null;
    var canFull = !IS_TV && !!(root.requestFullscreen || root.webkitRequestFullscreen);
    function noAsk() { if (asking) { asking.remove(); asking = null; document.removeEventListener('keydown', pressed, true); } }
    function pressed(e) { e.preventDefault(); e.stopPropagation(); if (e.type === 'keydown' && e.key === 'Escape') { noAsk(); return; } noAsk(); enter(function () { W.FS_KEEP = false; }); }
    function enter(refused) {
      W.FS_KEEP = true;
      try {
        var p = (root.requestFullscreen || root.webkitRequestFullscreen).call(root);
        if (p && p.catch) { p.catch(refused); }
      } catch (e) { refused(); }
    }
    function full(on) {
      noAsk();
      if (!canFull || !!A.fsEl() === on) { return; }
      if (!on) { W.FS_KEEP = false; A.fsExit(); return; }
      enter(function () {
        if (A.fsEl()) { return; }
        W.FS_KEEP = false; noAsk();
        var press = IS_XBOX ? 'Tryck på A för helskärm' : 'Klicka eller tryck på en tangent för helskärm';
        asking = h('button', { type: 'button', style: 'position:fixed;top:0;right:0;bottom:0;left:0;z-index:200;display:flex;align-items:center;justify-content:center;background:rgba(0,0,0,.55);color:#fff;font-size:30px;font-weight:700', text: press, onclick: pressed });
        document.body.appendChild(asking);
        document.addEventListener('keydown', pressed, true);
        var mine = asking; setTimeout(function () { if (asking === mine) { noAsk(); } }, 30000);
        send({ say: 'Tryck en gång på ' + (IS_XBOX ? 'A på handkontrollen' : 'datorn') + '. Sedan stannar helskärmen kvar.' });
      });
    }
    ['fullscreenchange', 'webkitfullscreenchange'].forEach(function (n) { document.addEventListener(n, function () { if (!A.fsEl()) { W.FS_KEEP = false; } look(); }); });
    function act(m) {
      var v = m.v;
      switch (m['do']) {
        case 'play': if (P.open && video.paused) { A.togglePlay(); } return;
        case 'pause': if (P.open && !video.paused) { A.togglePlay(); } return;
        case 'skip': if (P.open && isFinite(v)) { A.skip(+v); } return;
        case 'seek': if (P.open && !P.live && isFinite(v) && video.duration) { video.currentTime = Math.max(0, Math.min(video.duration - 1, +v)); } return;
        case 'next': if (P.open && P.meta && P.meta.next) { A.goNext(); } return;
        case 'channel': if (P.iptv) { A.zap(v > 0 ? 1 : -1); } return;
        case 'track': if (P.open && v < P.tracks.length) { A.selectTrack(+v); } return;
        case 'size': if (P.open) { A.subSize(v); } return;
        case 'shift': if (P.open && isFinite(v)) { A.shiftSubs(Math.max(-5, Math.min(5, +v))); } return;
        case 'full': full(!!v); return;
        case 'vol': if (A.CAN_HOVER && isFinite(v)) { A.setVol(+v); } return;
        case 'stop': if (P.open) { A.leave(); } return;
        case 'open': open(m); return;
      }
    }
    function open(m) {
      if (typeof m.v !== 'string' || !/^[\w-]+$/.test(m.v)) { return; }
      var to = 0;
      if (m.at && typeof m.at === 'object' && m.at.t > 0) { m.at.at = Date.now(); A.saveProgress(m.v, m.at); to = m.meta && m.meta.fromStart ? 0 : A.goesOn(m.v, m.at); }  // (where the phone was in it)
      if (P.open && P.id === m.v) {
        if ((to || (m.meta && m.meta.fromStart)) && !P.live && video.duration > to) { video.currentTime = to; }
        if (video.paused) { A.togglePlay(); }
        return;
      }
      if (m.list && m.list.length) { A.channels(m.list); }
      A.openHere(m.v, m.meta && typeof m.meta === 'object' ? m.meta : {});
    }
    /* A browser plays with sound only after something was pressed on that very page: the phone says so. */
    A.onRefused = function () { send({ say: 'Tryck en gång på ' + (IS_XBOX ? 'A på handkontrollen' : 'skärmen') + ' så börjar det spela.' }); };
  }

  /* ================================================================ a phone */
  function phone() {
    document.head.appendChild(h('link', { rel: 'stylesheet', href: 'link.css?v=5' }));
    var screens = [], online = false, page = null, drawn = '', bar = null, later = null, top = null;
    var chosen = '', to = A.store('linkTo');  // the screen connected to, by name (the TV is another window each time its app starts)
    if (to && typeof to === 'object' && Date.now() - to.at < 3 * 3600000) { chosen = to.n; }  // (not still the TV the next evening, in bed)
    function connectTo(name) { chosen = name; A.store('linkTo', name ? { n: name, at: Date.now() } : null); draw(); }
    hello = function () { online = true; send({ role: 'phone' }); };
    gone = function () { online = false; screens = []; draw(); };
    take = function (m) {
      if (m.screens) {
        var seen = {};
        screens = m.screens.map(function (s) {
          var n = seen[s.name] = (seen[s.name] || 0) + 1;
          return { id: s.id, name: n > 1 ? s.name + ' ' + n : s.name, state: s.state || {}, at: Date.now() };
        });
        if (later) { var f = later; later = null; f(); }
      } else if (m.state) { screens.forEach(function (s) { if (s.id === m.id) { s.state = m.state; s.at = Date.now(); } }); }
      else if (m.say) { A.toast(m.say, 6000); return; }
      draw();
    };
    function connected() { return screens.filter(function (s) { return s.name === chosen; })[0] || null; }
    function playing() { return screens.filter(function (s) { return s.state.play; })[0] || null; }
    function target() { return connected() || playing(); }  // whose picture the page and the bar are about
    function tell(what, v, more) {
      var t = target(), o = { to: t && t.id, 'do': what, v: v }, k;
      for (k in more || {}) { o[k] = more[k]; }
      if (!t || !send(o)) { A.toast('Ingen kontakt med skärmen just nu'); connect(); return false; }
      return true;
    }
    function buzz() { if (navigator.vibrate) { try { navigator.vibrate(12); } catch (e) {} } }
    function place(s) {
      var t = s.state.t || 0;
      if (!s.state.paused && !s.state.wait) { t += (Date.now() - s.at) / 1000; }
      return s.state.d ? Math.min(t, s.state.d) : t;
    }
    var IC = {
      cast: '<svg viewBox="0 0 24 24"><path d="M1 18v3h3c0-1.66-1.34-3-3-3zm0-4v2c2.76 0 5 2.24 5 5h2c0-3.87-3.13-7-7-7zm0-4v2c4.97 0 9 4.03 9 9h2c0-6.08-4.93-11-11-11zm20-7H3c-1.1 0-2 .9-2 2v3h2V5h18v14h-7v2h7c1.1 0 2-.9 2-2V5c0-1.1-.9-2-2-2z"/></svg>',
      stop: '<svg viewBox="0 0 24 24"><path d="M6 6h12v12H6z"/></svg>',
      up: '<svg viewBox="0 0 24 24"><path d="M7.41 15.41 12 10.83l4.59 4.58L18 14l-6-6-6 6z"/></svg>',
      down: '<svg viewBox="0 0 24 24"><path d="M7.41 8.59 12 13.17l4.59-4.58L18 10l-6 6-6-6z"/></svg>',
      play: '<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>',
      pause: '<svg viewBox="0 0 24 24"><path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/></svg>',
      next: '<svg viewBox="0 0 24 24"><path d="M6 18l8.5-6L6 6v12zM16 6v12h2V6h-2z"/></svg>',
      rew: $('pRew').innerHTML, fwd: $('pFwd').innerHTML,
      share: '<svg viewBox="0 0 24 24"><path d="M12 2l4.5 4.5-1.4 1.4L13 5.8V15h-2V5.8L8.9 7.9 7.5 6.5zM5 10h3v2H7v8h10v-8h-1v-2h3v12H5z"/></svg>',
      more: '<svg viewBox="0 0 24 24"><path d="M12 4a2 2 0 1 1 0 4 2 2 0 0 1 0-4zm0 6a2 2 0 1 1 0 4 2 2 0 0 1 0-4zm0 6a2 2 0 1 1 0 4 2 2 0 0 1 0-4z"/></svg>'
    };
    function onRemote() { return /^#\/fjarr/.test(location.hash); }
    function draw() { drawBar(); drawTo(); drawPage(); if (top) { top.classList.toggle('on', !!connected()); } }

    /* ---------------- the bar at the bottom of every page */
    var barText, barHere, barPlay, barAt;
    function drawBar() {
      var t = target(), mine = !!t && t === connected(), show = !!t && !onRemote() && !A.P.open;
      if (!bar) {
        if (!show) { return; }
        barHere = h('button', { class: 'btn btn-play btn-small', onclick: function () { buzz(); var s = target(); if (s) { takeOver(s); } } });
        barPlay = h('button', { class: 'lk-round', onclick: pauseOrPlay });
        barText = h('button', { class: 'lk-bar-text', onclick: function () { var s = target(); if (s && s.state.play) { location.hash = '#/fjarr'; } else { pick(); } } });
        barAt = h('i');
        bar = h('div', { id: 'lkBar', html: IC.cast }, [barText, barHere, barPlay, barAt]);
        document.body.appendChild(bar);
      }
      bar.classList.toggle('hidden', !show); document.body.classList.toggle('lk-has-bar', show);
      if (!show) { return; }
      var s = t.state;
      barText.innerHTML = '';
      barText.appendChild(h('b', { text: s.play ? s.show || 'Spelar' : 'Ansluten till ' + t.name }));
      barText.appendChild(h('small', { text: !s.play ? 'Det du väljer spelas där' : s.wait || (s.paused ? 'Pausad på ' : 'Spelas på ') + t.name + (s.paused && s.d ? ' · ' + A.fmt(s.t || 0) : '') }));
      barHere.classList.toggle('hidden', mine); barPlay.classList.toggle('hidden', !mine || !s.play);
      barAt.style.width = s.play && s.d ? Math.min(100, 100 * place(t) / s.d).toFixed(1) + '%' : '0';
      barHere.textContent = s.live ? 'Titta här' : 'Fortsätt här';
      barPlay.innerHTML = s.paused ? IC.play : IC.pause;
      barPlay.setAttribute('aria-label', s.paused ? 'Spela' : 'Pausa');
    }
    function pauseOrPlay() {
      buzz();
      var s = target();
      if (!s || !tell(s.state.paused ? 'play' : 'pause')) { return; }
      s.state.t = place(s); s.at = Date.now(); s.state.paused = !s.state.paused; draw();  // (shown at once: the screen's own word follows)
    }

    /* ---------------- played in the app while connected: it plays on the screen */
    function clean(meta) {
      var o = JSON.parse(JSON.stringify(meta || {}));
      delete o.tried; delete o.sure; delete o.detour;
      return o;
    }
    function openOn(s, id, meta, at, list) {
      connectTo(s.name);
      if (!tell('open', id, { meta: meta, at: at, list: list })) { return; }
      s.state = { play: id, show: meta.show || meta.title || '', ep: meta.show && meta.title !== meta.show ? meta.title || '' : meta.sub || '', img: meta.img ? A.img(meta.img, 640, 'wide') : '',
                  live: !!meta.live, ch: /^iptv-/.test(id), wait: 'Startar på ' + s.name + '…', tracks: [], on: -1, want: -1, meta: about(meta) };
      s.at = Date.now();
      if (onRemote()) { draw(); } else { location.hash = '#/fjarr'; }
    }
    function playThere(id, meta, list) {
      if (!chosen) { return false; }
      var s = connected();
      function go(x) { openOn(x, id, clean(meta), meta.fromStart ? null : A.progressOf(id) || null, /^iptv-/.test(id) ? list : null); }
      if (s) { go(s); return true; }
      if (online) { return false; }  // (that screen is off: here, then)
      // Just out of the pocket: the line to the server is on its way back.
      var t = setTimeout(function () { later = null; A.openHere(id, meta); }, 2000);
      later = function () { clearTimeout(t); var x = connected(); if (x) { go(x); } else { A.openHere(id, meta); } };
      connect();
      return true;
    }

    /* ---------------- from the screen to the phone, and from the phone's player to a screen */
    function takeOver(s) {
      var st = s.state, id = st.play, list = /^(vod|iptv)-/.test(id), meta = st.meta || { title: st.ep || st.show, show: st.show }, note, k, asked = Date.now();
      if (!st.live && st.d) {
        note = { t: place(s), d: st.d, at: Date.now(), done: false };
        for (k in meta) { note[k] = meta[k]; }
        A.saveProgress(id, note);
      }
      if (st.img && !meta.img) { meta.img = st.img; }
      connectTo('');
      // SVT's stays paused on the screen. A list has one connection: the screen lets go of it before the phone asks.
      send({ to: s.id, 'do': list || st.live ? 'stop' : 'pause' });
      function here() {
        if (onRemote()) { location.replace('#/'); setTimeout(function () { A.openHere(id, meta); }, 30); } else { A.openHere(id, meta); }
      }
      if (!list) { here(); return; }
      (function wait() {
        var now = screens.filter(function (x) { return x.id === s.id; })[0];
        if (now && now.state.play === id && Date.now() - asked < 1500) { setTimeout(wait, 50); return; }
        setTimeout(here, 200);
      }());
    }
    function sendTo(s) {
      var P = A.P, id = P.id, meta = clean(P.meta), at = null, list = P.iptv ? A.zapList() : null;
      delete meta.fromStart;
      if (!P.live) { A.video.pause(); A.saveNow(); at = A.progressOf(id); }
      shut(); connectTo(s.name);
      location.replace('#/fjarr');  // (closes the player: what it had of the list's connection is let go of)
      setTimeout(function () { openOn(s, id, meta, at, list); }, /^(vod|iptv)-/.test(id) ? 600 : 50);
    }
    var toBtn = h('button', { id: 'lkTo', class: 'pill hidden', onclick: function (e) { e.stopPropagation(); buzz(); if (screens.length === 1) { sendTo(screens[0]); } else { pick(); } } });
    $('pTop').appendChild(toBtn);
    function drawTo() {
      toBtn.classList.toggle('hidden', !screens.length);
      if (screens.length) { toBtn.textContent = (A.P.live ? 'Titta på ' : 'Fortsätt på ') + (screens.length === 1 ? screens[0].name : '…'); }
    }
    W.addEventListener('hashchange', function () { setTimeout(function () { draw(); installSoon(); }, 0); });

    /* ---------------- what the screen plays: #/fjarr */
    function btn(cls, icon, label, fn) {
      return h('button', { class: cls, 'aria-label': label, onclick: function () { buzz(); fn(); } }, [h('span', { html: icon })]);
    }
    var E = {}, drag = null;
    function build(root) {
      page = root; drawn = ''; root.innerHTML = '';
      E.title = h('h1', { class: 'page-title' });
      E.emptyText = h('p');
      E.empty = h('div', { class: 'lk-empty' }, [E.emptyText, h('a', { class: 'btn btn-play', href: '#/', text: 'Välj något' })]);
      E.img = h('img', { alt: '' }); E.img.onerror = function () { E.img.classList.add('hidden'); };
      E.show = h('b'); E.ep = h('span');
      E.now = h('div', { class: 'lk-now' }, [E.img, E.show, E.ep]);
      E.bar = h('input', { type: 'range', min: '0', max: '1', step: '1', 'aria-label': 'Plats i programmet' });
      E.t = h('span'); E.d = h('span');
      E.bar.addEventListener('input', function () { drag = +E.bar.value; tick(); });
      E.bar.addEventListener('change', function () { var s = target(), v = +E.bar.value; drag = null; if (s && tell('seek', v)) { s.state.t = v; s.at = Date.now(); } tick(); });
      E.time = h('div', { class: 'lk-time' }, [E.bar, h('div', {}, [E.t, E.d])]);
      E.play = h('button', { class: 'lk-play', 'aria-label': 'Spela eller pausa', onclick: pauseOrPlay }, [h('span')]);
      E.next = btn('lk-round', IC.next, 'Nästa avsnitt', function () { tell('next'); });
      E.stop = btn('lk-round', IC.stop, 'Avsluta på skärmen', function () { if (tell('stop')) { history.back(); } });
      E.rew = btn('lk-round', IC.rew, '10 sekunder bakåt', function () { tell('skip', -10); });
      E.fwd = btn('lk-round', IC.fwd, '10 sekunder framåt', function () { tell('skip', 10); });
      E.chUp = btn('lk-round', IC.up, 'Nästa kanal', function () { tell('channel', 1); });
      E.chDown = btn('lk-round', IC.down, 'Föregående kanal', function () { tell('channel', -1); });
      E.keys = h('div', { class: 'lk-keys' }, [E.stop, E.chDown, E.rew, E.play, E.fwd, E.chUp, E.next]);
      E.tracks = h('div', { class: 'seg lk-tracks' });
      E.sizes = h('div', { class: 'seg' }, [['s', 'Liten'], ['m', 'Mellan'], ['l', 'Stor']].map(function (x) {
        return h('button', { text: x[1], 'data-size': x[0], onclick: function () { buzz(); tell('size', x[0]); } });
      }));
      E.shift = h('span');
      E.shiftBox = h('div', {}, [h('h2', { text: 'Textens tid' }), h('div', { class: 'seg' }, [
        h('button', { text: '−0,5 s', 'aria-label': 'Texten en halv sekund tidigare', onclick: function () { buzz(); tell('shift', -0.5); } }), E.shift,
        h('button', { text: '+0,5 s', 'aria-label': 'Texten en halv sekund senare', onclick: function () { buzz(); tell('shift', 0.5); } })])]);
      E.sizeBox = h('div', {}, [h('h2', { text: 'Textens storlek' }), E.sizes]);
      E.text = h('div', {}, [h('h2', { text: 'Textning' }), E.tracks, E.sizeBox, E.shiftBox]);
      E.full = h('button', { class: 'btn btn-ghost lk-here', onclick: function () { buzz(); var s = target(); if (s) { tell('full', !s.state.full); } } });
      E.vol = h('input', { type: 'range', min: '0', max: '1', step: '0.05', 'aria-label': 'Volym' });
      E.vol.addEventListener('input', function () { tell('vol', +E.vol.value); });
      E.volBox = h('div', { class: 'lk-vol' }, [h('h2', { text: 'Volym' }), E.vol]);
      E.here = h('button', { class: 'btn btn-ghost lk-here', onclick: function () { buzz(); var s = target(); if (s) { takeOver(s); } } });
      E.all = h('div', { class: 'lk-all' }, [E.now, E.time, E.keys, E.full, E.text, E.volBox, E.here]);
      root.appendChild(h('div', { class: 'lk page-pad' }, [E.title, E.empty, E.all]));
      root._onShow = draw;
      draw();
    }
    function drawPage() {
      if (!page || !onRemote()) { return; }
      var t = target(), s = t && t.state, on = !!(s && s.play);
      E.title.textContent = on ? (s.paused ? 'Pausad på ' : 'Spelas på ') + t.name : t ? t.name : 'Ingen skärm är på';
      E.empty.classList.toggle('hidden', on); E.all.classList.toggle('hidden', !on);
      if (!on) { E.emptyText.textContent = t ? 'Det du väljer i appen spelas på ' + t.name + '.' : 'Öppna ' + (W.BRAND || 'undertext') + ' på TV:n eller i Edge på Xbox. Då kan du välja den här.'; return; }
      var key = JSON.stringify([t.id, s.tracks, s.on, s.want]);
      if (key !== drawn) {  // (the buttons are made again only when they are others: a thumb may be on one)
        drawn = key;
        E.tracks.innerHTML = '';
        (s.tracks || []).concat(['Av']).forEach(function (name, i, all) {
          var off = i === all.length - 1, sel = s.want >= 0 ? i === s.want : off ? s.on < 0 : i === s.on;
          E.tracks.appendChild(h('button', { class: sel ? 'on' : '', text: name, onclick: function () { buzz(); tell('track', off ? -1 : i); } }));
        });
      }
      E.text.classList.toggle('hidden', !(s.tracks || []).length);
      E.sizeBox.classList.toggle('hidden', !s.size || s.on < 0);
      [].forEach.call(E.sizes.children, function (b) { b.classList.toggle('on', b.getAttribute('data-size') === s.size); });
      E.shiftBox.classList.toggle('hidden', typeof s.shift !== 'number');
      if (typeof s.shift === 'number') { E.shift.textContent = (s.shift > 0 ? '+' : '') + s.shift.toFixed(1).replace('.', ',') + ' s'; }
      E.full.classList.toggle('hidden', typeof s.full !== 'boolean');
      E.full.textContent = s.full ? 'Lämna helskärm på ' + t.name : 'Helskärm på ' + t.name;
      E.time.classList.toggle('hidden', !s.d);
      E.volBox.classList.toggle('hidden', typeof s.vol !== 'number');
      E.show.textContent = s.show || ''; E.ep.textContent = s.wait || s.ep || '';
      if (E.img.getAttribute('data-of') !== (s.img || '')) { E.img.setAttribute('data-of', s.img || ''); E.img.classList.toggle('hidden', !s.img); if (s.img) { E.img.src = s.img; } }
      E.play.firstChild.innerHTML = s.paused ? IC.play : IC.pause;
      E.next.style.visibility = s.next && !s.ch ? '' : 'hidden';  // (its room stays: Play in the middle)
      E.rew.classList.toggle('hidden', !!s.ch); E.fwd.classList.toggle('hidden', !!s.ch);
      E.chUp.classList.toggle('hidden', !s.ch); E.chDown.classList.toggle('hidden', !s.ch);
      E.here.textContent = s.live ? 'Titta här i telefonen' : 'Fortsätt här i telefonen';
      if (document.activeElement !== E.vol && typeof s.vol === 'number') { E.vol.value = String(s.vol); }
      tick();
    }
    function tick() {
      var t = target();
      if (!page || !onRemote() || document.hidden || !t || !t.state.play || !t.state.d) { return; }
      var at = drag === null ? place(t) : drag;
      E.bar.max = String(t.state.d);
      if (drag === null) { E.bar.value = String(Math.round(at)); }
      E.bar.style.setProperty('--at', (100 * at / t.state.d) + '%');
      E.t.textContent = A.fmt(at); E.d.textContent = A.fmt(t.state.d);
    }
    setInterval(tick, 500);

    /* ---------------- where to watch: this phone or a screen that is on */
    var sheet = null;
    function shut() { if (sheet) { sheet.remove(); sheet = null; } }
    W.addEventListener('hashchange', shut);
    function pick() {
      shut();
      var here = connected(), inPlayer = A.P.open;
      function choice(name, on, fn) { return h('button', { class: 'lk-choice' + (on ? ' on' : ''), 'aria-pressed': on ? 'true' : 'false', text: name, onclick: function () { buzz(); shut(); fn(); } }); }
      var rows = [choice('Den här telefonen', !here, function () { connectTo(''); })];
      screens.forEach(function (s) { rows.push(choice(s.name, s === here, function () { if (inPlayer) { sendTo(s); } else { connectTo(s.name); } })); });
      if (!screens.length) { rows.push(h('p', { text: 'Öppna ' + (W.BRAND || 'undertext') + ' på TV:n eller i Edge på Xbox, så går den att välja här.' })); }
      sheet = h('div', { class: 'lk-sheet', onclick: function (e) { if (e.target === sheet) { shut(); } } }, [h('div', { role: 'dialog', 'aria-label': 'Titta på' }, [h('b', { text: 'Titta på' })].concat(rows))]);
      document.body.appendChild(sheet);
    }

    /* ---------------- on the home screen, as an app
       Android asks by itself, but only on a page with https (beforeinstallprompt). Elsewhere, and on every iPhone,
       only the browser's own menu can do it: then the way there is shown. */
    var offer = null, card = null;
    var app = navigator.standalone === true || W.matchMedia('(display-mode: standalone)').matches;
    W.addEventListener('beforeinstallprompt', function (e) { e.preventDefault(); offer = e; if (card) { card.remove(); card = null; } installSoon(); });
    W.addEventListener('appinstalled', function () { A.store('installAsked', Date.now() + 1e12); if (card) { card.remove(); card = null; } });
    function installSoon() {
      if (card) { card.classList.toggle('hidden', A.P.open || onRemote()); return; }
      if (app || A.P.open || onRemote() || sheet || A.store('quiet') === true || Date.now() - (A.store('installAsked') || 0) < 30 * 86400000) { return; }
      install();
    }
    function install() {
      var apple = /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
      var name = W.BRAND || 'undertext';
      function done() { A.store('installAsked', Date.now()); card.remove(); card = null; }
      var how = offer ? h('p', { text: 'Öppnas som en app, utan adressfältet.' })
        : h('p', {}, apple ? ['Tryck på ', h('i', { html: IC.share }), ' Dela och välj ', h('b', { text: 'Lägg till på hemskärmen' }), '.']
                           : ['Tryck på ', h('i', { html: IC.more }), ' i webbläsaren och välj ', h('b', { text: 'Lägg till på startskärmen' }), '.']);
      card = h('div', { id: 'lkInstall' }, [h('img', { src: '/brand/apple-touch-icon.png', alt: '', width: '52', height: '52' }),
        h('div', {}, [h('b', { text: 'Spara ' + name + ' på hemskärmen' }), how, h('div', { class: 'lk-btns' }, [
          offer ? h('button', { class: 'btn btn-play btn-small', text: 'Installera', onclick: function () { var o = offer; offer = null; done(); o.prompt(); } }) : null,
          h('button', { class: 'btn btn-ghost btn-small', text: offer ? 'Inte nu' : 'Okej', onclick: done })])])]);
      document.body.appendChild(card);
    }
    setTimeout(installSoon, 4000);

    top = h('button', { id: 'lkTop', 'aria-label': 'Välj var du tittar', html: IC.cast, onclick: function () { buzz(); pick(); } });
    $('top').insertBefore(top, $('searchForm').nextSibling);
    W.LINK = { page: build, play: playThere };
    if (W.LINK_PAGE) { build(W.LINK_PAGE); W.LINK_PAGE = null; }
  }
}());

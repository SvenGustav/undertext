/* svengustav on old LG TVs: the plain remote (arrows, OK, Back, ▶ ⏸ ⏪ ⏩ ■, CH+/CH−, colour keys).
 * Loaded after app.js. The web app is made for a pointer; this moves a focus mark between the things that
 * can be chosen instead, scrolls them into view, and gives the player TV-style keys. A Magic Remote's
 * pointer still works as a mouse. ES5 only (Chromium 38).
 *
 *   arrows       move between rows, tiles, buttons and links (sideways in a row scrolls the row)
 *   OK           choose
 *   Back         close the menu / the player / the drawer, else the previous page; on Start, twice to leave
 *   player       ← → 10 s back/forward when the controls are hidden, OK pause/play, ↑ ↓ show the controls
 *   ▶ ⏸ ⏪ ⏩ ■    play, pause, 10 s back, 10 s forward, stop
 *   CH+ / CH−    the next / previous channel (IPTV)
 *   red          subtitles menu      green  next episode
 *   yellow       English 0.5 s earlier   blue  English 0.5 s later
 */
(function () {
  'use strict';

  var FOCUSABLE = 'a[href], button, input, select, textarea, [tabindex], .ep, .channel, p.desc';
  var SKIP = '.arrow, .hidden, [tabindex="-1"], [disabled], iframe';
  var docEl = document.documentElement;
  function $(id) { return document.getElementById(id); }
  function hasClass(el, c) { return el && el.classList && el.classList.contains(c); }
  function topH() { var t = $('top'); return t ? t.offsetHeight : 72; }
  function playerOpen() { var p = $('player'); return p && !hasClass(p, 'hidden'); }

  /* ---------------------------------------------------------------- screen size
     The layout is made for 1920×1080 (the TV's app screen). Should the window be another size, zoom it. */
  function fit() {
    var z = window.innerWidth / 1920;
    docEl.style.zoom = Math.abs(z - 1) > 0.02 ? String(z) : '';
  }
  window.addEventListener('resize', fit);
  fit();

  /* ---------------------------------------------------------------- clickable boxes get a tab stop */
  function tabStops(root) {
    var list = (root || document).querySelectorAll('.ep, .channel, p.desc');
    for (var i = 0; i < list.length; i++) {
      if (!list[i].hasAttribute('tabindex') && list[i].tagName !== 'A') { list[i].setAttribute('tabindex', '0'); }
    }
  }

  /* ---------------------------------------------------------------- images only when near the screen
     (app.js gives row pictures a data-src on the TV, so a long start page doesn't fill the TV's memory) */
  var lazyPending = false;
  function lazy() {
    lazyPending = false;
    var imgs = document.querySelectorAll('img[data-src]'), vw = window.innerWidth, vh = window.innerHeight;
    for (var i = 0; i < imgs.length; i++) {
      var im = imgs[i], r = im.getBoundingClientRect();
      if (!r.width && !r.height) { var p = im.parentNode; r = p && p.getBoundingClientRect ? p.getBoundingClientRect() : r; }
      if ((r.width || r.height) && r.bottom > -vh * 0.6 && r.top < vh * 1.8 && r.right > -vw * 0.5 && r.left < vw * 1.6) {
        im.src = im.getAttribute('data-src');
        im.removeAttribute('data-src');
      }
    }
  }
  function lazySoon() { if (!lazyPending) { lazyPending = true; setTimeout(lazy, 80); } }
  window.addEventListener('scroll', lazySoon, true);
  setInterval(lazy, 700);



  /* ---------------------------------------------------------------- text boxes
     Read-only until OK is pressed on one, so the TV's keyboard doesn't jump up when the focus only passes by. */
  var search = $('searchInput');
  function textBox(el) {
    return el && (el.tagName === 'TEXTAREA' || (el.tagName === 'INPUT' && !/^(checkbox|radio|button|submit|file|range|color|hidden)$/i.test(el.type)));
  }
  function guard(root) {
    var list = (root || document).querySelectorAll('input, textarea');
    for (var i = 0; i < list.length; i++) {
      var el = list[i];
      if (!textBox(el) || el.getAttribute('data-tv')) { continue; }
      el.setAttribute('data-tv', '1');
      if (document.activeElement !== el) { el.setAttribute('readonly', ''); }
      el.addEventListener('blur', function () { this.setAttribute('readonly', ''); });
      el.addEventListener('mousedown', function () { this.removeAttribute('readonly'); });
    }
  }
  function openBox(el) { el.blur(); el.removeAttribute('readonly'); el.focus(); }  // (blur first: it locks the box again)
  function typing(el) {
    return el && (el.tagName === 'TEXTAREA' || (el.tagName === 'INPUT' && !/^(checkbox|radio|button|submit|file)$/i.test(el.type))) && !el.hasAttribute('readonly');
  }

  new MutationObserver(function () { tabStops(); guard(); lazySoon(); }).observe(document.body, { childList: true, subtree: true });
  tabStops();
  guard();

  /* ---------------------------------------------------------------- what can be chosen now */
  function shown(el) {
    if (el.matches(SKIP)) { return false; }
    if (!el.offsetWidth && !el.offsetHeight) { return false; }
    for (var e = el; e && e !== document.body; e = e.parentNode) {
      if (hasClass(e, 'hidden')) { return false; }
      if (e !== el && e.matches('a, button')) { return false; }  // a link inside a card: the card itself is the stop
    }
    var cs = window.getComputedStyle(el);
    return cs.visibility !== 'hidden' && cs.opacity !== '0';
  }
  function layer() {  // the part of the page that has the remote's attention
    var m;
    if (playerOpen()) {
      if (!hasClass($('pMsg'), 'hidden')) { return $('pMsg'); }
      if (!hasClass($('pMenu'), 'hidden')) { return $('pMenu'); }
      return $('player');
    }
    if ((m = document.querySelector('.iptv-drawer'))) { return m; }
    return document.body;
  }
  // Everything focusable in the layer, cheapest test first: a box with no size is hidden; the costlier
  // test (shown(): styles up the tree) only when `deep` (the start page has well over a thousand tiles).
  function raw(root) {
    var all = root.querySelectorAll(FOCUSABLE), out = [], pl = root === document.body ? $('player') : null;
    for (var i = 0; i < all.length; i++) {
      if (pl && pl.contains(all[i])) { continue; }
      out.push(all[i]);
    }
    return out;
  }
  /* ---------------------------------------------------------------- moving the focus */
  function rectOf(el) {
    var r = el.getBoundingClientRect();
    return { l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height, cx: r.left + r.width / 2, cy: r.top + r.height / 2 };
  }
  function stripOf(el) { return el && el.parentNode && hasClass(el.parentNode, 'strip') ? el.parentNode : null; }
  function next(cur, dir, root) {
    // Sideways in a row of tiles: simply the neighbour (most of the row is outside the screen).
    var strip = stripOf(cur);
    if (strip && (dir === 'left' || dir === 'right')) {
      var s = dir === 'left' ? cur.previousElementSibling : cur.nextElementSibling;
      while (s && !shown(s)) { s = dir === 'left' ? s.previousElementSibling : s.nextElementSibling; }
      if (s) { return s; }
      return null;
    }
    var a = rectOf(cur), list = raw(root), found = [], vw = window.innerWidth, vh = window.innerHeight;
    for (var i = 0; i < list.length; i++) {
      var el = list[i];
      if (el === cur) { continue; }
      var b = rectOf(el);
      if (!b.w && !b.h) { continue; }
      if (b.b < a.t - vh * 2 || b.t > a.b + vh * 2) { continue; }  // far away: never the nearest
      var main, side, overlap;
      if (dir === 'down') { main = b.t - a.b; overlap = Math.min(a.r, b.r) - Math.max(a.l, b.l); side = overlap > 0 ? 0 : Math.abs(b.cx - a.cx); if (b.cy <= a.cy + 2) { continue; } }
      else if (dir === 'up') { main = a.t - b.b; overlap = Math.min(a.r, b.r) - Math.max(a.l, b.l); side = overlap > 0 ? 0 : Math.abs(b.cx - a.cx); if (b.cy >= a.cy - 2) { continue; } }
      else if (dir === 'right') { main = b.l - a.r; overlap = Math.min(a.b, b.b) - Math.max(a.t, b.t); side = overlap > 0 ? 0 : Math.abs(b.cy - a.cy); if (b.cx <= a.cx + 2) { continue; } }
      else { main = a.l - b.r; overlap = Math.min(a.b, b.b) - Math.max(a.t, b.t); side = overlap > 0 ? 0 : Math.abs(b.cy - a.cy); if (b.cx >= a.cx - 2) { continue; } }
      if (main < -Math.min(a.h, a.w) / 2) { main = Math.abs(main) * 3; }  // overlapping boxes: possible, but last
      var score = Math.max(0, main) + side * 2.2;
      // Up/down into a row of tiles: one that is on the screen, the nearest to the left edge of where we are.
      if ((dir === 'up' || dir === 'down') && stripOf(el)) {
        if (b.r < 0 || b.l > vw) { continue; }
        score = Math.max(0, main) + Math.abs(b.l - Math.max(a.l, 0)) * 0.6;
      }
      found.push({ el: el, score: score });
    }
    found.sort(function (x, y) { return x.score - y.score; });
    for (var j = 0; j < found.length; j++) {
      var f = found[j].el;
      if (cur.contains(f) || f.contains(cur)) { continue; }
      if (shown(f)) { return f; }
    }
    return null;
  }

  var scrollingTo = null;
  function reveal(el) {
    var strip = stripOf(el), pad = 64, vw = window.innerWidth, vh = window.innerHeight, r;
    if (strip) {
      r = el.getBoundingClientRect();
      if (r.right > vw - pad) { strip.scrollLeft += r.right - (vw - pad); }
      else if (r.left < pad) { strip.scrollLeft -= pad - r.left; }
      if (!el.previousElementSibling) { strip.scrollLeft = 0; }
    }
    if (playerOpen() || el.closest('.iptv-drawer, #top')) { scrollInside(el); return; }
    r = el.getBoundingClientRect();
    var top = topH() + 20;
    if (window.scrollY < 4 && r.bottom < vh * 0.82) { return; }  // the top of the page: leave the banner in view
    if (r.top < top || r.bottom > vh - 40) {
      var y = window.scrollY + r.top - Math.max(top, Math.round(vh * 0.3) - (r.height > vh * 0.4 ? 0 : 0));
      if (r.height > vh * 0.5) { y = window.scrollY + r.top - top; }
      if (y < 0 || window.scrollY + r.top < vh * 0.45) { y = 0; }
      window.scrollTo(0, Math.max(0, y));
    }
  }
  function scrollInside(el) {  // a box that scrolls by itself (the subtitles menu, the schedule drawer, the IPTV side list)
    for (var p = el.parentNode; p && p !== document.body; p = p.parentNode) {
      if (p.scrollHeight > p.clientHeight + 4 && /(auto|scroll)/.test(window.getComputedStyle(p).overflowY)) {
        var r = el.getBoundingClientRect(), pr = p.getBoundingClientRect();
        if (r.top < pr.top + 10) { p.scrollTop -= pr.top + 10 - r.top; }
        else if (r.bottom > pr.bottom - 10) { p.scrollTop += r.bottom - (pr.bottom - 10); }
        return;
      }
    }
  }
  function focus(el) {
    if (!el) { return false; }
    var x = window.scrollX, y = window.scrollY;
    el.focus();
    if (window.scrollY !== y || window.scrollX !== x) { window.scrollTo(x, y); }  // ours, not the browser's jump
    reveal(el);
    remember(el);
    return true;
  }
  function current() {
    var a = document.activeElement;
    return a && a !== document.body && a !== docEl && layer().contains(a) && shown(a) ? a : null;
  }
  function firstIn(root) {  // where to start: Spela on a title page, else the first thing on screen below the top bar
    var list = raw(root), vh = window.innerHeight, vw = window.innerWidth, top = root === document.body ? topH() : -1, i, r, el;
    function onScreen(el) {
      r = el.getBoundingClientRect();
      return (r.width || r.height) && r.top >= top - 2 && r.bottom <= vh + 2 && r.left >= -2 && r.right <= vw + 2;
    }
    for (i = 0; i < list.length; i++) {
      el = list[i];
      if (hasClass(el, 'btn-play') && onScreen(el) && shown(el)) { return el; }
    }
    for (i = 0; i < list.length; i++) {
      el = list[i];
      if (textBox(el) || el.closest('#top')) { continue; }
      if (onScreen(el) && shown(el)) { return el; }
    }
    for (i = 0; i < list.length; i++) { if (!list[i].closest('#top') && shown(list[i])) { return list[i]; } }
    for (i = 0; i < list.length; i++) { if (shown(list[i])) { return list[i]; } }
    return null;
  }

  /* ---------------------------------------------------------------- remembering where we were, per page */
  var spots = {};
  function pathOf(el) {
    var parts = [];
    for (var e = el; e && e !== document.body; e = e.parentNode) {
      var i = 0, s = e;
      while ((s = s.previousElementSibling)) { i++; }
      parts.unshift(i);
    }
    return parts;
  }
  function byPath(parts) {
    var e = document.body;
    for (var i = 0; i < parts.length && e; i++) { e = e.children[parts[i]]; }
    return e || null;
  }
  function remember(el) {
    if (playerOpen() || !document.body.contains(el)) { return; }
    var st = stripOf(el);
    spots[location.hash || '#/'] = { path: pathOf(el), href: el.getAttribute('href'), y: window.scrollY, sx: st ? st.scrollLeft : 0 };
  }
  function restore() {
    var s = spots[location.hash || '#/'], el = null;
    if (s) {
      el = byPath(s.path);
      if (el && s.href && el.getAttribute('href') !== s.href) { el = document.querySelector('a[href="' + s.href.replace(/"/g, '\\"') + '"]'); }
      if (el && !shown(el)) { el = null; }
      if (el) {
        var st = stripOf(el); if (st) { st.scrollLeft = s.sx; }
        el.focus();
        if (Math.abs(window.scrollY - s.y) > 4) { window.scrollTo(0, s.y); }
        reveal(el);
        return;
      }
    }
    focus(firstIn(document.body));
  }
  // After a page change: wait for it to be drawn (no spinner or grey placeholders), then put the focus back.
  var settleTimer = null, routing = false;
  function afterRoute(old) {  // old: what the page showed before, so we wait for the new page, not see the old one
    clearTimeout(settleTimer);
    var t0 = Date.now();
    routing = true;
    (function wait() {
      if (playerOpen()) { routing = false; return; }
      var view = $('view');
      var busy = !view || !view.firstChild || view.querySelector('.spinner, .skeleton') || (old && view.firstChild === old && Date.now() - t0 < 2500);
      if (busy && Date.now() - t0 < 8000) { settleTimer = setTimeout(wait, 120); return; }
      settleTimer = setTimeout(function () { routing = false; if (!current()) { restore(); } }, 80);
    }());
  }
  window.addEventListener('hashchange', function () {
    if (/^#\/spela\//.test(location.hash)) { setTimeout(playerFocus, 400); return; }
    var a = document.activeElement;
    if (typing(a)) { return; }  // the search box opens the results page while one types: stay in the box
    if (a && a.blur && a !== document.body) { a.blur(); }
    afterRoute($('view') && $('view').firstChild);
  });

  /* ---------------------------------------------------------------- the player */
  function wake() {  // the controls come back as for a moving pointer
    var p = $('player');
    try { p.dispatchEvent(new MouseEvent('mousemove', { bubbles: true })); }
    catch (e) { var ev = document.createEvent('MouseEvents'); ev.initMouseEvent('mousemove', true, true, window, 0, 0, 0, 0, 0, false, false, false, false, 0, null); p.dispatchEvent(ev); }
  }
  function idle() { return hasClass($('player'), 'idle'); }
  function playerFocus() {
    if (!playerOpen()) { return; }
    var a = current();
    if (!a) { var pl = $('pPlay'); if (pl && shown(pl)) { pl.focus(); } }
  }
  function click(id) { var b = $(id); if (b && !hasClass(b, 'hidden')) { b.click(); return true; } return false; }
  function video() { return $('video'); }

  /* ---------------------------------------------------------------- leaving the app */
  var exitArmed = 0;
  function atStart() { return !location.hash || location.hash === '#/' || location.hash === '#'; }
  function toast(text) {
    var t = $('toast'); if (!t) { return; }
    t.textContent = text; t.classList.remove('hidden');
    clearTimeout(toast.timer); toast.timer = setTimeout(function () { t.classList.add('hidden'); }, 2200);
  }
  function back() {
    var d = document.querySelector('.iptv-drawer');
    if (d) { d.remove(); afterRoute(); return; }
    if (atStart()) {
      if (Date.now() - exitArmed < 2500) {
        try { if (window.webOS && window.webOS.platformBack) { window.webOS.platformBack(); return; } } catch (e) {}
        window.close();
        return;
      }
      exitArmed = Date.now();
      toast('Tryck Tillbaka igen för att stänga svengustav');
      return;
    }
    history.back();
  }

  /* ---------------------------------------------------------------- keys */
  var DIRS = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down' };
  function stop(e) { e.preventDefault(); e.stopPropagation(); if (e.stopImmediatePropagation) { e.stopImmediatePropagation(); } }

  window.addEventListener('keydown', function (e) {
    var k = e.key, dir = DIRS[k], a = document.activeElement, inPlayer = playerOpen();
    exitArmed = k === 'GoBack' || k === 'Escape' || k === 'Backspace' ? exitArmed : 0;

    // Typing in a text box: arrows move the caret, except up/down (and sideways at its ends), which leave it.
    if (typing(a)) {
      if (k === 'GoBack' || k === 'Escape') { stop(e); a.blur(); a.setAttribute('readonly', ''); focus(a); return; }
      if (!dir) { return; }
      var atEnd = a.selectionStart === a.value.length && a.selectionEnd === a.value.length, atStart0 = a.selectionStart === 0 && a.selectionEnd === 0;
      if ((dir === 'left' && !atStart0) || (dir === 'right' && !atEnd)) { return; }
    }

    if (inPlayer) {
      var v = video();
      if (k === 'MediaPlay') { stop(e); if (v.paused) { click('pPlay'); } else { wake(); } return; }
      if (k === 'MediaPause') { stop(e); if (!v.paused) { click('pPlay'); } else { wake(); } return; }
      if (k === 'MediaRewind') { stop(e); click('pRew'); return; }
      if (k === 'MediaFastForward') { stop(e); click('pFwd'); return; }
      if (k === 'MediaStop') { stop(e); click('pBack'); return; }
      if (k === 'ColorF0Red') { stop(e); click('pSubsBtn'); setTimeout(function () { focus(firstIn($('pMenu'))); }, 50); return; }
      if (k === 'ColorF1Green') { stop(e); click('pNext'); return; }
      if (k === 'ColorF2Yellow') { stop(e); wake(); click('pEarlier'); return; }
      if (k === 'ColorF3Blue') { stop(e); wake(); click('pLater'); return; }
      var menuOpen = !hasClass($('pMenu'), 'hidden'), msg = !hasClass($('pMsg'), 'hidden');
      if (dir) {
        // Controls hidden (or the focus on nothing): ← → wind 10 s (app.js does that), ↑ ↓ bring the controls back.
        if (!menuOpen && !msg && (idle() || !current())) {
          if (dir === 'left' || dir === 'right') { return; }
          stop(e); wake(); playerFocus(); return;
        }
        stop(e); wake();
        var cur = current();
        if (!cur) { focus(firstIn(layer())); return; }
        var n = next(cur, dir, layer());
        if (n) { focus(n); }
        else if (!menuOpen && !msg && (dir === 'left' || dir === 'right') && cur.id === 'pPlay') { click(dir === 'left' ? 'pRew' : 'pFwd'); }
        return;
      }
      if (k === 'Enter') {
        if (idle() && !menuOpen && !msg) { stop(e); click('pPlay'); return; }  // OK with the controls hidden: pause/play
        var c = current();
        if (c && !c.matches('a, button, input')) { stop(e); c.click(); wake(); return; }
        wake();
        return;  // a button: the browser clicks it
      }
      if (k === 'GoBack' || k === 'Escape' || k === 'Backspace') {
        if (menuOpen) { stop(e); $('pMenu').classList.add('hidden'); focus($('pSubsBtn')); return; }
        if (msg) { var mb = $('msgBack'); stop(e); if (mb) { mb.click(); } else { click('pBack'); } return; }
        return;  // app.js closes the player
      }
      return;  // everything else: app.js (CH+/CH− zap channels)
    }

    // Pages
    if (k === 'GoBack' || k === 'Escape' || (k === 'Backspace' && !typing(a))) { stop(e); back(); return; }
    if (dir) {
      stop(e);
      var c2 = current();
      if (!c2) { focus(firstIn(layer())); return; }
      var n2 = next(c2, dir, layer());
      if (n2) { focus(n2); }
      else if (dir === 'up') { window.scrollTo(0, 0); var nav = document.querySelector('#nav a.on') || document.querySelector('#nav a'); if (nav && !c2.closest('#top')) { focus(nav); } }
      return;
    }
    if (k === 'Enter') {
      var t = current();
      if (!t) { return; }
      if (textBox(t) && t.hasAttribute('readonly')) { stop(e); openBox(t); return; }
      if (typing(t) || t.tagName === 'SELECT') { return; }  // a text box: the browser (OK sends the form)
      stop(e); t.click();  // links, buttons, tick boxes and clickable boxes
      return;
    }
    if (k === 'MediaPlay' || k === 'MediaPlayPause') {  // ▶ on a tile: play it, as OK would
      var p = current(); if (p) { stop(e); p.click(); }
    }
  }, true);

  // A Magic Remote pointer or a click puts the remote's focus where it points.
  document.addEventListener('mousedown', function (e) {
    var el = e.target && e.target.closest && e.target.closest(FOCUSABLE);
    if (el && shown(el) && !playerOpen()) { remember(el); }
  }, true);

  // The player closing: back to the tile it was started from.
  // The page drawn again under the focus (the focus falls to the page itself): put it back.
  var wasOpen = false, lost = 0;
  setInterval(function () {
    var o = playerOpen();
    if (wasOpen && !o) { afterRoute(); }
    if (o && !wasOpen) { setTimeout(playerFocus, 300); }
    wasOpen = o;
    var a = document.activeElement;
    if (!o && !routing && (!a || a === document.body || a === docEl)) {
      if (++lost >= 2) { lost = 0; restore(); }
    } else { lost = 0; }
  }, 250);

  // Start: the first row (or the banner's buttons) once the start page is drawn.
  afterRoute();
}());

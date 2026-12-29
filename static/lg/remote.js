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
 *   red, or the remote's own subtitle button (if the TV passes it on)   subtitles menu      green  next episode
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
  // The page doesn't scroll on the TV: compat.js moves it (TVPAGE). The screen's size is the one it measured.
  var PG = window.TVPAGE || null;
  function fit() {
    var z = window.innerWidth / 1920;
    docEl.style.zoom = Math.abs(z - 1) > 0.02 ? String(z) : '';
    if (PG) { PG.measure(); }
  }
  function vw() { return PG ? PG.vw : window.innerWidth; }
  function vh() { return PG ? PG.vh : window.innerHeight; }
  function pageY() { return PG ? PG.y : window.scrollY; }
  function pageTo(y) { if (PG) { PG.set(y); } else { window.scrollTo(0, y); } }
  function stripX(st) { return PG ? PG.stripX(st) : st.scrollLeft; }
  function stripTo(st, x) { if (PG) { PG.stripTo(st, x); } else { st.scrollLeft = x; } }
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
    var imgs = document.querySelectorAll('img[data-src]'), w = vw(), hh = vh();
    for (var i = 0; i < imgs.length; i++) {
      var im = imgs[i], r = im.getBoundingClientRect();
      if (!r.width && !r.height) { var p = im.parentNode; r = p && p.getBoundingClientRect ? p.getBoundingClientRect() : r; }
      if ((r.width || r.height) && r.bottom > -hh * 0.6 && r.top < hh * 1.8 && r.right > -w * 0.5 && r.left < w * 1.6) {
        im.src = im.getAttribute('data-src');
        im.removeAttribute('data-src');
      }
    }
  }
  function lazySoon() { if (!lazyPending) { lazyPending = true; setTimeout(lazy, 80); } }
  window.addEventListener('scroll', lazySoon, true);
  setInterval(lazy, 1500);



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
      if (!hasClass($('pMsg'), 'hidden') && $('pMsg').querySelector('a[href], button')) { return $('pMsg'); }  // (a message with nothing to choose: the controls)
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
  /* The top bar: the tabs and the search box, in their own order. Never found by measuring: on the real TV the
     logo's box is not where a computer's browser puts it, and Right from it went into the page. The logo itself
     is no stop (it opens Start, as the first tab does). */
  function topStops() {
    var list = document.querySelectorAll('#nav a, #searchInput'), out = [];
    for (var i = 0; i < list.length; i++) { if (list[i].offsetWidth && !hasClass(list[i], 'hidden')) { out.push(list[i]); } }
    return out;
  }
  function inTop(el) { var t = $('top'); return !!(t && el && t.contains(el)); }
  function tabNow() { var s = topStops(), on = document.querySelector('#nav a.on'); return on && s.indexOf(on) >= 0 ? on : s[0] || null; }
  function next(cur, dir, root) {
    if (root === document.body && inTop(cur)) {
      var stops = topStops(), at = stops.indexOf(cur);
      if (dir === 'left') { return at > 0 ? stops[at - 1] : (at < 0 ? stops[0] : null); }
      if (dir === 'right') { return at < 0 ? stops[0] : stops[at + 1] || null; }
      if (dir === 'down') { return firstIn(document.body); }
      return null;
    }
    // A channel in the list is a stop that holds buttons of its own (its schedule, its star): Right goes in and
    // along them, Left comes back out to the channel, Up and Down go on as from the channel.
    var box = cur.closest('.iptv-row');
    if (box && root.contains(box)) {
      if (dir === 'left' || dir === 'right') {
        var ins = [], all0 = box.querySelectorAll(FOCUSABLE), k0;
        for (k0 = 0; k0 < all0.length; k0++) { if (shown(all0[k0])) { ins.push(all0[k0]); } }
        k0 = ins.indexOf(cur);
        if (cur !== box) { return dir === 'right' ? ins[k0 + 1] || null : (k0 > 0 ? ins[k0 - 1] : box); }
        if (dir === 'right') { return ins[0] || null; }
        // Left from a channel: the group that is shown, in the list on the left (not whichever group is at that height)
        var on = document.querySelector('.iptv-side .iptv-side-item.on') || document.querySelector('.iptv-side .iptv-side-item');
        if (on && root.contains(on) && shown(on)) { return on; }
      } else { cur = box; }
    }
    // Right from the list of groups: into the channels, also when the group is short and none is at that height.
    if (dir === 'right' && cur.closest('.iptv-side') && root.contains(cur)) {
      var rows = root.querySelectorAll('.iptv-list .iptv-row'), best = null, gap = 1e9, ra = cur.getBoundingClientRect(), k1, rb;
      for (k1 = 0; k1 < rows.length; k1++) {
        rb = rows[k1].getBoundingClientRect();
        if (rb.bottom > 80 && rb.top < window.innerHeight && Math.abs(rb.top - ra.top) < gap) { gap = Math.abs(rb.top - ra.top); best = rows[k1]; }
      }
      if (best) { return best; }
    }
    // A row's "Visa alla ›" is the stop after its last tile (in the heading it would be a stop between every two
    // rows). Left or Down from it: back to the tile it was reached from.
    var rw, sp, tile;
    if (hasClass(cur, 'row-more') && dir !== 'up') {
      rw = cur.closest('.row'); sp = rw && rw.querySelector('.strip'); tile = cur._from;
      if (dir === 'right' || !sp) { return null; }
      if (!tile || tile.parentNode !== sp || !shown(tile)) { for (tile = sp.lastElementChild; tile && !shown(tile); tile = tile.previousElementSibling) {} }
      return tile || null;
    }
    // Sideways in a row of tiles: simply the neighbour (most of the row is outside the screen).
    var strip = stripOf(cur);
    if (strip && (dir === 'left' || dir === 'right')) {
      var s = dir === 'left' ? cur.previousElementSibling : cur.nextElementSibling;
      while (s && !shown(s)) { s = dir === 'left' ? s.previousElementSibling : s.nextElementSibling; }
      if (s) { return s; }
      rw = dir === 'right' ? strip.closest('.row') : null; sp = rw && rw.querySelector('.row-more');
      if (sp && shown(sp)) { sp._from = cur; return sp; }
      return null;
    }
    // Up/down in a list: the item before or after, when it sits right above or below (A–Ö has thousands of links,
    // too many to weigh at every press on an old TV).
    if (dir === 'up' || dir === 'down') {
      var sib = dir === 'up' ? cur.previousElementSibling : cur.nextElementSibling;
      if (sib && sib.matches(FOCUSABLE) && root.contains(sib)) {
        var p = rectOf(cur), q = rectOf(sib);
        var gap = dir === 'down' ? q.t - p.b : p.t - q.b;
        if (q.h && gap > -2 && gap < p.h / 2 && Math.abs(q.l - p.l) < 4 && Math.abs(q.w - p.w) < 4 && shown(sib)) { return sib; }
      }
    }
    var a = rectOf(cur), list = raw(root), found = [], sw = vw(), sh = vh(), topEl = root === document.body ? $('top') : null;
    var vert = dir === 'up' || dir === 'down', lastStrip = null, skipStrip = false, sr;
    for (var i = 0; i < list.length; i++) {
      var el = list[i];
      if (el === cur) { continue; }
      if (topEl && topEl.contains(el)) { continue; }  // (the top bar: see below, and topStops)
      if (hasClass(el, 'row-more')) { continue; }     // (reached from its row's last tile: see above)
      // A row of tiles is weighed as a whole first: one measurement instead of one for each of its tiles
      // (a long start page has a thousand tiles, and the TV takes 20-40 ms to measure them all at every press).
      var st = el.parentNode;
      if (st && hasClass(st, 'strip')) {
        if (st !== lastStrip) {
          lastStrip = st; sr = st.getBoundingClientRect();
          skipStrip = (!sr.width && !sr.height) || sr.bottom < a.t - sh * 2 || sr.top > a.b + sh * 2 ||
            (dir === 'down' && sr.bottom <= a.cy) || (dir === 'up' && sr.top >= a.cy) ||
            (!vert && (sr.bottom <= a.t || sr.top >= a.b));
        }
        if (skipStrip) { continue; }
      }
      var b = rectOf(el);
      if (!b.w && !b.h) { continue; }
      if (b.b < a.t - sh * 2 || b.t > a.b + sh * 2) { continue; }  // far away: never the nearest
      var main, side, overlap;
      if (dir === 'down') { main = b.t - a.b; overlap = Math.min(a.r, b.r) - Math.max(a.l, b.l); side = overlap > 0 ? 0 : Math.abs(b.cx - a.cx); if (b.cy <= a.cy + 2) { continue; } }
      else if (dir === 'up') { main = a.t - b.b; overlap = Math.min(a.r, b.r) - Math.max(a.l, b.l); side = overlap > 0 ? 0 : Math.abs(b.cx - a.cx); if (b.cy >= a.cy - 2) { continue; } }
      else if (dir === 'right') { main = b.l - a.r; overlap = Math.min(a.b, b.b) - Math.max(a.t, b.t); side = overlap > 0 ? 0 : Math.abs(b.cy - a.cy); if (b.cx <= a.cx + 2) { continue; } }
      else { main = a.l - b.r; overlap = Math.min(a.b, b.b) - Math.max(a.t, b.t); side = overlap > 0 ? 0 : Math.abs(b.cy - a.cy); if (b.cx >= a.cx - 2) { continue; } }
      // Sideways: only what is beside, on the same line (not diagonally into the next part of the page)
      if ((dir === 'left' || dir === 'right') && overlap <= Math.min(a.h, b.h) * 0.25) { continue; }
      if (main < -Math.min(a.h, a.w) / 2) { main = Math.abs(main) * 3; }  // overlapping boxes: possible, but last
      var score = Math.max(0, main) + side * 2.2;
      // Up/down into a row of tiles: one that is on the screen, the nearest to the left edge of where we are.
      if ((dir === 'up' || dir === 'down') && stripOf(el)) {
        if (b.r < 0 || b.l > sw) { continue; }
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
    // Up with nothing above in the page: the tab bar, on the tab of the page we are on.
    if (dir === 'up' && topEl) { return tabNow(); }
    return null;
  }

  function reveal(el) {
    var strip = stripOf(el), sw = vw(), sh = vh(), pad = Math.round(sw / 30), r;
    if (strip) {
      r = el.getBoundingClientRect();
      var x = stripX(strip);
      if (!el.previousElementSibling) { x = 0; }
      else if (r.right > sw - pad) { x += r.right - (sw - pad); }
      else if (r.left < pad) { x -= pad - r.left; }
      stripTo(strip, x);
    }
    if (playerOpen() || el.closest('.iptv-drawer, #top, .iptv-side')) { scrollInside(el); return; }  // (the side list stays where it is: app.js)
    if (el.closest('.hero')) { pageTo(0); return; }  // the banner's buttons: the whole banner, not its lower half
    r = el.getBoundingClientRect();
    var t = $('top'), top = (t ? t.getBoundingClientRect().height : 72) + 20, y0 = pageY();
    if (y0 < 4 && r.top >= top - 20 && r.bottom < sh - 8) { return; }  // the top of the page: leave the banner in view
    if (r.top < top || r.bottom > sh - 40) {
      var y = y0 + r.top - Math.max(top, Math.round(sh * 0.3));
      if (r.height > sh * 0.5) { y = y0 + r.top - top; }
      if (y < 0 || y0 + r.top < sh * 0.45) { y = 0; }
      pageTo(Math.max(0, y));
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
    // The page is moved first, so the thing is on the screen when it gets the focus. Chromium 38 otherwise scrolls
    // the page's box by itself to show it, by an amount no script can read or undo there: everything then sat that
    // much too high (the first row under the top bar) until the app was started again.
    if (PG) { reveal(el); }
    el.focus();
    if (PG) { PG.unscroll(); }  // ours, not the browser's jump
    else if (window.scrollY !== y || window.scrollX !== x) { window.scrollTo(x, y); }
    if (window.TV_ONFOCUS) { window.TV_ONFOCUS(el); }  // (app.js fetches a title's page while the focus rests on it)
    reveal(el);
    remember(el);
    return true;
  }
  window.TV_FOCUS = function (el) { if (el && document.body.contains(el) && shown(el)) { focus(el); } };  // (app.js: a row drawn again under the marker)
  function current() {
    var a = document.activeElement;
    return a && a !== document.body && a !== docEl && layer().contains(a) && shown(a) ? a : null;
  }
  function firstIn(root) {  // where to start: Spela on a title page, else the first thing on screen below the top bar
    var list = raw(root), sh = vh(), sw = vw(), tb = $('top'), top = root === document.body ? (tb ? tb.getBoundingClientRect().height : 72) : -1, i, r, el;
    function onScreen(el) {
      r = el.getBoundingClientRect();
      return (r.width || r.height) && r.top >= top - 2 && r.bottom <= sh + 2 && r.left >= -2 && r.right <= sw + 2;
    }
    for (i = 0; i < list.length; i++) {
      el = list[i];
      if (hasClass(el, 'btn-play') && onScreen(el) && shown(el)) { return el; }
    }
    for (i = 0; i < list.length; i++) {
      el = list[i];
      if (textBox(el) || el.closest('#top') || hasClass(el, 'row-more')) { continue; }
      if (onScreen(el) && shown(el)) { return el; }
    }
    for (i = 0; i < list.length; i++) { if (!list[i].closest('#top') && !hasClass(list[i], 'row-more') && shown(list[i])) { return list[i]; } }
    if (root === document.body) { return tabNow(); }  // an empty page: the tab it belongs to (never the logo, which is no stop)
    for (i = 0; i < list.length; i++) { if (shown(list[i])) { return list[i]; } }
    return null;
  }

  /* ---------------------------------------------------------------- remembering where we were, per page */
  var spots = {}, tabPressed = 0;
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
    spots[location.hash || '#/'] = { path: pathOf(el), href: el.getAttribute('href'), y: pageY(), sx: st ? stripX(st) : 0 };
  }
  function restore() {
    var s = spots[location.hash || '#/'], el = null;
    // Back puts the page where it was (app.js), and the focus returns to its tile. A page opened anew (from the
    // menu) starts at its top, so the focus does too.
    if (s && s.y > 40 && Math.abs(pageY() - s.y) > 60) { s = null; }
    if (s) {
      el = byPath(s.path);
      if (el && s.href && el.getAttribute('href') !== s.href) { el = document.querySelector('a[href="' + s.href.replace(/"/g, '\\"') + '"]'); }
      if (el && (!el.matches(FOCUSABLE) || !shown(el))) { el = null; }  // (the page changed: what sits there now may be no stop)
      if (el) {
        var st = stripOf(el); if (st) { stripTo(st, s.sx); }
        if (Math.abs(pageY() - s.y) > 4) { pageTo(s.y); }
        if (PG) { reveal(el); }  // (on the screen before it gets the focus: see focus())
        el.focus();
        if (PG) { PG.unscroll(); }
        reveal(el);
        return;
      }
    }
    focus(firstIn(document.body));
  }
  // After a page change: wait for it to be drawn (no spinner or grey placeholders), then put the focus back.
  // The mark goes on the new page the moment it is drawn: the page is watched as it changes (not looked at now and
  // then), so the mark comes with the page's first picture, not a while after it.
  var settleTimer = null, settleWatch = null, routing = false;
  function afterRoute() {
    clearInterval(settleTimer);
    if (settleWatch) { settleWatch.disconnect(); settleWatch = null; }
    var t0 = Date.now();
    routing = true;
    function end() {
      clearInterval(settleTimer);
      if (settleWatch) { settleWatch.disconnect(); settleWatch = null; }
      routing = false;
    }
    function check() {
      if (playerOpen()) { end(); return; }
      var view = $('view');
      var busy = !view || !view.firstChild || view.querySelector('.spinner, .skeleton');
      var empty = !busy && !view.querySelector('a[href], button, [tabindex]');  // nothing to choose yet: still being fetched
      if ((busy && Date.now() - t0 < 8000) || (empty && Date.now() - t0 < 4000)) { return; }
      end();
      if (!current()) { restore(); }
      if (routeT0) { stats.routes.push([(location.hash || '#/').split('/').slice(0, 2).join('/'), Math.round(now() - routeT0)]); routeT0 = 0; }
    }
    check();
    if (!routing) { return; }
    settleWatch = new MutationObserver(check);
    settleWatch.observe($('view'), { childList: true, subtree: true });
    settleTimer = setInterval(check, 250);  // (for the time limits above)
  }
  window.addEventListener('hashchange', function () {
    if (/^#\/spela\//.test(location.hash)) { setTimeout(playerFocus, 400); return; }
    var a = document.activeElement;
    routeT0 = now();
    if (typing(a)) { return; }  // the search box opens the results page while one types: stay in the box
    // A tab chosen in the top bar: the mark stays on the tab (it is there at once; ↓ goes into the page).
    var onTab = a && a.closest && a.closest('#top') && Date.now() - tabPressed < 1500;
    if (!onTab && a && a.blur && a !== document.body) { a.blur(); }
    afterRoute();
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

  // Choosing in a menu that draws itself again (the subtitles menu): the focus stays on the same choice.
  function clickKeep(c) {
    var box = layer(), list = raw(box), i = list.indexOf(c), text = c.textContent;
    c.click();
    setTimeout(function () {
      if (current()) { return; }
      var now = raw(layer()), same = null;
      for (var j = 0; j < now.length && !same; j++) { if (now[j].textContent === text && shown(now[j])) { same = now[j]; } }
      // (In the player the first stop is Back: after "Nästa avsnitt" or "Spela här" the next OK would leave the film.)
      var play = $('pPlay'), inPlayer = play && layer() === $('player') && shown(play);
      focus(same || (i >= 0 && now.length === list.length && now[i] && shown(now[i]) ? now[i] : inPlayer ? play : firstIn(layer())));
    }, 60);
  }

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
      toast('Tryck Tillbaka igen för att stänga ' + (window.BRAND || 'undertext'));
      return;
    }
    history.back();
  }

  /* ---------------------------------------------------------------- keys */
  var DIRS = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down' };
  function stop(e) { e.preventDefault(); e.stopPropagation(); if (e.stopImmediatePropagation) { e.stopImmediatePropagation(); } }

  /* ---------------------------------------------------------------- how fast the TV is
     Nobody can look inside the TV, so it tells the server (data/server.log, lines "tv: …"): what it is, and for
     each key press how long the app's own work took and how long until the screen had been drawn again. */
  var stats = { keys: [], routes: [] }, told = false, routeT0 = 0, quiet = 0;
  function now() { return window.performance && performance.now ? performance.now() : Date.now(); }
  function frame(fn) { (window.requestAnimationFrame || window.webkitRequestAnimationFrame || function (f) { setTimeout(f, 16); })(fn); }
  function where(el) {  // a short name for what has the focus, for the report
    if (!el || el === document.body) { return '-'; }
    var r = el.getBoundingClientRect(), n = el.id || (el.className && el.className.split ? el.className.split(' ')[0] : '') || el.tagName;
    return (inTop(el) ? 'top:' : '') + n + ':' + (el.textContent || '').replace(/\s+/g, ' ').slice(0, 10) + '@' + Math.round(r.left) + ',' + Math.round(r.top);
  }
  function box(sel) {
    var el = document.querySelector(sel); if (!el) { return null; }
    var r = el.getBoundingClientRect();
    return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)];
  }
  /* What took long. app.js and compat.js say what they spent (rows added, the layout after, lists read): summed for
     each kind. And a pulse four times a second: when it comes much too late the TV was stopped, and the report
     says for how long, where, and what of the above ran meanwhile (nothing: the TV was drawing, or tidying memory). */
  var spentNow = [], cost = {}, stalls = [], pulse = now();
  window.TV_SPENT = function (label, ms) {
    if (ms < 20) { return; }
    var c = cost[label] || (cost[label] = [0, 0, 0]);
    c[0]++; c[1] += ms; if (ms > c[2]) { c[2] = ms; }
    if (spentNow.length < 12) { spentNow.push(label + ' ' + ms); }
  };
  setInterval(function () {
    var t = now(), late = t - pulse - 250;
    pulse = t;
    if (late > 600 && !document.hidden && stalls.length < 12) {
      stalls.push([Math.round(late), (location.hash || '#/').slice(0, 14), document.getElementsByTagName('*').length, pageY(), spentNow.join(', ')]);
    }
    spentNow = [];
    if (!firstPic) { firstPicture(); }
    watchPicture(t);
  }, 250);
  /* Hiccups in the picture. The position in the report moves 30 s every 30 s even when the picture stood still
     for a moment now and then, so a stutter left no trace. Counted here: the times the position stood still for
     half a second or more while it should have moved [how many, ms in all, the longest], and the decoder's own
     count of frames [shown, dropped] where the TV keeps one. */
  var hic = [0, 0, 0], hicT = -1, hicAt = 0, hicStuck = 0;
  function watchPicture(t) {
    var v = null, ct;
    try { v = video(); } catch (e) {}
    if (!v || !firstPic || v.paused || v.ended || !(v.videoWidth > 0) || !playerOpen()) { hicT = -1; hicStuck = 0; return; }
    ct = v.currentTime;
    if (hicT >= 0 && ct === hicT) { hicStuck += t - hicAt; }
    else {
      if (hicStuck >= 500) { hic[0]++; hic[1] += Math.round(hicStuck); if (hicStuck > hic[2]) { hic[2] = Math.round(hicStuck); } }
      hicStuck = 0;
    }
    hicT = ct; hicAt = t;
  }
  function frames(v) {
    try {
      if (v && v.getVideoPlaybackQuality) { var q = v.getVideoPlaybackQuality(); return [q.totalVideoFrames, q.droppedVideoFrames]; }
      if (v && typeof v.webkitDecodedFrameCount === 'number') { return [v.webkitDecodedFrameCount, v.webkitDroppedFrameCount]; }
    } catch (e) {}
    return null;
  }
  /* What was on when the page last ended. An app that closes or starts again in the middle of a film leaves
     nothing behind to read, so a few words are kept every 5 s while the player is open and taken away when it
     is left. Words still there at the next start mean the page ended with the player open, and the first report
     passes them on ("before": when, what, position, picture width, paused, video library, memory in MB, seconds
     the player had been open, ms until the first picture, seconds of video kept [behind, ahead], and what went through
     the player since the page started [pieces, MB, of them let go]). */
  var CRUMB = 'sg.tvLast', crumbOld = null, crumbOn = false, openedAt = 0, openedFor = '', firstPic = 0;
  try { crumbOld = localStorage.getItem(CRUMB); localStorage.removeItem(CRUMB); } catch (e) {}
  function firstPicture() {  // (asked four times a second until the picture is there)
    if (!playerOpen()) { return; }
    var v = video();
    if (!openedAt || openedFor !== location.hash) { openedFor = location.hash; openedAt = Date.now(); firstPic = 0; }  // (the next episode starts the count again)
    if (!firstPic && v && v.videoWidth > 0 && v.currentTime > 0) { firstPic = Math.max(1, Date.now() - openedAt); }
  }
  function held(v) {  // seconds of video kept: [behind, ahead]
    try {
      var b = v.buffered, t = v.currentTime, i;
      for (i = 0; i < b.length; i++) { if (t >= b.start(i) - 0.5 && t <= b.end(i) + 0.5) { return [Math.round(t - b.start(i)), Math.round(b.end(i) - t)]; } }
    } catch (e) {}
    return null;
  }
  function crumb() {
    try {
      if (!playerOpen()) {
        if (crumbOn) { crumbOn = false; localStorage.removeItem(CRUMB); }
        openedAt = 0; firstPic = 0;
        return;
      }
      var v = video(), pm = window.performance && performance.memory;
      firstPicture(); crumbOn = true;
      localStorage.setItem(CRUMB, JSON.stringify([Date.now(), (location.hash || '').slice(0, 40), v ? Math.round(v.currentTime) : -1,
        v ? v.videoWidth : 0, v && v.paused ? 1 : 0, String(window.TV_HLS || '').slice(0, 60),
        pm ? Math.round(pm.usedJSHeapSize / 1048576) : 0, Math.round((Date.now() - openedAt) / 1000), firstPic,
        held(v), window.TV_FED || 0]));
    } catch (e) {}
  }
  setInterval(crumb, 5000);
  window.addEventListener('hashchange', function () { setTimeout(crumb, 0); });
  /* What this TV is slow at, measured once a while after the start and sent with the next report ("probe"): a
     loop, making objects, reading text as JSON (made here, as it comes from the server, as a copy, and in a
     worker), and whether the video library loads in a worker. What is worth changing next is decided by these. */
  var probe = null, probeSent = false, lastKeyAt = 0;
  window.addEventListener('keydown', function () { lastKeyAt = Date.now(); }, true);
  function runProbe() {
    if (playerOpen() || Date.now() - lastKeyAt < 4000) { setTimeout(runProbe, 5000); return; }
    var r = {}, t, i, a, s;
    try {
      t = now(); for (i = 0, a = 0; i < 300000; i++) { a += i % 7; } r.loop = Math.round(now() - t);
      t = now(); a = []; for (i = 0; i < 5000; i++) { a.push({ id: 'vod-' + i, title: 'Titel ' + i, n: i }); } r.alloc = Math.round(now() - t);
      s = JSON.stringify(a.slice(0, 250)); r.kb = Math.round(s.length / 1024);
      t = now(); JSON.parse(s); r.parse = Math.round(now() - t);
      try { r.hls = document.createElement('video').canPlayType('application/vnd.apple.mpegurl') || '-'; } catch (e0) { r.hls = 'error'; }
    } catch (e) { r.error = String(e).slice(0, 120); }
    try {
      var x = new XMLHttpRequest();
      x.open('GET', '/api/lg/probe', true);
      x.onload = function () {
        try {
          var txt = x.responseText, t1 = now();
          JSON.parse(txt); r.xparse = Math.round(now() - t1); r.xkb = Math.round(txt.length / 1024);
          var copy = txt + ' '; t1 = now(); JSON.parse(copy); r.cparse = Math.round(now() - t1);
          var w = new Worker('probe.js');
          w.onmessage = function (m) {
            var d = m.data || {};
            r.worker = d.r || {};
            if (r.worker.sent) { r.worker.back = Date.now() - r.worker.sent; delete r.worker.sent; }
            probe = r; w.terminate();
          };
          w.onerror = function (er) { r.worker = { error: String(er && er.message).slice(0, 120) }; probe = r; };
          w.postMessage({ url: '/api/lg/probe', hls: window.LG_HLS || '' });
          setTimeout(function () { if (!probe) { r.worker = r.worker || { error: 'no answer' }; probe = r; } }, 20000);
        } catch (e2) { r.error2 = String(e2).slice(0, 120); probe = r; }
      };
      x.onerror = function () { probe = r; };
      x.send();
    } catch (e3) { probe = r; }
  }
  setTimeout(runProbe, 20000);
  function timed(k, t0) {
    var t1 = now(), w = where(document.activeElement);
    frame(function () { frame(function () { if (stats.keys.length < 80) { stats.keys.push([k.replace('Arrow', ''), Math.round(t1 - t0), Math.round(now() - t0), w]); } }); });
  }
  setInterval(function () {
    var errs = window.TV_ERRORS || [], playing = playerOpen();
    quiet = playing ? quiet + 1 : 0;
    // (while something plays: a line every half minute even with no key pressed, so what is on can be seen)
    if (told && !stats.keys.length && !stats.routes.length && !errs.length && !stalls.length && !(probe && !probeSent) && !(playing && quiet % 3 === 1)) { return; }
    var o = { page: (location.hash || '#/').split('/').slice(0, 2).join('/'), els: document.getElementsByTagName('*').length, y: pageY(),
              keys: stats.keys.splice(0, 80), routes: stats.routes.splice(0, 20), errors: errs.splice(0, 20) };
    if (stalls.length) { o.stalls = stalls.splice(0, 12); }
    if (probe && !probeSent) { probeSent = true; o.probe = probe; }
    for (var ck in cost) { o.cost = cost; cost = {}; break; }
    try { var pm = window.performance && performance.memory; if (pm) { o.mem = [Math.round(pm.usedJSHeapSize / 1048576), Math.round(pm.totalJSHeapSize / 1048576), Math.round(pm.jsHeapSizeLimit / 1048576)]; } } catch (e) {}
    if (playing) {
      try {
        var v = video(), tr = [], on = document.querySelector('#pTracks button.on'), sb = $('subs');
        for (var q = 0; v && v.textTracks && q < v.textTracks.length; q++) {
          var tk = v.textTracks[q];
          tr.push(tk.kind + '|' + tk.label + '|' + tk.mode + '|' + (tk.activeCues ? tk.activeCues.length : '-'));
        }
        o.play = { id: (location.hash || '').slice(0, 40), t: v ? Math.round(v.currentTime) : -1, paused: v ? v.paused : null,
                   size: v ? v.videoWidth + 'x' + v.videoHeight : '', hls: (window.TV_HLS || '') + (window.TV_MP4 ? ' / ' + window.TV_MP4 : ''), frag: window.TV_FRAG || null, aes: window.TV_AES || null, en: window.TV_EN ? window.TV_EN() : null, tracks: tr, chosen: on ? (on.textContent || '').slice(0, 30) : '',
                   ours: sb ? (sb.textContent || '').slice(0, 50) : '', first: firstPic, start: window.TV_START || null, buf: held(v), fed: window.TV_FED || null,
                   hic: hic, frames: frames(v) };
        hic = [0, 0, 0];
      } catch (e1) { o.play = { error: String(e1) }; }
    }
    if (!told) {
      told = true;
      if (crumbOld) {
        try { var was = JSON.parse(crumbOld); was[0] = Math.round((Date.now() - was[0]) / 1000) + ' s ago'; o.before = was; } catch (e4) { o.before = String(crumbOld).slice(0, 200); }
        crumbOld = null;
      }
      var t = window.performance && performance.timing;
      o.tv = { ua: navigator.userAgent, w: window.innerWidth, h: window.innerHeight, screen: screen.width + 'x' + screen.height,
               dpr: window.devicePixelRatio, zoom: docEl.style.zoom || '1', vw: vw(), vh: vh(), k: PG ? PG.k : 1,
               ready: t ? t.domContentLoadedEventEnd - t.navigationStart : 0,
               boxes: { top: box('#top'), logo: box('#top .logo'), tab1: box('#nav a'), search: box('#searchInput'),
                        hero: box('.hero'), play: box('.hero .btn-play'), row1: box('#view .strip') } };
    }
    try { var x = new XMLHttpRequest(); x.open('POST', '/api/lg/report', true); x.setRequestHeader('Content-Type', 'text/plain'); x.send(JSON.stringify(o)); } catch (e) {}
  }, 10000);

  // A held arrow sends presses faster than the TV draws: one is taken, and the next only when the screen has
  // caught up, so the focus stops where the finger does (not many steps later).
  var drawing = 0;
  window.addEventListener('keydown', function (e) {
    var t0 = now();
    if (DIRS[e.key] && e.repeat && drawing && Date.now() - drawing < 1500 && !typing(document.activeElement)) { stop(e); return; }
    // Back and OK held down count once (held Back went several pages back, and at Start closed the app).
    if (e.repeat && !typing(document.activeElement) && (e.key === 'Enter' || e.key === 'GoBack' || e.key === 'Escape' || e.key === 'Backspace')) { stop(e); return; }
    onKey(e);
    // A button this file doesn't know (the remote's own subtitle button, say): its number goes in the report.
    if ((!e.key || e.key === 'Unidentified') && stats.keys.length < 80) { stats.keys.push(['k' + (e.keyCode || e.which || 0), 0, 0]); }
    // (the channel button too, with its number: which way it goes was the wrong way round once)
    if (/^(Page|Channel)(Up|Down)$/.test(e.key || '') && stats.keys.length < 80) { stats.keys.push([e.key + ' k' + (e.keyCode || e.which || 0), 0, 0, (location.hash || '').slice(0, 30)]); }
    if (DIRS[e.key] || e.key === 'Enter') {
      drawing = Date.now();
      frame(function () { frame(function () { drawing = 0; }); });
      timed(e.key, t0);
    }
  }, true);
  function onKey(e) {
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
      if (k === 'ColorF0Red' || k === 'Subtitle') { stop(e); click('pSubsBtn'); setTimeout(function () { focus(firstIn($('pMenu'))); }, 50); return; }
      if (k === 'ColorF1Green') { stop(e); click('pNext'); return; }
      if (k === 'ColorF2Yellow') { stop(e); wake(); click('pEarlier'); return; }
      if (k === 'ColorF3Blue') { stop(e); wake(); click('pLater'); return; }
      var menuOpen = !hasClass($('pMenu'), 'hidden'), msg = layer() === $('pMsg');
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
        if (c && !textBox(c)) { stop(e); clickKeep(c); wake(); return; }  // (not left to the browser: some TVs don't)
        wake();
        return;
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
      if (c2.parentNode && c2.parentNode._more) { c2.parentNode._more(c2); }  // a row drawn bit by bit: the next tiles first
      var n2 = next(c2, dir, layer());
      if (n2) { focus(n2); }
      else if (dir === 'up') { pageTo(0); }
      return;
    }
    if (k === 'Enter') {
      var t = current();
      if (!t) { return; }
      if (textBox(t) && t.hasAttribute('readonly')) { stop(e); openBox(t); return; }
      if (typing(t) || t.tagName === 'SELECT') { return; }  // a text box: the browser (OK sends the form)
      if (t.closest('#top')) { tabPressed = Date.now(); }
      stop(e); t.click();  // links, buttons, tick boxes and clickable boxes
      return;
    }
    if (k === 'MediaPlay' || k === 'MediaPlayPause') {  // ▶ on a tile: play it, as OK would
      var p = current(); if (p) { stop(e); p.click(); }
    }
  }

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
    if (!o && !routing && (!a || a === document.body || a === docEl || !current())) {  // (also: on a tile that was since hidden)
      if (++lost >= 2) { lost = 0; restore(); }
    } else { lost = 0; }
  }, 250);

  // Start: the first row (or the banner's buttons) once the start page is drawn.
  afterRoute();
}());

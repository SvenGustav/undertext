/* svengustav on old LG TVs (webOS 3.x, Chromium 38): what the web app uses that this browser lacks.
 * Loaded before app.js; core-js (newer Array/String methods, for the video library) only when something is first played.
 * Each part only fills a gap: a browser that has the real thing keeps it. ES5 only. */
(function () {
  'use strict';
  var W = window;

  /* ---------------------------------------------------------------- errors on the TV are kept
     (nobody sees its console: remote.js sends them to the server's log) */
  W.TV_ERRORS = [];
  W.addEventListener('error', function (e) {
    if (W.TV_ERRORS.length < 20) { W.TV_ERRORS.push(String(e.message || e) + ' @' + String(e.filename || '').split('/').pop().split('?')[0] + ':' + (e.lineno || 0)); }
  });

  /* ---------------------------------------------------------------- KeyboardEvent.key (Chrome 51) */
  var KEYS = { 8: 'Backspace', 9: 'Tab', 13: 'Enter', 19: 'MediaPause', 27: 'Escape', 32: ' ', 33: 'PageUp', 34: 'PageDown',
               35: 'End', 36: 'Home', 37: 'ArrowLeft', 38: 'ArrowUp', 39: 'ArrowRight', 40: 'ArrowDown', 46: 'Delete',
               191: '/', 403: 'ColorF0Red', 404: 'ColorF1Green', 405: 'ColorF2Yellow', 406: 'ColorF3Blue', 412: 'MediaRewind',
               413: 'MediaStop', 415: 'MediaPlay', 417: 'MediaFastForward', 460: 'Subtitle', 461: 'GoBack', 10009: 'GoBack', 10252: 'MediaPlayPause' };
  if (W.KeyboardEvent && !('key' in W.KeyboardEvent.prototype)) {
    Object.defineProperty(W.KeyboardEvent.prototype, 'key', {
      configurable: true,
      get: function () {
        var c = this.keyCode || this.which;
        if (KEYS[c]) { return KEYS[c]; }
        if (c >= 65 && c <= 90) { var l = String.fromCharCode(c); return this.shiftKey ? l : l.toLowerCase(); }
        if (c >= 48 && c <= 57) { return String.fromCharCode(c); }
        return 'Unidentified';
      }
    });
  }

  /* ---------------------------------------------------------------- Element helpers */
  var EP = W.Element.prototype;
  if (!EP.matches) { EP.matches = EP.webkitMatchesSelector; }
  if (!EP.closest) {
    EP.closest = function (sel) {
      for (var e = this; e && e.nodeType === 1; e = e.parentNode) { if (e.matches(sel)) { return e; } }
      return null;
    };
  }
  /* Array find/findIndex (Chrome 45): core-js comes only with the video library now */
  ['find', 'findIndex'].forEach(function (name) {
    if (Array.prototype[name]) { return; }
    Object.defineProperty(Array.prototype, name, { configurable: true, writable: true, value: function (fn, that) {
      for (var i = 0; i < this.length; i++) { if (fn.call(that, this[i], i, this)) { return name === 'find' ? this[i] : i; } }
      return name === 'find' ? undefined : -1;
    } });
  });
  if (W.NodeList && !W.NodeList.prototype.forEach) { W.NodeList.prototype.forEach = Array.prototype.forEach; }
  if (W.HTMLCollection && !W.HTMLCollection.prototype.forEach) { W.HTMLCollection.prototype.forEach = Array.prototype.forEach; }

  // scrollTo/scrollBy with an options object ({ left, top, behavior }); elements had none before Chrome 61.
  function args(a, b, el, by) {
    if (a && typeof a === 'object') {
      return [a.left != null ? +a.left : (by ? 0 : el.scrollLeft), a.top != null ? +a.top : (by ? 0 : el.scrollTop)];
    }
    return [+a || 0, +b || 0];
  }
  if (!EP.scrollTo) {
    EP.scrollTo = function (a, b) { var p = args(a, b, this, false); this.scrollLeft = p[0]; this.scrollTop = p[1]; };
  }
  if (!EP.scrollBy) {
    EP.scrollBy = function (a, b) { var p = args(a, b, this, true); this.scrollLeft += p[0]; this.scrollTop += p[1]; };
  }
  var wTo = W.scrollTo, wBy = W.scrollBy;
  W.scrollTo = function (a, b) {
    if (a && typeof a === 'object') { return wTo.call(W, a.left != null ? a.left : W.scrollX, a.top != null ? a.top : W.scrollY); }
    return wTo.call(W, a, b);
  };
  W.scrollBy = function (a, b) {
    if (a && typeof a === 'object') { return wBy.call(W, a.left || 0, a.top || 0); }
    return wBy.call(W, a, b);
  };

  /* ---------------------------------------------------------------- the TV moves the page itself
     On the TV the window doesn't scroll when asked to (the focus mark went below the screen and stayed there).
     So nothing scrolls: the screen is fixed, and the page (#view) and the rows of tiles (.strip) are moved with
     a transform, which the TV's graphics chip does without drawing anything again. window.scrollTo/scrollBy and
     scrollIntoView move the page this way too, so app.js needs no other code for the TV.
     Sizes are measured (not window.innerHeight): a zoomed page measures differently from browser to browser. */
  if (W.LG_TV) {
    var pg = W.TVPAGE = { y: 0, k: 1, vw: 1920, vh: 1080 }, probe = null;
    var measure = pg.measure = function () {
      if (!document.body) { return; }
      if (!probe) {
        probe = document.createElement('div');
        probe.style.cssText = 'position:fixed;left:0;top:0;right:0;bottom:0;visibility:hidden;pointer-events:none;z-index:-1';
        document.body.appendChild(probe);
      }
      var r = probe.getBoundingClientRect();
      if (r.width && r.height) { pg.vw = r.width; pg.vh = r.height; pg.k = probe.offsetWidth ? r.width / probe.offsetWidth : 1; }
    };
    var shift = function (el, x, y) {
      var t = x || y ? 'translate3d(' + (-x / pg.k) + 'px,' + (-y / pg.k) + 'px,0)' : '';
      el.style.webkitTransform = t; el.style.transform = t;
    };
    var moved = function () {  // what waits for the page to move (pictures near the screen, more rows) hears a scroll
      var ev = document.createEvent('Event'); ev.initEvent('scroll', false, false); ev.tv = true;
      W.dispatchEvent(ev);
    };
    pg.max = function () {
      var v = document.getElementById('view'); if (!v) { return 0; }
      return Math.max(0, Math.round(v.getBoundingClientRect().bottom + pg.y - pg.vh));
    };
    pg.set = function (y) {
      var v = document.getElementById('view'); if (!v) { return; }
      measure();
      y = Math.max(0, Math.min(Math.round(+y || 0), pg.max()));
      if (y === pg.y) { return; }
      pg.y = y;
      shift(v, 0, y);
      moved();
    };
    pg.stripX = function (strip) { return strip._x || 0; };
    pg.stripTo = function (strip, x) {
      if (!(+x > 0) && !strip._x) { return; }  // (at the start already: measuring the row would lay the page out at once)
      var last = strip.lastElementChild, far = 0;
      while (last && !last.offsetWidth) { last = last.previousElementSibling; }  // (a hidden tile has no place: the last one shown)
      if (last) { far = Math.max(0, last.getBoundingClientRect().right + (strip._x || 0) - pg.vw + 64); }
      x = Math.max(0, Math.min(Math.round(+x || 0), Math.round(far)));
      if (x === (strip._x || 0)) { return; }
      strip._x = x;
      shift(strip, x, 0);
      moved();
    };
    // The browser's own scrolling (it tries when the focus moves) is put back at once: only the transforms move things.
    var real = W.scrollTo;
    pg.unscroll = function () {
      if (W.pageYOffset || W.pageXOffset) { real.call(W, 0, 0); }
      var b = document.body, d = document.documentElement;
      if (b && (b.scrollTop || b.scrollLeft)) { b.scrollTop = 0; b.scrollLeft = 0; }
      if (d.scrollTop || d.scrollLeft) { d.scrollTop = 0; d.scrollLeft = 0; }
    };
    W.addEventListener('scroll', function (e) {
      if (e.tv) { return; }
      pg.unscroll();
      var t = e.target;
      if (t && t.nodeType === 1 && (t.id === 'view' || (t.classList && t.classList.contains('strip')))) { t.scrollTop = 0; t.scrollLeft = 0; }
    }, true);
    W.scrollTo = function (a, b) { if (a && typeof a === 'object') { b = a.top != null ? a.top : pg.y; } pg.set(b); };
    W.scrollBy = function (a, b) { if (a && typeof a === 'object') { b = a.top || 0; } pg.set(pg.y + (+b || 0)); };
    var intoView = EP.scrollIntoView;
    EP.scrollIntoView = function () {
      for (var p = this.parentNode; p && p.nodeType === 1 && p !== document.body && p.id !== 'view'; p = p.parentNode) {
        if (p.scrollHeight > p.clientHeight + 4 && /(auto|scroll)/.test(W.getComputedStyle(p).overflowY)) { return intoView.apply(this, arguments); }
      }
      var top = document.getElementById('top');
      pg.set(pg.y + this.getBoundingClientRect().top - (top ? top.getBoundingClientRect().height : 0) - 20);
    };
    W.addEventListener('resize', function () { measure(); });
  }

  /* ---------------------------------------------------------------- video.play() as a promise (Chrome 50) */
  var MP = W.HTMLMediaElement && W.HTMLMediaElement.prototype;
  if (MP) {
    var play = MP.play;
    MP.play = function () {
      var r = play.apply(this, arguments);
      return r && r.then ? r : Promise.resolve();
    };
  }

  /* ---------------------------------------------------------------- AbortController (Chrome 66) */
  if (!W.AbortController) {
    var Signal = function () { this.aborted = false; this._on = []; this.onabort = null; };
    Signal.prototype.addEventListener = function (t, fn) { if (t === 'abort') { this._on.push(fn); } };
    Signal.prototype.removeEventListener = function (t, fn) { var i = this._on.indexOf(fn); if (i >= 0) { this._on.splice(i, 1); } };
    W.AbortController = function () { this.signal = new Signal(); };
    W.AbortController.prototype.abort = function () {
      var s = this.signal, ev = { type: 'abort', target: s };
      if (s.aborted) { return; }
      s.aborted = true;
      if (s.onabort) { s.onabort(ev); }
      s._on.slice().forEach(function (fn) { fn(ev); });
    };
  }

  /* ---------------------------------------------------------------- fetch (Chrome 42) */
  if (!W.fetch) {
    var Headers = function (raw) {
      var map = {};
      (raw || '').split(/\r?\n/).forEach(function (line) {
        var i = line.indexOf(':');
        if (i > 0) { map[line.slice(0, i).trim().toLowerCase()] = line.slice(i + 1).trim(); }
      });
      this._map = map;
    };
    Headers.prototype.get = function (k) { var v = this._map[String(k).toLowerCase()]; return v == null ? null : v; };
    Headers.prototype.has = function (k) { return this.get(k) != null; };
    var Response = function (xhr, url) {
      this.status = xhr.status;
      this.statusText = xhr.statusText;
      this.ok = xhr.status >= 200 && xhr.status < 300;
      this.url = xhr.responseURL || url;
      this.headers = new Headers(xhr.getAllResponseHeaders());
      this._body = xhr.responseText;
    };
    Response.prototype.text = function () { return Promise.resolve(this._body); };
    Response.prototype.json = function () {
      var b = this._body;
      return new Promise(function (ok) {
        var t0 = Date.now(), v = JSON.parse(b);
        if (W.TV_SPENT && b.length > 100000) { W.TV_SPENT('read ' + Math.round(b.length / 1024) + ' KB', Date.now() - t0); }
        ok(v);
      });
    };
    Response.prototype.clone = function () { return this; };
    W.fetch = function (input, opts) {
      opts = opts || {};
      var url = typeof input === 'string' ? input : input.url;
      return new Promise(function (resolve, reject) {
        var xhr = new XMLHttpRequest(), sig = opts.signal, done = false, k;
        function abort() {
          if (done) { return; }
          done = true;
          try { xhr.abort(); } catch (e) {}
          var err = new Error('The user aborted a request.'); err.name = 'AbortError';
          reject(err);
        }
        if (sig && sig.aborted) { return abort(); }
        xhr.open(opts.method || 'GET', url, true);
        var hd = opts.headers || {};
        if (hd._map) { hd = hd._map; }
        for (k in hd) { if (Object.prototype.hasOwnProperty.call(hd, k)) { xhr.setRequestHeader(k, hd[k]); } }
        if (opts.credentials === 'include') { xhr.withCredentials = true; }
        xhr.onload = function () { if (!done) { done = true; resolve(new Response(xhr, url)); } };
        xhr.onerror = xhr.ontimeout = function () { if (!done) { done = true; reject(new TypeError('Failed to fetch')); } };
        if (sig) { sig.addEventListener('abort', abort); }
        xhr.send(opts.body == null ? null : opts.body);
      });
    };
  }

  /* ---------------------------------------------------------------- sendBeacon (Chrome 39) */
  if (!navigator.sendBeacon) {
    navigator.sendBeacon = function (url, data) {
      try { var x = new XMLHttpRequest(); x.open('POST', url, true); x.send(data == null ? null : data); } catch (e) { return false; }
      return true;
    };
  }

  /* ---------------------------------------------------------------- IntersectionObserver (Chrome 51)
     Enough for the app: "is this element (within rootMargin) on screen?", checked when anything scrolls,
     the window changes size, and twice a second. */
  if (!W.IntersectionObserver) {
    var all = [], pending = false;
    var margin = function (m) {
      var p = String(m || '0px').split(/\s+/).map(function (x) { return parseFloat(x) || 0; });
      return { t: p[0], r: p.length > 1 ? p[1] : p[0], b: p.length > 2 ? p[2] : p[0], l: p.length > 3 ? p[3] : (p.length > 1 ? p[1] : p[0]) };
    };
    var check = function () {
      pending = false;
      var vw = W.innerWidth, vh = W.innerHeight;
      all.slice().forEach(function (io) {
        var changed = [];
        io._els.forEach(function (o) {
          var r = o.el.getBoundingClientRect(), m = io._m;
          var shown = document.documentElement.contains(o.el) && (r.width || r.height) &&
                      r.bottom >= -m.t && r.top <= vh + m.b && r.right >= -m.l && r.left <= vw + m.r;
          var ratio = 0;
          if (shown && r.width && r.height) {
            var w = Math.min(r.right, vw) - Math.max(r.left, 0), h = Math.min(r.bottom, vh) - Math.max(r.top, 0);
            ratio = Math.max(0, w) * Math.max(0, h) / (r.width * r.height);
          }
          var hit = !!shown && ratio >= io._t;
          if (io._t === 0) { hit = !!shown; }
          if (hit !== o.hit) { o.hit = hit; changed.push({ target: o.el, isIntersecting: hit, intersectionRatio: ratio, boundingClientRect: r }); }
        });
        if (changed.length) { io._cb(changed, io); }
      });
    };
    var soon = function () { if (!pending) { pending = true; setTimeout(check, 60); } };
    W.addEventListener('scroll', soon, true);
    W.addEventListener('resize', soon);
    setInterval(check, 500);
    W.IntersectionObserver = function (cb, opts) {
      opts = opts || {};
      this._cb = cb; this._els = []; this._m = margin(opts.rootMargin);
      var t = opts.threshold; this._t = (t && t.length ? t[0] : t) || 0;
      all.push(this);
    };
    W.IntersectionObserver.prototype.observe = function (el) {
      if (this._els.some(function (o) { return o.el === el; })) { return; }
      this._els.push({ el: el, hit: null });
      soon();
    };
    W.IntersectionObserver.prototype.unobserve = function (el) { this._els = this._els.filter(function (o) { return o.el !== el; }); };
    W.IntersectionObserver.prototype.disconnect = function () {
      this._els = [];
      var i = all.indexOf(this); if (i >= 0) { all.splice(i, 1); }
    };
  }
  /* ---------------------------------------------------------------- video handed over is let go at once
     Every piece of video is a block of memory (8 MB for an IPTV channel) that the page has no more use for once the
     browser has taken it into the player. This browser only clears such blocks away when its script memory fills,
     which for a page with 10 MB of script never happens: they pile up until the TV closes the app "to free memory".
     So each block is given away (moved, not copied) to a small worker, and the worker is ended: that frees it for
     certain, at once. W.TV_FED says what went through: [pieces, MB, of them let go]. */
  (function () {
    var SB = W.SourceBuffer, own = SB && SB.prototype && SB.prototype.appendBuffer;
    var fed = W.TV_FED = [0, 0, 0], bin = null, held = 0, off = false, url = null, bytes = 0;
    if (!own) { return; }
    function drop(buf) {
      if (off || !buf.byteLength) { return; }
      try {
        if (!url) { url = W.URL.createObjectURL(new W.Blob(['onmessage=function(){}'], { type: 'application/javascript' })); }
        if (!bin) { bin = new W.Worker(url); }
        bin.postMessage(buf, [buf]);
        if (buf.byteLength) { off = true; }  // copied, not moved: that would only make it worse
        else { fed[2]++; }
        if (++held >= 2 || off) { bin.terminate(); bin = null; held = 0; }
      } catch (e) { off = true; }
    }
    SB.prototype.appendBuffer = function (data) {
      var sb = this, buf = data && (data.buffer || data), n = data ? data.byteLength || 0 : 0;
      own.call(sb, data);
      fed[0]++; bytes += n; fed[1] = Math.round(bytes / 1048576);
      // Only whole blocks of their own (never a small one, or a part of a bigger one that someone may still read).
      if (!off && buf && n >= 262144 && buf.byteLength === n) {
        var done = function () { sb.removeEventListener('updateend', done); drop(buf); };
        sb.addEventListener('updateend', done);
      }
    };
  }());
  /* ---------------------------------------------------------------- films that come locked (HLS AES-128)
     SVT's bought-in films are encrypted piece by piece, with a key its server gives any web player. A browser has its
     own code for that (WebCrypto), but this one keeps it from pages that don't come over https, so the video library
     did it in script on the page's own thread: 2-5.6 s for each 3.8 s of film (27 Dec 2026). The picture stood still
     while the sound went on, and no key was answered. Here a small worker does it, in whole numbers only (the
     library's way goes through numbers over 2^31, which this engine is slow with), and the bytes are never turned
     round: they are read as the processor has them. The library asks for it in its Decrypter.decrypt. */
  function unlocker() {
    var S = new Uint8Array(256), V = new Uint8Array(256), T0 = new Int32Array(256), T1 = new Int32Array(256), T2 = new Int32Array(256), T3 = new Int32Array(256);
    (function () {
      var pow = new Uint8Array(256), log = new Uint8Array(256), i, x = 1, a, b, w;
      for (i = 0; i < 255; i++) { pow[i] = x; log[x] = i; x ^= (x << 1) ^ (x & 128 ? 0x11b : 0); x &= 255; }
      function mul(p, q) { return p && q ? pow[(log[p] + log[q]) % 255] : 0; }
      for (i = 0; i < 256; i++) {
        a = i ? pow[(255 - log[i]) % 255] : 0;
        b = a ^ (a << 1) ^ (a << 2) ^ (a << 3) ^ (a << 4);
        b = ((b >>> 8) ^ (b & 255) ^ 0x63) & 255;
        S[i] = b; V[b] = i;
      }
      for (i = 0; i < 256; i++) {
        a = V[i]; w = mul(a, 14) | (mul(a, 9) << 8) | (mul(a, 13) << 16) | (mul(a, 11) << 24);
        T0[i] = w; T1[i] = (w << 8) | (w >>> 24); T2[i] = (w << 16) | (w >>> 16); T3[i] = (w << 24) | (w >>> 8);
      }
    }());
    // (on its own, with all it reads handed to it: the engine makes that much faster than what it has to look for outside)
    function run(from, to, D, v, n, A, B, C, E, V) {
      var p0 = v[0] | 0, p1 = v[1] | 0, p2 = v[2] | 0, p3 = v[3] | 0, c0 = 0, c1 = 0, c2 = 0, c3 = 0, a = 0, b = 0, c = 0, d = 0, e = 0, f = 0, g = 0, r = 0, at = 0;
      var k0 = D[0] | 0, k1 = D[1] | 0, k2 = D[2] | 0, k3 = D[3] | 0, z0 = D[40] | 0, z1 = D[41] | 0, z2 = D[42] | 0, z3 = D[43] | 0;
      for (at = 0; at < n; at = (at + 4) | 0) {
        c0 = from[at] | 0; c1 = from[at + 1] | 0; c2 = from[at + 2] | 0; c3 = from[at + 3] | 0;
        a = c0 ^ k0; b = c1 ^ k1; c = c2 ^ k2; d = c3 ^ k3;
        for (r = 4; r < 40; r = (r + 4) | 0) {
          e = A[a & 255] ^ B[(d >> 8) & 255] ^ C[(c >> 16) & 255] ^ E[(b >> 24) & 255] ^ D[r];
          f = A[b & 255] ^ B[(a >> 8) & 255] ^ C[(d >> 16) & 255] ^ E[(c >> 24) & 255] ^ D[r + 1];
          g = A[c & 255] ^ B[(b >> 8) & 255] ^ C[(a >> 16) & 255] ^ E[(d >> 24) & 255] ^ D[r + 2];
          d = A[d & 255] ^ B[(c >> 8) & 255] ^ C[(b >> 16) & 255] ^ E[(a >> 24) & 255] ^ D[r + 3];
          a = e; b = f; c = g;
        }
        to[at] = p0 ^ z0 ^ (V[a & 255] | (V[(d >> 8) & 255] << 8) | (V[(c >> 16) & 255] << 16) | (V[(b >> 24) & 255] << 24));
        to[at + 1] = p1 ^ z1 ^ (V[b & 255] | (V[(a >> 8) & 255] << 8) | (V[(d >> 16) & 255] << 16) | (V[(c >> 24) & 255] << 24));
        to[at + 2] = p2 ^ z2 ^ (V[c & 255] | (V[(b >> 8) & 255] << 8) | (V[(a >> 16) & 255] << 16) | (V[(d >> 24) & 255] << 24));
        to[at + 3] = p3 ^ z3 ^ (V[d & 255] | (V[(c >> 8) & 255] << 8) | (V[(b >> 16) & 255] << 16) | (V[(a >> 24) & 255] << 24));
        p0 = c0; p1 = c1; p2 = c2; p3 = c3;
      }
    }
    return function (data, key, iv) {  // (Uint8Array, ArrayBuffer of 16, ArrayBuffer of 16) -> ArrayBuffer, without the filling at the end
      var K = new Int32Array(44), D = new Int32Array(44), k = new Int32Array(key.slice(0)), v = new Int32Array(iv.slice(0)), i, t, rcon = 1;
      for (i = 0; i < 4; i++) { K[i] = k[i]; }
      for (; i < 44; i++) {
        t = K[i - 1];
        if (i % 4 === 0) {
          t = (t >>> 8) | (t << 24);
          t = S[t & 255] | (S[(t >>> 8) & 255] << 8) | (S[(t >>> 16) & 255] << 16) | (S[t >>> 24] << 24);
          t ^= rcon; rcon = (rcon << 1) ^ (rcon & 128 ? 0x11b : 0);
        }
        K[i] = K[i - 4] ^ t;
      }
      for (i = 0; i < 44; i++) {
        t = K[40 - (i & ~3) + (i & 3)];
        D[i] = i < 4 || i >= 40 ? t : T0[S[t & 255]] ^ T1[S[(t >>> 8) & 255]] ^ T2[S[(t >>> 16) & 255]] ^ T3[S[t >>> 24]];
      }
      var whole = data.byteOffset === 0 && data.byteLength === data.buffer.byteLength;
      var n = data.byteLength >> 4 << 2, from = new Int32Array(whole ? data.buffer : data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength), 0, n), to = new Int32Array(n);
      run(from, to, D, v, n, T0, T1, T2, T3, V);
      var fill = n ? (to[n - 1] >>> 24) & 255 : 0;
      return fill > 0 && fill <= 16 ? to.buffer.slice(0, n * 4 - fill) : to.buffer;
    };
  }
  (function () {
    var worker = null, broken = false, here = null, asked = {}, count = 0;
    function now() { return Date.now(); }
    function onPage(q) {
      try { here = here || unlocker(); q.ok(here(q.data, q.key, q.iv)); } catch (e) { q.no(e); }
    }
    function failed() {  // (the worker can't be had: slower, but the film plays)
      var left = asked;
      broken = true; asked = {};
      if (W.TV_AES) { W.TV_AES[3] = 'page'; }
      if (worker) { worker.terminate(); worker = null; }
      Object.keys(left).forEach(function (n) { onPage(left[n]); });
    }
    function start() {
      var text = 'var u=(' + unlocker + ')();onmessage=function(e){var q=e.data,t=Date.now(),b=u(new Uint8Array(q.data),q.key,q.iv);postMessage({n:q.n,data:b,ms:Date.now()-t},[b]);};';
      worker = new W.Worker(W.URL.createObjectURL(new W.Blob([text], { type: 'application/javascript' })));
      worker.onerror = function (e) { if (e && e.preventDefault) { e.preventDefault(); } failed(); };
      worker.onmessage = function (e) {
        var q = asked[e.data.n];
        delete asked[e.data.n];
        if (!q) { return; }
        W.TV_AES = [Math.round(q.data.byteLength / 1024), e.data.ms, now() - q.t, 'worker'];  // kB, ms of work, ms until it was back (in the TV's report)
        q.ok(e.data.data);
      };
    }
    W.LG_AES = function (data, key, iv) {
      return new Promise(function (ok, no) {
        var q = { data: data, key: key, iv: iv, ok: ok, no: no, t: now() }, n = ++count;
        if (broken) { onPage(q); return; }
        asked[n] = q;
        try {
          if (!worker) { start(); }
          worker.postMessage({ n: n, key: key, iv: iv, data: data.byteLength === data.buffer.byteLength ? data.buffer : data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength) });
        } catch (e) { failed(); }
      });
    };
  }());
}());

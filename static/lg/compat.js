/* svengustav on old LG TVs (webOS 3.x, Chromium 38): what the web app uses that this browser lacks.
 * Loaded after core-js (which brings the newer Array/String/Promise methods) and before app.js.
 * Each part only fills a gap: a browser that has the real thing keeps it. ES5 only. */
(function () {
  'use strict';
  var W = window;

  /* ---------------------------------------------------------------- KeyboardEvent.key (Chrome 51) */
  var KEYS = { 8: 'Backspace', 9: 'Tab', 13: 'Enter', 19: 'MediaPause', 27: 'Escape', 32: ' ', 33: 'PageUp', 34: 'PageDown',
               35: 'End', 36: 'Home', 37: 'ArrowLeft', 38: 'ArrowUp', 39: 'ArrowRight', 40: 'ArrowDown', 46: 'Delete',
               191: '/', 403: 'ColorF0Red', 404: 'ColorF1Green', 405: 'ColorF2Yellow', 406: 'ColorF3Blue', 412: 'MediaRewind',
               413: 'MediaStop', 415: 'MediaPlay', 417: 'MediaFastForward', 461: 'GoBack', 10009: 'GoBack', 10252: 'MediaPlayPause' };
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
      return new Promise(function (ok) { ok(JSON.parse(b)); });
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
}());

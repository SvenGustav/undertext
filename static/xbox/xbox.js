/* Xbox layer for SVT Sven Gustav (the LG webOS app), loaded before app.js.
 *
 *  1. Controller -> the remote keys the app already understands (arrows, OK, Back, play/pause, rewind/forward).
 *  2. B / Edge's own "back" stays inside the app instead of leaving the page.
 *  3. The fixed 1920x1080 layout is scaled to whatever the browser window is.
 *  4. English subtitles: an "Engelska" track backed by this PC's server
 *     (OpenSubtitles first, Whisper translating the Swedish audio as a fallback).
 *     Live channels: Whisper follows the channel; cues come in wall-clock time and are
 *     placed using the wall-clock time of the frame on screen (hls.js playingDate).
 */
(function () {
  'use strict';

  var SITE = 'https://www.svtplay.se';

  /* ---------------------------------------------------------------- 3. scaling */
  function fit() {
    var s = Math.min(window.innerWidth / 1920, window.innerHeight / 1080);
    var x = Math.round((window.innerWidth - 1920 * s) / 2), y = Math.round((window.innerHeight - 1080 * s) / 2);
    document.body.style.transform = 'translate(' + x + 'px,' + y + 'px) scale(' + s + ')';
  }
  window.addEventListener('resize', fit);
  document.addEventListener('DOMContentLoaded', fit);

  /* ---------------------------------------------------------------- toast */
  var toastEl = null, toastTimer = null;
  function toast(text, sticky) {
    if (!toastEl) { toastEl = document.createElement('div'); toastEl.id = 'xboxToast'; document.body.appendChild(toastEl); }
    toastEl.textContent = text || '';
    toastEl.className = text ? '' : 'hidden';
    clearTimeout(toastTimer);
    if (text && !sticky) { toastTimer = setTimeout(function () { toastEl.className = 'hidden'; }, 2500); }
  }

  /* ---------------------------------------------------------------- 1. controller */
  var lastSynth = {};   // key -> time of our last synthetic press, to drop the browser's duplicate
  function sendKey(key, repeat) {
    lastSynth[key] = Date.now();
    var opts = { key: key, bubbles: true, cancelable: true, repeat: !!repeat };
    document.dispatchEvent(new KeyboardEvent('keydown', opts));
    if (!repeat) { setTimeout(function () { document.dispatchEvent(new KeyboardEvent('keyup', opts)); }, 60); }
  }
  // If Edge also turns the same button into a real key press, keep only ours.
  var NATIVE_TWIN = { ArrowUp: 'ArrowUp', ArrowDown: 'ArrowDown', ArrowLeft: 'ArrowLeft', ArrowRight: 'ArrowRight',
                      Enter: 'Enter', GamepadA: 'Enter', GamepadB: 'GoBack', Escape: 'GoBack', BrowserBack: 'GoBack' };
  window.addEventListener('keydown', function (e) {
    var twin = NATIVE_TWIN[e.key];
    if (e.isTrusted && twin && Date.now() - (lastSynth[twin] || 0) < 200) { e.stopImmediatePropagation(); e.preventDefault(); }
  }, true);

  var PAD = { 12: 'ArrowUp', 13: 'ArrowDown', 14: 'ArrowLeft', 15: 'ArrowRight', 0: 'Enter', 1: 'GoBack',
              3: 'MediaPlayPause', 6: 'MediaRewind', 7: 'MediaFastForward', 9: 'Enter' };
  var REPEATS = { ArrowUp: 1, ArrowDown: 1, ArrowLeft: 1, ArrowRight: 1, MediaRewind: 1, MediaFastForward: 1 };
  var held = {};
  function padAction(name, repeat) {
    if (name === 'LB' || name === 'RB') { return shiftSubs(name === 'LB' ? -0.5 : 0.5); }
    sendKey(name, repeat);
  }
  function pollPads() {
    var pads = navigator.getGamepads ? navigator.getGamepads() : [], now = Date.now(), i, p, state, k, name, ax;
    for (i = 0; i < pads.length; i++) {
      p = pads[i];
      if (!p) { continue; }
      state = {};
      for (k in PAD) { if (p.buttons[k] && (p.buttons[k].pressed || p.buttons[k].value > 0.5)) { state[PAD[k]] = true; } }
      if (p.buttons[4] && p.buttons[4].pressed) { state.LB = true; }
      if (p.buttons[5] && p.buttons[5].pressed) { state.RB = true; }
      ax = p.axes || [];
      if (ax[0] < -0.6) { state.ArrowLeft = true; }
      if (ax[0] > 0.6) { state.ArrowRight = true; }
      if (ax[1] < -0.6) { state.ArrowUp = true; }
      if (ax[1] > 0.6) { state.ArrowDown = true; }
      for (name in state) {
        k = p.index + ':' + name;
        if (!held[k]) { held[k] = now + 450; padAction(name, false); }
        else if (REPEATS[name] && now >= held[k]) { held[k] = now + 110; padAction(name, true); }
      }
      for (k in held) { if (k.indexOf(p.index + ':') === 0 && !state[k.slice(k.indexOf(':') + 1)]) { delete held[k]; } }
    }
    requestAnimationFrame(pollPads);
  }
  try { navigator.gamepadInputEmulation = 'gamepad'; } catch (e) {}   // older Edge on Xbox: give the controller to the page
  requestAnimationFrame(pollPads);

  /* ---------------------------------------------------------------- 2. back stays in the app */
  // Edge on Xbox maps B to browser Back. Keep one history entry in hand and turn "back" into the remote's Back key.
  history.pushState({ svtsg: 1 }, '');
  window.addEventListener('popstate', function () {
    history.pushState({ svtsg: 1 }, '');
    if (Date.now() - (lastSynth.GoBack || 0) > 300) { sendKey('GoBack'); }
  });

  /* ---------------------------------------------------------------- 4. English subtitles */
  var en = { track: null, job: null, version: '', raw: [], offset: 0, selected: false, timer: null,
             video: null, source: null, covered: [], complete: false, held: false, gen: 0,
             live: null, clock: null };   // live: channel id; clock: wall-clock seconds minus video time

  function api(method, path, body, cb) {
    var x = new XMLHttpRequest();
    x.open(method, path, true);
    x.setRequestHeader('Content-Type', 'application/json');
    x.timeout = 15000;
    x.onreadystatechange = function () {
      if (x.readyState !== 4) { return; }
      var j = null;
      try { j = JSON.parse(x.responseText); } catch (e) {}
      cb(x.status >= 200 && x.status < 300 ? null : (j && j.detail) || ('HTTP ' + x.status), j);
    };
    x.send(body ? JSON.stringify(body) : null);
  }

  function applyOffset() {
    if (!en.track) { return; }
    var o = en.offset - (en.live ? en.clock || 0 : 0), out = [], i, c;
    for (i = 0; i < en.raw.length; i++) { c = en.raw[i]; out.push({ s: c.s + o, e: c.e + o, t: c.t }); }
    en.track.cues = out;
  }

  function shiftSubs(d) {
    var player = document.getElementById('player');
    if (!player || player.className.indexOf('hidden') >= 0 || !en.track) { return; }
    en.offset = Math.round((en.offset + d) * 10) / 10;
    applyOffset();
    toast('Engelsk textning ' + (en.offset > 0 ? '+' : '') + en.offset.toFixed(1) + ' s');
  }

  function label() {
    if (!en.track) { return; }
    en.track.label = en.job && en.job.status === 'error' ? 'Engelska – fel på servern'
      : en.source === 'opensubtitles' ? 'Engelska (OpenSubtitles)'
      : en.source === 'subdl' ? 'Engelska (SubDL)'
      : en.source === 'subsource' ? 'Engelska (SubSource)'
      : en.source === 'translated' ? 'Engelska (SVT:s text, översatt)'
      : en.source === 'whisper' ? 'Engelska (Whisper, direkt)'
      : en.job && en.job.status === 'ready' ? 'Engelska – hittades inte'
      : en.job && en.job.status === 'error' ? 'Engelska – fel på servern' : 'Engelska (hämtas…)';
  }

  function isCovered(t, ahead) {
    if (en.complete) { return true; }
    var d = en.video && isFinite(en.video.duration) ? en.video.duration : 0, i, a, b;
    var k = en.live ? (en.clock === null ? NaN : en.clock) : 0;
    for (i = 0; i < en.covered.length; i++) {
      a = en.covered[i][0] - k; b = en.covered[i][1] - k;
      if (a - 0.5 <= t && (t + ahead <= b || (d && b >= d - 2))) { return true; }
    }
    return false;
  }

  // Live: the start of English text later than `t` that the stream still has, as a video time.
  function firstCoveredAfter(t) {
    var v = en.video, s = v.seekable, best = null, i, a, b;
    if (en.clock === null || !s || !s.length) { return null; }
    for (i = 0; i < en.covered.length; i++) {
      a = en.covered[i][0] - en.clock + 0.3; b = en.covered[i][1] - en.clock;
      if (a > t + 0.5 && b - a > 3 && a < s.end(s.length - 1) - 1 && (best === null || a < best)) { best = a; }
    }
    return best;
  }

  // Whisper runs a little ahead of playback; after a jump, wait a few seconds rather than play without subtitles.
  // Never for long, never when Whisper has failed, and not again soon if the viewer presses play while waiting.
  function holdForWhisper() {
    var v = en.video, now = Date.now(), ahead;
    function release() { en.held = false; toast(''); try { v.play(); } catch (e) {} }
    if (!v || !en.selected || en.source !== 'whisper' || en.error || (en.job && en.job.status === 'error')) {
      if (en.held) { release(); } return;
    }
    var t = v.currentTime;
    if (en.held && !v.paused) {  // the viewer pressed play
      en.held = false; en.noHoldUntil = now + 60000; toast(''); return;
    }
    if (!v.paused && !isCovered(t, 1) && !(en.noHoldUntil > now)) {
      en.held = true; en.heldAt = now; v.pause(); toast('Översätter till engelska…', true);
    } else if (en.held && isCovered(t, 6)) {
      release();
    } else if (en.held) {
      ahead = en.live ? firstCoveredAfter(t) : null;
      if (ahead !== null) { v.currentTime = ahead; }
      else if (now - en.heldAt > 45000) { en.noHoldUntil = now + 60000; release(); }
    }
  }

  // Live: wall-clock time of the frame on screen, as (wall-clock seconds - video.currentTime).
  function liveClock(v) {
    var h = window.XBOX.hls, d;
    try { if (h && h.media === v && h.playingDate) { return h.playingDate.getTime() / 1000 - v.currentTime; } } catch (e) {}
    try { if (v.getStartDate) { d = v.getStartDate().getTime(); if (isFinite(d) && d > 0) { return d / 1000; } } } catch (e2) {}
    return null;
  }

  function poll(gen) {
    if (gen !== en.gen || !en.job) { return; }
    var pos = en.video ? en.video.currentTime : 0, path;
    if (en.live) {
      var c = en.video && en.video.readyState >= 2 ? liveClock(en.video) : null;
      if (c !== null && (en.clock === null || Math.abs(c - en.clock) > 0.25)) { en.clock = c; applyOffset(); }
      pos = en.clock === null ? NaN : pos + en.clock;
      path = '/api/live/' + en.live + '/cues';
    } else {
      path = '/api/jobs/' + en.job.id + '/cues';
    }
    // Only steer Whisper while English is the chosen track (it uses the GPU).
    // Wait until the video has data (and the app's resume jump is done) before steering Whisper to a position.
    var steer = en.selected && en.video && en.video.readyState >= 2 && !en.video.seeking && isFinite(pos);
    var q = path + '?have=' + encodeURIComponent(en.version) + (steer ? '&pos=' + pos.toFixed(1) : '');
    api('GET', q, null, function (err, d) {
      if (gen !== en.gen) { return; }
      if (d) {
        en.source = d.source; en.job.status = d.status; en.error = d.error || null;
        en.covered = d.covered || []; en.complete = !!d.complete;
        if (d.cues) { en.raw = d.cues; en.version = d.version; applyOffset(); }
        label();
      }
      en.timer = setTimeout(function () { poll(gen); }, 1500);
    });
  }

  var holdTimer = setInterval(holdForWhisper, 250);

  function newTrack(video) {
    en.gen++;
    en.video = video; en.raw = []; en.version = ''; en.source = null; en.covered = []; en.complete = false;
    en.offset = 0; en.job = null; en.live = null; en.clock = null; en.error = null; en.held = false; en.noHoldUntil = 0;
    en.track = { label: 'Engelska (hämtas…)', lang: 'en', xbox: true, cues: [] };
    en.selected = localStorage.getItem('xbox.subs') !== 'other';
    return en.gen;
  }

  function liveSubs(tracks, pick, video, channel) {
    var gen = newTrack(video);
    en.live = channel;
    en.job = { id: channel, status: 'pending' };
    en.track.label = 'Engelska (Whisper, direkt)';
    tracks.unshift(en.track);
    poll(gen);
    return en.selected ? 0 : (pick >= 0 ? pick + 1 : -1);
  }

  window.XBOX = {
    toast: toast,

    url: function (u) {
      return u.indexOf(SITE + '/') === 0 ? '/svtproxy' + u.slice(SITE.length) : u;
    },

    // Called by the player when subtitle tracks are set up. Returns the track index to show.
    subs: function (tracks, a, pick, video) {
      window.XBOX.stop();
      var m = a && a.meta, url = (m && m.url) || '';
      if (a && a.live && window.XBOX.channel) { return liveSubs(tracks, pick, video, window.XBOX.channel); }
      if (!a || a.live || !m || !m.id) { return pick; }
      if (url && url.indexOf('http') !== 0) { url = SITE + (url.charAt(0) === '/' ? '' : '/') + url; }
      var gen = newTrack(video), wantEnglish = en.selected;
      tracks.unshift(en.track);
      api('POST', '/api/queue', { url: url, svt_id: m.id, title: m.show || '', season: m.sn || null, episode: m.en },
          function (err, job) {
        if (gen !== en.gen) { return; }
        if (err || !job) { en.track.label = 'Engelska – servern svarar inte'; return; }
        en.job = job;
        poll(gen);
      });
      return wantEnglish ? 0 : (pick >= 0 ? pick + 1 : -1);
    },

    picked: function (tr) {
      en.selected = !!(tr && tr === en.track);
      localStorage.setItem('xbox.subs', en.selected ? 'en' : 'other');
    },

    stop: function () {
      en.gen++;
      clearTimeout(en.timer);
      en.track = null; en.job = null; en.selected = false; en.held = false; en.live = null; en.clock = null;
      toast('');
    }
  };
})();

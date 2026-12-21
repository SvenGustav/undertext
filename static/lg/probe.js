/* Run in a worker by remote.js, once after the TV app starts: how long this TV takes to fetch and read an answer
   away from the page's own thread, and whether the video library loads here. The numbers go into the server's log. */
self.onmessage = function (e) {
  var r = {}, t = Date.now(), v = null;
  try {
    var x = new XMLHttpRequest();
    x.open('GET', e.data.url, false); x.send();
    r.fetch = Date.now() - t; t = Date.now();
    v = JSON.parse(x.responseText); r.parse = Date.now() - t;
    if (e.data.hls) {
      t = Date.now();
      try { importScripts(e.data.hls); r.hls = typeof self.Hls; } catch (err) { r.hls = 'error: ' + String(err).slice(0, 120); }
      r.hlsMs = Date.now() - t;
    }
  } catch (err2) { r.error = String(err2).slice(0, 120); }
  r.sent = Date.now();
  self.postMessage({ r: r, v: v });
};

'use strict';
/*
 * Fetch gallery photo bytes from the extension background worker.
 *
 * This is the whole reason the extension exists: on the listing page,
 * copying a photo is blocked when the photo CDN sends no CORS headers
 * (the bookmarklet got canvas_blocked and 0 photos saved on Zameen).
 * The extension holds host permissions, so its background fetch is not
 * CORS-bound and the real bytes come back. Only URLs the selection
 * picked from the page the user opened are fetched, without cookies
 * (credentials: 'omit') — no login is used, sent or bypassed.
 *
 * Every failure is honest and coded, never hidden:
 *   http_<status>  the photo link did not open
 *   not_image      what came back is not a photo file
 *   too_small      real file is under 400px both ways (icon/thumbnail)
 *   too_large      over the per-photo cap
 *   timeout        took too long
 *   fetch_failed   network error
 */
(function (root, factory) {
  var api = factory();
  root.BCExtFetchPhotos = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  var MAX_PHOTO_BYTES = 5000000;
  var MIN_PHOTO_WIDTH = 400;
  var DEFAULT_TIMEOUT_MS = 8000;
  var DEFAULT_CONCURRENCY = 4;

  function u16be(b, o) { return (b[o] << 8) | b[o + 1]; }
  function u32be(b, o) {
    return ((b[o] << 24) | (b[o + 1] << 16) | (b[o + 2] << 8) | b[o + 3]) >>> 0;
  }
  function u16le(b, o) { return b[o] | (b[o + 1] << 8); }
  function u24le(b, o) { return b[o] | (b[o + 1] << 8) | (b[o + 2] << 16); }

  /**
   * Sniff {type, width, height} from the file header (PNG/JPEG/GIF/
   * WebP), or null when the bytes are not one of those photos.
   * Width/height may be 0 when the header does not carry them in the
   * part we scan — the backend re-checks real dimensions on save.
   */
  function sniffImage(bytes) {
    if (!bytes || bytes.length < 12) return null;
    var b = bytes;
    // PNG: 89 50 4E 47, IHDR width/height big-endian at 16/20.
    if (b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4e && b[3] === 0x47) {
      return {type: 'image/png', width: u32be(b, 16), height: u32be(b, 20)};
    }
    // GIF: 'GIF8', logical screen size little-endian at 6/8.
    if (b[0] === 0x47 && b[1] === 0x49 && b[2] === 0x46 && b[3] === 0x38) {
      return {type: 'image/gif', width: u16le(b, 6), height: u16le(b, 8)};
    }
    // WebP: 'RIFF'....'WEBP', then VP8 / VP8L / VP8X chunk.
    if (b[0] === 0x52 && b[1] === 0x49 && b[2] === 0x46 && b[3] === 0x46
        && b[8] === 0x57 && b[9] === 0x45 && b[10] === 0x42 && b[11] === 0x50) {
      var chunk = String.fromCharCode(b[12], b[13], b[14], b[15]);
      if (chunk === 'VP8X' && b.length >= 30) {
        return {type: 'image/webp',
                width: u24le(b, 24) + 1, height: u24le(b, 27) + 1};
      }
      if (chunk === 'VP8L' && b.length >= 25) {
        var bits = b[21] | (b[22] << 8) | (b[23] << 16) | (b[24] << 24);
        return {type: 'image/webp',
                width: (bits & 0x3fff) + 1, height: ((bits >> 14) & 0x3fff) + 1};
      }
      if (chunk === 'VP8 ' && b.length >= 30) {
        return {type: 'image/webp',
                width: u16le(b, 26) & 0x3fff, height: u16le(b, 28) & 0x3fff};
      }
      return {type: 'image/webp', width: 0, height: 0};
    }
    // JPEG: FF D8, walk segments to a Start-Of-Frame marker.
    if (b[0] === 0xff && b[1] === 0xd8) {
      var o = 2;
      while (o + 9 < b.length) {
        if (b[o] !== 0xff) break;
        var marker = b[o + 1];
        if (marker === 0xd8 || marker === 0x01
            || (marker >= 0xd0 && marker <= 0xd7)) { o += 2; continue; }
        var len = u16be(b, o + 2);
        if (len < 2) break;
        var isSof = marker >= 0xc0 && marker <= 0xcf
          && marker !== 0xc4 && marker !== 0xc8 && marker !== 0xcc;
        if (isSof) {
          return {type: 'image/jpeg',
                  height: u16be(b, o + 5), width: u16be(b, o + 7)};
        }
        o += 2 + len;
      }
      return {type: 'image/jpeg', width: 0, height: 0};
    }
    return null;
  }

  function bytesToBase64(bytes) {
    if (typeof Buffer !== 'undefined') {
      return Buffer.from(bytes).toString('base64');
    }
    var bin = '';
    var CHUNK = 0x8000;
    for (var i = 0; i < bytes.length; i += CHUNK) {
      bin += String.fromCharCode.apply(
        null, bytes.subarray(i, i + CHUNK));
    }
    return btoa(bin);
  }

  /**
   * Fetch one photo. opts: {fetchImpl, timeoutMs, maxBytes, minWidth}.
   * Resolves {ok: true, dataUrl, byteSize, width, height} or
   * {ok: false, reason}. Never rejects.
   */
  function fetchOnePhoto(url, opts) {
    opts = opts || {};
    var fetchImpl = opts.fetchImpl
      || (typeof fetch !== 'undefined' ? fetch : null);
    var timeoutMs = opts.timeoutMs || DEFAULT_TIMEOUT_MS;
    var maxBytes = opts.maxBytes || MAX_PHOTO_BYTES;
    var minWidth = opts.minWidth || MIN_PHOTO_WIDTH;
    if (!fetchImpl) return Promise.resolve({ok: false, reason: 'fetch_failed'});
    if (!/^https?:\/\//i.test(String(url || ''))) {
      return Promise.resolve({ok: false, reason: 'fetch_failed'});
    }
    var ctl = typeof AbortController !== 'undefined'
      ? new AbortController() : null;
    var timer = ctl ? setTimeout(function () { ctl.abort(); }, timeoutMs) : 0;
    var done = function (r) { if (timer) clearTimeout(timer); return r; };
    return fetchImpl(url, {
      credentials: 'omit',
      redirect: 'follow',
      referrerPolicy: 'no-referrer',
      signal: ctl ? ctl.signal : undefined,
    }).then(function (resp) {
      if (!resp.ok) return done({ok: false, reason: 'http_' + resp.status});
      var declared = 0;
      try {
        declared = parseInt(
          (resp.headers && resp.headers.get
            && resp.headers.get('content-length')) || '0', 10) || 0;
      } catch (e) { declared = 0; }
      if (declared > maxBytes) return done({ok: false, reason: 'too_large'});
      return resp.arrayBuffer().then(function (buf) {
        var bytes = new Uint8Array(buf);
        if (bytes.length > maxBytes) {
          return done({ok: false, reason: 'too_large'});
        }
        var sniffed = sniffImage(bytes);
        if (!sniffed) return done({ok: false, reason: 'not_image'});
        if (sniffed.width && sniffed.height
            && sniffed.width < minWidth && sniffed.height < minWidth) {
          return done({ok: false, reason: 'too_small'});
        }
        return done({
          ok: true,
          dataUrl: 'data:' + sniffed.type + ';base64,'
            + bytesToBase64(bytes),
          byteSize: bytes.length,
          width: sniffed.width,
          height: sniffed.height,
        });
      });
    }).catch(function (e) {
      return done({
        ok: false,
        reason: e && e.name === 'AbortError' ? 'timeout' : 'fetch_failed',
      });
    });
  }

  /** Fetch a batch with limited concurrency, results in input order. */
  function fetchPhotoBatch(urls, opts) {
    opts = opts || {};
    var list = urls || [];
    var concurrency = Math.max(1, opts.concurrency || DEFAULT_CONCURRENCY);
    var results = new Array(list.length);
    var next = 0;
    function worker() {
      if (next >= list.length) return Promise.resolve();
      var i = next++;
      return fetchOnePhoto(list[i], opts).then(function (r) {
        results[i] = r;
        return worker();
      });
    }
    var workers = [];
    for (var k = 0; k < Math.min(concurrency, list.length); k++) {
      workers.push(worker());
    }
    return Promise.all(workers).then(function () { return results; });
  }

  return {
    MAX_PHOTO_BYTES: MAX_PHOTO_BYTES,
    MIN_PHOTO_WIDTH: MIN_PHOTO_WIDTH,
    DEFAULT_TIMEOUT_MS: DEFAULT_TIMEOUT_MS,
    sniffImage: sniffImage,
    bytesToBase64: bytesToBase64,
    fetchOnePhoto: fetchOnePhoto,
    fetchPhotoBatch: fetchPhotoBatch,
  };
});

'use strict';
/*
 * Capture payload + handshake helpers — pure logic, no DOM, no chrome.*.
 *
 * The extension delivers through the app's EXISTING capture receiver,
 * exactly like the bookmarklet (frontend/src/lib/repair.ts):
 *   listing tab  --window.postMessage-->  app tab (127.0.0.1:8000)
 *   {type: 'brochure-capture', id, payload}
 *   app tab acks {type: 'brochure-capture-ack', id} from the app origin,
 *   queues the payload (survives sign-in), opens Create, imports it with
 *   the user's own signed-in session and lands on Check details.
 * No app token or password ever enters the extension or the listing page.
 *
 * Payload shape = backend CaptureIn (backend/app/main.py):
 *   {source_url, title, html, text, image_urls, image_data,
 *    photo_failures, captured_at, capture_id}
 * image_data[i] is the copied bytes (data URL) for image_urls[i], or ''
 * when that photo could not be copied — the reason is then in
 * photo_failures as {url, reason}. Alignment is never broken: filtering
 * empties out would attach one photo's bytes to another photo's link.
 */
(function (root, factory) {
  var api = factory();
  root.BCExtPayload = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  var CAPS = {
    maxPhotos: 20,               // same as the bookmarklet
    maxPhotoBytes: 5000000,      // per photo file (backend allows 15 MB)
    maxTotalDataUrlChars: 40000000,
    minPhotoWidth: 400,
    maxHtmlChars: 1800000,       // backend CaptureIn html cap is 2,000,000
    maxTextChars: 300000,
    maxTitleChars: 1000,         // backend CaptureIn title cap
  };

  var DEFAULT_APP_ORIGIN = 'http://127.0.0.1:8000';
  var CAPTURE_MESSAGE_TYPE = 'brochure-capture';
  var CAPTURE_ACK_TYPE = 'brochure-capture-ack';
  var APP_CAPTURE_PATH = '/create?mode=bookmarklet';
  var APP_WINDOW_NAME = 'brochureCapture';

  function makeCaptureId(now, rand) {
    var t = typeof now === 'number' ? now : Date.now();
    var r = typeof rand === 'number' ? rand : Math.random();
    return 'cap-' + t + '-' + r.toString(36).slice(2, 10);
  }

  /**
   * Normalize a user-entered app address to an origin, or null.
   * Accepts "127.0.0.1:8000", "http://localhost:8000/", a LAN address…
   * Rejects credentials in the URL and non-http(s) schemes.
   */
  function validateAppOrigin(input) {
    var raw = String(input || '').trim();
    if (!raw) return null;
    if (!/^https?:\/\//i.test(raw)) raw = 'http://' + raw;
    var u;
    try { u = new URL(raw); } catch (e) { return null; }
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return null;
    if (u.username || u.password) return null;
    if (!u.hostname) return null;
    return u.origin;
  }

  /**
   * Can this tab be captured? Only a normal web page the user opened —
   * never browser/extension pages, never the app itself.
   * Returns {ok: true} or {ok: false, reason: '<plain code>'}.
   */
  function isCapturableUrl(url, appOrigin) {
    var u;
    try { u = new URL(String(url || '')); } catch (e) {
      return {ok: false, reason: 'no_page'};
    }
    if (u.protocol !== 'http:' && u.protocol !== 'https:') {
      return {ok: false, reason: 'not_web_page'};
    }
    var app = validateAppOrigin(appOrigin || DEFAULT_APP_ORIGIN);
    if (app && u.origin === app) return {ok: false, reason: 'is_app'};
    // The app also answers on localhost when the address says 127.0.0.1
    // (and the other way round) — capturing the app into itself is junk.
    if (app) {
      try {
        var a = new URL(app);
        var loopback = {localhost: 1, '127.0.0.1': 1, '[::1]': 1};
        if (loopback[u.hostname] && loopback[a.hostname]
            && u.port === a.port) {
          return {ok: false, reason: 'is_app'};
        }
      } catch (e) { /* app already validated above */ }
    }
    return {ok: true};
  }

  /**
   * Host-permission match pattern for one URL's origin, or null.
   * The extension holds NO all-sites host permission: the popup asks
   * per site (optional_host_permissions) when the user clicks capture.
   */
  function originPattern(url) {
    var u;
    try { u = new URL(String(url || '')); } catch (e) { return null; }
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return null;
    return u.protocol + '//' + u.hostname + '/*';
  }

  /**
   * Patterns to request for one capture: the listing site itself, its
   * subdomains (gallery photos usually live on a CDN subdomain such as
   * images.<site>), and the app origin when it is not loopback (the
   * manifest already covers 127.0.0.1/localhost). Never all sites:
   * an unrelated photo CDN is not requested, its photos keep their
   * link with an honest permission_not_granted failure instead.
   */
  function sitePermissionPatterns(tabUrl, appOrigin) {
    var out = [];
    var add = function (p) { if (p && out.indexOf(p) < 0) out.push(p); };
    var u;
    try { u = new URL(String(tabUrl || '')); } catch (e) { u = null; }
    if (u && (u.protocol === 'http:' || u.protocol === 'https:')) {
      add(originPattern(tabUrl));
      var labels = u.hostname.split('.');
      // Registrable-ish domain: last two labels (three for co.pk-style).
      var keep = labels.length > 2
        && /^(co|com|org|net|gov|edu)$/.test(labels[labels.length - 2])
        ? 3 : 2;
      if (labels.length > keep
          && !/^\d+\.\d+\.\d+\.\d+$/.test(u.hostname)) {
        add(u.protocol + '//*.' + labels.slice(-keep).join('.') + '/*');
      }
    }
    var app = validateAppOrigin(appOrigin || DEFAULT_APP_ORIGIN);
    if (app) {
      var a = new URL(app);
      if (a.hostname !== '127.0.0.1' && a.hostname !== 'localhost') {
        add(originPattern(app));
      }
    }
    return out;
  }

  /**
   * Merge selected photo URLs with per-photo fetch results into the
   * aligned image_urls / image_data / photo_failures triple.
   * results[i] = {ok: true, dataUrl} | {ok: false, reason}.
   * too_small / not_image links are dropped entirely (they were never
   * property photos); other failures keep their link so the app can
   * still try it, with '' bytes and the honest reason recorded.
   * Photos past the total-size cap keep their link, reason total_limit.
   */
  function assemblePhotoResults(selectedUrls, results, caps) {
    var limit = (caps && caps.maxTotalDataUrlChars)
      || CAPS.maxTotalDataUrlChars;
    var urls = (selectedUrls || []).slice(0, CAPS.maxPhotos);
    var failures = [];
    var drop = {};
    var data = urls.map(function (url, i) {
      var r = (results || [])[i];
      if (r && r.ok && typeof r.dataUrl === 'string'
          && r.dataUrl.indexOf('data:image/') === 0) {
        return r.dataUrl;
      }
      var reason = (r && r.reason) || 'fetch_failed';
      failures.push({url: url, reason: String(reason).slice(0, 80)});
      if (reason === 'too_small' || reason === 'not_image') drop[url] = 1;
      return '';
    });
    var total = 0;
    data = data.map(function (dataUrl, i) {
      if (!dataUrl) return '';
      if (total + dataUrl.length > limit) {
        failures.push({url: urls[i], reason: 'total_limit'});
        return '';
      }
      total += dataUrl.length;
      return dataUrl;
    });
    var imageUrls = [];
    var imageData = [];
    urls.forEach(function (url, i) {
      if (drop[url]) return;
      imageUrls.push(url);
      imageData.push(data[i] || '');
    });
    return {
      image_urls: imageUrls,
      image_data: imageData,
      photo_failures: failures,
      photosCopied: imageData.filter(Boolean).length,
    };
  }

  /** Build the capture payload in the app's existing format. */
  function buildPayload(input) {
    input = input || {};
    var assembled = assemblePhotoResults(
      input.selectedUrls || [], input.results || [], input.caps);
    var payload = {
      source_url: String(input.source_url || ''),
      title: String(input.title || '').slice(0, CAPS.maxTitleChars),
      text: String(input.text || '').slice(0, CAPS.maxTextChars),
      html: String(input.html || '').slice(0, CAPS.maxHtmlChars),
      image_urls: assembled.image_urls,
      image_data: assembled.image_data,
      photo_failures: assembled.photo_failures,
      captured_at: input.captured_at || new Date().toISOString(),
      capture_id: input.capture_id || makeCaptureId(),
    };
    return {payload: payload, photosCopied: assembled.photosCopied};
  }

  /** The exact message the app receiver expects. */
  function captureMessage(payload) {
    return {
      type: CAPTURE_MESSAGE_TYPE,
      id: payload.capture_id,
      payload: payload,
    };
  }

  /** Is this window message the app's ack for our capture? The ack must
   *  come from the app origin — a listing page cannot fake success. */
  function isAckMessage(data, origin, appOrigin, captureId) {
    return !!data
      && data.type === CAPTURE_ACK_TYPE
      && data.id === captureId
      && origin === appOrigin;
  }

  return {
    CAPS: CAPS,
    DEFAULT_APP_ORIGIN: DEFAULT_APP_ORIGIN,
    CAPTURE_MESSAGE_TYPE: CAPTURE_MESSAGE_TYPE,
    CAPTURE_ACK_TYPE: CAPTURE_ACK_TYPE,
    APP_CAPTURE_PATH: APP_CAPTURE_PATH,
    APP_WINDOW_NAME: APP_WINDOW_NAME,
    makeCaptureId: makeCaptureId,
    validateAppOrigin: validateAppOrigin,
    isCapturableUrl: isCapturableUrl,
    originPattern: originPattern,
    sitePermissionPatterns: sitePermissionPatterns,
    assemblePhotoResults: assemblePhotoResults,
    buildPayload: buildPayload,
    captureMessage: captureMessage,
    isAckMessage: isAckMessage,
  };
});

'use strict';
/*
 * Content script — injected only when the user clicks the extension on
 * a listing page they opened (no always-on access to any site).
 *
 * One click, same proven flow as the bookmarklet, except the photo
 * bytes are fetched by the background worker (host permissions, so a
 * CDN without CORS headers can no longer block the copy):
 *   banner -> open app tab -> expand Read-More -> scroll for lazy
 *   photos -> pick real gallery photos -> background copies the bytes
 *   -> postMessage handshake with the app tab -> ack = success.
 * If the app tab cannot confirm, a listing-capture.json file downloads
 * (photos inside it) and the banner says so in red. Never silent,
 * never a false success.
 *
 * It reads only this page. It never clicks logins, CAPTCHAs, paywalls
 * or form buttons, and no app password/token is asked for or stored.
 */
(function () {
  if (window.__brochureCaptureExtLoaded) return;
  window.__brochureCaptureExtLoaded = true;

  var Select = window.BCExtSelect;
  var Payload = window.BCExtPayload;

  var LABELS = {
    en: {
      working: 'Brochures: working — do not close this tab…',
      openingApp: 'Brochures: app tab opened. Collecting this listing — keep this tab open…',
      collecting: 'Brochures: collecting details and photos…',
      photos: 'Brochures: {{count}} property photos found. Copying them…',
      noPhotos: 'Brochures: no property photos found on this page. Sending the details only…',
      sending: 'Brochures: sending to the app tab…',
      sent: 'Listing sent to the app. Switch to the app tab and check the details — everything was collected automatically.',
      sentPhotos: ' {{copied}} of {{total}} photos copied.',
      sentPhotosFailed: ' {{count}} photo(s) could not be copied; their links were sent so the app can try.',
      downloadReady: 'The app tab did not confirm receipt. Capture file downloaded: listing-capture.json — if no download started, click the download link here. Then open the app, go to Create Brochure, choose the capture tab, and upload that file.',
      downloadBtn: 'Download listing-capture.json',
      failed: 'Could not send this page to the app.',
      already: 'Brochures: already working — please wait…',
      close: 'Close',
    },
    ur: {
      working: 'بروشور: کام جاری ہے — یہ ٹیب بند نہ کریں…',
      openingApp: 'بروشور: ایپ والا ٹیب کھل گیا۔ لسٹنگ جمع ہو رہی ہے — یہ ٹیب کھلا رکھیں…',
      collecting: 'بروشور: تفصیلات اور تصاویر جمع ہو رہی ہیں…',
      photos: 'بروشور: {{count}} پراپرٹی تصاویر مل گئیں۔ انہیں کاپی کیا جا رہا ہے…',
      noPhotos: 'بروشور: اس صفحے پر پراپرٹی تصاویر نہیں ملیں۔ صرف تفصیلات بھیجی جا رہی ہیں…',
      sending: 'بروشور: ایپ والے ٹیب کو بھیجا جا رہا ہے…',
      sent: 'لسٹنگ ایپ کو بھیج دی گئی۔ ایپ والے ٹیب پر جا کر تفصیلات جانچ لیں — سب کچھ خودکار طور پر جمع ہو گیا۔',
      sentPhotos: ' {{total}} میں سے {{copied}} تصاویر کاپی ہو گئیں۔',
      sentPhotosFailed: ' {{count}} تصاویر کاپی نہیں ہو سکیں؛ ان کے لنک بھیج دیے گئے ہیں تاکہ ایپ کوشش کر سکے۔',
      downloadReady: 'ایپ والے ٹیب نے وصولی کی تصدیق نہیں کی۔ کیپچر فائل ڈاؤن لوڈ ہو گئی: listing-capture.json — اگر ڈاؤن لوڈ شروع نہ ہو تو یہاں ڈاؤن لوڈ لنک کلک کریں۔ پھر ایپ کھول کر Create Brochure میں کیپچر ٹیب چن کر وہ فائل اپ لوڈ کریں۔',
      downloadBtn: 'listing-capture.json ڈاؤن لوڈ کریں',
      failed: 'یہ صفحہ ایپ کو نہیں بھیجا جا سکا۔',
      already: 'بروشور: کام پہلے سے جاری ہے — براہ کرم انتظار کریں…',
      close: 'بند کریں',
    },
  };

  var running = false;

  function fill(template, vars) {
    return String(template).replace(/\{\{(\w+)\}\}/g, function (_, k) {
      return vars && vars[k] !== undefined ? String(vars[k]) : '';
    });
  }

  function statusToPopup(state, message) {
    try {
      var p = chrome.runtime.sendMessage(
        {type: 'bcext:status', state: state, message: message});
      if (p && p.catch) p.catch(function () { /* popup closed */ });
    } catch (e) { /* popup closed */ }
  }

  function contextOf(el) {
    var parts = [];
    var node = el;
    for (var d = 0; node && d < 6; d++) {
      parts.push(node.className && node.className.baseVal !== undefined
        ? node.className.baseVal : (node.className || ''));
      parts.push(node.id || '');
      if (node.getAttribute) {
        parts.push(node.getAttribute('role') || '');
        parts.push(node.getAttribute('aria-label') || '');
      }
      node = node.parentElement;
    }
    return parts.join(' ');
  }

  function absUrl(u) {
    try { return new URL(u, location.href).href; } catch (e) { return ''; }
  }

  /** Build candidate descriptors from the rendered page. */
  function collectCandidates() {
    var candidates = [];
    var order = 0;
    document.querySelectorAll('img').forEach(function (img) {
      var variants = [];
      var knownW = 0;
      var noteSrcset = function (ss) {
        var bestW = 0;
        Select.parseSrcset(ss).forEach(function (v) {
          if (v.w > bestW) bestW = v.w;
          if (v.w > knownW) knownW = v.w;
        });
        var best = Select.largestSrcsetUrl(ss);
        if (best) {
          variants.push({url: best,
                         eff: Math.max(bestW, Select.widthHint(best)),
                         prio: 3});
        }
      };
      var pic = img.closest ? img.closest('picture') : null;
      if (pic) {
        pic.querySelectorAll('source').forEach(function (srcEl) {
          noteSrcset(srcEl.getAttribute('srcset'));
        });
      }
      noteSrcset(img.getAttribute('srcset'));
      [['data-full', 9999], ['data-original', 9999], ['data-zoom', 9000],
       ['data-large', 5000], ['data-src', 0], ['data-lazy-src', 0]]
        .forEach(function (pair) {
          var v = img.getAttribute(pair[0]);
          if (v) {
            variants.push({url: v,
                           eff: Math.max(pair[1], Select.widthHint(v)),
                           prio: pair[1] ? 4 : 2});
          }
        });
      if (img.currentSrc) {
        variants.push({url: img.currentSrc,
                       eff: Math.max(Select.widthHint(img.currentSrc),
                                     img.naturalWidth || 0),
                       prio: 1});
      }
      if (img.src) {
        variants.push({url: img.src, eff: Select.widthHint(img.src), prio: 0});
      }
      var chosen = Select.chooseVariant(variants);
      if (!chosen) return;
      var rect = img.getBoundingClientRect
        ? img.getBoundingClientRect() : {width: 0, height: 0};
      candidates.push({
        url: absUrl(chosen.url),
        clientW: Math.round(rect.width || img.clientWidth || 0),
        clientH: Math.round(rect.height || img.clientHeight || 0),
        naturalW: img.naturalWidth || 0,
        naturalH: img.naturalHeight || 0,
        context: contextOf(img),
        alt: img.getAttribute('alt') || '',
        extraScore: 0,
        order: order++,
        knownWidth: Math.max(knownW,
                             chosen.eff >= 5000 ? chosen.eff : 0),
        hasElement: true,
      });
    });
    document.querySelectorAll(
      '[class*="gallery"] *,[class*="slider"] *,[class*="carousel"] *,'
      + '[class*="hero"] *').forEach(function (el) {
      if (el.tagName === 'IMG') return;
      try {
        var bg = window.getComputedStyle(el).backgroundImage || '';
        var m = bg.match(/url\(["']?(https?:[^"')]+)["']?\)/i);
        if (!m) return;
        var rect = el.getBoundingClientRect
          ? el.getBoundingClientRect() : {width: 0, height: 0};
        candidates.push({
          url: absUrl(m[1]),
          clientW: Math.round(rect.width || 0),
          clientH: Math.round(rect.height || 0),
          naturalW: 0, naturalH: 0,
          context: contextOf(el), alt: '',
          extraScore: 5, order: order++, knownWidth: 0, hasElement: true,
        });
      } catch (e) { /* unreadable style: skip that element */ }
    });
    var og = document.querySelector('meta[property="og:image"]');
    if (og && og.content) {
      candidates.push({
        url: absUrl(og.content),
        clientW: 0, clientH: 0, naturalW: 0, naturalH: 0,
        context: '', alt: '', extraScore: 20, order: order++,
        knownWidth: 0, hasElement: false,
      });
    }
    return candidates;
  }

  function run(config) {
    var L = LABELS[config.lang] || LABELS.en;
    var appOrigin = config.appOrigin;
    var appUrl = appOrigin + Payload.APP_CAPTURE_PATH;

    var old = document.getElementById('brochure-capture-banner');
    if (running) {
      if (old && old.firstChild) old.firstChild.textContent = L.already;
      return Promise.resolve({ok: false, reason: 'already_running'});
    }
    if (old) old.remove();
    running = true;

    var banner = document.createElement('div');
    banner.id = 'brochure-capture-banner';
    banner.setAttribute('role', 'status');
    banner.style.cssText = 'position:fixed;top:0;left:0;right:0;'
      + 'z-index:2147483647;background:#1c1917;color:#fff7ed;'
      + 'font:600 16px/1.45 system-ui,Arial,sans-serif;'
      + 'padding:14px 48px 14px 16px;box-shadow:0 4px 24px rgba(0,0,0,.45)';
    var msg = document.createElement('span');
    msg.textContent = L.working;
    banner.appendChild(msg);
    var closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.textContent = '×';
    closeBtn.setAttribute('aria-label', L.close);
    closeBtn.style.cssText = 'position:absolute;top:6px;right:10px;'
      + 'background:transparent;border:0;color:inherit;font-size:24px;'
      + 'cursor:pointer;line-height:1';
    closeBtn.onclick = function () {
      if (banner._url) URL.revokeObjectURL(banner._url);
      banner.remove();
    };
    banner.appendChild(closeBtn);
    (document.body || document.documentElement).appendChild(banner);
    var say = function (text, bg) {
      msg.textContent = text;
      if (bg) banner.style.background = bg;
    };

    var payload = null;
    var wait = function (ms) {
      return new Promise(function (r) { setTimeout(r, ms); });
    };

    function downloadCapture(reason) {
      try {
        var blob = new Blob([JSON.stringify(payload)],
                            {type: 'application/json'});
        var url = URL.createObjectURL(blob);
        banner._url = url;
        var a = document.createElement('a');
        a.href = url;
        a.download = 'listing-capture.json';
        a.textContent = L.downloadBtn;
        a.style.cssText = 'display:inline-block;margin-inline-start:12px;'
          + 'color:#fff;background:#b45309;padding:6px 14px;'
          + 'border-radius:8px;text-decoration:underline';
        banner.appendChild(a);
        say(reason, '#7f1d1d');
        banner.setAttribute('role', 'alert');
        try { a.click(); } catch (e) { /* link stays clickable */ }
      } catch (e2) {
        say(reason + ' ' + L.failed + ' ' + e2, '#7f1d1d');
        banner.setAttribute('role', 'alert');
      }
      statusToPopup('download', reason);
    }

    var work = async function () {
      // Open the app tab first so it loads while we collect. Direct
      // window.open can be popup-blocked (the click was in the
      // extension popup, not on this page), so if it returns null the
      // background worker opens the tab instead — extension tabs are
      // never popup-blocked — and names it so we can find it again.
      var appWin = null;
      try {
        appWin = window.open(appUrl, Payload.APP_WINDOW_NAME);
      } catch (e) { appWin = null; }
      if (appWin) {
        say(L.openingApp);
        try { window.focus(); } catch (e) { /* keep collecting */ }
      } else {
        try {
          await chrome.runtime.sendMessage(
            {type: 'bcext:open-app-tab', appOrigin: appOrigin});
        } catch (e) { /* fallback file still possible at the end */ }
        say(L.openingApp);
      }

      // Expand Read-More sections (never form/submit/link buttons).
      var wanted = /^(read more|show more|see more|view more|load more|more details|show all|view all|expand|مزید|مزید دیکھیں|اور دیکھیں)\b/i;
      for (var round = 0; round < 3; round++) {
        var clicked = 0;
        document.querySelectorAll('summary,button,[aria-expanded="false"]')
          .forEach(function (el) {
            if (clicked >= 25) return;
            var txt = (el.innerText || el.textContent || '').trim();
            if (!txt || txt.length > 40 || !wanted.test(txt)) return;
            if (el.tagName === 'BUTTON'
                && (el.type === 'submit' || el.closest('form'))) return;
            if (el.getAttribute && el.getAttribute('href')) return;
            try { el.click(); clicked++; } catch (e) { /* skip */ }
          });
        document.querySelectorAll('details:not([open])')
          .forEach(function (d) { d.open = true; clicked++; });
        if (!clicked) break;
        await wait(700);
      }
      // Scroll so lazy photos load, then back to the top.
      var startY = window.scrollY || 0;
      var H = document.body ? document.body.scrollHeight : 0;
      for (var y = 0; y < H && y < 12000; y += 1000) {
        window.scrollTo(0, y);
        await wait(250);
      }
      window.scrollTo(0, startY);
      await wait(400);
      say(L.collecting);

      var selected = Select.selectPhotos(collectCandidates());
      var urls = selected.map(function (c) { return c.url; });
      if (urls.length) say(fill(L.photos, {count: urls.length}));
      else say(L.noPhotos);
      statusToPopup('collecting',
                    urls.length ? fill(L.photos, {count: urls.length})
                                : L.noPhotos);

      // Background copies the photo bytes in batches of 4 (each batch
      // is its own message, which also keeps the worker awake).
      var results = [];
      for (var k = 0; k < urls.length; k += 4) {
        var batch = urls.slice(k, k + 4);
        var resp = null;
        try {
          resp = await chrome.runtime.sendMessage(
            {type: 'bcext:fetch-photos', urls: batch});
        } catch (e) { resp = null; }
        var batchResults = resp && Array.isArray(resp.results)
          ? resp.results : batch.map(function () {
              return {ok: false, reason: 'fetch_failed'};
            });
        results = results.concat(batchResults);
      }

      var built = Payload.buildPayload({
        source_url: location.href,
        title: document.title || '',
        text: (document.body && document.body.innerText) || '',
        html: document.documentElement.outerHTML,
        selectedUrls: urls,
        results: results,
      });
      payload = built.payload;
      var failures = payload.photo_failures.length;

      // Handshake: re-post until the app tab acks (a slow-loading app
      // tab must not lose the capture behind a false success).
      say(L.sending);
      var acked = false;
      var onAck = function (e) {
        if (Payload.isAckMessage(e.data, e.origin, appOrigin,
                                 payload.capture_id)) acked = true;
      };
      window.addEventListener('message', onAck);
      var message = Payload.captureMessage(payload);
      for (var t = 0; t < 40 && !acked; t++) {
        if (!appWin || appWin.closed) {
          try {
            appWin = window.open('', Payload.APP_WINDOW_NAME)
              || window.open(appUrl, Payload.APP_WINDOW_NAME);
          } catch (e) { appWin = null; }
        }
        if (appWin && !appWin.closed) {
          try { appWin.postMessage(message, appOrigin); } catch (e) { /* retry */ }
        }
        await wait(500);
      }
      window.removeEventListener('message', onAck);

      if (acked) {
        var sentText = L.sent + fill(L.sentPhotos, {
          copied: built.photosCopied, total: payload.image_urls.length,
        });
        if (failures) {
          sentText += fill(L.sentPhotosFailed, {count: failures});
        }
        say(sentText, '#14532d');
        statusToPopup('sent', sentText);
        try { if (appWin) appWin.focus(); } catch (e) { /* user switches */ }
        return {ok: true, photosCopied: built.photosCopied,
                photoFailures: failures};
      }
      downloadCapture(L.downloadReady);
      return {ok: false, reason: 'no_ack',
              photosCopied: built.photosCopied, photoFailures: failures};
    };

    return work().catch(function (e) {
      if (payload) downloadCapture(L.failed + ' ' + e);
      else {
        say(L.failed + ' ' + e, '#7f1d1d');
        banner.setAttribute('role', 'alert');
        statusToPopup('failed', L.failed + ' ' + e);
      }
      return {ok: false, reason: 'error', error: String(e)};
    }).then(function (result) {
      running = false;
      return result;
    });
  }

  chrome.runtime.onMessage.addListener(function (message, sender, sendResponse) {
    if (!message || message.type !== 'bcext:start') return false;
    var appOrigin = Payload.validateAppOrigin(message.appOrigin)
      || Payload.DEFAULT_APP_ORIGIN;
    run({appOrigin: appOrigin, lang: message.lang === 'ur' ? 'ur' : 'en'})
      .then(sendResponse);
    return true; // async response
  });
})();

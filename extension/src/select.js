'use strict';
/*
 * Photo selection for the capture extension — pure logic, no DOM.
 *
 * The content script turns every <img> / gallery background / og:image on
 * the page the user opened into a plain candidate descriptor:
 *   {url, clientW, clientH, naturalW, naturalH, context, alt,
 *    extraScore, order, knownWidth}
 * and this module decides which ones are real property photos.
 *
 * Rules (kept in step with the bookmarklet in frontend/src/lib/repair.ts,
 * which learned them from real listing pages):
 *  - a photo qualifies when it is shown large (rendered width >= 400, or
 *    a large box on screen) or its real file is at least 400px wide;
 *  - icons, logos, avatars, agent photos, maps, ads, QR codes and
 *    similar/related-listing thumbnails never qualify;
 *  - gallery / main-photo context ranks first;
 *  - size variants of the same photo collapse to the best one;
 *  - at most MAX_PHOTOS photos, in ranked order.
 *
 * Loaded three ways: content script (global BCExtSelect), background /
 * popup (importScripts / <script>), and Node tests (module.exports).
 */
(function (root, factory) {
  var api = factory();
  root.BCExtSelect = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  var MAX_PHOTOS = 20;
  var MIN_PHOTO_WIDTH = 400;

  var BAD_CONTEXT = /(similar|related|recommend|you-may|other-propert|more-propert|nearby-propert|listing-card|property-card|search-result|header|footer|navbar|site-nav|main-menu|sidebar|advert|sponsor|promo-banner|agent-card|agent-photo|avatar|profile-pic|profile-photo|user-photo|logo|site-icon|sprite|google-map|street-?view|map-container|qr-code|social-share|share-buttons)/i;
  var BAD_FILE = /(logo|icon|sprite|avatar|profile|agent|map|marker|map-pin|qr[-_]?code|placeholder|blank|loading|spinner|badge|favicon|whatsapp|facebook|instagram|twitter|youtube|play[-_]?button|arrow|chevron|star[-_]?rating|watermark[-_]?sample)/i;
  var GALLERY_CONTEXT = /(gallery|slider|carousel|swiper|slick|lightbox|photo|image|media|hero|main-photo|property-images|listing-images|thumbnails)/i;

  /** Width hinted by the URL itself (?w=1200, -800x600, _1024w). */
  function widthHint(u) {
    var s = String(u || '');
    var m = s.match(/[?&](?:w|width)=(\d{2,5})\b/i)
      || s.match(/[-_/](\d{3,5})x\d{2,5}\b/)
      || s.match(/[-_](\d{3,5})w\b/);
    return m ? parseInt(m[1], 10) : 0;
  }

  /** Parse a srcset attribute into [{url, w}] (w = width descriptor,
   *  density descriptors scaled so 2x counts as 2000). */
  function parseSrcset(ss) {
    var out = [];
    if (!ss) return out;
    String(ss).split(',').forEach(function (part) {
      var bits = part.trim().split(/\s+/);
      if (!bits[0]) return;
      var w = 0;
      if (bits[1]) {
        var m = bits[1].match(/^(\d+(?:\.\d+)?)(w|x)$/);
        if (m) w = m[2] === 'w' ? parseFloat(m[1]) : parseFloat(m[1]) * 1000;
      }
      out.push({url: bits[0], w: w});
    });
    return out;
  }

  function largestSrcsetUrl(ss) {
    var list = parseSrcset(ss);
    if (!list.length) return '';
    list.sort(function (a, b) {
      return (b.w || widthHint(b.url)) - (a.w || widthHint(a.url));
    });
    return list[0].url;
  }

  /** Same photo, different size/quality params -> same key. */
  function variantKey(u) {
    try {
      var parsed = new URL(u);
      ['w', 'h', 'width', 'height', 'resize', 'fit', 'crop', 'quality',
       'q', 'format', 'auto', 'dpr', 'blur', 'sat', 'cs']
        .forEach(function (k) { parsed.searchParams.delete(k); });
      var path = parsed.pathname.toLowerCase()
        .replace(/[-_/](thumb|thumbnail|small|medium|large|big|full|original|preview|mini|tiny|square|detail)(?=[-_./]|$)/g, '')
        .replace(/[-_/]\d{2,5}x\d{2,5}(?=[-_./]|$)/g, '')
        .replace(/[-_]\d{3,5}w(?=[-_./]|$)/g, '');
      return parsed.origin + path + '?' + parsed.searchParams.toString();
    } catch (e) {
      return String(u).toLowerCase();
    }
  }

  /**
   * Pick the best URL variant for one <img>: variants are
   * [{url, eff, prio}] where eff is the effective width on offer and
   * prio breaks ties (data-full > srcset > data-src > currentSrc > src).
   * A small src thumbnail must never beat the large variant the page
   * itself offers. Returns the winning variant or null.
   */
  function chooseVariant(variants) {
    var list = (variants || []).filter(function (v) { return v && v.url; });
    if (!list.length) return null;
    list.sort(function (a, b) {
      return (b.eff || 0) - (a.eff || 0) || (b.prio || 0) - (a.prio || 0);
    });
    return list[0];
  }

  /**
   * Score one candidate descriptor. Returns null when the candidate is
   * not a real property photo, otherwise the candidate with `score` and
   * `hint` filled in.
   */
  function scoreCandidate(c) {
    if (!c || !c.url) return null;
    var u = String(c.url);
    if (!/^https?:/i.test(u)) return null;
    if (/\.(svg|ico)(\?|#|$)/i.test(u)) return null;
    var file = u.split(/[?#]/)[0].split('/').pop() || '';
    if (BAD_FILE.test(file)) return null;
    var ctx = String(c.context || '');
    var alt = String(c.alt || '');
    if (BAD_CONTEXT.test(ctx) || BAD_FILE.test(alt)) return null;

    var clientW = Math.round(c.clientW || 0);
    var clientH = Math.round(c.clientH || 0);
    var naturalW = c.naturalW || 0;
    var naturalH = c.naturalH || 0;
    var hint = widthHint(u);
    var knownWidth = c.knownWidth || 0;
    var hasElement = c.hasElement !== false;

    var largeClient = clientW >= MIN_PHOTO_WIDTH
      || (clientW >= 320 && clientH >= 240);
    var largeFile = naturalW >= MIN_PHOTO_WIDTH
      || (naturalW >= 300 && naturalH >= 600)
      || hint >= MIN_PHOTO_WIDTH
      || knownWidth >= MIN_PHOTO_WIDTH;
    var gallery = GALLERY_CONTEXT.test(ctx);

    // Element-less candidates (og:image) are trusted as the main photo;
    // everything rendered on the page must prove it is large.
    if (hasElement && !largeClient && !largeFile
        && !(gallery && naturalW === 0 && clientW >= 160)) return null;
    // Wide, very short strips are banners, not photos (unless gallery).
    if (clientW >= MIN_PHOTO_WIDTH && clientH > 0 && clientH < 120
        && clientW / clientH > 6 && !gallery) return null;

    var score = (c.extraScore || 0) + (gallery ? 50 : 0);
    if (/(hero|main-photo|cover-photo|featured)/i.test(ctx)) score += 30;
    score += Math.min(clientW, 1200) / 40
      + Math.min(naturalW, hint || 0, 1600) / 80;
    return {
      url: u, score: score, order: c.order || 0, hint: hint,
      naturalW: naturalW, clientW: clientW,
    };
  }

  /**
   * Select the property photos from candidate descriptors: filter,
   * collapse size variants (keeping the best-ranked, widest), rank,
   * cap. Returns [{url, score, order, hint, ...}] best first.
   */
  function selectPhotos(candidates, maxPhotos) {
    var cap = maxPhotos || MAX_PHOTOS;
    var scored = [];
    (candidates || []).forEach(function (c, i) {
      var copy = Object.assign({}, c);
      if (copy.order === undefined) copy.order = i;
      var s = scoreCandidate(copy);
      if (s) scored.push(s);
    });
    var byVariant = {};
    scored.forEach(function (c) {
      var key = variantKey(c.url);
      var prev = byVariant[key];
      if (!prev || c.score > prev.score
          || (c.score === prev.score && c.hint > prev.hint)) {
        byVariant[key] = c;
      }
    });
    var selected = Object.keys(byVariant).map(function (k) {
      return byVariant[k];
    });
    selected.sort(function (a, b) {
      return b.score - a.score || a.order - b.order;
    });
    return selected.slice(0, cap);
  }

  return {
    MAX_PHOTOS: MAX_PHOTOS,
    MIN_PHOTO_WIDTH: MIN_PHOTO_WIDTH,
    BAD_CONTEXT: BAD_CONTEXT,
    BAD_FILE: BAD_FILE,
    GALLERY_CONTEXT: GALLERY_CONTEXT,
    widthHint: widthHint,
    parseSrcset: parseSrcset,
    largestSrcsetUrl: largestSrcsetUrl,
    variantKey: variantKey,
    chooseVariant: chooseVariant,
    scoreCandidate: scoreCandidate,
    selectPhotos: selectPhotos,
  };
});

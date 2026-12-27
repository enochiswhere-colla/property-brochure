'use strict';
/*
 * Background service worker.
 *
 * Jobs:
 *  - popup asks to capture the active tab: validate it is a normal web
 *    page (never a browser page, never the app itself), inject the
 *    content script, tell it to start;
 *  - content script could not open the app tab (popup blocker): open
 *    it here — extension-created tabs are never popup-blocked — with
 *    the listing tab as opener, and name the window so the content
 *    script can find it again for the postMessage handshake;
 *  - fetch gallery photo bytes only from origins the user granted
 *    per site in the popup (optional_host_permissions; the extension
 *    holds no all-sites host permission), no cookies sent;
 *  - popup health check: is the app answering on 127.0.0.1:8000?
 *
 * No app token/password is read, stored or sent anywhere. The app tab
 * imports the capture with the user's own signed-in session.
 */
importScripts('payload.js', 'fetch-photos.js');

var Payload = self.BCExtPayload;
var FetchPhotos = self.BCExtFetchPhotos;

function plainError(reason) {
  return {ok: false, reason: reason};
}

async function startCapture(message) {
  var appOrigin = Payload.validateAppOrigin(message.appOrigin)
    || Payload.DEFAULT_APP_ORIGIN;
  var tabs = await chrome.tabs.query({active: true, currentWindow: true});
  var tab = tabs && tabs[0];
  if (!tab || tab.id === undefined) return plainError('no_page');
  var check = Payload.isCapturableUrl(tab.url || '', appOrigin);
  if (!check.ok) return plainError(check.reason);
  try {
    await chrome.scripting.executeScript({
      target: {tabId: tab.id},
      files: ['src/select.js', 'src/payload.js', 'src/content.js'],
    });
  } catch (e) {
    // Browser-internal pages and the extension store refuse injection.
    return plainError('cannot_read_page');
  }
  try {
    var result = await chrome.tabs.sendMessage(tab.id, {
      type: 'bcext:start',
      appOrigin: appOrigin,
      lang: message.lang === 'ur' ? 'ur' : 'en',
    });
    return result || {ok: true};
  } catch (e) {
    return plainError('cannot_read_page');
  }
}

async function openAppTab(message, sender) {
  var appOrigin = Payload.validateAppOrigin(message.appOrigin)
    || Payload.DEFAULT_APP_ORIGIN;
  var url = appOrigin + Payload.APP_CAPTURE_PATH;
  var createOpts = {url: url, active: false};
  if (sender && sender.tab && sender.tab.id !== undefined) {
    createOpts.openerTabId = sender.tab.id;
    createOpts.windowId = sender.tab.windowId;
  }
  var tab = await chrome.tabs.create(createOpts);
  // Name the app window so the listing tab can find it again with
  // window.open('', name). window.name survives navigation in the tab;
  // set it now and again once loading completes, in case the first
  // document is replaced before the name lands.
  var nameIt = function () {
    chrome.scripting.executeScript({
      target: {tabId: tab.id},
      func: function (name) { window.name = name; },
      args: [Payload.APP_WINDOW_NAME],
    }).catch(function () { /* app tab may still be loading */ });
  };
  nameIt();
  var onUpdated = function (tabId, info) {
    if (tabId !== tab.id) return;
    if (info.status === 'complete') {
      chrome.tabs.onUpdated.removeListener(onUpdated);
      nameIt();
    }
  };
  chrome.tabs.onUpdated.addListener(onUpdated);
  setTimeout(function () {
    chrome.tabs.onUpdated.removeListener(onUpdated);
  }, 60000);
  return {ok: true, tabId: tab.id};
}

async function originGranted(url) {
  var pattern = Payload.originPattern(url);
  if (!pattern) return false;
  if (!chrome.permissions || !chrome.permissions.contains) return false;
  try {
    return !!(await chrome.permissions.contains({origins: [pattern]}));
  } catch (e) {
    return false;
  }
}

async function fetchPhotos(message) {
  var urls = Array.isArray(message.urls) ? message.urls.slice(0, 4) : [];
  // Only origins the user allowed for this site are fetched. Anything
  // else (e.g. an unrelated CDN) keeps its link with an honest reason;
  // the app can still try the link itself.
  var granted = await Promise.all(urls.map(originGranted));
  var allowed = urls.filter(function (_, i) { return granted[i]; });
  var fetched = await FetchPhotos.fetchPhotoBatch(allowed, {
    concurrency: 4,
    timeoutMs: FetchPhotos.DEFAULT_TIMEOUT_MS,
    maxBytes: Payload.CAPS.maxPhotoBytes,
    minWidth: Payload.CAPS.minPhotoWidth,
  });
  var next = 0;
  var results = urls.map(function (_, i) {
    return granted[i] ? fetched[next++]
      : {ok: false, reason: 'permission_not_granted'};
  });
  return {ok: true, results: results};
}

async function pingApp(message) {
  var appOrigin = Payload.validateAppOrigin(message.appOrigin)
    || Payload.DEFAULT_APP_ORIGIN;
  var ctl = new AbortController();
  var timer = setTimeout(function () { ctl.abort(); }, 3000);
  try {
    var resp = await fetch(appOrigin + '/api/health', {
      credentials: 'omit',
      signal: ctl.signal,
    });
    clearTimeout(timer);
    return {ok: resp.ok, status: resp.status};
  } catch (e) {
    clearTimeout(timer);
    return {ok: false, reason: 'app_not_answering'};
  }
}

chrome.runtime.onMessage.addListener(function (message, sender, sendResponse) {
  if (!message || typeof message.type !== 'string') return false;
  var handler = null;
  if (message.type === 'bcext:start-capture') {
    handler = function () { return startCapture(message); };
  } else if (message.type === 'bcext:open-app-tab') {
    handler = function () { return openAppTab(message, sender); };
  } else if (message.type === 'bcext:fetch-photos') {
    handler = function () { return fetchPhotos(message); };
  } else if (message.type === 'bcext:ping-app') {
    handler = function () { return pingApp(message); };
  }
  if (!handler) return false; // e.g. bcext:status is for the popup
  handler().then(sendResponse, function (e) {
    sendResponse(plainError('error'));
  });
  return true; // async response
});

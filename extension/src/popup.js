'use strict';
/* Popup: one big button. Language + app address are remembered in
 * extension storage; nothing else is stored, and no app password or
 * token is ever asked for here. */
(function () {
  var Payload = window.BCExtPayload;

  var STRINGS = {
    en: {
      title: 'Send page to Brochures',
      capture: 'Send this page to Brochures',
      working: 'Working… keep the listing tab open. The banner on the page shows progress.',
      pageLine: 'This page: {{host}}',
      pageUnknown: 'Open a listing page first, then click the extension.',
      appOk: 'App found at {{origin}} — keep it open.',
      appDown: 'App not answering at {{origin}}. Open the Brochures app on this computer first, then try again.',
      rights: 'Only capture listings you are allowed to use. This reads only the page you opened — it never bypasses logins or CAPTCHAs, and never stores your app password.',
      settingsTitle: 'App address',
      appAddress: 'App address',
      save: 'Save',
      saved: 'App address saved.',
      badAddress: 'That address is not valid. Example: http://127.0.0.1:8000',
      settingsHelp: 'Normally http://127.0.0.1:8000 (the app on this computer). Change it only if the app runs at a different address.',
      openGuide: 'Install / help guide (opens the app)',
      errors: {
        no_page: 'No page found. Open the listing page, then try again.',
        not_web_page: 'This is not a normal web page. Open the listing page, then try again.',
        is_app: 'This tab is the Brochures app itself. Open the listing page in another tab, then click the extension there.',
        cannot_read_page: 'The browser would not let the extension read this page. Open the listing page and try again.',
        permission_denied: 'Permission for this site was not allowed, so its photos cannot be copied. Click Send again and choose Allow for this site, or paste the listing text in the app instead.',
        already_running: 'Already working on this page — please wait for the banner to finish.',
        no_ack: 'The app tab did not confirm. A capture file was downloaded — upload it in the app (Create Brochure → capture tab).',
        error: 'Something went wrong. The banner on the page says more; you can also use the bookmark or paste the listing text in the app.',
      },
      sentPhotos: 'Sent. {{copied}} photo(s) copied — check the details in the app tab.',
    },
    ur: {
      title: 'صفحہ بروشرز کو بھیجیں',
      capture: 'یہ صفحہ بروشرز کو بھیجیں',
      working: 'کام جاری ہے… لسٹنگ ٹیب کھلا رکھیں۔ صفحے پر بینر پیش رفت دکھائے گا۔',
      pageLine: 'یہ صفحہ: {{host}}',
      pageUnknown: 'پہلے لسٹنگ صفحہ کھولیں، پھر ایکسٹینشن کلک کریں۔',
      appOk: 'ایپ {{origin}} پر مل گئی — اسے کھلا رکھیں۔',
      appDown: 'ایپ {{origin}} پر جواب نہیں دے رہی۔ پہلے اس کمپیوٹر پر بروشرز ایپ کھولیں، پھر دوبارہ کوشش کریں۔',
      rights: 'صرف وہ لسٹنگ کیپچر کریں جن کے استعمال کی اجازت ہو۔ یہ صرف وہی صفحہ پڑھتا ہے جو آپ نے کھولا — لاگ ان یا CAPTCHA کبھی بائی پاس نہیں ہوتے، اور آپ کا ایپ پاس ورڈ کبھی محفوظ نہیں ہوتا۔',
      settingsTitle: 'ایپ کا پتہ',
      appAddress: 'ایپ کا پتہ',
      save: 'محفوظ کریں',
      saved: 'ایپ کا پتہ محفوظ ہو گیا۔',
      badAddress: 'یہ پتہ درست نہیں۔ مثال: http://127.0.0.1:8000',
      settingsHelp: 'عام طور پر http://127.0.0.1:8000 (اس کمپیوٹر پر چلنے والی ایپ)۔ صرف تب بدلیں جب ایپ کسی اور پتے پر چل رہی ہو۔',
      openGuide: 'انسٹال / مدد گائیڈ (ایپ کھلے گی)',
      errors: {
        no_page: 'کوئی صفحہ نہیں ملا۔ لسٹنگ صفحہ کھول کر دوبارہ کوشش کریں۔',
        not_web_page: 'یہ عام ویب صفحہ نہیں۔ لسٹنگ صفحہ کھول کر دوبارہ کوشش کریں۔',
        is_app: 'یہ ٹیب خود بروشرز ایپ ہے۔ لسٹنگ صفحہ دوسرے ٹیب میں کھولیں، پھر وہاں ایکسٹینشن کلک کریں۔',
        cannot_read_page: 'براؤزر نے ایکسٹینشن کو یہ صفحہ پڑھنے نہیں دیا۔ لسٹنگ صفحہ کھول کر دوبارہ کوشش کریں۔',
        permission_denied: 'اس سائٹ کی اجازت نہیں دی گئی، اس لیے اس کی تصاویر کاپی نہیں ہو سکتیں۔ دوبارہ بھیجیں کلک کر کے اس سائٹ کے لیے اجازت دیں، یا لسٹنگ متن ایپ میں چسپاں کریں۔',
        already_running: 'اس صفحے پر کام پہلے سے جاری ہے — بینر مکمل ہونے کا انتظار کریں۔',
        no_ack: 'ایپ والے ٹیب نے تصدیق نہیں کی۔ کیپچر فائل ڈاؤن لوڈ ہو گئی ہے — اسے ایپ میں اپ لوڈ کریں (Create Brochure ← کیپچر ٹیب)۔',
        error: 'کچھ غلط ہو گیا۔ صفحے پر بینر مزید بتائے گا؛ آپ بک مارک بھی استعمال کر سکتے ہیں یا لسٹنگ متن ایپ میں چسپاں کر سکتے ہیں۔',
      },
      sentPhotos: 'بھیج دیا گیا۔ {{copied}} تصاویر کاپی ہو گئیں — ایپ والے ٹیب میں تفصیلات جانچ لیں۔',
    },
  };

  var els = {};
  ['title', 'capture', 'page-line', 'app-line', 'status', 'rights',
   'settings-title', 'app-address-label', 'app-origin', 'save-origin',
   'settings-help', 'open-guide', 'lang-en', 'lang-ur']
    .forEach(function (id) { els[id] = document.getElementById(id); });

  var lang = 'en';
  var appOrigin = Payload.DEFAULT_APP_ORIGIN;
  var currentTabUrl = ''; // cached so the click can request site
  // permission synchronously inside the user gesture

  function fill(template, vars) {
    return String(template).replace(/\{\{(\w+)\}\}/g, function (_, k) {
      return vars && vars[k] !== undefined ? String(vars[k]) : '';
    });
  }
  function t() { return STRINGS[lang] || STRINGS.en; }

  function setStatus(text, kind) {
    els.status.textContent = text || '';
    els.status.className = kind || '';
  }

  function applyLang() {
    var s = t();
    document.documentElement.lang = lang;
    document.documentElement.dir = lang === 'ur' ? 'rtl' : 'ltr';
    els.title.textContent = s.title;
    els.capture.textContent = s.capture;
    els.rights.textContent = s.rights;
    els['settings-title'].textContent = s.settingsTitle;
    els['app-address-label'].textContent = s.appAddress;
    els['save-origin'].textContent = s.save;
    els['settings-help'].textContent = s.settingsHelp;
    els['open-guide'].textContent = s.openGuide;
    els['lang-en'].setAttribute('aria-pressed', String(lang === 'en'));
    els['lang-ur'].setAttribute('aria-pressed', String(lang === 'ur'));
  }

  async function refreshContext() {
    var s = t();
    try {
      var tabs = await chrome.tabs.query(
        {active: true, currentWindow: true});
      var tab = tabs && tabs[0];
      var host = '';
      currentTabUrl = (tab && tab.url) || '';
      try { host = new URL(tab.url).host; } catch (e) { host = ''; }
      els['page-line'].textContent = host
        ? fill(s.pageLine, {host: host}) : s.pageUnknown;
    } catch (e) {
      els['page-line'].textContent = s.pageUnknown;
    }
    try {
      var ping = await chrome.runtime.sendMessage(
        {type: 'bcext:ping-app', appOrigin: appOrigin});
      els['app-line'].textContent = ping && ping.ok
        ? fill(s.appOk, {origin: appOrigin})
        : fill(s.appDown, {origin: appOrigin});
    } catch (e) {
      els['app-line'].textContent = fill(s.appDown, {origin: appOrigin});
    }
  }

  async function init() {
    try {
      var stored = await chrome.storage.local.get(
        ['bcext_lang', 'bcext_app_origin']);
      if (stored.bcext_lang === 'ur') lang = 'ur';
      var origin = Payload.validateAppOrigin(stored.bcext_app_origin);
      if (origin) appOrigin = origin;
    } catch (e) { /* defaults stand */ }
    els['app-origin'].value = appOrigin;
    applyLang();
    refreshContext();
  }

  els['lang-en'].addEventListener('click', function () {
    lang = 'en';
    chrome.storage.local.set({bcext_lang: lang});
    applyLang(); refreshContext();
  });
  els['lang-ur'].addEventListener('click', function () {
    lang = 'ur';
    chrome.storage.local.set({bcext_lang: lang});
    applyLang(); refreshContext();
  });

  els['save-origin'].addEventListener('click', function () {
    var origin = Payload.validateAppOrigin(els['app-origin'].value);
    if (!origin) { setStatus(t().badAddress, 'err'); return; }
    appOrigin = origin;
    els['app-origin'].value = origin;
    chrome.storage.local.set({bcext_app_origin: origin});
    setStatus(t().saved, 'ok');
    refreshContext();
  });

  els['open-guide'].addEventListener('click', function () {
    chrome.tabs.create({url: appOrigin + Payload.APP_CAPTURE_PATH});
  });

  // Live status from the content script while the popup stays open.
  chrome.runtime.onMessage.addListener(function (message) {
    if (!message || message.type !== 'bcext:status') return;
    if (message.state === 'sent') setStatus(message.message, 'ok');
    else if (message.state === 'failed' || message.state === 'download') {
      setStatus(message.message, 'err');
    } else setStatus(message.message, '');
  });

  els.capture.addEventListener('click', async function () {
    els.capture.disabled = true;
    setStatus(t().working, '');
    try {
      // Per-site permission, asked only now and only for this site
      // (plus its subdomains, where gallery photos usually live).
      // The extension holds no all-sites host permission.
      var patterns = Payload.sitePermissionPatterns(
        currentTabUrl, appOrigin);
      if (patterns.length && chrome.permissions
          && chrome.permissions.request) {
        var granted = await chrome.permissions.request(
          {origins: patterns});
        if (!granted) {
          setStatus(t().errors.permission_denied, 'err');
          return;
        }
      }
      var result = await chrome.runtime.sendMessage({
        type: 'bcext:start-capture', appOrigin: appOrigin, lang: lang,
      });
      if (result && result.ok) {
        setStatus(fill(t().sentPhotos,
                       {copied: result.photosCopied || 0}), 'ok');
      } else {
        var reason = (result && result.reason) || 'error';
        setStatus(t().errors[reason] || t().errors.error, 'err');
      }
    } catch (e) {
      setStatus(t().errors.error, 'err');
    } finally {
      els.capture.disabled = false;
    }
  });

  init();
})();

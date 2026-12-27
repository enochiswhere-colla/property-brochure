'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Payload = require('../src/payload.js');

const ok = (n) => ({ok: true, dataUrl: `data:image/jpeg;base64,${n}`});

test('image_data stays aligned with image_urls through failures', () => {
  const {payload, photosCopied} = Payload.buildPayload({
    source_url: 'https://listing.example.com/house-1',
    title: 'House', text: 'details', html: '<html></html>',
    selectedUrls: [
      'https://cdn.example.com/1.jpg',
      'https://cdn.example.com/2.jpg',
      'https://cdn.example.com/3.jpg',
    ],
    results: [ok('AA'), {ok: false, reason: 'http_403'}, ok('BB')],
  });
  assert.deepEqual(payload.image_urls, [
    'https://cdn.example.com/1.jpg',
    'https://cdn.example.com/2.jpg',
    'https://cdn.example.com/3.jpg',
  ]);
  assert.deepEqual(payload.image_data, [
    'data:image/jpeg;base64,AA', '', 'data:image/jpeg;base64,BB',
  ]);
  assert.deepEqual(payload.photo_failures,
                   [{url: 'https://cdn.example.com/2.jpg',
                     reason: 'http_403'}]);
  assert.equal(photosCopied, 2);
});

test('too_small / not_image links are dropped, other failures keep their link', () => {
  const {payload} = Payload.buildPayload({
    source_url: 'https://listing.example.com/h', title: '', text: 'x',
    html: '',
    selectedUrls: [
      'https://cdn.example.com/tiny.jpg',
      'https://cdn.example.com/notaphoto.jpg',
      'https://cdn.example.com/blocked.jpg',
    ],
    results: [
      {ok: false, reason: 'too_small'},
      {ok: false, reason: 'not_image'},
      {ok: false, reason: 'timeout'},
    ],
  });
  assert.deepEqual(payload.image_urls,
                   ['https://cdn.example.com/blocked.jpg']);
  assert.deepEqual(payload.image_data, ['']);
  assert.equal(payload.photo_failures.length, 3);
});

test('total size cap keeps the link and records total_limit', () => {
  const big = 'data:image/jpeg;base64,' + 'A'.repeat(1000);
  const {payload, photosCopied} = Payload.buildPayload({
    source_url: 'https://listing.example.com/h', title: '', text: 'x',
    html: '',
    selectedUrls: ['https://cdn.example.com/1.jpg',
                   'https://cdn.example.com/2.jpg'],
    results: [{ok: true, dataUrl: big}, {ok: true, dataUrl: big}],
    caps: {maxTotalDataUrlChars: 1500},
  });
  assert.equal(photosCopied, 1);
  assert.equal(payload.image_data[1], '');
  assert.deepEqual(payload.photo_failures,
                   [{url: 'https://cdn.example.com/2.jpg',
                     reason: 'total_limit'}]);
});

test('payload respects backend CaptureIn caps and shape', () => {
  const {payload} = Payload.buildPayload({
    source_url: 'https://listing.example.com/h',
    title: 'T'.repeat(5000),
    text: 'x'.repeat(400000),
    html: 'y'.repeat(3000000),
    selectedUrls: [], results: [],
    captured_at: '2026-12-27T00:00:00.000Z',
    capture_id: 'cap-test-1',
  });
  assert.ok(payload.title.length <= 1000);
  assert.ok(payload.text.length <= 300000);
  assert.ok(payload.html.length <= 1800000); // backend cap: 2,000,000
  assert.ok(payload.image_urls.length <= 60);
  assert.ok(payload.image_data.length <= 60);
  assert.equal(payload.captured_at, '2026-12-27T00:00:00.000Z');
  assert.equal(payload.capture_id, 'cap-test-1');
  // Only fields the backend CaptureIn schema knows (+ capture_id,
  // which the bookmarklet also sends and the app receiver uses).
  const allowed = new Set(['source_url', 'title', 'html', 'text',
    'image_urls', 'captured_at', 'image_data', 'photo_failures',
    'photo_report', 'capture_id']);
  for (const key of Object.keys(payload)) assert.ok(allowed.has(key), key);
});

test('handshake message and ack matching use the existing app format', () => {
  const {payload} = Payload.buildPayload({
    source_url: 'https://listing.example.com/h', title: '', text: 'x',
    html: '', selectedUrls: [], results: [], capture_id: 'cap-abc',
  });
  assert.deepEqual(Payload.captureMessage(payload), {
    type: 'brochure-capture', id: 'cap-abc', payload,
  });
  assert.ok(Payload.isAckMessage(
    {type: 'brochure-capture-ack', id: 'cap-abc'},
    'http://127.0.0.1:8000', 'http://127.0.0.1:8000', 'cap-abc'));
  // A listing page cannot fake the ack from its own origin.
  assert.ok(!Payload.isAckMessage(
    {type: 'brochure-capture-ack', id: 'cap-abc'},
    'https://listing.example.com', 'http://127.0.0.1:8000', 'cap-abc'));
  assert.ok(!Payload.isAckMessage(
    {type: 'brochure-capture-ack', id: 'cap-other'},
    'http://127.0.0.1:8000', 'http://127.0.0.1:8000', 'cap-abc'));
});

test('handshake strings still match the app receiver source', () => {
  const repair = fs.readFileSync(
    path.join(__dirname, '..', '..', 'frontend', 'src', 'lib', 'repair.ts'),
    'utf8');
  assert.ok(repair.includes("'brochure-capture'"));
  assert.ok(repair.includes("'brochure-capture-ack'"));
  assert.ok(repair.includes('/create?mode=bookmarklet'));
});

test('validateAppOrigin normalizes and rejects bad addresses', () => {
  assert.equal(Payload.validateAppOrigin('127.0.0.1:8000'),
               'http://127.0.0.1:8000');
  assert.equal(Payload.validateAppOrigin('http://localhost:8000/'),
               'http://localhost:8000');
  assert.equal(Payload.validateAppOrigin('http://192.168.1.10:8000/x'),
               'http://192.168.1.10:8000');
  assert.equal(Payload.validateAppOrigin(''), null);
  assert.equal(Payload.validateAppOrigin('javascript:alert(1)'), null);
  assert.equal(Payload.validateAppOrigin('http://user:pass@127.0.0.1:8000'),
               null);
});

test('isCapturableUrl only allows normal web pages, never the app', () => {
  const app = 'http://127.0.0.1:8000';
  assert.deepEqual(
    Payload.isCapturableUrl('https://www.zameen.com/Property/x.html', app),
    {ok: true});
  assert.equal(Payload.isCapturableUrl('chrome://extensions', app).reason,
               'not_web_page');
  assert.equal(Payload.isCapturableUrl('edge://settings', app).reason,
               'not_web_page');
  assert.equal(Payload.isCapturableUrl('about:blank', app).reason,
               'not_web_page');
  assert.equal(
    Payload.isCapturableUrl('http://127.0.0.1:8000/create', app).reason,
    'is_app');
  assert.equal(
    Payload.isCapturableUrl('http://localhost:8000/create', app).reason,
    'is_app');
  assert.equal(Payload.isCapturableUrl('', app).reason, 'no_page');
});

test('site permission patterns are per-site, never all sites', () => {
  assert.deepEqual(
    Payload.sitePermissionPatterns(
      'https://www.zameen.com/Property/house-55038956.html',
      'http://127.0.0.1:8000'),
    ['https://www.zameen.com/*', 'https://*.zameen.com/*']);
  // co.pk-style registrable domain keeps three labels.
  assert.deepEqual(
    Payload.sitePermissionPatterns('https://www.example.co.pk/x', ''),
    ['https://www.example.co.pk/*', 'https://*.example.co.pk/*']);
  // Bare domain: only itself, no wildcard invented.
  assert.deepEqual(
    Payload.sitePermissionPatterns('https://zameen.com/x', ''),
    ['https://zameen.com/*']);
  // LAN app origin is requested too; loopback already in manifest.
  assert.deepEqual(
    Payload.sitePermissionPatterns(
      'https://www.zameen.com/x', 'http://192.168.1.5:8000'),
    ['https://www.zameen.com/*', 'https://*.zameen.com/*',
     'http://192.168.1.5/*']);
  assert.equal(Payload.originPattern('chrome://extensions'), null);
  assert.equal(
    Payload.originPattern('https://images.zameen.com/a.jpg'),
    'https://images.zameen.com/*');
});

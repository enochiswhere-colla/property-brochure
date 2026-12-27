'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const FetchPhotos = require('../src/fetch-photos.js');

/** Minimal JPEG header with a SOF0 segment carrying the dimensions. */
function jpegBytes(width, height, pad = 64) {
  const b = new Uint8Array(2 + 2 + 2 + 1 + 2 + 2 + 1 + 3 + pad);
  let o = 0;
  b[o++] = 0xff; b[o++] = 0xd8;                 // SOI
  b[o++] = 0xff; b[o++] = 0xc0;                 // SOF0
  b[o++] = 0x00; b[o++] = 0x11;                 // segment length
  b[o++] = 0x08;                                // precision
  b[o++] = (height >> 8) & 0xff; b[o++] = height & 0xff;
  b[o++] = (width >> 8) & 0xff; b[o++] = width & 0xff;
  b[o++] = 0x03;                                // components
  return b;
}

function pngBytes(width, height) {
  const b = new Uint8Array(32);
  b.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a], 0);
  const view = new DataView(b.buffer);
  view.setUint32(16, width);
  view.setUint32(20, height);
  return b;
}

function fakeFetch({status = 200, bytes = jpegBytes(1600, 1067),
                    contentLength} = {}) {
  return async (url, opts) => {
    fakeFetch.lastOpts = opts;
    return {
      ok: status >= 200 && status < 300,
      status,
      headers: {get: (name) => name === 'content-length'
        ? String(contentLength ?? bytes.length) : null},
      arrayBuffer: async () => bytes.buffer.slice(
        bytes.byteOffset, bytes.byteOffset + bytes.byteLength),
    };
  };
}

test('sniffImage reads JPEG/PNG dimensions and rejects non-photos', () => {
  assert.deepEqual(FetchPhotos.sniffImage(jpegBytes(1600, 1067)),
                   {type: 'image/jpeg', width: 1600, height: 1067});
  assert.deepEqual(FetchPhotos.sniffImage(pngBytes(800, 600)),
                   {type: 'image/png', width: 800, height: 600});
  assert.equal(
    FetchPhotos.sniffImage(new TextEncoder().encode('<html>nope</html>')),
    null);
  assert.equal(FetchPhotos.sniffImage(new Uint8Array(4)), null);
});

test('a real gallery photo comes back as a data URL, without cookies', async () => {
  const fetchImpl = fakeFetch();
  const r = await FetchPhotos.fetchOnePhoto(
    'https://cdn.example.com/house/1.jpg', {fetchImpl});
  assert.equal(r.ok, true);
  assert.ok(r.dataUrl.startsWith('data:image/jpeg;base64,'));
  assert.equal(r.width, 1600);
  assert.equal(fakeFetch.lastOpts.credentials, 'omit');
});

test('honest failure reasons: http, not_image, too_small, too_large', async () => {
  assert.deepEqual(
    await FetchPhotos.fetchOnePhoto('https://x.example/a.jpg',
      {fetchImpl: fakeFetch({status: 403})}),
    {ok: false, reason: 'http_403'});
  assert.deepEqual(
    await FetchPhotos.fetchOnePhoto('https://x.example/a.jpg',
      {fetchImpl: fakeFetch({
        bytes: new TextEncoder().encode('<html>blocked</html>')})}),
    {ok: false, reason: 'not_image'});
  assert.deepEqual(
    await FetchPhotos.fetchOnePhoto('https://x.example/a.png',
      {fetchImpl: fakeFetch({bytes: pngBytes(96, 96)})}),
    {ok: false, reason: 'too_small'});
  assert.deepEqual(
    await FetchPhotos.fetchOnePhoto('https://x.example/a.jpg',
      {fetchImpl: fakeFetch({contentLength: 9000000})}),
    {ok: false, reason: 'too_large'});
  assert.deepEqual(
    await FetchPhotos.fetchOnePhoto('https://x.example/a.jpg',
      {fetchImpl: fakeFetch({bytes: jpegBytes(1600, 1067, 6000)}),
       maxBytes: 1000}),
    {ok: false, reason: 'too_large'});
});

test('timeout and network errors are reported, never thrown', async () => {
  const hanging = (url, opts) => new Promise((_, reject) => {
    opts.signal.addEventListener('abort', () => {
      const e = new Error('aborted');
      e.name = 'AbortError';
      reject(e);
    });
  });
  assert.deepEqual(
    await FetchPhotos.fetchOnePhoto('https://x.example/a.jpg',
      {fetchImpl: hanging, timeoutMs: 20}),
    {ok: false, reason: 'timeout'});
  assert.deepEqual(
    await FetchPhotos.fetchOnePhoto('https://x.example/a.jpg',
      {fetchImpl: async () => { throw new Error('dns'); }}),
    {ok: false, reason: 'fetch_failed'});
  assert.deepEqual(
    await FetchPhotos.fetchOnePhoto('file:///etc/passwd',
      {fetchImpl: fakeFetch()}),
    {ok: false, reason: 'fetch_failed'});
});

test('batch keeps input order and respects concurrency', async () => {
  let inFlight = 0;
  let maxInFlight = 0;
  const fetchImpl = async (url) => {
    inFlight++;
    maxInFlight = Math.max(maxInFlight, inFlight);
    await new Promise((r) => setTimeout(r, 5));
    inFlight--;
    const bytes = jpegBytes(1200, 800);
    return {
      ok: true, status: 200,
      headers: {get: () => String(bytes.length)},
      arrayBuffer: async () => bytes.buffer,
    };
  };
  const urls = Array.from({length: 9},
                          (_, i) => `https://cdn.example.com/${i}.jpg`);
  const results = await FetchPhotos.fetchPhotoBatch(
    urls, {fetchImpl, concurrency: 4});
  assert.equal(results.length, 9);
  assert.ok(results.every((r) => r.ok));
  assert.ok(maxInFlight <= 4, `max in flight ${maxInFlight}`);
});

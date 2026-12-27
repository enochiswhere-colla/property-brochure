'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const Select = require('../src/select.js');

const gallery = (url, extra = {}) => ({
  url,
  clientW: 900, clientH: 600, naturalW: 1600, naturalH: 1067,
  context: 'property-gallery slider', alt: 'House front',
  extraScore: 0, knownWidth: 0, hasElement: true, ...extra,
});

test('real gallery photos are selected, best first', () => {
  const out = Select.selectPhotos([
    gallery('https://cdn.example.com/house/2.jpg'),
    gallery('https://cdn.example.com/house/1.jpg',
            {context: 'hero main-photo gallery', clientW: 1200}),
  ]);
  assert.deepEqual(out.map((c) => c.url), [
    'https://cdn.example.com/house/1.jpg',
    'https://cdn.example.com/house/2.jpg',
  ]);
});

test('icons, logos, maps, avatars and ads never qualify', () => {
  const junk = [
    gallery('https://cdn.example.com/logo.png'),
    gallery('https://cdn.example.com/map-tile.jpg'),
    gallery('https://cdn.example.com/agent-avatar.jpg'),
    gallery('https://cdn.example.com/photo.jpg',
            {context: 'site-header navbar'}),
    gallery('https://cdn.example.com/photo2.jpg',
            {context: 'advert sponsor-banner'}),
    gallery('https://cdn.example.com/qr-code.png'),
    gallery('https://cdn.example.com/icon.svg'),
  ];
  assert.deepEqual(Select.selectPhotos(junk), []);
});

test('similar / related listing thumbnails are skipped', () => {
  const out = Select.selectPhotos([
    gallery('https://cdn.example.com/main/1.jpg'),
    gallery('https://cdn.example.com/other/9.jpg',
            {context: 'similar-properties listing-card'}),
    gallery('https://cdn.example.com/other/10.jpg',
            {context: 'related recommend property-card'}),
  ]);
  assert.deepEqual(out.map((c) => c.url),
                   ['https://cdn.example.com/main/1.jpg']);
});

test('small thumbnails do not qualify as photos', () => {
  const out = Select.selectPhotos([
    gallery('https://cdn.example.com/thumb/1.jpg',
            {clientW: 120, clientH: 90, naturalW: 120, naturalH: 90,
             context: 'photo'}),
  ]);
  assert.deepEqual(out, []);
});

test('a photo qualifies by file width even when shown small in a gallery strip', () => {
  const out = Select.selectPhotos([
    gallery('https://cdn.example.com/house/1.jpg?w=1600',
            {clientW: 180, clientH: 120, naturalW: 0, naturalH: 0}),
  ]);
  assert.equal(out.length, 1);
});

test('wide short banner strips are dropped outside a gallery', () => {
  const out = Select.selectPhotos([
    gallery('https://cdn.example.com/banner.jpg',
            {clientW: 1400, clientH: 100, context: 'promo'}),
  ]);
  assert.deepEqual(out, []);
});

test('size variants of one photo collapse to one', () => {
  const out = Select.selectPhotos([
    gallery('https://cdn.example.com/house/1-400x300.jpg',
            {clientW: 400, clientH: 300, naturalW: 400, naturalH: 300}),
    gallery('https://cdn.example.com/house/1-1600x1200.jpg'),
    gallery('https://cdn.example.com/house/1.jpg?w=800&q=70'),
  ]);
  assert.equal(out.length, 1);
});

test('selection is capped at 20 photos', () => {
  const many = Array.from({length: 35}, (_, i) =>
    gallery(`https://cdn.example.com/house/${i}.jpg`));
  assert.equal(Select.selectPhotos(many).length, 20);
  assert.equal(Select.selectPhotos(many, 5).length, 5);
});

test('og:image (no element) is trusted as a main photo', () => {
  const out = Select.selectPhotos([{
    url: 'https://cdn.example.com/house/cover.jpg',
    clientW: 0, clientH: 0, naturalW: 0, naturalH: 0,
    context: '', alt: '', extraScore: 20, knownWidth: 0,
    hasElement: false,
  }]);
  assert.equal(out.length, 1);
});

test('chooseVariant prefers the largest variant the page offers', () => {
  const chosen = Select.chooseVariant([
    {url: 'small.jpg', eff: 300, prio: 0},
    {url: 'srcset-1600.jpg', eff: 1600, prio: 3},
    {url: 'lazy.jpg', eff: 0, prio: 2},
  ]);
  assert.equal(chosen.url, 'srcset-1600.jpg');
  const full = Select.chooseVariant([
    {url: 'srcset-1600.jpg', eff: 1600, prio: 3},
    {url: 'full.jpg', eff: 9999, prio: 4},
  ]);
  assert.equal(full.url, 'full.jpg');
  assert.equal(Select.chooseVariant([]), null);
});

test('srcset parsing picks the widest entry', () => {
  assert.equal(
    Select.largestSrcsetUrl('a-400.jpg 400w, a-1600.jpg 1600w, a-800.jpg 800w'),
    'a-1600.jpg');
  assert.equal(Select.widthHint('https://x.example/p.jpg?w=1200'), 1200);
  assert.equal(Select.widthHint('https://x.example/p-800x600.jpg'), 800);
  assert.equal(Select.widthHint('https://x.example/p.jpg'), 0);
});

test('variantKey ignores size and quality parameters', () => {
  assert.equal(
    Select.variantKey('https://cdn.example.com/h/1.jpg?w=400&q=60'),
    Select.variantKey('https://cdn.example.com/h/1.jpg?w=1600&q=90'));
  assert.notEqual(
    Select.variantKey('https://cdn.example.com/h/1.jpg'),
    Select.variantKey('https://cdn.example.com/h/2.jpg'));
});

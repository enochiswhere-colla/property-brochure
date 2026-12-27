'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.join(__dirname, '..');
const manifest = JSON.parse(
  fs.readFileSync(path.join(root, 'manifest.json'), 'utf8'));

test('manifest is Manifest V3 with popup + service worker', () => {
  assert.equal(manifest.manifest_version, 3);
  assert.ok(manifest.name.length > 0);
  assert.match(manifest.version, /^\d+\.\d+\.\d+$/);
  assert.equal(manifest.action.default_popup, 'src/popup.html');
  assert.equal(manifest.background.service_worker, 'src/background.js');
});

test('permissions are exactly the documented minimum', () => {
  // activeTab+scripting: inject the capture script into the tab the
  // user clicked on. storage: remember language + app address. Host
  // permissions cover ONLY the local app; listing sites are asked
  // per site at capture time (optional_host_permissions), never
  // all-sites up front.
  assert.deepEqual([...manifest.permissions].sort(),
                   ['activeTab', 'scripting', 'storage']);
  assert.deepEqual([...manifest.host_permissions].sort(),
                   ['http://127.0.0.1/*', 'http://localhost/*']);
  assert.deepEqual([...manifest.optional_host_permissions].sort(),
                   ['http://*/*', 'https://*/*']);
  // No always-on content scripts: nothing runs on any page until the
  // user clicks the extension there.
  assert.equal(manifest.content_scripts, undefined);
  assert.equal(manifest.web_accessible_resources, undefined);
});

test('every file the manifest references exists', () => {
  const refs = [
    manifest.action.default_popup,
    manifest.background.service_worker,
    ...Object.values(manifest.icons),
    ...Object.values(manifest.action.default_icon),
  ];
  for (const ref of refs) {
    assert.ok(fs.existsSync(path.join(root, ref)), ref);
  }
});

test('icons are real PNGs at the declared sizes', () => {
  for (const [size, ref] of Object.entries(manifest.icons)) {
    const bytes = fs.readFileSync(path.join(root, ref));
    assert.deepEqual([...bytes.subarray(0, 4)], [0x89, 0x50, 0x4e, 0x47]);
    assert.equal(bytes.readUInt32BE(16), Number(size), ref);
    assert.equal(bytes.readUInt32BE(20), Number(size), ref);
  }
});

test('no remote code, no eval, no token handling in extension sources', () => {
  const srcDir = path.join(root, 'src');
  for (const name of fs.readdirSync(srcDir)) {
    const text = fs.readFileSync(path.join(srcDir, name), 'utf8');
    assert.ok(!/\beval\s*\(/.test(text), `${name}: eval`);
    assert.ok(!/new Function\s*\(/.test(text), `${name}: Function`);
    assert.ok(!/<script[^>]+src=["']https?:/i.test(text),
              `${name}: remote script`);
    // The app token/password must never enter the extension.
    assert.ok(!/app_token|Authorization|Bearer/.test(text),
              `${name}: credential handling`);
  }
});

test('popup loads only local scripts that exist', () => {
  const html = fs.readFileSync(
    path.join(root, 'src', 'popup.html'), 'utf8');
  const scripts = [...html.matchAll(/<script src="([^"]+)"><\/script>/g)]
    .map((m) => m[1]);
  assert.deepEqual(scripts, ['payload.js', 'popup.js']);
  for (const s of scripts) {
    assert.ok(fs.existsSync(path.join(root, 'src', s)), s);
  }
});

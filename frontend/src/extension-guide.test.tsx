import {render, screen} from '@testing-library/react';
import {describe, it, expect, afterEach} from 'vitest';
import {BookmarkletPanel} from './components/extraction';
import {applyLang, resources} from './lib/i18n';

afterEach(() => { applyLang('en'); });

describe('browser extension install guide in the capture panel', () => {
  it('shows Edge + Chrome load-unpacked steps in English', () => {
    applyLang('en');
    render(<BookmarkletPanel onImport={() => {}}/>);
    expect(screen.getByText(/add the browser extension/i)).toBeTruthy();
    expect(screen.getByText(/edge:\/\/extensions/)).toBeTruthy();
    expect(screen.getByText(/chrome:\/\/extensions/)).toBeTruthy();
    expect(screen.getAllByText(/Load unpacked/).length).toBe(2);
    expect(screen.getByText(/Developer mode must stay on/)).toBeTruthy();
    expect(screen.getByText(/never stores your app password/)).toBeTruthy();
  });

  it('shows the same guide in Urdu', () => {
    applyLang('ur');
    render(<BookmarkletPanel onImport={() => {}}/>);
    expect(screen.getByText(/edge:\/\/extensions/)).toBeTruthy();
    expect(screen.getByText(/chrome:\/\/extensions/)).toBeTruthy();
    expect(screen.getByText(/Developer mode آن رکھنا ضروری ہے/)).toBeTruthy();
  });

  it('every extension-guide key exists in both languages', () => {
    const en = resources.en.translation as Record<string, string>;
    const ur = resources.ur.translation as Record<string, string>;
    const keys = Object.keys(en).filter((k) => k.startsWith('extGuide'));
    expect(keys.length).toBe(8);
    for (const k of keys) {
      expect(en[k], k).toBeTruthy();
      expect(ur[k], k).toBeTruthy();
      expect(ur[k], k).not.toBe(en[k]);
    }
  });
});

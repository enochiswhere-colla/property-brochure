import {describe, it, expect} from 'vitest';
import {brochureRenderKey, stableStringify} from './lib/render-key';

// The old preview-stale key used only the JSON length of the fields +
// photo ids/status, so same-length edits looked "current". The full
// payload key must change for every content change.
const base = () => ({
  settings: {blocks: ['cover', 'specs'], footer_override: ''},
  templateId: 'corporate-grid', layout: 'a4', lang: 'en',
  profileId: 'p1', profile: {id: 'p1', name: 'Sample Estates'},
  property: {
    id: 'prop1',
    fields: {price_amount: {value: 27500000}, title: {value: 'House A'}},
    features: [{value: 'Terrace'}], amenities: [], nearby: [],
    extra_specs: [], source_url: 'https://example.com/1',
    images: [{id: 'i1', caption: 'Front', clean_status: 'cleaned',
              included: true, is_main: true, sort_order: 0}],
  },
});

describe('brochureRenderKey', () => {
  it('is stable for identical payloads regardless of key order', () => {
    const a = base();
    const b = base();
    b.property.fields = {title: {value: 'House A'},
                         price_amount: {value: 27500000}};
    expect(brochureRenderKey(a)).toBe(brochureRenderKey(b));
    expect(stableStringify({b: 1, a: 2})).toBe(stableStringify({a: 2, b: 1}));
  });

  it('changes on a same-length field edit (old length key missed this)', () => {
    const a = base(); const b = base();
    b.property.fields.price_amount.value = 28500000; // same JSON length
    expect(JSON.stringify(b.property.fields).length)
      .toBe(JSON.stringify(a.property.fields).length);
    expect(brochureRenderKey(a)).not.toBe(brochureRenderKey(b));
  });

  it('changes on caption, feature, template, settings and profile edits', () => {
    const a = base();
    const cap = base(); cap.property.images[0].caption = 'Back';
    expect(brochureRenderKey(cap)).not.toBe(brochureRenderKey(a));
    const feat = base(); feat.property.features.push({value: 'Pool'});
    expect(brochureRenderKey(feat)).not.toBe(brochureRenderKey(a));
    const tpl = base(); tpl.templateId = 'dark-tech';
    expect(brochureRenderKey(tpl)).not.toBe(brochureRenderKey(a));
    const set = base(); set.settings.footer_override = 'Call today';
    expect(brochureRenderKey(set)).not.toBe(brochureRenderKey(a));
    const prof = base(); prof.profile = {id: 'p1', name: 'Renamed Estates'};
    expect(brochureRenderKey(prof)).not.toBe(brochureRenderKey(a));
    const order = base();
    order.property.images.push({id: 'i2', caption: '', clean_status: 'none',
                                included: true, is_main: false, sort_order: 1});
    expect(brochureRenderKey(order)).not.toBe(brochureRenderKey(a));
  });
});

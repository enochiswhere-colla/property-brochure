// Full-payload key for "is the preview still current?".
//
// The old stale check compared only the JSON *length* of the property
// fields plus photo ids/status, so editing a field to a different value
// of the same length (e.g. price 2.75 -> 2.85 crore, or swapping two
// photos' captions) left the preview looking current when it was not.
// This key covers the whole payload that determines the rendered
// brochure: settings, template, layout, language, company profile, all
// property fields/features/amenities/nearby/extra specs, and every
// photo's identity, order, caption and clean/included/main state.
// The server render hash (preview response `render_hash`) is the
// authoritative export=preview proof; this key is the instant local
// stale check before any server round-trip.

export function stableStringify(value: unknown): string {
  if (value === null || typeof value !== 'object') {
    return JSON.stringify(value) ?? 'null';
  }
  if (Array.isArray(value)) {
    return '[' + value.map(stableStringify).join(',') + ']';
  }
  const keys = Object.keys(value as Record<string, unknown>).sort();
  return '{' + keys
    .map(k => JSON.stringify(k) + ':' +
      stableStringify((value as Record<string, unknown>)[k]))
    .join(',') + '}';
}

export interface RenderKeyInput {
  settings: unknown;
  templateId: string;
  layout: string;
  lang: string;
  profileId: string;
  profile?: unknown;
  property?: any;
}

export function brochureRenderKey(input: RenderKeyInput): string {
  const p = input.property || {};
  const images = (p.images || []).map((x: any) => ({
    id: x.id, url: x.url, thumb_url: x.thumb_url,
    caption: x.caption, clean_status: x.clean_status,
    included: x.included, is_main: x.is_main, sort_order: x.sort_order,
    content_hash: x.content_hash, width: x.width, height: x.height,
    enhanced: x.enhanced, replacement_status: x.replacement_status,
  }));
  return stableStringify({
    settings: input.settings,
    templateId: input.templateId,
    layout: input.layout,
    lang: input.lang,
    profileId: input.profileId,
    profile: input.profile ?? null,
    property: {
      id: p.id,
      fields: p.fields || {},
      features: p.features || [],
      amenities: p.amenities || [],
      nearby: p.nearby || [],
      extra_specs: p.extra_specs || [],
      source_url: p.source_url || null,
      images,
    },
  });
}

// Shared source-merge contract (Agent A). Types only: the merge itself
// runs in the backend (backend/app/source_merge.py) so the UI, the
// brochure side (Agent B) and every import route share ONE format and
// one set of never-erase rules. See
// docs/SOURCE-MERGE-AND-EXTRACT-PAGE.md.

/** How a bundle of property data arrived. */
export type SourceMethod =
  | "url" // listing link read by the app
  | "capture" // one-click bookmarklet / extension capture
  | "screenshot" // screenshots read by OCR
  | "paste" // pasted text/HTML
  | "upload" // uploaded saved page / capture file
  | "in_app_browser" // "Extract this page" in the visible in-app browser
  | "manual"; // typed by the user

/** A value another source stated for the same field, kept (never
 * silently dropped) when it disagrees with the primary value. */
export interface FieldAlternative {
  value: unknown;
  unit: string | null;
  source: string; // fine-grained provenance: dom | json-ld | text | manual | …
  source_ref: string;
  method: SourceMethod;
  confidence: number; // 0..1
  verified_by_user: boolean;
  original_text: string;
}

/** One property field with full provenance. The first seven keys are
 * the existing stored shape; `method`/`conflicts` are additive. */
export interface SourceField extends FieldAlternative {
  conflicts: FieldAlternative[];
}

/** Top-level conflict, existing PDF-gate shape. `blocking` conflicts
 * must be picked by the user in Check details before a brochure/PDF. */
export interface SourceConflict {
  field: string;
  values: string[];
  blocking: boolean;
  message: string;
}

export type ImageType = "photo" | "floor_plan" | "map" | "logo" | "unknown";
/** What the photo shows — separate from `type` (what kind of image
 * it is). Same enum as backend photos.ROOM_LABELS. */
export type RoomLabel =
  | "front"
  | "lounge"
  | "bedroom"
  | "kitchen"
  | "bathroom"
  | "dining" | "study" | "terrace" | "garden" | "parking"
  | "floor_plan"
  | "other";
export type RightsStatus =
  | "own"
  | "partner"
  | "permission"
  | "licensed"
  | "unknown";

/** One image with the metadata that must survive every merge:
 * file, source, type, order and rights. A URL-only record has
 * `file_path: null` and `rights_status: "unknown"` until the photo is
 * saved and the user confirms rights. */
export interface SourceImage {
  id: string | null;
  file_path: string | null;
  original_path: string | null;
  thumb_path: string | null;
  source: string; // upload | url | capture | in_app_browser | …
  source_url: string | null;
  source_site: string; // listing site, not the CDN host
  type: ImageType;
  room_label: RoomLabel;
  room_label_confidence: number; // 0..1, 0 = unlabelled
  room_label_user_set: boolean; // user pick beats classifier guesses
  order: number;
  is_main: boolean;
  included: boolean;
  caption: string;
  width: number;
  height: number;
  bytes: number;
  content_hash: string;
  phash: string;
  rights_status: RightsStatus;
  rights_confirmed_at: string | null;
  rights_confirmed_by: string | null;
}

/** One source's whole contribution, normalized. Merging bundles never
 * erases an existing non-empty value; see the design doc. */
export interface SourceBundle {
  method: SourceMethod;
  methods: SourceMethod[]; // every method merged in so far, in order
  source_url: string | null;
  captured_at: string | null;
  fields: Record<string, SourceField>;
  features: SourceField[];
  amenities: SourceField[];
  nearby: SourceField[];
  extra_specs: Array<{ label: string; value: string }>;
  warnings: string[];
  conflicts: SourceConflict[];
  images: SourceImage[];
  previous_branding: Record<string, string[]>;
  merge_report?: {
    added_fields: string[];
    kept_fields: string[];
    conflict_fields: string[];
    added_list_items: number;
    added_images: number;
    duplicate_images: number;
    warnings: string[];
  };
}

/** Payload the visible in-app browser sends on "Extract this page" —
 * the same shape the bookmarklet/extension capture already sends, so
 * it reuses the existing capture import. User-opened page only; the
 * app never logs in, solves CAPTCHAs, or crawls from it. */
export interface ExtractPagePayload {
  source_url: string;
  title: string;
  html: string;
  text: string;
  image_urls: string[];
  captured_at: string; // ISO date string
}

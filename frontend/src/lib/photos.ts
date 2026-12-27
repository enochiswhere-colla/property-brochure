// Photo arranging + screenshot-photo types (Agent B PHOTOS).
// Room labels mirror backend app/photos.py ROOM_LABELS exactly.
export const ROOM_LABELS = [
  'front', 'lounge', 'bedroom', 'kitchen', 'bathroom', 'dining', 'study', 'terrace', 'garden', 'parking', 'floor_plan', 'other',
] as const;
export type RoomLabel = typeof ROOM_LABELS[number];

const LABEL_KEYS: Record<RoomLabel, string> = {
  front: 'roomFront',
  lounge: 'roomLounge',
  bedroom: 'roomBedroom',
  kitchen: 'roomKitchen',
  bathroom: 'roomBathroom',
  dining: 'roomDining', study: 'roomStudy', terrace: 'roomTerrace',
  garden: 'roomGarden', parking: 'roomParking',
  floor_plan: 'roomFloorPlan',
  other: 'roomOther',
};

export function roomLabelKey(label: string): string {
  return LABEL_KEYS[label as RoomLabel] || 'roomOther';
}

export function normalizeRoomLabel(value: unknown): RoomLabel {
  return (ROOM_LABELS as readonly string[]).includes(String(value))
    ? (value as RoomLabel) : 'other';
}

export type PhotoBbox = {x: number; y: number; w: number; h: number};

export type DetectedCrop = {
  bbox: PhotoBbox;
  confidence: number;
  suggested: boolean;
  thumb_data_url?: string;
  keep: boolean;
};

export type OcrWordBox = PhotoBbox & {text?: string};

/** One screenshot handed from the OCR panel to Create for upload:
 * the image file itself (so the backend can crop the photos out of
 * it), the words read on-device, and the review-grid choices.
 * acceptedCrops null = detection did not run/failed here, so the
 * backend auto-detects; [] = the user rejected every photo. */
export type ScreenshotSubmission = {
  file: File;
  text: string;
  boxes: OcrWordBox[];
  acceptedCrops: {bbox: PhotoBbox; confidence: number}[] | null;
};

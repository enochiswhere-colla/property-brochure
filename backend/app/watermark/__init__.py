"""Vendored watermark-removal engine (v1.3.0, copied from
~/workspace/watermark-remover/watermark_remover/).

Modules:
- autodetect: automatic logo/watermark detection (corner logos, badges,
  banners, diagonal/tiled text) -> confidence + regions + mask.
- core: auto_remove_watermark(image, prefer) -> (cleaned, info); Fast
  OpenCV inpainting, optional LaMa AI for hard cases.
- ai: optional LaMa (208 MB, Apache-2.0) + MI-GAN (28 MB, MIT) ONNX models,
  downloaded once on setup, SHA-256 verified (see THIRD_PARTY_LICENSES.md).
  AI cleaning auto-selects the engine per image. The app runs without
  them via the Fast path.
- brochure: rights gate + confidence policy helpers (ALLOWED_RIGHTS,
  threshold 0.65).

Imports are intentionally lazy: nothing here imports cv2/numpy at package
import time, so the backend still starts if the imaging stack is missing
(clean jobs then report a clear failure instead of crashing the app).
"""

__version__ = "1.3.0"
__all__ = ["__version__"]

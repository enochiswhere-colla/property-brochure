from __future__ import annotations

import hashlib
import os
import time as _time
import threading
import urllib.request
from pathlib import Path
from typing import Callable, Optional

import cv2
import numpy as np

# LaMa (big-lama) ONNX export by Carve. Apache-2.0.
# Input: image float32 [1,3,512,512] RGB 0..1, mask float32 [1,1,512,512] (1 = erase).
# Output: float32 [1,3,512,512] RGB 0..255.
MODEL_URL = "https://huggingface.co/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx"
MODEL_SHA256 = "1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6"
MODEL_SIZE = 208_044_816
MODEL_NAME = "lama_fp32.onnx"
MODEL_INPUT_SIZE = 512

# MI-GAN (Picsart AI Research, ICCV 2023) ONNX pipeline export by the
# authors (andraniksargsyan/migan, linked from the MI-GAN repo's
# "For Developers" section). MIT licence for code AND weights
# (LICENSE + LICENSE-WEIGHTS in Picsart-AI-Research/MI-GAN).
# Input: image uint8 [1,3,H,W] RGB, mask uint8 [1,1,H,W]
# (0 = erase/hole, 255 = keep -- opposite polarity to LaMa).
# Output: result uint8 [1,3,H,W], already composited at input size.
# The pipeline crops around the hole and runs the 512x512 Places2
# generator internally, so any crop size works.
MIGAN_MODEL_URL = (
    "https://huggingface.co/andraniksargsyan/migan/resolve/"
    "406830d0fa60666da0071c342ad2fbc8f30c5c64/migan_pipeline_v2.onnx"
)
MIGAN_MODEL_SHA256 = "6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b"
MIGAN_MODEL_SIZE = 28_079_181
MIGAN_MODEL_NAME = "migan_pipeline_v2.onnx"

# Auto-select candidate order (benchmark-informed; see
# tests/benchmark_engines.py + ENGINE-BENCHMARK.md evidence).
# "unblend+X" = alpha-deblend first (restores attenuated scene detail
# where the overlay model fits), then engine X fills only the pixels
# the deblend could not explain.
# Plain LaMa first (the production mask is already fringe-dilated;
# v6-mask LaMa + recomposite is the owner-approved v7 standard and
# the only full gate pass on Waleed's photo), lama-wide second
# (wins tight-mask white-on-white: ghost 0.013 vs 0.50 on his sample
# GT mask), unblend+lama third (best PSNR on synthetic centred
# logos), then MI-GAN (fast, 28 MB; wins low-resolution +
# portal-centre pack cases; ghost-fails white-on-white so never
# first there).
# Fast-first routing (owner speed requirement): MI-GAN / single-pass
# LaMa run in seconds on cropped regions and go first; the verify
# gate decides, tiled LaMa remains the escalation fallback.
# LaMa (tiled, then wide-mask = v7 standard) first for compact
# logos: MI-GAN ghost-fails white-on-white and lama-fast leaves a
# brighter fringe; both remain as later candidates. Scattered /
# frame-covering masks keep the fast LARGE_MASK_ORDER below.
AUTO_ORDER = ["lama", "lama-wide", "unblend+lama", "migan"]
# Large-area masks (tiled diagonal text covering the frame) make
# tiled LaMa cost 6 tiles x ~9s on a dual-core laptop. There the
# fast candidates go first and tiled LaMa remains the fallback
# when they fail the verify gate: measured on a2 (1024x768, GT
# mask) unblend+migan 3.2s/PSNR 28.6, lama-fast 9.0s/27.6,
# tiled lama 56.5s/35.3. Small/logo masks keep AUTO_ORDER, so
# the owner-approved wide-mask LaMa standard is untouched.
LARGE_MASK_ORDER = ["lama-fast", "unblend+migan", "migan"]
ENGINES = list(AUTO_ORDER) + ["lama-fast"]

Runner = Callable[[np.ndarray, np.ndarray], np.ndarray]


class AiUnavailable(RuntimeError):
    """Raised when AI mode cannot run yet (runtime or model missing)."""


def default_model_dir() -> Path:
    # Download/repair target only. Installed builds ship the models
    # inside the installer (bundled_model_dir) so no user download
    # step exists; this data-dir copy is the honest fallback.
    for key in ("BROCHURE_WM_MODEL_DIR", "WATERMARK_REMOVER_MODEL_DIR"):
        env = os.environ.get(key)
        if env:
            return Path(env)
    data_dir = os.environ.get("BROCHURE_DATA_DIR")
    if data_dir:
        return Path(data_dir) / "models"
    return Path(__file__).resolve().parents[2] / "data" / "models"


def bundled_model_dirs() -> list[Path]:
    """Folders where the installer preinstalled the AI models."""
    dirs: list[Path] = []
    for key in ("BROCHURE_BUNDLED_MODEL_DIR",):
        env = os.environ.get(key)
        if env:
            dirs.append(Path(env))
    res = os.environ.get("BROCHURE_RESOURCE_DIR")
    if res:
        dirs.append(Path(res) / "models")
    import sys
    exe_dir = Path(sys.executable).resolve().parent
    dirs += [exe_dir / "resources" / "models", exe_dir / "models",
             exe_dir.parent / "resources" / "models",
             exe_dir.parent / "models"]
    seen, out = set(), []
    for d in dirs:
        if str(d) not in seen:
            seen.add(str(d)); out.append(d)
    return out


def _resolve_model(name: str, size: int, sha256: str,
                   model_dir: str | Path | None = None) -> Path:
    """Bundled (preinstalled) model first, then data-dir copy.
    An explicit model_dir (tests) is honoured exactly."""
    if model_dir:
        return Path(model_dir) / name
    for d in bundled_model_dirs():
        cand = d / name
        if _file_is_valid(cand, size, sha256):
            return cand
    return default_model_dir() / name


def _is_bundled(path: Path) -> bool:
    return any(path.parent == d for d in bundled_model_dirs())


def model_path(model_dir: str | Path | None = None) -> Path:
    return _resolve_model(MODEL_NAME, MODEL_SIZE, MODEL_SHA256, model_dir)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


_valid_cache: dict[tuple[str, int, int], bool] = {}


def model_is_valid(path: Path) -> bool:
    """Size + SHA256 check, memoised on (path, size, mtime) so repeated
    status calls on slow PCs do not re-hash 208 MB every time."""
    if not path.exists():
        return False
    st = path.stat()
    if st.st_size != MODEL_SIZE:
        return False
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key not in _valid_cache:
        # Keep both models cached: clearing here re-hashed 208 MB
        # on every status call once MI-GAN was checked too.
        while len(_valid_cache) >= 8:
            _valid_cache.pop(next(iter(_valid_cache)))
        _valid_cache[key] = _sha256(path) == MODEL_SHA256
    return _valid_cache[key]


def runtime_available() -> bool:
    try:
        import onnxruntime  # noqa: F401

        return True
    except Exception:
        return False


def ai_status(model_dir: str | Path | None = None) -> dict:
    path = model_path(model_dir)
    present = path.exists()
    valid = False
    size = path.stat().st_size if present else 0
    # Full hash is a little slow on old PCs; model_is_valid memoises it.
    if present and size == MODEL_SIZE:
        valid = model_is_valid(path)
    return {
        "runtime_available": runtime_available(),
        "model_present": present,
        "model_valid": valid,
        "model_path": str(path),
        "model_size": size,
        "model_expected_size": MODEL_SIZE,
        "ready": runtime_available() and valid,
        "bundled": _is_bundled(path),
        "model_url": MODEL_URL,
    }


def ensure_model(
    model_dir: str | Path | None = None,
    download: bool = True,
    progress: Optional[Callable[[int, int], None]] = None,
) -> Path:
    """Return the LaMa model path, downloading and verifying it once if needed."""
    path = model_path(model_dir)
    if model_is_valid(path):
        return path
    if not download:
        raise AiUnavailable(
            "AI cleaning is included with the app but its model file is "
            "missing or damaged. Reinstall or repair the app; Fast "
            "cleaning works meanwhile."
        )
    path = (Path(model_dir) if model_dir else default_model_dir()) / MODEL_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".onnx.part")
    req = urllib.request.Request(MODEL_URL, headers={"User-Agent": "watermark-remover/1.1"})
    downloaded = 0
    with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as out:
        total = int(resp.headers.get("Content-Length") or MODEL_SIZE)
        while True:
            chunk = resp.read(1024 * 512)
            if not chunk:
                break
            out.write(chunk)
            downloaded += len(chunk)
            if progress:
                progress(downloaded, total)
    if tmp.stat().st_size != MODEL_SIZE or _sha256(tmp) != MODEL_SHA256:
        tmp.unlink(missing_ok=True)
        raise AiUnavailable("AI model download did not verify. Check the internet connection and try the download in Settings again.")
    tmp.replace(path)
    return path


def _file_is_valid(path: Path, size: int, sha256: str) -> bool:
    if not path.exists():
        return False
    st = path.stat()
    if st.st_size != size:
        return False
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key not in _valid_cache:
        while len(_valid_cache) >= 8:
            _valid_cache.pop(next(iter(_valid_cache)))
        _valid_cache[key] = _sha256(path) == sha256
    return _valid_cache[key]


def migan_model_path(model_dir: str | Path | None = None) -> Path:
    return _resolve_model(MIGAN_MODEL_NAME, MIGAN_MODEL_SIZE,
                          MIGAN_MODEL_SHA256, model_dir)


def migan_is_valid(path: Path) -> bool:
    return _file_is_valid(path, MIGAN_MODEL_SIZE, MIGAN_MODEL_SHA256)


def _download_verified(url: str, path: Path, size: int, sha256: str,
                       progress: Optional[Callable[[int, int], None]] = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".onnx.part")
    req = urllib.request.Request(url, headers={"User-Agent": "watermark-remover/1.4"})
    downloaded = 0
    with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as out:
        total = int(resp.headers.get("Content-Length") or size)
        while True:
            chunk = resp.read(1024 * 512)
            if not chunk:
                break
            out.write(chunk)
            downloaded += len(chunk)
            if progress:
                progress(downloaded, total)
    if tmp.stat().st_size != size or _sha256(tmp) != sha256:
        tmp.unlink(missing_ok=True)
        raise AiUnavailable("AI model download did not verify. Check internet and try again.")
    tmp.replace(path)
    return path


def ensure_migan_model(
    model_dir: str | Path | None = None,
    download: bool = True,
    progress: Optional[Callable[[int, int], None]] = None,
) -> Path:
    """Return the MI-GAN model path, downloading and verifying it once if needed."""
    path = migan_model_path(model_dir)
    if migan_is_valid(path):
        return path
    if not download:
        raise AiUnavailable(
            "AI cleaning is included with the app but its model file is "
            "missing or damaged. Reinstall or repair the app; Fast "
            "cleaning works meanwhile."
        )
    path = (Path(model_dir) if model_dir else default_model_dir()) / MIGAN_MODEL_NAME
    return _download_verified(MIGAN_MODEL_URL, path, MIGAN_MODEL_SIZE, MIGAN_MODEL_SHA256, progress)


def migan_status(model_dir: str | Path | None = None) -> dict:
    path = migan_model_path(model_dir)
    present = path.exists()
    size = path.stat().st_size if present else 0
    valid = migan_is_valid(path) if present and size == MIGAN_MODEL_SIZE else False
    return {
        "runtime_available": runtime_available(),
        "model_present": present,
        "model_valid": valid,
        "model_path": str(path),
        "model_size": size,
        "model_expected_size": MIGAN_MODEL_SIZE,
        "ready": runtime_available() and valid,
        "bundled": _is_bundled(path),
        "model_url": MIGAN_MODEL_URL,
    }


def engines_status(model_dir: str | Path | None = None) -> dict:
    """Per-engine readiness. ``ready`` = at least one AI engine can run."""
    lama = ai_status(model_dir)
    migan = migan_status(model_dir)
    return {
        "lama": lama,
        "migan": migan,
        "ready": bool(lama.get("ready") or migan.get("ready")),
        "bundled": bool(lama.get("bundled") and migan.get("bundled")),
        "runtime_available": runtime_available(),
    }


class LamaInpainter:
    """Lazy ONNX Runtime session for LaMa. One shared session per process."""

    _lock = threading.Lock()
    _instance: Optional["LamaInpainter"] = None

    def __init__(self, model_dir: str | Path | None = None, download: bool = True):
        try:
            import onnxruntime as ort
        except Exception as exc:
            raise AiUnavailable(
                "AI cleaning is included with the app but is not working "
                "in this copy. Close and reopen the app; if it still "
                "fails, reinstall it. Fast cleaning works meanwhile."
            ) from exc
        path = ensure_model(model_dir=model_dir, download=download)
        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        # Keep old dual-core laptops responsive; ONNX Runtime still parallelises inside ops.
        opts.intra_op_num_threads = max(1, min(2, (os.cpu_count() or 2)))  # 2-core target PC; more threads thrash
        opts.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])
        self.input_names = [i.name for i in self.session.get_inputs()]
        self.output_name = self.session.get_outputs()[0].name

    @classmethod
    def shared(cls, model_dir: str | Path | None = None, download: bool = True) -> "LamaInpainter":
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(model_dir=model_dir, download=download)
            return cls._instance

    def __call__(self, crop_bgr: np.ndarray, crop_mask: np.ndarray) -> np.ndarray:
        """Run LaMa on one square crop resized to 512x512. Returns BGR crop at original crop size."""
        h, w = crop_bgr.shape[:2]
        size = MODEL_INPUT_SIZE
        interp = cv2.INTER_AREA if max(h, w) > size else cv2.INTER_LINEAR
        img = cv2.resize(crop_bgr, (size, size), interpolation=interp)
        m = cv2.resize(crop_mask, (size, size), interpolation=cv2.INTER_NEAREST)
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        image_tensor = np.transpose(rgb, (2, 0, 1))[None, :, :, :]
        mask_tensor = (m.astype(np.float32) / 255.0)[None, None, :, :]
        feeds = {}
        # The Carve export names inputs image/mask; stay tolerant if a mirror renames them.
        if len(self.input_names) >= 2:
            feeds[self.input_names[0]] = image_tensor
            feeds[self.input_names[1]] = mask_tensor
        else:
            feeds[self.input_names[0]] = np.concatenate([image_tensor, mask_tensor], axis=1)
        out = self.session.run([self.output_name], feeds)[0][0]
        out_rgb = np.clip(out, 0, 255).astype(np.uint8)
        out_rgb = np.transpose(out_rgb, (1, 2, 0))
        out_bgr = cv2.cvtColor(out_rgb, cv2.COLOR_RGB2BGR)
        if (h, w) != (size, size):
            out_bgr = cv2.resize(out_bgr, (w, h), interpolation=cv2.INTER_LINEAR)
        return out_bgr


def _boxes_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int], gap: int) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return not (ax + aw + gap < bx or bx + bw + gap < ax or ay + ah + gap < by or by + bh + gap < ay)


def _merge_boxes(boxes: list[tuple[int, int, int, int]], gap: int) -> list[tuple[int, int, int, int]]:
    merged: list[tuple[int, int, int, int]] = []
    for box in boxes:
        x, y, w, h = box
        changed = True
        while changed:
            changed = False
            rest = []
            for other in merged:
                if _boxes_overlap((x, y, w, h), other, gap):
                    ox, oy, ow, oh = other
                    nx, ny = min(x, ox), min(y, oy)
                    x2, y2 = max(x + w, ox + ow), max(y + h, oy + oh)
                    x, y, w, h = nx, ny, x2 - nx, y2 - ny
                    changed = True
                else:
                    rest.append(other)
            merged = rest
        merged.append((x, y, w, h))
    return merged


def mask_regions(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Group nearby mask strokes into regions so LaMa gets useful local crops."""
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = [cv2.boundingRect(c) for c in contours if cv2.contourArea(c) > 0]
    if not boxes:
        return []
    h, w = mask.shape[:2]
    gap = max(24, int(min(h, w) * 0.06))
    return _merge_boxes(boxes, gap=gap)


def _square_crop_box(box: tuple[int, int, int, int], shape: tuple[int, int]) -> tuple[int, int, int, int]:
    h, w = shape
    x, y, bw, bh = box
    context = int(max(40, 0.32 * max(bw, bh)))
    side = int(max(bw, bh) + 2 * context)
    side = min(max(side, 224), max(h, w))
    cx, cy = x + bw // 2, y + bh // 2
    x0 = max(0, min(w - side, cx - side // 2)) if w >= side else 0
    y0 = max(0, min(h - side, cy - side // 2)) if h >= side else 0
    x1 = min(w, x0 + side)
    y1 = min(h, y0 + side)
    # If the image is smaller than the square on one side, keep the full extent there.
    return x0, y0, x1, y1


def _run_tiled(run: Runner, crop: np.ndarray, crop_mask: np.ndarray) -> np.ndarray:
    """Run LaMa on a crop, tiling at native resolution when the crop is
    large. Resizing a 1500px crop to LaMa's 512 input destroys texture;
    overlapping native-resolution tiles preserve it. Tiles blend by
    accumulated weight (feathered at overlaps)."""
    h, w = crop.shape[:2]
    size = MODEL_INPUT_SIZE
    if max(h, w) <= int(size * 1.25):
        return run(crop, crop_mask)
    stride = size - 64
    acc = np.zeros((h, w, 3), dtype=np.float32)
    wsum = np.zeros((h, w), dtype=np.float32)
    ys = list(range(0, max(1, h - size + 1), stride)) or [0]
    xs = list(range(0, max(1, w - size + 1), stride)) or [0]
    if ys[-1] != h - size and h > size:
        ys.append(h - size)
    if xs[-1] != w - size and w > size:
        xs.append(w - size)
    ramp = np.linspace(0.15, 1.0, 32, dtype=np.float32)
    for ty in ys:
        for tx in xs:
            th, tw = min(size, h - ty), min(size, w - tx)
            tile = crop[ty:ty + th, tx:tx + tw]
            tmask = crop_mask[ty:ty + th, tx:tx + tw]
            if not np.any(tmask):
                continue
            filled = run(tile, tmask)
            weight = np.ones((th, tw), dtype=np.float32)
            if tx > 0:
                weight[:, :32] *= ramp[None, :]
            if ty > 0:
                weight[:32, :] *= ramp[:, None]
            acc[ty:ty + th, tx:tx + tw] += filled.astype(np.float32) * weight[:, :, None]
            wsum[ty:ty + th, tx:tx + tw] += weight
    out = crop.copy()
    covered = wsum > 0
    out[covered] = np.clip(acc[covered] / wsum[covered][:, None], 0, 255).astype(np.uint8)
    return out


def _composite_masked(bgr: np.ndarray, canvas: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Composite canvas over bgr only where mask (plus a soft 1-2px seam) says."""
    mask_f = (mask.astype(np.float32) / 255.0)
    soft = cv2.GaussianBlur(mask_f, (0, 0), sigmaX=1.0)
    alpha = np.clip(soft * 1.6, 0.0, 1.0)
    alpha[mask > 0] = 1.0
    alpha3 = alpha[:, :, None]
    return (canvas.astype(np.float32) * alpha3 + bgr.astype(np.float32) * (1.0 - alpha3)).astype(np.uint8)


def _clean_with_runner(bgr: np.ndarray, mask: np.ndarray, run: Runner, tiled: bool) -> np.ndarray:
    """Per-region HD crop clean: crop each mask region with context, run
    the engine, composite back only the masked area (soft seam)."""
    if not np.any(mask):
        return bgr.copy()
    canvas = bgr.copy()
    regions = mask_regions(mask)
    if len(regions) > 3:
        # Many scattered components: per-region crops multiply
        # inference cost. One bbox crop around the whole mask is
        # a single inference at the same model resolution.
        ys, xs = np.where(mask > 0)
        regions = [(int(xs.min()), int(ys.min()),
                    int(xs.max() - xs.min() + 1),
                    int(ys.max() - ys.min() + 1))]
    if not regions:
        ys, xs = np.where(mask > 0)
        regions = [(int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))]
    for box in regions:
        x0, y0, x1, y1 = _square_crop_box(box, bgr.shape[:2])
        crop = bgr[y0:y1, x0:x1]
        crop_mask = mask[y0:y1, x0:x1]
        filled = _run_tiled(run, crop, crop_mask) if tiled else run(crop, crop_mask)
        canvas[y0:y1, x0:x1] = filled
    return _composite_masked(bgr, canvas, mask)


def remove_watermark_ai(
    bgr: np.ndarray,
    mask: np.ndarray,
    runner: Optional[Runner] = None,
    model_dir: str | Path | None = None,
    download: bool = True,
) -> np.ndarray:
    """
    AI-clean a BGR image with LaMa.

    The mask is split into nearby regions; each region is cropped with context,
    resized to LaMa's 512x512 input, filled, then composited back only where
    the mask (plus a soft 1-2 px seam) says to change pixels.
    """
    if not np.any(mask):
        return bgr.copy()
    run = runner or LamaInpainter.shared(model_dir=model_dir, download=download)
    return _clean_with_runner(bgr, mask, run, tiled=True)


class MiganInpainter:
    """Lazy ONNX Runtime session for MI-GAN pipeline. One shared session per process."""

    _lock = threading.Lock()
    _instance: Optional["MiganInpainter"] = None

    def __init__(self, model_dir: str | Path | None = None, download: bool = True,
                 progress: Optional[Callable[[int, int], None]] = None):
        try:
            import onnxruntime as ort
        except Exception as exc:
            raise AiUnavailable(
                "AI cleaning is included with the app but is not working in this copy. Reinstall it; Fast cleaning works meanwhile."
            ) from exc
        path = ensure_migan_model(model_dir=model_dir, download=download, progress=progress)
        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        opts.intra_op_num_threads = max(1, min(2, (os.cpu_count() or 2)))  # 2-core target PC; more threads thrash
        opts.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])
        self.input_names = [i.name for i in self.session.get_inputs()]
        self.output_name = self.session.get_outputs()[0].name

    @classmethod
    def shared(cls, model_dir: str | Path | None = None, download: bool = True,
               progress: Optional[Callable[[int, int], None]] = None) -> "MiganInpainter":
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(model_dir=model_dir, download=download, progress=progress)
            return cls._instance

    def __call__(self, crop_bgr: np.ndarray, crop_mask: np.ndarray) -> np.ndarray:
        """Run the MI-GAN pipeline on one crop at native size. The pipeline
        crops around the hole and resizes to 512 internally. Mask polarity
        is inverted vs LaMa: 0 = erase, 255 = keep. Returns BGR crop."""
        rgb = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB)
        keep = np.where(crop_mask > 0, 0, 255).astype(np.uint8)
        feeds = {}
        if len(self.input_names) >= 2:
            feeds[self.input_names[0]] = np.transpose(rgb, (2, 0, 1))[None, :, :, :]
            feeds[self.input_names[1]] = keep[None, None, :, :]
        out = self.session.run([self.output_name], feeds)[0][0]
        out_rgb = np.transpose(np.clip(out, 0, 255).astype(np.uint8), (1, 2, 0))
        return cv2.cvtColor(out_rgb, cv2.COLOR_RGB2BGR)


def remove_watermark_migan(
    bgr: np.ndarray,
    mask: np.ndarray,
    runner: Optional[Runner] = None,
    model_dir: str | Path | None = None,
    download: bool = True,
    progress: Optional[Callable[[int, int], None]] = None,
) -> np.ndarray:
    """AI-clean a BGR image with MI-GAN (HD crop per mask region, soft-seam composite)."""
    if not np.any(mask):
        return bgr.copy()
    run = runner or MiganInpainter.shared(model_dir=model_dir, download=download, progress=progress)
    return _clean_with_runner(bgr, mask, run, tiled=False)


def unblend_bump(bgr: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, dict]:
    """Alpha-deblend a translucent mark: I = B + a*(W-B) => B = (I-a*W)/(1-a).

    (a, W) are fitted against a Telea background estimate (autodetect's
    alpha-model fit on the mask band; whiteness-bump pixels seed the
    measurable zone). Pixels the model explains (residual < 15, alpha
    near the fitted a) are restored exactly -- scene detail under the
    mark survives; pixels with alpha ~ 0 keep their original values.
    Returns (image, info); info["residual_mask"] marks mask pixels the
    deblend could NOT explain (an inpainting engine should fill those).
    Honest limit: on its own this underperforms inpainting whenever the
    background estimate or alpha is off (white-on-white especially) --
    it is a pre-step for an engine, not a cleaner by itself.
    """
    info: dict = {"unblend_applied": False, "unblend_a": None, "unblend_frac": 0.0,
                  "residual_mask": mask.copy()}
    if not np.any(mask):
        return bgr.copy(), info
    try:
        from .autodetect import _alpha_estimate, _fit_alpha_model
    except Exception:
        return bgr.copy(), info
    sm = cv2.bilateralFilter(bgr, 9, 30, 6)
    dil = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)), iterations=1)
    bg0 = cv2.inpaint(sm, dil, 6, cv2.INPAINT_TELEA)
    eroded = cv2.erode(mask, np.ones((9, 9), np.uint8))
    band = cv2.bitwise_and(mask, cv2.bitwise_not(eroded))
    if int(np.count_nonzero(band)) < 200:
        band = mask
    fit = _fit_alpha_model(sm, bg0, band)
    a = W = None
    if fit is not None:
        band_sel = band > 0
        dev_rms = float(np.sqrt(np.mean((sm[band_sel].astype(np.float32) - bg0[band_sel].astype(np.float32)) ** 2)))
        if (0.07 <= float(fit["a"]) <= 0.86 and not (np.any(fit["W"] < -25) or np.any(fit["W"] > 280))
                and float(fit["resid"]) <= max(10.0, 0.40 * dev_rms)):
            a = float(fit["a"])
            W = fit["W"].astype(np.float32)
    if a is None:
        # Near-flat backgrounds make the band fit degenerate (W runs
        # away); the alpha-histogram peak still identifies the mark.
        try:
            from .core import _alpha_peak_fit

            peak = _alpha_peak_fit(sm, bg0, mask)
        except Exception:
            peak = None
        if peak is None:
            return bgr.copy(), info
        a, W = float(peak[0]), peak[1].astype(np.float32)
        if not (0.07 <= a <= 0.86):
            return bgr.copy(), info
    img_f = bgr.astype(np.float32)
    out = bgr.copy()
    bg_cur = bg0.astype(np.float32)
    zone = np.zeros(mask.shape, dtype=bool)
    keep = np.zeros(mask.shape, dtype=bool)
    for _pass in range(2):
        alpha_map, denom = _alpha_estimate(sm, bg_cur.astype(np.uint8), W)
        pred = bg_cur + np.clip(alpha_map, 0, 1)[..., None] * (W[None, None, :] - bg_cur)
        resid = np.max(np.abs(sm.astype(np.float32) - pred), axis=2)
        measurable = (mask > 0) & (denom > 500.0) & (resid < 15.0)
        zone = measurable & (np.abs(alpha_map - a) <= 0.18)
        keep = measurable & (alpha_map <= 0.05)
        if int(np.count_nonzero(zone)) < 100:
            return bgr.copy(), info
        alpha_use = np.clip(alpha_map, 0.03, 0.90)
        deblended = np.clip((img_f - alpha_use[..., None] * W[None, None, :]) / np.maximum(1.0 - alpha_use[..., None], 0.10), 0, 255)
        out = bgr.copy()
        out[zone] = deblended[zone].astype(np.uint8)
        bg_cur = bg0.astype(np.float32)
        bg_cur[zone] = deblended[zone]
        bg_cur[keep] = img_f[keep]
    residual = np.where((mask > 0) & ~zone & ~keep, 255, 0).astype(np.uint8)
    if np.any(residual):
        residual = cv2.dilate(residual, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)), iterations=1)
        residual = cv2.bitwise_and(residual, mask)
    info.update({"unblend_applied": True, "unblend_a": round(a, 3),
                 "unblend_frac": round(float(np.count_nonzero(zone)) / max(1, int(np.count_nonzero(mask))), 3),
                 "residual_mask": residual})
    return out, info


def run_engine(name: str, bgr: np.ndarray, mask: np.ndarray,
               runners: Optional[dict] = None,
               model_dir: str | Path | None = None,
               download: bool = True,
               progress: Optional[Callable[[int, int], None]] = None) -> tuple[np.ndarray, dict]:
    """Run one named engine candidate. Returns (cleaned, info).

    runners: optional {"lama": Runner, "migan": Runner} overrides (tests).
    """
    name = (name or "lama").lower()
    runners = runners or {}
    if name == "lama":
        return remove_watermark_ai(bgr, mask, runner=runners.get("lama"),
                                   model_dir=model_dir, download=download), {"engine": "lama"}
    if name == "lama-fast":
        # Single-pass LaMa per region crop (no native-resolution
        # tiling): one 512 inference instead of up to 6 tiles.
        # For frame-covering masks the texture loss is bounded
        # (a2 PSNR 27.6 vs 35.3 tiled) and the verify gate still
        # decides; tiled lama stays in the order as fallback.
        run = runners.get("lama") or LamaInpainter.shared(
            model_dir=model_dir, download=download)
        return _clean_with_runner(bgr, mask, run, tiled=False), {"engine": "lama-fast"}
    if name == "lama-wide":
        # Wide-mask single pass (v6 method): dilate by ~18% of the
        # smaller bbox side (5-25px) so the mark's soft fringe is
        # inside the fill; dark-detail recomposite restores details
        # the wider mask covers.
        ys, xs = np.where(mask > 0)
        bw, bh = int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)
        px = int(np.clip(round(0.18 * min(bw, bh)), 5, 25))
        wide = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * px + 1, 2 * px + 1)), iterations=1)
        return remove_watermark_ai(bgr, wide, runner=runners.get("lama"),
                                   model_dir=model_dir, download=download), {"engine": "lama-wide", "wide_px": px}
    if name == "migan":
        return remove_watermark_migan(bgr, mask, runner=runners.get("migan"),
                                      model_dir=model_dir, download=download, progress=progress), {"engine": "migan"}
    if name in {"unblend+lama", "unblend+migan", "unblend+lama-fast"}:
        base = name.split("+", 1)[1]
        ub, uinfo = unblend_bump(bgr, mask)
        residual = uinfo.get("residual_mask", mask)
        if not uinfo.get("unblend_applied") or not np.any(residual):
            cleaned, einfo = run_engine(base, ub if uinfo.get("unblend_applied") else bgr,
                                        residual if uinfo.get("unblend_applied") else mask,
                                        runners=runners, model_dir=model_dir,
                                        download=download, progress=progress)
            return cleaned, {"engine": name, **{k: v for k, v in uinfo.items() if k != "residual_mask"}, **einfo}
        cleaned, einfo = run_engine(base, ub, residual, runners=runners,
                                    model_dir=model_dir, download=download, progress=progress)
        return cleaned, {"engine": name, **{k: v for k, v in uinfo.items() if k != "residual_mask"}, **einfo}
    raise ValueError(f"Unknown engine: {name}")


def _dark_mask(bgr: np.ndarray, thresh: int = 140) -> np.ndarray:
    return (cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) < thresh).astype(np.uint8)


def dark_detail_recomposite(orig: np.ndarray, cleaned: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, dict]:
    """Restore compact original dark details after inpainting.

    A light semi-transparent mark barely changes compact dark details
    under it (door handles, sockets, fixtures), but inpainting often
    stubs or erases them. Restore the original pixels of compact dark
    components inside the mask zone (area 15-4000 px, bbox fill >= 0.25,
    <= 90 px -- not shadow/window structures), feathered.

    Light-mark guard: only applied when the mark reads light (median
    gray inside the mask >= ring median - 10, or the fitted overlay
    colour is bright); restoring dark components under a DARK mark
    would restore the mark itself.
    """
    info = {"recomposite_applied": False, "restored_components": 0, "restored_px": 0}
    if not np.any(mask):
        return cleaned, info
    gray = cv2.cvtColor(orig, cv2.COLOR_BGR2GRAY)
    ring = cv2.bitwise_and(
        cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25)), iterations=1),
        cv2.bitwise_not(mask))
    in_med = float(np.median(gray[mask > 0])) if np.any(mask) else 0.0
    ring_med = float(np.median(gray[ring > 0])) if int(np.count_nonzero(ring)) >= 50 else in_med
    if in_med < ring_med - 10.0:
        return cleaned, info  # dark mark: restoring dark pixels would restore the mark
    zone = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)), iterations=1)
    dark = _dark_mask(orig)
    n, lab, stats, cent = cv2.connectedComponentsWithStats(dark, connectivity=8)
    restore = np.zeros(mask.shape, np.uint8)
    kept = 0
    for i in range(1, n):
        x, y, w, h, area = [int(v) for v in stats[i]]
        cx, cy = cent[i]
        if zone[int(cy), int(cx)] == 0:
            continue
        fill = area / max(w * h, 1)
        if 15 <= area <= 4000 and fill >= 0.25 and w <= 90 and h <= 90:
            restore[lab == i] = 1
            kept += 1
    if kept == 0:
        return cleaned, info
    m = cv2.dilate(restore, np.ones((3, 3), np.uint8)).astype(np.float32)
    m = cv2.GaussianBlur(m, (0, 0), 0.8)
    m3 = m[:, :, None]
    out = (orig.astype(np.float32) * m3 + cleaned.astype(np.float32) * (1 - m3)).astype(np.uint8)
    info.update({"recomposite_applied": True, "restored_components": kept,
                 "restored_px": int(np.count_nonzero(restore))})
    return out, info


_VERIFY_CACHE: dict = {}


def _verify_key(orig: np.ndarray, mask: np.ndarray):
    import hashlib
    return (hashlib.blake2b(orig.tobytes(), digest_size=12).digest(),
            hashlib.blake2b(mask.tobytes(), digest_size=12).digest())


def damage_metrics(orig: np.ndarray, cleaned: np.ndarray, mask: np.ndarray) -> dict:
    """Invented/lost dark-detail counts inside the mask zone.

    invented_dark: candidate dark pixels with no original-dark support
    within 2 px (an inpainted pipe/handle that was never there).
    lost_dark / lost_frac: original dark pixels inside the zone with
    no candidate-dark support within 2 px (erased handle/fixtures).
    Reference separation on Waleed's photo: good clean invented=65,
    damaging automated cleans invented=2,359 / 3,985.
    """
    dc = _dark_mask(cleaned)
    dc_d = cv2.dilate(dc, np.ones((5, 5), np.uint8))
    # Original-side quantities are candidate-independent; cache
    # them (unblend_bump inside was rerun per engine candidate).
    _key = ("dmg",) + _verify_key(orig, mask)
    _hit = _VERIFY_CACHE.get(_key)
    if _hit is not None:
        (zone, do, do_d, support, orig_dark_zone, light_mark,
         invented_limit) = _hit
        invented_deblend = int(((dc == 1) & (support == 0) & zone).sum())
        invented = int(((dc == 1) & (do_d == 0) & zone).sum())
        lost = int(((do == 1) & (dc_d == 0) & zone).sum())
        lost_frac = lost / max(1, orig_dark_zone)
        damage_ok = invented <= invented_limit and (not light_mark or lost_frac <= 0.20)
        return {"invented_dark": invented, "invented_dark_deblend": invented_deblend, "lost_dark": lost,
                "lost_frac": round(lost_frac, 4), "light_mark": bool(light_mark),
                "orig_dark_zone": orig_dark_zone, "invented_limit": invented_limit,
                "damage_ok": bool(damage_ok)}
    zone = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25)), iterations=1) > 0
    do = _dark_mask(orig)
    do_d = cv2.dilate(do, np.ones((5, 5), np.uint8))
    # Deblend-aware invented count: dark scene legitimately restored
    # from under a light overlay (windows under a white logo) is not
    # invented. A candidate dark pixel is explainable when the
    # alpha-deblended original is dark-ish there too.
    support = do_d
    unblend_ok = False
    try:
        ub, uinfo = unblend_bump(orig, mask)
        if uinfo.get("unblend_applied"):
            support = cv2.bitwise_or(support, cv2.dilate(_dark_mask(ub, thresh=170), np.ones((5, 5), np.uint8)))
            unblend_ok = True
    except Exception:
        pass
    if not unblend_ok:
        # Fallback support: a light overlay over dark scene leaves the
        # original darkish (gray < 190); restored dark there is
        # explainable. An invented dark shape on a bright wall
        # (orig gray ~230) still counts as invented.
        support = cv2.bitwise_or(support, cv2.dilate(_dark_mask(orig, thresh=190), np.ones((5, 5), np.uint8)))
    invented_deblend = int(((dc == 1) & (support == 0) & zone).sum())
    # Gate uses the RAW count (original-dark support only): deblend
    # support can explain away a genuinely invented shape when alpha
    # is underestimated (the automated pipe on Waleed's photo scored
    # 2 deblend-aware vs 182 raw; the good v6 clean scores 65-84 raw).
    # Raw false-fails legitimately restored dark scene on some
    # synthetics -- the safe direction (needs-review, never false-clean).
    invented = int(((dc == 1) & (do_d == 0) & zone).sum())
    orig_dark_zone = int(((do == 1) & zone).sum())
    lost = int(((do == 1) & (dc_d == 0) & zone).sum())
    mask_px = int(np.count_nonzero(mask))
    invented_limit = int(max(120, 0.008 * mask_px))
    # Lost-detail gate abstains for dark marks: original dark pixels
    # inside the mask are then the mark itself, not scene detail.
    gray = cv2.cvtColor(orig, cv2.COLOR_BGR2GRAY)
    ring = cv2.bitwise_and(
        cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25)), iterations=1),
        cv2.bitwise_not(mask))
    in_med = float(np.median(gray[mask > 0])) if np.any(mask) else 0.0
    ring_med = float(np.median(gray[ring > 0])) if int(np.count_nonzero(ring)) >= 50 else in_med
    light_mark = in_med >= ring_med - 10.0
    lost_frac = lost / max(1, orig_dark_zone)
    damage_ok = invented <= invented_limit and (not light_mark or lost_frac <= 0.20)
    if len(_VERIFY_CACHE) > 8:
        _VERIFY_CACHE.clear()
    _VERIFY_CACHE[_key] = (zone, do, do_d, support, orig_dark_zone,
                           light_mark, invented_limit)
    return {"invented_dark": invented, "invented_dark_deblend": invented_deblend, "lost_dark": lost,
            "lost_frac": round(lost_frac, 4), "light_mark": bool(light_mark),
            "orig_dark_zone": orig_dark_zone, "invented_limit": invented_limit,
            "damage_ok": bool(damage_ok)}


def _bump_map(bgr: np.ndarray) -> np.ndarray:
    h, w = bgr.shape[:2]
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    white = np.clip(hsv[:, :, 2].astype(np.float32) - hsv[:, :, 1].astype(np.float32), 0, 255)
    # Wide-sigma blur at quarter resolution: the surround estimate
    # is low-frequency; full-res sigma~96 blur cost seconds per
    # verify candidate.
    small = cv2.resize(white, None, fx=0.25, fy=0.25,
                       interpolation=cv2.INTER_AREA)
    blur_small = cv2.GaussianBlur(
        small, (0, 0), sigmaX=max(2.0, min(h, w) / 32.0))
    blur = cv2.resize(blur_small, (w, h), interpolation=cv2.INTER_LINEAR)
    return white - blur


def ghost_check(orig: np.ndarray, cleaned: np.ndarray, mask: np.ndarray) -> dict:
    """Contrast-stretch ghost check (component-based, mirroring the
    production verify loop): a surviving overlay silhouette still
    forms a whiteness-bump COMPONENT near the mask whose bump retains
    >= 40% of the original strength. Scene bump (a bright wall region
    inside the mask) does not form such a component in the cleaned
    image once the mark is gone, so flat synthetic scenes do not
    false-fire the way a raw mask-interior bump average does.
    ghost_frac = retained bump-component pixels / original
    bump-component pixels in the mask zone (0 when none existed)."""
    if not np.any(mask):
        return {"ghost_ok": True, "ghost_frac": 0.0, "ghost_mean_bump": 0.0}
    try:
        from .core import bump_suspect
    except Exception:
        bump_suspect = None
    zone = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 21)), iterations=1)
    _key = ("ghost",) + _verify_key(orig, mask)
    _hit = _VERIFY_CACHE.get(_key)
    if _hit is not None:
        b0, before_comp = _hit
    else:
        b0 = _bump_map(orig)
        if bump_suspect is not None:
            before_comp = cv2.bitwise_and(bump_suspect(orig), zone)
        else:
            before_comp = np.where((b0 > 12) & (zone > 0), 255, 0).astype(np.uint8)
        if len(_VERIFY_CACHE) > 8:
            _VERIFY_CACHE.clear()
        _VERIFY_CACHE[_key] = (b0, before_comp)
    b1 = _bump_map(cleaned)
    if bump_suspect is not None:
        after_comp = cv2.bitwise_and(bump_suspect(cleaned), zone)
    else:
        after_comp = np.where((b1 > 12) & (zone > 0), 255, 0).astype(np.uint8)
    keep = np.where((b1 > 12) & (b0 > 12) & (b1 >= 0.4 * b0), 255, 0).astype(np.uint8)
    retained = cv2.bitwise_and(after_comp, keep)
    before_px = int(np.count_nonzero(before_comp))
    if before_px < 200:
        # No bump-component evidence in the original (scene bump and
        # mark bump confounded, e.g. flat synthetic exteriors): the
        # ghost check abstains rather than false-firing; remnant +
        # damage gates still apply.
        inner = cv2.erode(mask, np.ones((9, 9), np.uint8))
        if int(np.count_nonzero(inner)) < 100:
            inner = mask
        return {"ghost_ok": True, "ghost_frac": 0.0, "ghost_abstain": True,
                "ghost_mean_bump": round(float(np.mean(b1[inner > 0])), 2),
                "ghost_before_px": before_px}
    ghost_frac = float(np.count_nonzero(retained)) / max(1, before_px)
    inner = cv2.erode(mask, np.ones((9, 9), np.uint8))
    if int(np.count_nonzero(inner)) < 100:
        inner = mask
    return {"ghost_ok": bool(ghost_frac <= 0.10), "ghost_frac": round(ghost_frac, 4),
            "ghost_mean_bump": round(float(np.mean(b1[inner > 0])), 2),
            "ghost_before_px": before_px}



def tone_patch_metrics(cleaned: np.ndarray, mask: np.ndarray) -> dict:
    """Inside-vs-ring tone comparison: a fill that is much brighter/darker
    or much flatter than its surroundings reads as a visible patch even
    when no watermark remnant survives."""
    if not np.any(mask):
        return {"tone_ok": True, "delta_mean": 0.0, "std_ratio": 1.0, "ring_std": 0.0}
    inner = cv2.erode(mask, np.ones((9, 9), np.uint8))
    if int(np.count_nonzero(inner)) < 100:
        inner = mask
    ring = cv2.bitwise_and(
        cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25)), iterations=1),
        cv2.bitwise_not(cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)), iterations=1)))
    if int(np.count_nonzero(ring)) < 100:
        return {"tone_ok": True, "delta_mean": 0.0, "std_ratio": 1.0, "ring_std": 0.0}
    mean_in, stdv_in = cv2.meanStdDev(cleaned, mask=inner)
    mean_ring, stdv_ring = cv2.meanStdDev(cleaned, mask=ring)
    delta_mean = float(np.mean(np.abs(mean_in.reshape(3) - mean_ring.reshape(3))))
    std_in = float(np.mean(stdv_in.reshape(3)))
    std_ring = float(np.mean(stdv_ring.reshape(3)))
    std_ratio = std_in / max(1.0, std_ring)
    # A patch: mean tone off by >14 gray levels, or fill far flatter
    # than a textured surround (std ratio < 0.35 with real texture).
    tone_ok = delta_mean <= 14.0 and not (std_ring > 12.0 and std_ratio < 0.35)
    return {"tone_ok": bool(tone_ok), "delta_mean": round(delta_mean, 2),
            "std_ratio": round(float(std_ratio), 3), "ring_std": round(std_ring, 2),
            "std_in": round(std_in, 2)}


def _bump_remnant(cleaned: np.ndarray, mask: np.ndarray) -> float:
    """Whiteness-bump remnant inside the mask zone (0..1-ish): a ghost
    overlay still raises local whiteness above its wide-blur surround."""
    if not np.any(mask):
        return 0.0
    bump = _bump_map(cleaned)
    inner = cv2.erode(mask, np.ones((9, 9), np.uint8))
    if int(np.count_nonzero(inner)) < 100:
        inner = mask
    return float(np.clip(np.mean(bump[inner > 0]) / 20.0, 0.0, 1.0))


def default_verify(cleaned: np.ndarray, mask: np.ndarray,
                   orig: Optional[np.ndarray] = None) -> tuple[bool, float, dict]:
    """Pass = no bump remnant (<=0.25) AND no tone patch AND (when orig
    is given) ghost check + damage gate pass. Metrics alone never pass
    a photo: a clean can score remnant-clean while inventing a pipe or
    erasing a handle, so ghost/damage are hard gates. Score: lower better."""
    remnant = _bump_remnant(cleaned, mask)
    tone = tone_patch_metrics(cleaned, mask)
    passed = remnant <= 0.25 and tone["tone_ok"]
    score = remnant + (0.0 if tone["tone_ok"] else 0.5) + min(0.5, tone["delta_mean"] / 40.0)
    info: dict = {"remnant": round(remnant, 3), **tone}
    if orig is not None:
        ghost = ghost_check(orig, cleaned, mask)
        dmg = damage_metrics(orig, cleaned, mask)
        passed = passed and ghost["ghost_ok"] and dmg["damage_ok"]
        score += (0.0 if ghost["ghost_ok"] else 0.5) + (0.0 if dmg["damage_ok"] else 0.5)
        import math as _math
        score += min(0.5, _math.log1p(dmg["invented_dark"]) / 20.0)
        info.update(ghost)
        info.update(dmg)
    return passed, round(float(score), 3), info


def clean_best(bgr: np.ndarray, mask: np.ndarray,
               verify_fn: Optional[Callable[[np.ndarray], tuple]] = None,
               order: Optional[list] = None,
               runners: Optional[dict] = None,
               model_dir: str | Path | None = None,
               download: bool = True,
               progress: Optional[Callable[[int, int], None]] = None) -> tuple[np.ndarray, dict]:
    """Auto-select: try engine candidates in order; the first whose result
    passes verify (no remnant + no tone patch) wins. If none passes, the
    best-scoring result is returned with honest low confidence.

    verify_fn(cleaned) -> (passed: bool, score: float, info: dict);
    defaults to default_verify against this mask. Engines whose model
    cannot be obtained are skipped and recorded, never silently faked.
    Returns (cleaned, info) with info["attempts"] per candidate.
    """
    if not np.any(mask):
        return bgr.copy(), {"engine": "none", "attempts": [], "confidence": 1.0, "verified": True}
    if order:
        candidates = list(order)
    else:
        # Estimate tiled-LaMa cost: region crops larger than
        # 1.25x the model input tile at stride 448. Frame-
        # covering masks (>=3 tiles) try fast engines first. A
        # SCATTERED mask (tiled text: many components, low bbox
        # fill) caps at the fast three: the verify gates are
        # silhouette-shaped and fail every engine alike there
        # (a2: PSNR 31 yet remnant/tone/ghost/damage all fail),
        # so tiled-LaMa candidates only burn ~60s each before
        # the same honest low-confidence verdict. A COMPACT
        # large mask (centred logo) keeps AUTO_ORDER.
        _tiles = 0
        for _box in mask_regions(mask):
            _x0, _y0, _x1, _y1 = _square_crop_box(_box, bgr.shape[:2])
            _cw, _ch = _x1 - _x0, _y1 - _y0
            if max(_cw, _ch) <= int(MODEL_INPUT_SIZE * 1.25):
                _tiles += 1
            else:
                _tiles += (max(1, int(np.ceil((_cw - 64) / 448.0)))
                           * max(1, int(np.ceil((_ch - 64) / 448.0))))
        _scattered = False
        if _tiles >= 3:
            _n, _lab, _stats, _c = cv2.connectedComponentsWithStats(
                (mask > 0).astype(np.uint8), 8)
            _ys, _xs = np.nonzero(mask)
            _bbox = max(1, (int(_xs.max()) - int(_xs.min()) + 1)
                        * (int(_ys.max()) - int(_ys.min()) + 1))
            _fill = float(np.count_nonzero(mask)) / _bbox
            _scattered = (_n - 1) >= 8 or _fill < 0.35
        candidates = list(LARGE_MASK_ORDER if _scattered else AUTO_ORDER)
        # Large compact mask (centred logo): keep the full
        # LaMa-first order. Truncating to fast engines removed
        # the owner-approved wide-mask LaMa exactly on the large
        # white-on-white logos that need it (v3.2 regression).
    verify = verify_fn or (lambda c: default_verify(c, mask, orig=bgr))
    attempts: list[dict] = []
    best: Optional[tuple[float, np.ndarray, str]] = None
    # No coverage truncation: removing tiled/wide LaMa on large
    # masks left only engines that ghost-fail hard logos. The
    # score-based stopping below bounds the work instead.
    for name in candidates:
        # No wall-clock budget: engine choice must not depend on
        # VM load (Track N reproducibility). The candidate list is
        # short and score-based stopping below bounds the work.
        if best is not None and len(attempts) >= 2 and (best[0] <= 0.35 or best[0] >= 0.70):
            break  # two engines agree (good fill or damage-gate fail that
            # escalation cannot fix); stop (Track L)
        _t0 = _time.time()
        try:
            cleaned, einfo = run_engine(name, bgr, mask, runners=runners,
                                        model_dir=model_dir, download=download, progress=progress)
        except Exception as exc:
            # One engine crashing (ONNX session/shape error) must
            # not kill the whole clean: record it and try the next
            # candidate; AiUnavailable for all is raised below.
            attempts.append({"engine": name, "passed": False, "score": None, "unavailable": str(exc)})
            continue
        cleaned, rinfo = dark_detail_recomposite(bgr, cleaned, mask)
        passed, score, vinfo = verify(cleaned)
        vinfo = {**rinfo, **vinfo}
        if os.environ.get("WM_SDBG"):
            print(f"CLEANBEST {name} {_time.time()-_t0:.1f}s passed={passed} score={score:.3f}", flush=True)
        attempts.append({"engine": name, "passed": bool(passed), "score": float(score),
                         **{k: v for k, v in einfo.items() if k != "engine"}, **vinfo})
        # Tie-break by order: gate scores on scattered masks are
        # near-identical across engines (a2 spread 0.006) while
        # ghost removal differs hugely (masked PSNR 25.0 lama-fast
        # vs 20.9 unblend+migan); a later engine must win clearly.
        if best is None or float(score) < best[0] - 0.05:
            best = (float(score), cleaned, name)
        if passed:
            return cleaned, {"engine": name, "attempts": attempts,
                             "confidence": 0.85, "verified": True}
    if best is None:
        raise AiUnavailable("No AI engine is available in this copy of the app. Repair/reinstall it, or use Fast cleaning.")
    score, cleaned, name = best
    return cleaned, {"engine": name, "attempts": attempts,
                     "confidence": round(max(0.30, 0.60 - 0.25 * min(1.0, score)), 3),
                     "verified": False}

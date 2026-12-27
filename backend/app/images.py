import io, math, os, uuid
from pathlib import Path
from PIL import Image, ImageOps, ImageFilter
from . import config

Image.MAX_IMAGE_PIXELS = 60_000_000  # decompression-bomb guard
ALLOWED = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "BMP": ".bmp", "GIF": ".gif"}

def phash(img: Image.Image) -> str:
    try:
        import imagehash
        return str(imagehash.phash(img))
    except Exception:
        small = img.convert("L").resize((32, 32)).filter(ImageFilter.GaussianBlur(1))
        px = list(small.resize((8, 8)).tobytes()); avg = sum(px) / len(px)
        bits = "".join("1" if p > avg else "0" for p in px)
        return f"{int(bits, 2):016x}"

def phash_distance(a: str, b: str) -> int:
    try: return bin(int(a, 16) ^ int(b, 16)).count("1")
    except Exception: return 999

def blur_score(img: Image.Image) -> float:
    """Variance of Laplacian approximation via edge filter."""
    g = img.convert("L").resize((min(img.width, 400), max(1, int(img.height * min(img.width, 400) / max(img.width, 1)))))
    edges = g.filter(ImageFilter.FIND_EDGES)
    px = list(edges.tobytes()); mean = sum(px) / len(px)
    return sum((p - mean) ** 2 for p in px) / len(px)

def process_image(data: bytes, dest_dir: Path, stem: str) -> dict:
    if len(data) > config.MAX_IMAGE_BYTES:
        raise ValueError(f"Image is larger than {config.MAX_IMAGE_BYTES // (1024*1024)} MB. Please upload a smaller photo.")
    try:
        img = Image.open(io.BytesIO(data)); img.verify()
        img = Image.open(io.BytesIO(data))
    except Exception:
        raise ValueError("That file is not a readable image (JPEG, PNG, WebP, BMP or GIF).")
    if img.format not in ALLOWED:
        raise ValueError(f"Image type '{img.format}' is not supported. Use JPEG, PNG or WebP.")
    if img.width * img.height > Image.MAX_IMAGE_PIXELS:
        raise ValueError("Image dimensions are too large to process safely.")
    dest_dir.mkdir(parents=True, exist_ok=True)
    ext = ALLOWED[img.format]
    orig_path = dest_dir / f"{stem}-original{ext}"
    img = ImageOps.exif_transpose(img)  # honour EXIF rotation
    # Stored original is re-encoded without EXIF so GPS/camera metadata
    # never rides along into exports or shared files.
    _orig = img.convert("RGB") if ext == ".jpg" else img
    if ext == ".jpg":
        _orig.save(orig_path, "JPEG", quality=88, optimize=True)
    else:
        _orig.save(orig_path)
    # Re-save without EXIF => GPS/camera metadata stripped from working copies/exports.
    # Transparency composites onto white: a bare convert("RGB") drops the
    # alpha channel, turning transparent pixels black (palette PNG) or
    # leaking their hidden RGB colour (RGBA) into the brochure photo.
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        work = Image.new("RGB", rgba.size, (255, 255, 255))
        work.paste(rgba, mask=rgba.split()[3])
    else:
        work = img.convert("RGB")
    warnings = []
    if work.width < 800 or work.height < 600:
        warnings.append(f"Low resolution ({work.width}×{work.height}); may look soft in print.")
    sharpness = blur_score(work)
    if sharpness < 60:
        warnings.append("Photo may be blurry (low edge detail).")
    # Watermark FYI heuristic: edge-dense corners can indicate overlay text.
    # The auto-clean check runs separately and removes logos only with
    # confirmed reuse rights.
    try:
        corner = work.crop((int(work.width*0.7), int(work.height*0.85), work.width, work.height))
        if corner.width > 40 and blur_score(corner) > 900:
            warnings.append("Possible watermark/text overlay in a corner — photo cleaning will check "
                            "it automatically; make sure you have rights to use this photo.")
    except Exception: pass
    optimized = work.copy()
    optimized.thumbnail((2400, 2400))
    opt_path = dest_dir / f"{stem}.jpg"
    optimized.save(opt_path, "JPEG", quality=88, optimize=True)
    thumb = work.copy(); thumb.thumbnail((480, 480))
    thumb_path = dest_dir / f"{stem}-thumb.jpg"
    thumb.save(thumb_path, "JPEG", quality=80)
    return {"original": orig_path, "optimized": opt_path, "thumb": thumb_path,
            "width": work.width, "height": work.height, "bytes": opt_path.stat().st_size,
            "warnings": warnings, "phash": phash(work),
            "blur_score": sharpness,
            "mean_color": [round(c, 1) for c in
                           work.resize((1, 1)).getpixel((0, 0))]}

def atomic_save_jpeg(img: Image.Image, dest: Path, quality: int = 90) -> Path:
    """JPEG via unique temp + os.replace: readers never see a
    half-written photo during a transform/clean race."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.tmp")
    try:
        img.save(tmp, "JPEG", quality=quality)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest

def make_thumb(src: Path, dest: Path) -> Path:
    img = Image.open(src).convert("RGB")
    img.thumbnail((480, 480))
    return atomic_save_jpeg(img, dest, quality=80)

def _crop_number(crop: dict, key: str, default: float) -> float:
    v = crop.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)) \
            or not math.isfinite(v):
        raise ValueError(f"Crop '{key}' must be a number.")
    return float(v)

def transform_image(src: Path, dest: Path, rotate: int = 0, crop: dict | None = None) -> tuple[int, int]:
    if isinstance(rotate, bool) or rotate not in (0, 90, 180, 270):
        raise ValueError("Rotate must be 0, 90, 180 or 270 degrees.")
    if crop is not None and not isinstance(crop, dict):
        raise ValueError("Crop must be an object with x, y, w and h numbers.")
    img = Image.open(src).convert("RGB")
    if crop:
        x = _crop_number(crop, "x", 0); y = _crop_number(crop, "y", 0)
        w = _crop_number(crop, "w", img.width)
        h = _crop_number(crop, "h", img.height)
        if x < 0 or y < 0 or w <= 0 or h <= 0:
            raise ValueError("Crop x/y must not be negative and w/h must be positive.")
        x, y, w, h = int(x), int(y), int(w), int(h)
        x = max(0, min(x, img.width - 1)); y = max(0, min(y, img.height - 1))
        w = max(10, min(w, img.width - x)); h = max(10, min(h, img.height - y))
        img = img.crop((x, y, x + w, y + h))
    if rotate:
        img = img.rotate(-int(rotate), expand=True)
    atomic_save_jpeg(img, dest, quality=90)
    return img.width, img.height

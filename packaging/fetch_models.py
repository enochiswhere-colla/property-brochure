"""Fetch watermark AI models at BUILD time so the installer ships
them preinstalled -- the user never downloads anything.

Models (free licences, never committed to git):
- LaMa ONNX (Apache-2.0) 208,044,816 bytes
- MI-GAN pipeline ONNX (MIT code+weights) 28,079,181 bytes
Both SHA-256 verified; a mismatch fails the build loudly.
Usage: python packaging/fetch_models.py [--out DIR] (default packaging/models)
"""
import argparse, hashlib, sys, urllib.request
from pathlib import Path

MODELS = [
    ("lama_fp32.onnx",
     "https://huggingface.co/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx",
     208_044_816,
     "1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6"),
    ("migan_pipeline_v2.onnx",
     "https://huggingface.co/andraniksargsyan/migan/resolve/"
     "406830d0fa60666da0071c342ad2fbc8f30c5c64/migan_pipeline_v2.onnx",
     28_079_181,
     "6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b"),
]

def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def valid(p: Path, size: int, digest: str) -> bool:
    return p.exists() and p.stat().st_size == size and sha256(p) == digest

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).parent / "models"))
    args = ap.parse_args()
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    for name, url, size, digest in MODELS:
        dest = out / name
        if valid(dest, size, digest):
            print(f"cached OK {name} ({size/1e6:.0f} MB)"); continue
        tmp = dest.with_suffix(".onnx.part")
        # A dropped connection mid-208 MB must not fail the whole
        # installer build on the first try; retry, and never leave
        # a partial .part behind to poison the CI cache.
        for attempt in range(1, 4):
            print(f"downloading {name} ({size/1e6:.0f} MB) from {url} "
                  f"(attempt {attempt}/3)")
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "brochure-build/1.0"})
                with urllib.request.urlopen(req, timeout=300) as r, \
                        tmp.open("wb") as f:
                    while chunk := r.read(1024 * 512):
                        f.write(chunk)
            except Exception as exc:
                tmp.unlink(missing_ok=True)
                print(f"WARN: {name} download attempt {attempt} "
                      f"failed: {exc}", file=sys.stderr)
                continue
            if valid(tmp, size, digest):
                break
            tmp.unlink(missing_ok=True)
            print(f"WARN: {name} attempt {attempt} failed "
                  "size/SHA-256 verification", file=sys.stderr)
        else:
            print(f"ERROR: {name} could not be fetched and verified",
                  file=sys.stderr)
            return 1
        tmp.replace(dest)
        print(f"verified {name}")
    total = sum((out / n).stat().st_size for n, *_ in MODELS)
    print(f"Models ready in {out}: {total/1e6:.0f} MB total")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

"""v3.3 watermark regression tests.

Owner sample (white-on-white centre logo) judged still visible in
v3.2, plus the five-case ground-truth hunt (1 false-clean). Root
causes fixed: plate-skip counting plain logo regions, deblend
copying original pixels / mis-seeded fit / pre-empting AI,
suspect mask seeding onto bright scene, mask pruning vetoing
confident detection, ghost-gate zone mismatch, engine truncation
removing wide-mask LaMa, AI setup downloading only LaMa.
"""
import io

import numpy as np
import pytest


def _decode(data):
    import cv2
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


def test_corner_and_banner_plates_still_detected():
    from test_watermark_integration import banner_bytes, corner_logo_bytes
    from app.watermark.autodetect import detect_watermark_mask
    for data in (corner_logo_bytes(), banner_bytes()):
        det = detect_watermark_mask(_decode(data))
        assert det.detected
        assert any(r.fill_box for r in det.regions), det.regions


def test_diagonal_text_detected():
    from test_watermark_integration import diagonal_bytes
    from app.watermark.autodetect import detect_watermark_mask
    det = detect_watermark_mask(_decode(diagonal_bytes()))
    assert det.detected
    assert any(r.kind == "text" for r in det.regions), det.regions


def test_clean_scene_not_detected():
    from test_watermark_integration import clean_bytes
    from app.watermark.autodetect import detect_watermark_mask
    det = detect_watermark_mask(_decode(clean_bytes()))
    assert not det.detected, det.regions


def test_ai_engine_order_lama_first_no_truncation():
    from app.watermark import ai
    assert ai.AUTO_ORDER[0] == "lama"
    assert "lama-wide" in ai.AUTO_ORDER
    # MI-GAN ghost-fails white-on-white: never first for logos.
    assert ai.AUTO_ORDER.index("migan") > ai.AUTO_ORDER.index("lama-wide")


def test_deblend_seed_and_fallback_never_original():
    """Seeded deblend uses the refine fit; excluded pixels keep the
    (Telea) fallback, never the original watermark pixels."""
    import cv2
    from app.watermark.core import _deblend_fill
    rng = np.random.default_rng(7)
    bg = np.full((200, 300, 3), 120, np.uint8)
    bg[::7] = 90
    mask = np.zeros((200, 300), np.uint8)
    cv2.rectangle(mask, (80, 50), (220, 150), 255, -1)
    img = bg.copy()
    a, W = 0.32, np.array([255.0, 255.0, 255.0])
    img[mask > 0] = np.clip(
        bg[mask > 0] * (1 - a) + W * a, 0, 255).astype(np.uint8)
    fallback = np.full_like(img, 60)
    out, info = _deblend_fill(img, mask, fallback,
                              seed_a=a, seed_W=W)
    assert info["deblend_applied"]
    assert info["deblend_a"] == pytest.approx(a, abs=0.01)
    # Deblended interior is back near the true background.
    assert abs(int(out[100, 150, 0]) - 120) <= 12


def test_ai_setup_downloads_both_models(monkeypatch):
    from app import watermark_service as wm
    from app.watermark import ai as wm_ai
    calls = []
    monkeypatch.setattr(wm_ai, "ensure_model",
                        lambda download=True, progress=None:
                        calls.append("lama"))
    monkeypatch.setattr(wm_ai, "ensure_migan_model",
                        lambda download=True, progress=None:
                        calls.append("migan"))
    monkeypatch.setattr(wm_ai, "ai_status",
                        lambda: {"ready": True, "runtime_available": True})
    monkeypatch.setattr(wm_ai, "migan_status",
                        lambda: {"ready": True})

    class _Db:
        def commit(self):
            pass

    class _Job:
        progress = 0
        message = ""
        status = ""
        error = ""
        result = None
        fix = ""

    job = _Job()
    wm.run_ai_setup_job(_Db(), job)
    assert calls == ["lama", "migan"]
    assert job.status == "done"
    assert job.result["migan_ready"] is True


def test_model_ready_requires_lama(monkeypatch):
    from app import watermark_service as wm
    from app.watermark import ai as wm_ai
    monkeypatch.setattr(wm_ai, "ai_status", lambda: {
        "ready": False, "runtime_available": True,
        "model_present": False, "model_size": 0,
        "model_expected_size": 208_044_816})
    monkeypatch.setattr(wm_ai, "migan_status", lambda: {
        "ready": True, "model_size": 28_079_181,
        "model_expected_size": 28_079_181})
    st = wm.ai_status()
    assert st["migan_ready"] is True
    assert st["model_ready"] is False  # MI-GAN alone is not ready

"""Preinstalled AI models: bundled copy wins, no user download."""
import hashlib, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.watermark import ai

def _fake(tmp, name, data):
    p = tmp / name; p.write_bytes(data)
    return p, len(data), hashlib.sha256(data).hexdigest()

def test_bundled_model_resolved_first(tmp_path, monkeypatch):
    bundled = tmp_path / "bundled"; bundled.mkdir()
    data = tmp_path / "data"; data.mkdir()
    p, size, sha = _fake(bundled, "m.onnx", b"bundled-model")
    monkeypatch.setenv("BROCHURE_BUNDLED_MODEL_DIR", str(bundled))
    monkeypatch.setenv("BROCHURE_DATA_DIR", str(data))
    monkeypatch.delenv("BROCHURE_WM_MODEL_DIR", raising=False)
    assert ai._resolve_model("m.onnx", size, sha) == p
    assert ai._is_bundled(p)

def test_corrupt_bundled_falls_back_to_data(tmp_path, monkeypatch):
    bundled = tmp_path / "bundled"; bundled.mkdir()
    data = tmp_path / "data"; (data / "models").mkdir(parents=True)
    (bundled / "m.onnx").write_bytes(b"corrupt!")
    p, size, sha = _fake(data / "models", "m.onnx", b"good-model-bytes")
    monkeypatch.setenv("BROCHURE_BUNDLED_MODEL_DIR", str(bundled))
    monkeypatch.setenv("BROCHURE_DATA_DIR", str(data))
    monkeypatch.delenv("BROCHURE_WM_MODEL_DIR", raising=False)
    assert ai._resolve_model("m.onnx", size, sha) == p

def test_missing_everywhere_targets_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("BROCHURE_BUNDLED_MODEL_DIR", str(tmp_path / "none"))
    monkeypatch.setenv("BROCHURE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("BROCHURE_WM_MODEL_DIR", raising=False)
    got = ai._resolve_model("m.onnx", 10, "0" * 64)
    assert got == tmp_path / "data" / "models" / "m.onnx"

def test_explicit_dir_honoured(tmp_path):
    assert ai._resolve_model("m.onnx", 1, "x", tmp_path) == tmp_path / "m.onnx"

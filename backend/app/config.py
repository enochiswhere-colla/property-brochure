import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("BROCHURE_DATA_DIR", BACKEND_DIR / "data")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DATABASE_URL = os.environ.get("DATABASE_URL", f"sqlite:///{DATA_DIR / 'brochure.db'}")
# Known placeholder/example secrets shipped in docs or compose files at
# some point. Any of these (or anything shorter than 32 chars) is refused
# as a signing secret: the app falls back to the generated per-install
# .app-secret below instead of signing tokens with a public value.
_PLACEHOLDER_SECRET_MARKERS = (
    "change-me", "change_me", "changeme", "placeholder", "example",
    "dev-only", "local-dev", "test-secret", "your-secret", "replace-me",
    "replace_me", "insecure", "default-secret", "brochure-secret",
    "please-change", "set-a-secret", "random-secret-here",
)

def _secret_is_usable(value: str) -> bool:
    v = (value or "").strip()
    if len(v) < 32:
        return False
    low = v.lower()
    return not any(marker in low for marker in _PLACEHOLDER_SECRET_MARKERS)

def _load_secret() -> str:
    env = os.environ.get("BROCHURE_SECRET", "")
    if _secret_is_usable(env):
        return env.strip()
    if env:
        import sys
        print("WARNING: BROCHURE_SECRET is a known placeholder or shorter "
              "than 32 characters; ignoring it and using the generated "
              "per-install secret instead.", file=sys.stderr)
    secret_file = DATA_DIR / ".app-secret"
    try:
        if secret_file.exists():
            val = secret_file.read_text().strip()
            if _secret_is_usable(val): return val
        import secrets as _secrets
        val = _secrets.token_hex(32)
        # Atomic create: two processes starting together must not each
        # generate (and overwrite) a different secret, or tokens signed
        # by one are rejected by the other. Loser reads the winner's.
        try:
            fd = os.open(secret_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            existing = secret_file.read_text().strip()
            if _secret_is_usable(existing):
                return existing
            secret_file.write_text(val)  # existing value unusable: replace
            try: os.chmod(secret_file, 0o600)
            except Exception: pass
            return val
        with os.fdopen(fd, "w") as f:
            f.write(val)
        return val
    except Exception:
        import secrets as _secrets
        return _secrets.token_hex(32)
SECRET = _load_secret()
ENV = os.environ.get("BROCHURE_ENV", "dev").strip().lower()  # dev | prod | production
IS_PRODUCTION = ENV in ("prod", "production")
TEMPLATES_DIR = Path(os.environ.get("BROCHURE_TEMPLATES_DIR", BACKEND_DIR.parent / "templates")).resolve()
# Serve the built frontend by default when it sits next to the backend
# (release packages ship frontend/dist); launchers may still override.
_default_dist = BACKEND_DIR.parent / "frontend" / "dist"
FRONTEND_DIST = os.environ.get(
    "BROCHURE_FRONTEND_DIST",
    str(_default_dist) if (_default_dist / "index.html").exists() else "")
USER_AGENT = "Mozilla/5.0 (compatible; PropertyBrochure/3.1; +self-hosted)"
ACCESS_TTL_MIN = int(os.environ.get("BROCHURE_ACCESS_TTL_MIN", "30"))
REFRESH_TTL_DAYS = int(os.environ.get("BROCHURE_REFRESH_TTL_DAYS", "14"))
MAX_IMAGE_BYTES = int(os.environ.get("BROCHURE_MAX_IMAGE_MB", "15")) * 1024 * 1024
# Saved listing pages (.mhtml with embedded photos) routinely exceed
# 10 MB; 64 MB default so a complete saved page is not rejected.
MAX_UPLOAD_BYTES = int(os.environ.get("BROCHURE_MAX_UPLOAD_MB", "64")) * 1024 * 1024
SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("SMTP_FROM", SMTP_USER or "no-reply@localhost")
AI_PROVIDER = os.environ.get("BROCHURE_AI_PROVIDER", "")  # ollama | huggingface
AI_BASE_URL = os.environ.get("BROCHURE_AI_BASE_URL", "")
AI_MODEL = os.environ.get("BROCHURE_AI_MODEL", "")
AI_API_KEY = os.environ.get("BROCHURE_AI_API_KEY", "")
VERSION = "3.3.0"

import hashlib, hmac, secrets, time
from datetime import datetime, timedelta, timezone
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHashError
from . import config

_ph = PasswordHasher()  # argon2id by default
def hash_password(pw: str) -> str: return _ph.hash(pw)
def verify_password(pw: str, h: str) -> bool:
    try: return _ph.verify(h, pw)
    except (VerifyMismatchError, InvalidHashError, Exception): return False

def make_access(user) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": user.id, "org": user.org_id, "role": user.role, "type": "access",
                       "iat": now, "exp": now + timedelta(minutes=config.ACCESS_TTL_MIN)},
                      config.SECRET, algorithm="HS256")

def make_refresh(user) -> tuple[str, str]:
    jti = secrets.token_hex(16); now = datetime.now(timezone.utc)
    tok = jwt.encode({"sub": user.id, "org": user.org_id, "type": "refresh", "jti": jti,
                      "iat": now, "exp": now + timedelta(days=config.REFRESH_TTL_DAYS)},
                     config.SECRET, algorithm="HS256")
    return tok, jti

def decode_token(tok: str, typ: str) -> dict | None:
    try:
        d = jwt.decode(tok, config.SECRET, algorithms=["HS256"])
        return d if d.get("type") == typ else None
    except Exception:
        return None

def hash_token(tok: str) -> str: return hashlib.sha256(tok.encode()).hexdigest()

# Short-lived signed URL token for <img> tags (HMAC, bound to image+org)
def sign_file_token(image_id: str, org_id: str, ttl: int = 900) -> str:
    exp = int(time.time()) + ttl
    msg = f"{image_id}.{org_id}.{exp}"
    sig = hmac.new(config.SECRET.encode(), msg.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{exp}.{sig}"

def verify_file_token(image_id: str, org_id: str, token: str) -> bool:
    try:
        exp_s, sig = token.split(".", 1); exp = int(exp_s)
        if exp < time.time(): return False
        msg = f"{image_id}.{org_id}.{exp}"
        good = hmac.new(config.SECRET.encode(), msg.encode(), hashlib.sha256).hexdigest()[:32]
        return hmac.compare_digest(sig, good)
    except Exception:
        return False

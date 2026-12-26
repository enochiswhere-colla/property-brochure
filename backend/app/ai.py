"""Optional Layer-2 AI polish. Provider-agnostic; facts-lock validator."""
import re
import httpx
from .parser import TAXONOMY, parse_features
from .utils import normalize_digits

class AIUnconfigured(Exception): pass
class FactsLockViolation(Exception): pass

def _numbers(text): return set(re.findall(r"\d+(?:\.\d+)?", normalize_digits(text or "")))

def facts_lock_validate(source_text: str, fields: dict, output: str) -> list[str]:
    """Reject invented numbers / amenities / locations not present in source+fields."""
    problems = []
    allowed_nums = _numbers(source_text)
    for f in (fields or {}).values():
        if isinstance(f, dict): allowed_nums |= _numbers(str(f.get("value", ""))) | _numbers(f.get("original_text", ""))
    for n in _numbers(output):
        if n not in allowed_nums and float(n) not in (1.0,):  # 'a/1' style trivial
            problems.append(f"New number '{n}' is not in the source data.")
    src_feats = set(parse_features(source_text))
    for feat in parse_features(output):
        if feat not in src_feats:
            # also allow if feature explicitly in fields
            problems.append(f"Amenity/feature '{feat}' is not in the source data.")
    from .parser import CITIES
    for city in CITIES:
        if city.lower() in output.lower() and city.lower() not in (source_text or "").lower():
            vals = " ".join(str(f.get("value","")) for f in (fields or {}).values() if isinstance(f, dict))
            if city.lower() not in vals.lower():
                problems.append(f"Location '{city}' is not in the source data.")
    return problems

# Hosts that may receive the server-wide BROCHURE_AI_API_KEY when the
# organization (not the server operator) chose the AI settings. An
# org-chosen base URL must never receive the global key: any admin of
# any org could otherwise point it at their own server and harvest it.
_HF_KEY_HOSTS = {"api-inference.huggingface.co", "huggingface.co",
                 "router.huggingface.co"}
_LOCAL_PROVIDERS = {"ollama", "local"}

def _host_is_private(host: str) -> bool:
    import ipaddress
    host = (host or "").lower().rstrip(".")
    if not host or host == "localhost" or "." not in host:
        return True
    if host.endswith((".local", ".internal", ".lan", ".home")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_multicast or ip.is_reserved or ip.is_unspecified
                or ip in ipaddress.ip_network("100.64.0.0/10"))

def _guard_base_url(base: str, provider: str,
                    server_configured: bool = False) -> str:
    """SSRF guard for AI base URLs.

    Private/local addresses are allowed only for explicitly local
    providers (Ollama) or when the server operator configured the
    endpoint via environment variables. An organization-chosen
    "custom"/"openai-compatible"/Hugging Face URL must be a public
    http(s) address (DNS-checked), so org admins cannot aim the
    server at internal services."""
    from urllib.parse import urlparse
    u = urlparse(base or "")
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https") or not host:
        raise AIUnconfigured("AI base URL must be a full http(s) address.")
    if u.username or u.password:
        raise AIUnconfigured("AI base URL must not contain a username/password.")
    if _host_is_private(host):
        if provider in _LOCAL_PROVIDERS or server_configured:
            return base
        raise AIUnconfigured(
            "Local/private AI addresses are only allowed for the local "
            "Ollama provider. Choose Ollama for a local model, or use a "
            "public AI address.")
    from .extraction import validate_url, SSRFError
    try:
        validate_url(base)
    except SSRFError:
        raise AIUnconfigured("That AI address is not a public server address.")
    return base

def _may_send_global_key(provider: str, base: str,
                         server_configured: bool) -> bool:
    """The global BROCHURE_AI_API_KEY goes only to an operator-configured
    endpoint or to Hugging Face's own hosts — never to an org-chosen host."""
    if server_configured:
        return True
    from urllib.parse import urlparse
    host = (urlparse(base or "").hostname or "").lower()
    return provider in ("huggingface", "hf") and host in _HF_KEY_HOSTS

def polish(settings_ai: dict, source_text: str, fields: dict,
           server_configured: bool = False) -> str:
    provider = (settings_ai or {}).get("provider") or ""
    if provider == "custom": provider = "openai-compatible"
    if provider == "local": provider = "ollama"
    base = (settings_ai or {}).get("base_url") or ""
    model = (settings_ai or {}).get("model") or ""
    if not provider or not model:
        raise AIUnconfigured("AI polish is not configured.")
    prompt = ("Rewrite this property description clearly and professionally. Use ONLY facts, numbers, "
              "amenities and locations already present. Do not add anything new.\n\n" + source_text[:6000])
    if provider == "ollama":
        url = _guard_base_url(base or "http://localhost:11434", provider,
                              server_configured).rstrip("/") + "/api/generate"
        r = httpx.post(url, json={"model": model, "prompt": prompt, "stream": False}, timeout=120)
        r.raise_for_status(); out = r.json().get("response", "").strip()
    elif provider in ("huggingface", "hf", "openai-compatible"):
        url = _guard_base_url(base or "https://api-inference.huggingface.co/models",
                              provider, server_configured).rstrip("/")
        if provider != "openai-compatible":
            from urllib.parse import quote as _quote
            url = url + "/" + "/".join(_quote(seg, safe="")
                                        for seg in str(model).split("/"))
        else: url = url + "/chat/completions"
        headers = {}
        import os
        key = os.environ.get("BROCHURE_AI_API_KEY", "")
        if key and _may_send_global_key(provider, url, server_configured):
            headers["Authorization"] = f"Bearer {key}"
        if provider == "openai-compatible":
            r = httpx.post(url, headers=headers, timeout=120,
                           json={"model": model, "messages": [{"role": "user", "content": prompt}]})
            r.raise_for_status(); out = r.json()["choices"][0]["message"]["content"].strip()
        else:
            r = httpx.post(url, headers=headers, timeout=120, json={"inputs": prompt})
            r.raise_for_status(); data = r.json()
            out = (data[0].get("generated_text", "") if isinstance(data, list) and data else "").strip()
    else:
        raise AIUnconfigured(f"Unknown AI provider '{provider}'. Use 'ollama', 'huggingface' or 'custom'.")
    if not out: raise FactsLockViolation("The AI returned empty text.")
    problems = facts_lock_validate(source_text, fields, out)
    if problems:
        raise FactsLockViolation("AI output was rejected by the facts-lock check: " + "; ".join(problems))
    return out

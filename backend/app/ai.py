"""Optional Layer-2 AI polish. Provider-agnostic; facts-lock validator."""
import re
import httpx
from .parser import TAXONOMY, parse_features
from .utils import normalize_digits

class AIUnconfigured(Exception): pass
class FactsLockViolation(Exception): pass

def _numbers(text):
    # "2,50,00,000" in the source and "25000000" in the output are the
    # same number; comma grouping must not false-reject honest polish.
    t = re.sub(r"(?<=\d),(?=\d)", "", normalize_digits(text or ""))
    return set(re.findall(r"\d+(?:\.\d+)?", t))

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
    if not host or host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        from .extraction import _ip_is_nonpublic
        return _ip_is_nonpublic(ip)
    if "." not in host:
        return True
    return host.endswith((".local", ".internal", ".lan", ".home"))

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
    if u.query or u.fragment:
        raise AIUnconfigured("AI base URL must not contain a query or fragment.")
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

def _post_json_capped(url, payload, headers=None):
    """POST and parse JSON with a hard response-size cap: a hostile or
    broken provider must not stream an unbounded body into memory."""
    import json as _json
    chunks, total = [], 0
    # trust_env=False: an org-chosen AI host must never be routed
    # through proxy env vars (host-confusion / key leak vector).
    with httpx.stream("POST", url, json=payload, headers=headers or {},
                      timeout=120, trust_env=False) as r:
        r.raise_for_status()
        for chunk in r.iter_bytes():
            total += len(chunk)
            if total > 2 * 1024 * 1024:
                raise FactsLockViolation("The AI provider reply was too large.")
            chunks.append(chunk)
    return _json.loads(b"".join(chunks) or b"{}")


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
        out = str(_post_json_capped(
            url, {"model": model, "prompt": prompt, "stream": False}
        ).get("response", "")).strip()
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
            data = _post_json_capped(
                url, {"model": model,
                      "messages": [{"role": "user", "content": prompt}]}, headers)
            out = str(data["choices"][0]["message"]["content"]).strip()
        else:
            data = _post_json_capped(url, {"inputs": prompt}, headers)
            out = (data[0].get("generated_text", "") if isinstance(data, list) and data else "").strip()
    else:
        raise AIUnconfigured(f"Unknown AI provider '{provider}'. Use 'ollama', 'huggingface' or 'custom'.")
    if not out: raise FactsLockViolation("The AI returned empty text.")
    problems = facts_lock_validate(source_text, fields, out)
    if problems:
        raise FactsLockViolation("AI output was rejected by the facts-lock check: " + "; ".join(problems))
    return out

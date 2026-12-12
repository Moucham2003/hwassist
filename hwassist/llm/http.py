from __future__ import annotations

from http.client import HTTPException
import json
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

from .base import LLMError


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request(req, timeout):
    # Even loopback requests must never be forwarded by environment proxies or redirects.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(req, timeout=timeout) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("model response too large")
    result = json.loads(raw.decode("utf-8"))
    if not isinstance(result, dict):
        raise ValueError("expected JSON object")
    return result


def post_json(url: str, payload: Dict[str, Any], headers: Optional[Dict[str, str]] = None, timeout: float = 120) -> Dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    try:
        return _request(req, timeout)
    except urllib.error.HTTPError as exc:
        raise LLMError(f"HTTP {exc.code} from model server") from exc
    except (urllib.error.URLError, TimeoutError, HTTPException, OSError) as exc:
        raise LLMError(f"cannot reach model server: {getattr(exc, 'reason', exc)}")
    except (ValueError, RecursionError) as exc:
        raise LLMError(f"model server returned invalid JSON: {exc}")


def get_json(url: str, timeout: float = 1.5) -> Optional[Dict[str, Any]]:
    try:
        return _request(url, timeout)
    except (urllib.error.URLError, TimeoutError, HTTPException, OSError, ValueError, RecursionError):
        return None

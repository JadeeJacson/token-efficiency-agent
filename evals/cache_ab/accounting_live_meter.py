"""Fixed host transport. No redirects, automatic retries or response logging."""

import json
import re
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, HTTPRedirectHandler, Request, build_opener
from urllib.error import HTTPError, URLError
from .accounting_ledger import MAX_RESPONSE
from .qwen_policy import wire_request


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kw):
        return None


def validate_endpoint(value):
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or not parsed.path.endswith("/chat/completions")
    ):
        raise ValueError("fixed HTTPS Chat Completions URL required")
    return value


def provider(endpoint, key, model, effort, output_cap):
    endpoint = validate_endpoint(endpoint)
    assert isinstance(key, str) and key and "\n" not in key and "\r" not in key
    opener = build_opener(ProxyHandler({}), NoRedirect())
    diagnostics = []

    def request_id(headers):
        for name in ("x-request-id", "request-id", "x-dashscope-request-id"):
            value = headers.get(name) if headers else None
            if isinstance(value, str) and re.fullmatch(
                r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}", value
            ):
                return value
        return None

    def send(req):
        # Only allowlisted status/stage/UUID metadata, never body, prompts or error text.
        info = {"seq": len(diagnostics) + 1, "phase": "wire_validation"}
        diagnostics.append(info)
        try:
            raw = json.dumps(
                wire_request(req, model, endpoint, effort, output_cap), ensure_ascii=False
            ).encode()
            request = Request(
                endpoint,
                data=raw,
                headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
                method="POST",
            )
            info["phase"] = "transport"
            with opener.open(request, timeout=90) as resp:
                info.update(http_status=resp.status, request_id=request_id(resp.headers), phase="response")
                if resp.status != 200:
                    raise ValueError("provider status")
                body = resp.read(MAX_RESPONSE + 1)
                if len(body) > MAX_RESPONSE:
                    raise ValueError("response limit")
                info["phase"] = "response_received"
                return body
        except HTTPError as exc:
            info.update(phase="http_error", http_status=exc.code, request_id=request_id(exc.headers))
            raise
        except TimeoutError:
            info["phase"] = "timeout"
            raise
        except URLError:
            info["phase"] = "connection_error"
            raise

    send.diagnostics = diagnostics
    return send

"""Discover model IDs from an OpenAI-compatible endpoint without logging credentials."""

import json
from urllib.parse import urlsplit

import httpx
from .credentials import validate_api_key


EFFORTS = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}


def discover_models(base_url, key, *, transport=None):
    base_url = base_url.strip().rstrip("/")
    url = urlsplit(base_url)
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("请输入有效的 API 地址，不要包含账号、密码或查询参数")
    local = url.hostname in ("localhost", "127.0.0.1", "::1")
    if not local and url.scheme != "https":
        raise ValueError("远程服务地址必须使用 HTTPS")
    if not local and not key:
        raise ValueError("请先输入 API Key")
    validate_api_key(key)
    headers = {"Authorization": "Bearer " + key} if key else {}
    try:
        with httpx.Client(timeout=10, follow_redirects=False, transport=transport) as client:
            with client.stream("GET", base_url + "/models", headers=headers) as response:
                if response.status_code != 200:
                    raise ValueError(f"模型列表请求失败（HTTP {response.status_code}）；可手动输入模型 ID")
                content = bytearray()
                for chunk in response.iter_bytes():
                    content.extend(chunk)
                    if len(content) > 2_000_000:
                        raise ValueError("模型列表过大；可手动输入模型 ID")
        payload = json.loads(content)
    except (httpx.HTTPError, json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError("无法读取模型列表；请检查地址和网络，或手动输入模型 ID") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("服务未返回兼容的模型列表；可手动输入模型 ID")
    result = {}
    for item in payload["data"]:
        if not isinstance(item, dict):
            continue
        name = item.get("id")
        if not isinstance(name, str) or not name or len(name) > 200 or any(ord(c) < 32 or c.isspace() for c in name):
            continue
        values = item.get("supported_reasoning_efforts")
        result[name] = [x for x in values if isinstance(x, str) and x in EFFORTS] if isinstance(values, list) else []
    if not result:
        raise ValueError("服务未返回可用的模型 ID；可手动输入")
    return result

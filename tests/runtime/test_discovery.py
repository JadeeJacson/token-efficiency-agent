import httpx
import pytest

from control.discovery import discover_models


def test_discovery_sends_key_to_models_endpoint_and_reads_capabilities():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"data": [
            {"id": "alpha", "supported_reasoning_efforts": ["low", "high", "invented"]},
            {"id": "beta"},
        ]})

    result = discover_models("https://example.org/v1", "test-key", transport=httpx.MockTransport(handler))
    assert result == {"alpha": ["low", "high"], "beta": []}
    assert str(seen[0].url) == "https://example.org/v1/models"
    assert seen[0].headers["Authorization"] == "Bearer test-key"


def test_discovery_does_not_follow_redirects_and_allows_manual_fallback():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(302, headers={"Location": "https://other.example/models"})

    with pytest.raises(ValueError, match="HTTP 302"):
        discover_models("https://example.org/v1", "test-key", transport=httpx.MockTransport(handler))
    assert len(seen) == 1


def test_discovery_refuses_insecure_remote_address():
    with pytest.raises(ValueError, match="HTTPS"):
        discover_models("http://example.org/v1", "test-key")

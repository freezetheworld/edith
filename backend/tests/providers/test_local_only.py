"""docs/53 Phase 9: in local-only mode no prompt leaves this machine or its network."""

import asyncio

import pytest

from app.foundation.config import settings
from app.providers import client


def test_local_only_refuses_every_cloud_provider_and_keeps_local_ones(monkeypatch):
    monkeypatch.setattr(settings, "local_only", True)
    for url in ("http://127.0.0.1:11434/v1", "http://localhost:1234/v1", "http://192.168.1.20:8080/v1", "http://gpu.local/v1"):
        assert client.is_local(url), url

    async def get(url):
        return client._client(url)

    assert asyncio.run(get("http://127.0.0.1:11434/v1"))
    for url in ("https://api.openai.com/v1", "https://8.8.8.8/v1", "https://127.0.0.1.evil.example/v1"):
        with pytest.raises(client.ProviderError) as refused:
            asyncio.run(get(url))
        assert refused.value.failover and "Local-only" in str(refused.value)

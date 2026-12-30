from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def provider_api(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("SHSCODE_HOME", str(tmp_path / "home"))
    from app.config import Config
    monkeypatch.setattr('app.config._HOME', tmp_path / 'home')
    from app.providers import ProviderRegistry
    from app.server import main as server

    Config.reset()
    registry = ProviderRegistry(path=tmp_path / "providers.json")
    monkeypatch.setattr("app.providers._registry", registry)
    server.db.close()
    from app.db.session import SessionDB
    server.db = SessionDB(db_path=tmp_path / "sessions.db")
    with TestClient(server.app) as client:
        yield client
    server.db.close()
    Config.reset()


def test_provider_crud_masks_secrets_and_preserves_omitted_key(provider_api):
    created = provider_api.post("/providers", json={
        "name": "local-nim",
        "display_name": "Local NIM",
        "api_type": "openai-compat",
        "base_url": "http://127.0.0.1:9999/v1",
        "api_key": "private-secret",
        "model": "model-a",
        "models": ["model-a", "model-b"],
        "thinking_support": True,
    })
    assert created.status_code == 200
    assert "private-secret" not in created.text
    assert created.json()["provider"]["name"] == "local-nim"

    listed = provider_api.get("/providers")
    assert listed.status_code == 200
    assert listed.json()["providers"][0]["api_key"] == "********"
    assert "private-secret" not in listed.text

    edited = provider_api.put("/providers/local-nim", json={"model": "model-c"})
    assert edited.status_code == 200
    assert edited.json()["provider"]["model"] == "model-c"
    from app.providers import get_providers
    assert get_providers().get("local-nim")["api_key"] == "private-secret"


def test_provider_switch_sets_model_and_thinking_level(provider_api):
    added = provider_api.post("/providers", json={
        "name": "local-reasoner",
        "api_type": "openai-compat",
        "base_url": "http://127.0.0.1:9999/v1",
        "model": "model-a",
        "thinking_support": True,
    })
    assert added.status_code == 200

    switched = provider_api.post("/providers/local-reasoner/switch", json={
        "model": "model-b", "thinking_level": "high",
    })
    assert switched.status_code == 200, switched.text
    result = switched.json()["result"]
    assert result["profile_id"] == "local-reasoner"
    assert result["model"] == "model-b"
    assert result["thinking_level"] == "high"

    models = provider_api.get("/providers/local-reasoner/models")
    assert models.status_code == 200
    assert models.json()["models"] == ["model-a"]

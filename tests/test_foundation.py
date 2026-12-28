import asyncio
import json
import logging

import httpx
import pytest
from pydantic import ValidationError

from jobegal.api import app
from jobegal.config import Settings
from jobegal.logging_config import JsonFormatter


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for field in Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
    monkeypatch.chdir(tmp_path)


def test_defaults():
    settings = Settings(_env_file=None)
    assert not settings.paid_api_enabled and settings.budget_usd == 0
    assert all(
        getattr(settings, f) is None
        for f in Settings.model_fields
        if f.endswith("_key")
    )


def test_secret(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-marker")
    settings = Settings(_env_file=None)
    assert settings.gemini_api_key
    assert "test-marker" not in repr(settings) + settings.model_dump_json()
    assert not settings.paid_api_enabled


@pytest.mark.parametrize("value", ["-1", "NaN", "Infinity"])
def test_invalid_budget(value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, budget_usd=value)


def test_liveness():
    async def check():
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            response = await client.get("/health")
            assert response.status_code == 200
            assert response.json() == {"status": "ok", "service": "jobegal"}

    asyncio.run(check())


def test_log_format():
    record = logging.LogRecord("jobegal", logging.INFO, "", 0, "api.started", (), None)
    assert json.loads(JsonFormatter().format(record))["event"] == "api.started"

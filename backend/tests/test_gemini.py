import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.config import settings
from app.services import gemini


def test_generate_json_uses_current_interactions_schema(monkeypatch):
    schema = {"type": "object", "properties": {"reply": {"type": "string"}}}
    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(output_text=json.dumps({"reply": "Ready"}))

    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.8-flash")
    monkeypatch.setattr(
        gemini.genai,
        "Client",
        lambda **kwargs: SimpleNamespace(
            interactions=SimpleNamespace(create=create)
        ),
    )

    result = gemini.generate_json("Say ready", schema, "Be concise")

    assert result == {"reply": "Ready"}
    assert captured["response_format"] == {
        "type": "text",
        "mime_type": "application/json",
        "schema": schema,
    }
    assert captured["generation_config"] == {"thinking_level": "low"}
    assert captured["timeout"] == 60
    assert captured["store"] is False


def test_generate_json_reports_invalid_provider_json(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    monkeypatch.setattr(
        gemini.genai,
        "Client",
        lambda **kwargs: SimpleNamespace(
            interactions=SimpleNamespace(
                create=lambda **options: SimpleNamespace(output_text="not-json")
            )
        ),
    )

    with pytest.raises(HTTPException) as error:
        gemini.generate_json("Say ready", {"type": "object"})

    assert error.value.status_code == 502

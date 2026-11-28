import json
from fastapi import HTTPException
from google import genai
from app.core.config import settings


def generate_json(prompt: str, schema: dict, system_instruction: str = "") -> dict:
    if not settings.gemini_api_key:
        raise HTTPException(503, "Gemini is not configured yet. Add GEMINI_API_KEY to the backend environment.")
    try:
        client = genai.Client(api_key=settings.gemini_api_key)
        result = client.interactions.create(
            model=settings.gemini_model,
            input=prompt,
            system_instruction=system_instruction or "Return only accurate structured output based on the supplied context.",
            generation_config={"thinking_level": "low"},
            response_format={"type": "text", "mime_type": "application/json", "schema": schema},
            store=False,
            timeout=60,
        )
        parsed = json.loads(result.output_text or "{}")
        if not isinstance(parsed, dict):
            raise ValueError("Expected a JSON object")
        return parsed
    except HTTPException:
        raise
    except Exception as exc:
        # Keep provider details out of user-facing errors; server logs retain the traceback.
        import logging
        logging.getLogger("planora.ai").exception("Gemini request failed")
        raise HTTPException(502, "The AI service could not complete this request. Please retry.") from exc


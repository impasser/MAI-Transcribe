"""Azure AI Speech Fast Transcription client for MAI-Transcribe-2.5."""

import json
from pathlib import Path
from typing import Any, Optional

import httpx


async def transcribe_with_mai(
    audio_path: Path,
    endpoint: str,
    subscription_key: str,
    api_version: str = "2025-10-15",
    model: str = "MAI-Transcribe-2.5",
    diarization: bool = True,
    locales: Optional[list[str]] = None,
    phrases: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Call Azure Fast Transcription REST API with MAI-Transcribe model."""
    if not endpoint or not subscription_key:
        raise RuntimeError("系統尚未設定 AZURE_SPEECH_ENDPOINT 或 AZURE_SPEECH_KEY。")

    url = f"{endpoint.rstrip('/')}/speechtotext/transcriptions:transcribe?api-version={api_version}"

    definition: dict[str, Any] = {
        "enhancedMode": {
            "enabled": True,
            "model": model,
            "modelOptions": {
                "timestamps": "word",
            },
        },
        "diarization": {
            "enabled": diarization,
        },
    }
    if locales:
        definition["locales"] = locales
    if phrases:
        definition["phraseList"] = {"phrases": phrases}

    headers = {
        "Ocp-Apim-Subscription-Key": subscription_key,
    }

    async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=30.0)) as client:
        with audio_path.open("rb") as f:
            files = {
                "audio": (audio_path.name, f, "audio/mpeg"),
            }
            data = {
                "definition": json.dumps(definition, ensure_ascii=False),
            }
            resp = await client.post(url, headers=headers, files=files, data=data)

    if resp.status_code >= 400:
        raise RuntimeError(f"Azure Speech API 錯誤 ({resp.status_code}): {resp.text[:500]}")

    return resp.json()

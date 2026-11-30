"""Public defaults persisted separately from controller credentials."""

import json
from typing import Literal

from pydantic import BaseModel, Field

from .config import Settings
from .credentials import with_credentials


class InferenceSettings(BaseModel):
    provider: Literal["gemini", "gemini_api", "openai", "anthropic", "anthropic_vertex", "local"] = "gemini"
    model: str = Field(default="gemini-3.7-flash", min_length=1, max_length=120)
    google_project: str = ""
    model_output_tokens: int = Field(default=16384, ge=1024, le=65536)
    thinking_level: Literal["auto", "low", "medium", "high"] = "auto"
    google_location: str = Field(default="eu", min_length=1, max_length=60)
    local_base_url: str = Field(default="http://127.0.0.1:18080/v1", min_length=1, max_length=300)
    local_model: str = Field(default="qwen3-coder", min_length=1, max_length=120)
    local_context_chars: int = Field(default=48000, ge=8000, le=1_000_000)
    local_context_tokens: int = Field(default=32768, ge=4096, le=1_000_000)
    context_window_tokens: int = Field(default=131072, ge=8192, le=2_000_000)
    local_vision: bool = False
    local_thinking: bool = False
    local_output_tokens: int = Field(default=4096, ge=512, le=32768)
    job_output_bytes: int = Field(default=32_000_000, ge=65536, le=1_000_000_000)
    input_usd_per_million: float = Field(default=0, ge=0, allow_inf_nan=False)
    output_usd_per_million: float = Field(default=0, ge=0, allow_inf_nan=False)


def load_configuration(settings=None):
    settings = settings or Settings()
    path = settings.data_dir / 'inference.json'
    if path.exists():
        saved = InferenceSettings.model_validate(json.loads(path.read_text()))
        # Old files have no google_project: retain the existing .env value.
        settings = settings.reconfigured(saved.model_dump(exclude_unset=True))
    return with_credentials(settings)

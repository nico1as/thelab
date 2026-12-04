from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from .inference_catalog import DEFAULT_LOCAL_PORT, DEFAULT_LOCAL_URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LAB_", env_file=".env", extra="ignore")
    data_dir: Path = Path("data")
    google_project: str = ""
    google_location: str = "eu"
    credentials_file: Path | None = Field(
        default=None, validation_alias="GOOGLE_APPLICATION_CREDENTIALS"
    )
    provider: Literal["gemini", "gemini_api", "openai", "anthropic", "anthropic_vertex", "local"] = "gemini"
    gemini_api_key: SecretStr | None = Field(default=None, exclude=True, repr=False,
        validation_alias=AliasChoices("GEMINI_API_KEY", "GOOGLE_API_KEY"))
    openai_api_key: SecretStr | None = Field(default=None, exclude=True, repr=False,
        validation_alias="OPENAI_API_KEY")
    anthropic_api_key: SecretStr | None = Field(default=None, exclude=True, repr=False,
        validation_alias="ANTHROPIC_API_KEY")
    model: str = "gemini-3.7-flash"
    thinking_level: Literal["auto", "low", "medium", "high"] = "auto"
    local_base_url: str = DEFAULT_LOCAL_URL
    local_server_port: int = Field(default=DEFAULT_LOCAL_PORT, ge=1024, le=65535)
    local_model: str = "qwen3-coder"
    local_context_chars: int = Field(default=48_000, ge=8000)
    # Legacy character settings only size supplemental excerpts, never trigger compaction.
    local_context_tokens: int = Field(default=32768, ge=4096, le=1_000_000)
    context_window_tokens: int = Field(default=131072, ge=8192, le=2_000_000)
    local_vision: bool = False
    local_thinking: bool = False
    local_output_tokens: int = Field(default=4096, ge=512, le=32768)
    local_parallel_requests: int = Field(default=1, ge=1, le=16)
    local_timeout_seconds: int = Field(default=300, ge=10, le=3600)
    command_wait_seconds: float = Field(default=1, ge=0, le=10)
    job_output_bytes: int = Field(default=32_000_000, ge=65536, le=1_000_000_000)
    docker_host: str = "unix:///var/run/docker.sock"
    containerized: bool = False
    shared_projects: bool = False
    host_projects_dir: str = "./projects"
    preview_bind_host: str = "127.0.0.1"
    preview_port: int = Field(default=0, ge=0, le=65535)
    sandbox_image: str = "the-lab-sandbox:local"
    userns: str = ""
    selinux: bool = False
    memory_mb: int = Field(default=4096, ge=256)
    cpus: float = Field(default=2, gt=0)
    max_agents: int = Field(default=6, ge=1, le=32)
    max_jobs: int = Field(default=8, ge=1, le=64)
    context_chars: int = Field(default=100_000, ge=8000)
    model_output_tokens: int = Field(default=16_384, ge=1024, le=65_536)
    model_response_attempts: int = Field(default=3, ge=1, le=3)
    input_usd_per_million: float = Field(default=0, ge=0)
    output_usd_per_million: float = Field(default=0, ge=0)

    def reconfigured(self, updates):
        """Validate a selection without reloading .env or losing controller credentials.

        credentials_file uses a validation-only alias, so model_dump(by_alias=True)
        alone cannot round-trip it. It remains controller-owned and is not one of
        the persisted per-agent/public inference fields.
        """
        return type(self)(_env_file=None, **{
            **self.model_dump(), **updates,
            "GOOGLE_APPLICATION_CREDENTIALS": self.credentials_file,
            "GEMINI_API_KEY": self.gemini_api_key,
            "OPENAI_API_KEY": self.openai_api_key,
            "ANTHROPIC_API_KEY": self.anthropic_api_key,
        })

    @property
    def active_model(self):
        return self.local_model if self.provider == "local" else self.model

    @property
    def active_context_chars(self):
        return self.local_context_chars if self.provider == "local" else self.context_chars

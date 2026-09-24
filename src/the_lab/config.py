from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LAB_", env_file=".env", extra="ignore")
    data_dir: Path = Path("data")
    google_project: str = "prj-b3e6-atlantis-dev-dbfb"
    google_location: str = "europe-west4"
    credentials_file: Path | None = Field(
        default=None, validation_alias="GOOGLE_APPLICATION_CREDENTIALS"
    )
    model: str = "gemini-2.5-pro"
    docker_host: str = "unix:///var/run/docker.sock"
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

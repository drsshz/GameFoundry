from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "vendor/pacman"

NonEmptyStr = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
]


class _Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GAMEFOUNDRY_",
        env_file=ROOT / ".env",
        env_file_encoding="utf-8",
        frozen=True,
    )

    engine_dir: Path = ENGINE
    layout_dir: Path = ENGINE / "layouts"

    mcp_server_name: NonEmptyStr = "GameFoundry"
    transport: Literal["stdio", "streamable-http"] = "stdio"
    mcp_server_url: NonEmptyStr =  "http://127.0.0.1:8000/mcp"
    layout: str = Field(
        default="originalClassic.lay",
        pattern=r"^[a-zA-Z0-9_-]+\.lay$",
    )

    @field_validator("layout", mode="before")
    @classmethod
    def add_layout_extension(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.endswith(".lay"):
            return f"{value}.lay"

        return value

    @property
    def layout_path(self) -> Path:
        return self.layout_dir / self.layout


settings = _Settings()
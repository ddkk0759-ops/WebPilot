"""Configuration is owned by the server process, never supplied in a browser task."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from pydantic import Field, SecretStr, model_validator

from webpilot.models import Schema

LAB_ORIGIN = "https://shop.webpilot.test"
LOCAL_MODEL_URL = "http://127.0.0.1:8181/v1"


class ModelConfig(Schema):
    base_url: str = LOCAL_MODEL_URL
    api_key: SecretStr | None = None
    model: str = Field("qwen3-vl-4b", min_length=1)
    timeout_s: float = Field(45.0, ge=1, le=600)
    input_price: float | None = Field(None, ge=0)
    output_price: float | None = Field(None, ge=0)
    response_format: str = Field("json_object", pattern="^(json_object|json_schema|none)$")
    max_output: int = Field(380, ge=64, le=8192)
    context_window: int | None = Field(None, ge=1024, le=10_000_000)

    @property
    def window(self) -> int | None:
        if self.context_window:
            return self.context_window
        if self.local and self.model == "qwen3-vl-4b":
            return 5120
        return None

    @property
    def local(self) -> bool:
        return urlsplit(self.base_url).hostname in {"localhost", "127.0.0.1", "::1"}

    @model_validator(mode="after")
    def trusted_endpoint(self) -> ModelConfig:
        url = urlsplit(self.base_url)
        if not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError("模型地址必须是无凭证、无查询参数的服务根地址")
        if url.scheme != "https" and not (self.local and url.scheme == "http"):
            raise ValueError("非本机的模型服务必须使用 HTTPS")
        if (self.input_price is None) != (self.output_price is None):
            raise ValueError("请同时配置每百万输入和输出 Token 的单价")
        return self


class Settings(Schema):
    data_dir: Path = Path(".webpilot")
    model: ModelConfig = Field(default_factory=ModelConfig)
    concurrency: int = Field(2, ge=1, le=8)
    allowed_origins: tuple[str, ...] = ()
    headless: bool = True
    trust_fake_ip: bool = False
    enable_web_model: bool = True
    queue_size: int = Field(10, ge=1, le=100)

    @model_validator(mode="after")
    def remote_opt_in(self) -> Settings:
        # The directly constructed Python config should have the same defaults as .env.
        if not self.model.local and "enable_web_model" not in self.model_fields_set:
            self.enable_web_model = False
        return self

    @classmethod
    def load(cls, dotenv: Path | None = None) -> Settings:
        load_dotenv(dotenv_path=dotenv or Path(".env"), override=False, interpolate=False)
        get = os.environ.get
        model = ModelConfig.model_validate(
            {
                "base_url": get("WEBPILOT_BASE_URL", LOCAL_MODEL_URL).rstrip("/"),
                "model": get("WEBPILOT_MODEL", "qwen3-vl-4b"),
                "api_key": get("WEBPILOT_API_KEY") or None,
                "timeout_s": get("WEBPILOT_MODEL_TIMEOUT", "45"),
                "input_price": get("WEBPILOT_INPUT_PRICE") or None,
                "output_price": get("WEBPILOT_OUTPUT_PRICE") or None,
                "response_format": get("WEBPILOT_RESPONSE_FORMAT", "json_object"),
                "max_output": get("WEBPILOT_MAX_OUTPUT", "380"),
                "context_window": get("WEBPILOT_CONTEXT_WINDOW") or None,
            }
        )
        return cls(
            data_dir=Path(get("WEBPILOT_DATA_DIR", ".webpilot")).expanduser(),
            model=model,
            concurrency=int(get("WEBPILOT_CONCURRENCY", "2")),
            allowed_origins=tuple(
                item.strip().rstrip("/")
                for item in get("WEBPILOT_ALLOWED_ORIGINS", "").split(",")
                if item.strip()
            ),
            enable_web_model=get("WEBPILOT_WEB_MODEL", "1" if model.local else "0") == "1",
        )

"""Small OpenRouter client used by the optional language-model features."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

MODEL = "z-ai/glm-5.3-flash"
API_BASE = "https://openrouter.ai/api/v1"


class RunError(RuntimeError):
    """A provider error that is safe to display in the local interface."""


def load_config(root: Path) -> tuple[str, str]:
    """Load the API key and model from the environment or a local .env file."""
    values: dict[str, str] = {}
    env_path = root / ".env"
    if env_path.exists():
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            name, separator, value = line.partition("=")
            if separator and name.strip() in {"OPENROUTER_API_KEY", "OPENROUTER_MODEL"}:
                values[name.strip()] = value.strip().strip("\"'")

    key = os.environ.get("OPENROUTER_API_KEY", values.get("OPENROUTER_API_KEY", "")).strip()
    model = os.environ.get("OPENROUTER_MODEL", values.get("OPENROUTER_MODEL", MODEL)).strip()
    if not key or key.startswith("your-"):
        raise RunError("Set OPENROUTER_API_KEY in .env or the environment.")
    if "\n" in key or "\r" in key:
        raise RunError("The API key contains invalid characters.")
    if not model:
        raise RunError("OPENROUTER_MODEL cannot be empty.")
    return key, model


class OpenRouter:
    """Minimal JSON client for OpenRouter chat completions."""

    def __init__(self, key: str):
        self.key = key

    def complete(self, payload: dict) -> dict:
        request = urllib.request.Request(
            f"{API_BASE}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.key}",
                "Content-Type": "application/json",
                "X-Title": "Personal Academic Planner",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                result = json.loads(response.read(2_000_000))
        except urllib.error.HTTPError as exc:
            raise RunError(f"OpenRouter request failed with HTTP {exc.code}.") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise RunError("OpenRouter request failed or timed out.") from None
        except (ValueError, UnicodeError):
            raise RunError("OpenRouter returned invalid JSON.") from None
        if not isinstance(result, dict) or result.get("error"):
            raise RunError("OpenRouter returned an API error.")
        return result

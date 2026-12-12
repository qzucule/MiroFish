"""Configuração e definições persistentes.

As definições vivem em ``<MIROFISH_HOME>/settings.json`` e podem ser
alteradas na interface. Variáveis de ambiente (ou um ficheiro ``.env``)
compatíveis com o MiroFish original (LLM_API_KEY, LLM_BASE_URL,
LLM_MODEL_NAME) têm precedência sobre os valores por omissão, mas não
sobre o que o utilizador gravou na interface.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any, Dict

# ---------------------------------------------------------------------------
# Pastas
# ---------------------------------------------------------------------------


def _load_dotenv() -> None:
    """Carrega um ``.env`` simples (KEY=VALUE) sem dependências externas."""
    candidates = [Path.cwd() / ".env"]
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / ".env")
    home = os.environ.get("MIROFISH_HOME")
    if home:
        candidates.append(Path(home).expanduser() / ".env")
    else:
        candidates.append(Path.home() / "MiroFishStandalone" / ".env")
    for env_path in candidates:
        if not env_path.is_file():
            continue
        try:
            for raw in env_path.read_text(encoding="utf-8-sig").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
        except OSError:
            continue


_load_dotenv()


def data_home() -> Path:
    env = os.environ.get("MIROFISH_HOME")
    path = Path(env).expanduser() if env else Path.home() / "MiroFishStandalone"
    path.mkdir(parents=True, exist_ok=True)
    (path / "uploads").mkdir(exist_ok=True)
    (path / "exports").mkdir(exist_ok=True)
    return path


def static_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    candidate = base / "mirofish" / "static"
    if candidate.is_dir():
        return candidate
    return Path(__file__).resolve().parent / "static"


# ---------------------------------------------------------------------------
# Fornecedores de LLM (todos via API compatível com OpenAI)
# ---------------------------------------------------------------------------

PROVIDER_PRESETS: Dict[str, Dict[str, Any]] = {
    "demo": {
        "label": "Demonstração (offline, sem LLM)",
        "base_url": "",
        "model": "mirofish-demo",
        "needs_key": False,
        "notes": "Motor determinístico interno. Serve para testar o fluxo completo sem custos.",
    },
    "ollama": {
        "label": "Ollama (local, 100% offline)",
        "base_url": "http://localhost:11434/v1",
        "model": "qwen2.5:7b",
        "needs_key": False,
        "notes": "Instale o Ollama e faça 'ollama pull qwen2.5:7b' (ou outro modelo).",
    },
    "lmstudio": {
        "label": "LM Studio (local)",
        "base_url": "http://localhost:1234/v1",
        "model": "local-model",
        "needs_key": False,
        "notes": "Active o servidor local no LM Studio.",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "needs_key": True,
    },
    "anthropic": {
        "label": "Anthropic Claude (compatibilidade OpenAI)",
        "base_url": "https://api.anthropic.com/v1/",
        "model": "claude-haiku-5-5",
        "needs_key": True,
    },
    "gemini": {
        "label": "Google Gemini (compatibilidade OpenAI)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-2.5-flash",
        "needs_key": True,
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "needs_key": True,
    },
    "qwen": {
        "label": "Alibaba Qwen (DashScope)",
        "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "needs_key": True,
        "notes": "O MiroFish original recomenda qwen-plus.",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openai/gpt-4o-mini",
        "needs_key": True,
    },
    "custom": {
        "label": "Personalizado (qualquer API compatível com OpenAI)",
        "base_url": "",
        "model": "",
        "needs_key": False,
    },
}

CONTENT_LANGUAGES = {
    "pt-PT": "Português europeu (pré-AO90)",
    "pt-BR": "Português do Brasil",
    "en": "English",
    "es": "Español",
    "fr": "Français",
}

DEFAULT_SETTINGS: Dict[str, Any] = {
    # LLM
    "provider": "demo",
    "base_url": "",
    "api_key": "",
    "model": "mirofish-demo",
    "temperature": 0.7,
    "json_mode": "auto",  # auto | on | off
    "timeout": 180,
    "max_retries": 3,
    "concurrency": 4,
    # Idiomas
    "ui_language": "pt",
    "content_language": "pt-PT",
    # Grafo
    "chunk_size": 1800,
    "chunk_overlap": 150,
    "max_chunks": 40,
    # Ambiente / simulação
    "max_agents": 24,
    "crowd_agents": 8,
    "max_rounds": 12,
    "agents_batch": 3,
    "feed_size": 6,
    # Relatório
    "report_max_tool_calls": 4,
    "report_max_sections": 5,
    # Fontes web e redes sociais
    "web_max_items": 30,
    "respect_robots": True,
    "anonymize_authors": True,
    "web_user_agent": "",
    "youtube_api_key": "",
    "facebook_token": "",
    "facebook_api_version": "v26.0",
    "instagram_user_id": "",
    "x_bearer_token": "",
}

SECRET_KEYS = ("api_key", "youtube_api_key", "facebook_token", "x_bearer_token")


def _env_overrides() -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    key = os.environ.get("LLM_API_KEY")
    base = os.environ.get("LLM_BASE_URL")
    model = os.environ.get("LLM_MODEL_NAME")
    if key or base:
        out["provider"] = os.environ.get("LLM_PROVIDER", "custom")
        if base:
            out["base_url"] = base
        if key:
            out["api_key"] = key
        if model:
            out["model"] = model
    elif os.environ.get("LLM_PROVIDER"):
        out["provider"] = os.environ["LLM_PROVIDER"]
        preset = PROVIDER_PRESETS.get(out["provider"], {})
        out["base_url"] = preset.get("base_url", "")
        out["model"] = model or preset.get("model", "")
    return out


_NUMERIC_LIMITS = {
    "temperature": (0.0, 2.0, float),
    "timeout": (10, 900, int),
    "max_retries": (0, 10, int),
    "concurrency": (1, 32, int),
    "chunk_size": (400, 8000, int),
    "chunk_overlap": (0, 1000, int),
    "max_chunks": (1, 400, int),
    "max_agents": (2, 200, int),
    "crowd_agents": (0, 200, int),
    "max_rounds": (1, 200, int),
    "agents_batch": (1, 10, int),
    "feed_size": (2, 20, int),
    "report_max_tool_calls": (1, 10, int),
    "report_max_sections": (2, 10, int),
    "web_max_items": (1, 500, int),
}


class Settings:
    """Definições persistentes, seguras para múltiplas threads."""

    def __init__(self, path: Path | None = None):
        self.path = path or (data_home() / "settings.json")
        self._lock = threading.RLock()
        self._data: Dict[str, Any] = dict(DEFAULT_SETTINGS)
        self._data.update(_env_overrides())
        if self.path.is_file():
            try:
                stored = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(stored, dict):
                    self._data.update({k: v for k, v in stored.items() if k in DEFAULT_SETTINGS})
            except (OSError, json.JSONDecodeError):
                pass
        self._data = self._sanitize(self._data)

    @staticmethod
    def _sanitize(data: Dict[str, Any]) -> Dict[str, Any]:
        clean = dict(DEFAULT_SETTINGS)
        clean.update({k: v for k, v in data.items() if k in DEFAULT_SETTINGS})
        for key, (lo, hi, cast) in _NUMERIC_LIMITS.items():
            try:
                clean[key] = max(lo, min(hi, cast(clean[key])))
            except (TypeError, ValueError):
                clean[key] = DEFAULT_SETTINGS[key]
        if clean["provider"] not in PROVIDER_PRESETS:
            clean["provider"] = "custom"
        if clean["json_mode"] not in ("auto", "on", "off"):
            clean["json_mode"] = "auto"
        if clean["content_language"] not in CONTENT_LANGUAGES:
            clean["content_language"] = "pt-PT"
        if clean["ui_language"] not in ("pt", "en"):
            clean["ui_language"] = "pt"
        for key in ("base_url", "api_key", "model", "web_user_agent", "youtube_api_key", "facebook_token",
                    "facebook_api_version", "instagram_user_id", "x_bearer_token"):
            clean[key] = str(clean.get(key) or "").strip()
        if not re.match(r"^v\d+\.\d+$", clean["facebook_api_version"]):
            clean["facebook_api_version"] = DEFAULT_SETTINGS["facebook_api_version"]
        for key in ("respect_robots", "anonymize_authors"):
            v = clean.get(key)
            clean[key] = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "on", "yes", "sim")
        return clean

    def all(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def update(self, values: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            merged = dict(self._data)
            for key, value in (values or {}).items():
                if key not in DEFAULT_SETTINGS:
                    continue
                # Uma chave mascarada vinda da interface não substitui a verdadeira.
                if key in SECRET_KEYS and isinstance(value, str) and value.startswith("••"):
                    continue
                merged[key] = value
            if values and values.get("provider") and values.get("provider") != self._data.get("provider"):
                preset = PROVIDER_PRESETS.get(values["provider"], {})
                if "base_url" not in values:
                    merged["base_url"] = preset.get("base_url", "")
                if "model" not in values:
                    merged["model"] = preset.get("model", "")
            self._data = self._sanitize(merged)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
            return dict(self._data)

    def public(self) -> Dict[str, Any]:
        data = self.all()
        for k in SECRET_KEYS:
            key = data.get(k) or ""
            data[k] = ("••••" + key[-4:]) if key else ""
            data["has_" + k] = bool(key)
        return data

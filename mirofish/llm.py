"""Cliente LLM compatível com a API OpenAI (/chat/completions), sem dependências.

Funciona com OpenAI, Anthropic (camada de compatibilidade), Gemini, DeepSeek,
Qwen/DashScope, OpenRouter, Ollama, LM Studio, vLLM, etc.  Quando o
fornecedor é ``demo`` usa o motor determinístico :mod:`mirofish.mock_llm`,
que permite correr o fluxo inteiro offline.
"""

from __future__ import annotations

import json
import random
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from . import __version__
from .textutil import extract_json, strip_thinking


class LLMError(RuntimeError):
    pass


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    try:  # executáveis PyInstaller (sobretudo macOS) podem não ter certificados de sistema
        import certifi

        ctx.load_verify_locations(certifi.where())
    except Exception:
        pass
    return ctx


_SSL = None
_SSL_LOCK = threading.Lock()


def _get_ssl() -> ssl.SSLContext:
    global _SSL
    with _SSL_LOCK:
        if _SSL is None:
            _SSL = _ssl_context()
        return _SSL


UsageCallback = Callable[[str, str, int, int, int, bool], None]


class LLMClient:
    def __init__(self, settings: Dict[str, Any], usage_cb: Optional[UsageCallback] = None):
        self.settings = dict(settings)
        self.provider = self.settings.get("provider", "demo")
        self.base_url = (self.settings.get("base_url") or "").rstrip("/")
        self.api_key = self.settings.get("api_key") or ""
        self.model = self.settings.get("model") or ""
        self.temperature = float(self.settings.get("temperature", 0.7))
        self.timeout = int(self.settings.get("timeout", 180))
        self.max_retries = int(self.settings.get("max_retries", 3))
        mode = self.settings.get("json_mode", "auto")
        self._json_supported: Optional[bool] = {"on": True, "off": False}.get(mode)
        self.usage_cb = usage_cb
        self._mock = None
        if self.is_demo:
            from .mock_llm import MockLLM

            self._mock = MockLLM(self.settings.get("content_language", "pt-PT"))

    # ------------------------------------------------------------------
    @property
    def is_demo(self) -> bool:
        return self.provider == "demo"

    @property
    def label(self) -> str:
        if self.is_demo:
            return "demo"
        return f"{self.provider}:{self.model}"

    def _record(self, purpose: str, pt: int, ct: int, ms: int, ok: bool) -> None:
        if self.usage_cb:
            try:
                self.usage_cb(purpose, self.label, pt, ct, ms, ok)
            except Exception:
                pass

    # ------------------------------------------------------------------
    def chat(
        self,
        messages: List[Dict[str, str]],
        purpose: str = "general",
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        json_mode: bool = False,
        hints: Optional[Dict[str, Any]] = None,
    ) -> str:
        if self._mock is not None:
            t0 = time.time()
            out = self._mock.chat(messages, purpose=purpose, hints=hints or {}, json_mode=json_mode)
            self._record(purpose, 0, 0, int((time.time() - t0) * 1000), True)
            return out
        if not self.base_url:
            raise LLMError("URL base do LLM não configurado. Abra as Definições.")
        if not self.model:
            raise LLMError("Modelo do LLM não configurado. Abra as Definições.")

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
        }
        if max_tokens:
            payload["max_tokens"] = int(max_tokens)
        use_json = json_mode and self._json_supported is not False
        if use_json:
            payload["response_format"] = {"type": "json_object"}

        last_err: Optional[Exception] = None
        attempts = self.max_retries + 1
        for attempt in range(attempts):
            t0 = time.time()
            try:
                data = self._post("/chat/completions", payload)
                ms = int((time.time() - t0) * 1000)
                usage = data.get("usage") or {}
                choice = (data.get("choices") or [{}])[0]
                message = choice.get("message") or {}
                content = message.get("content")
                if isinstance(content, list):  # alguns fornecedores devolvem partes
                    content = "".join(
                        p.get("text", "") for p in content if isinstance(p, dict)
                    )
                content = strip_thinking(content or "")
                if not content and message.get("reasoning_content"):
                    content = strip_thinking(message.get("reasoning_content") or "")
                self._record(
                    purpose,
                    int(usage.get("prompt_tokens") or 0),
                    int(usage.get("completion_tokens") or 0),
                    ms,
                    True,
                )
                if use_json and self._json_supported is None:
                    self._json_supported = True
                if not content:
                    raise LLMError("O LLM devolveu uma resposta vazia.")
                return content
            except _HTTPError as exc:
                self._record(purpose, 0, 0, int((time.time() - t0) * 1000), False)
                last_err = exc
                if exc.status == 400 and "response_format" in payload and self._json_supported is not True:
                    # Fornecedor não suporta modo JSON: repetir sem ele.
                    self._json_supported = False
                    payload.pop("response_format", None)
                    continue
                if exc.status in (401, 403):
                    raise LLMError(f"Autenticação recusada pelo fornecedor ({exc.status}). Verifique a chave de API. {exc.body[:300]}")
                if exc.status == 404:
                    raise LLMError(f"Endpoint ou modelo não encontrado (404). Verifique o URL base e o nome do modelo. {exc.body[:300]}")
                if exc.status in (400, 413, 422):
                    raise LLMError(f"Pedido rejeitado ({exc.status}): {exc.body[:400]}")
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, LLMError) as exc:
                self._record(purpose, 0, 0, int((time.time() - t0) * 1000), False)
                last_err = exc
            if attempt < attempts - 1:
                time.sleep(min(30, (2 ** attempt) + random.random()))
        raise LLMError(f"Falha ao contactar o LLM após {attempts} tentativas: {last_err}")

    def chat_json(
        self,
        messages: List[Dict[str, str]],
        purpose: str = "general",
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        hints: Optional[Dict[str, Any]] = None,
        retries: int = 2,
    ) -> Any:
        msgs = list(messages)
        last_text = ""
        for attempt in range(retries + 1):
            text = self.chat(
                msgs,
                purpose=purpose,
                temperature=temperature if attempt == 0 else 0.2,
                max_tokens=max_tokens,
                json_mode=True,
                hints=hints,
            )
            last_text = text
            try:
                return extract_json(text)
            except ValueError:
                msgs = list(messages) + [
                    {"role": "assistant", "content": text[:4000]},
                    {
                        "role": "user",
                        "content": "A resposta anterior não era JSON válido. Responde APENAS com um objecto JSON válido, sem texto adicional nem blocos de código.",
                    },
                ]
        raise LLMError(f"O LLM não devolveu JSON válido ({purpose}). Início da resposta: {last_text[:300]}")

    # ------------------------------------------------------------------
    def _post(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        url = self.base_url + path
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"MiroFish-Standalone/{__version__}",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if "openrouter.ai" in url:
            headers["HTTP-Referer"] = "https://github.com/mirofish-standalone"
            headers["X-Title"] = "MiroFish Standalone"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            ctx = _get_ssl() if url.startswith("https") else None
            with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                err_body = ""
            if exc.code == 429 or exc.code >= 500:
                raise LLMError(f"HTTP {exc.code}: {err_body[:300]}")
            raise _HTTPError(exc.code, err_body)
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            raise LLMError(f"Resposta não-JSON do servidor: {raw[:300]}")

    def test(self) -> Dict[str, Any]:
        t0 = time.time()
        reply = self.chat(
            [
                {"role": "system", "content": "Responde em JSON."},
                {"role": "user", "content": 'Devolve exactamente o JSON {"ok": true, "msg": "pronto"}.'},
            ],
            purpose="test",
            json_mode=True,
            max_tokens=60,
            temperature=0,
        )
        ms = int((time.time() - t0) * 1000)
        try:
            parsed = extract_json(reply)
            ok = bool(parsed)
        except ValueError:
            ok = bool(reply)
        return {"ok": ok, "latency_ms": ms, "reply": reply[:200], "model": self.label}


class _HTTPError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status
        self.body = body or ""

"""
Cascade — LLM Backend
Supports: Ollama (local) · Anthropic Claude (cloud)
Streams tokens for all generation tasks.
"""
from __future__ import annotations
import json
import logging
import httpx

import config

logger = logging.getLogger("cascade.llm")

# Local models are slower than cloud APIs, and the three agents can run
# concurrently against a single Ollama instance. Keep this generous so a
# long DDL generation does not abort mid-stream.
OLLAMA_TIMEOUT = 600.0

# ── Backend detection ────────────────────────────────────────────────────────

def detect_backend() -> str:
    if config.anthropic_configured():
        return "anthropic"
    # Try Ollama
    try:
        r = httpx.get(f"{config.OLLAMA_HOST}/api/tags", timeout=3)
        if r.status_code == 200:
            return "ollama"
    except Exception:
        pass
    return "none"


BACKEND = detect_backend()
logger.info("LLM backend: %s", BACKEND)


# ── Streaming generator ──────────────────────────────────────────────────────

async def stream_text(prompt: str, system: str = "", max_tokens: int = 4096):
    """
    Async generator yielding text tokens.
    Works with both Ollama and Anthropic.
    """
    if BACKEND == "anthropic":
        async for tok in _stream_anthropic(prompt, system, max_tokens):
            yield tok
    elif BACKEND == "ollama":
        async for tok in _stream_ollama(prompt, system, max_tokens):
            yield tok
    else:
        yield "[No LLM backend configured. Add ANTHROPIC_API_KEY or start Ollama.]"


async def _stream_anthropic(prompt: str, system: str, max_tokens: int):
    import anthropic
    client = anthropic.AsyncAnthropic(api_key=config.ANTHROPIC_KEY)
    messages = [{"role": "user", "content": prompt}]
    kwargs = dict(model="claude-opus-4-5", max_tokens=max_tokens, messages=messages)
    if system:
        kwargs["system"] = system
    async with client.messages.stream(**kwargs) as stream:
        async for text in stream.text_stream:
            yield text


async def _stream_ollama(prompt: str, system: str, max_tokens: int):
    payload = {
        "model":  config.OLLAMA_MODEL,
        "prompt": f"{system}\n\n{prompt}" if system else prompt,
        "stream": True,
        "options": {"num_predict": max_tokens, "temperature": 0.3},
    }
    async with httpx.AsyncClient(timeout=OLLAMA_TIMEOUT) as client:
        async with client.stream("POST", f"{config.OLLAMA_HOST}/api/generate", json=payload) as resp:
            async for line in resp.aiter_lines():
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    tok = data.get("response", "")
                    if tok:
                        yield tok
                    if data.get("done"):
                        break
                except Exception:
                    continue


# ── One-shot (non-streaming) for internal use ────────────────────────────────

async def complete(prompt: str, system: str = "", max_tokens: int = 2048) -> str:
    result = []
    async for tok in stream_text(prompt, system, max_tokens):
        result.append(tok)
    return "".join(result)

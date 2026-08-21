"""OpenAI-compatible LLM client with routing, JSON repair, caching, cost log.

Everything here mirrors what the Node.js orchestration layer will do in
production: same endpoint style, same retry-with-repair, same cache keys
(sha256 of content + prompt version + model), same per-call cost logging.
"""
from dataclasses import dataclass, field
import hashlib
import json
import os
import re
import time

from openai import OpenAI

from .config import PRICES_PER_MTOK, PROMPT_VERSION, CACHE_DIR, RunSettings


@dataclass
class CallRecord:
    tier: str
    model: str
    input_tokens: int
    output_tokens: int
    seconds: float
    cached: bool
    cost_usd: float


@dataclass
class CostLedger:
    calls: list[CallRecord] = field(default_factory=list)

    def add(self, rec: CallRecord) -> None:
        self.calls.append(rec)

    @property
    def total_cost(self) -> float:
        return sum(c.cost_usd for c in self.calls)

    @property
    def total_tokens(self) -> tuple[int, int]:
        return (sum(c.input_tokens for c in self.calls),
                sum(c.output_tokens for c in self.calls))


def _price(model: str, in_tok: int, out_tok: int) -> float:
    pin, pout = PRICES_PER_MTOK.get(model, (0.50, 3.00))
    return (in_tok * pin + out_tok * pout) / 1_000_000


def _cache_key(*parts: str) -> str:
    return hashlib.sha256("||".join(parts).encode()).hexdigest()[:32]


def _cache_path(key: str) -> str:
    os.makedirs(CACHE_DIR, exist_ok=True)
    return os.path.join(CACHE_DIR, key + ".json")


def _strip_fences(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


class LLMClient:
    """Router supporting two providers, selected by settings.provider:
    - "gemini_openai": OpenAI-compatible endpoint (AI Studio key)
    - "vertex_express": Vertex AI Express Mode via google-genai (vertexai=True)
    Both expose the same call_json(tier=...) / embed() interface, so the
    pipeline code is provider-agnostic — same design as the Node backend.
    """

    def __init__(self, settings: RunSettings, ledger: CostLedger):
        self.settings = settings
        self.ledger = ledger
        self.provider = getattr(settings, "provider", "gemini_openai")
        if self.provider == "vertex_express":
            from google import genai
            self._genai = genai
            self._client = genai.Client(vertexai=True, api_key=settings.api_key)
        else:
            self._client = OpenAI(api_key=settings.api_key,
                                  base_url=settings.base_url)

    # ---- unified JSON chat call ----------------------------------------
    def call_json(self, tier: str, system: str, user: str,
                  max_tokens: int = 8000) -> dict:
        model = self.settings.models[tier]
        key = _cache_key(PROMPT_VERSION, self.provider, model, system, user)
        bypass = getattr(self.settings, "force_bypass_cache", False)

        if self.settings.use_cache and not bypass and os.path.exists(_cache_path(key)):
            with open(_cache_path(key), encoding="utf-8") as f:
                data = json.load(f)
            self.ledger.add(CallRecord(tier, model, 0, 0, 0.0, True, 0.0))
            return data

        t0 = time.time()
        if self.provider == "vertex_express":
            raw, in_tok, out_tok, finish_reason = self._genai_chat(model, system, user, max_tokens)
        else:
            raw, in_tok, out_tok, finish_reason = self._openai_chat(model, system, user, max_tokens)

        # If truncated due to max_tokens ceiling, record initial call tokens and retry once with increased ceiling
        if ("max_tokens" in finish_reason or "length" in finish_reason or finish_reason in ["length", "max_tokens"]) and max_tokens < 16000:
            self.ledger.add(CallRecord(tier, model, in_tok, out_tok,
                                       time.time() - t0, False,
                                       _price(model, in_tok, out_tok)))
            t0 = time.time()
            if self.provider == "vertex_express":
                raw, in_tok, out_tok, _ = self._genai_chat(model, system, user, 16000)
            else:
                raw, in_tok, out_tok, _ = self._openai_chat(model, system, user, 16000)

        clean_raw = _strip_fences(raw)
        try:
            data = json.loads(clean_raw, strict=False)
        except json.JSONDecodeError:
            try:
                data, extra = self._repair_json(model, raw)
                in_tok += extra[0]
                out_tok += extra[1]
            except json.JSONDecodeError:
                # Fallback: sanitize unescaped control characters
                sanitized = re.sub(r'[\x00-\x1f]', lambda m: '\\n' if m.group(0) == '\n' else ('\\r' if m.group(0) == '\r' else ('\\t' if m.group(0) == '\t' else '')), clean_raw)
                data = json.loads(sanitized, strict=False)

        self.ledger.add(CallRecord(tier, model, in_tok, out_tok,
                                   time.time() - t0, False,
                                   _price(model, in_tok, out_tok)))
        if self.settings.use_cache:
            with open(_cache_path(key), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        return data

    # ---- provider-specific chat backends -------------------------------
    def _openai_chat(self, model, system, user, max_tokens):
        resp = self._call_with_backoff(lambda: self._client.chat.completions.create(
            model=model, temperature=self.settings.temperature,
            max_tokens=max_tokens, response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}]))
        u = resp.usage
        choice = resp.choices[0] if resp.choices else None
        finish_reason = getattr(choice, "finish_reason", "stop") or "stop"
        return (choice.message.content if choice else "",
                getattr(u, "prompt_tokens", 0) or 0,
                getattr(u, "completion_tokens", 0) or 0,
                finish_reason)

    def _genai_chat(self, model, system, user, max_tokens):
        cfg = self._genai.types.GenerateContentConfig(
            system_instruction=system,
            temperature=self.settings.temperature,
            max_output_tokens=max_tokens,
            response_mime_type="application/json")
        resp = self._call_with_backoff(
            lambda: self._client.models.generate_content(
                model=model, contents=user, config=cfg))
        um = getattr(resp, "usage_metadata", None)
        in_tok = getattr(um, "prompt_token_count", 0) or 0
        out_tok = getattr(um, "candidates_token_count", 0) or 0

        finish_reason = "stop"
        if getattr(resp, "candidates", None) and resp.candidates:
            cand = resp.candidates[0]
            finish_reason = str(getattr(cand, "finish_reason", "STOP")).lower()

        return (resp.text or "", in_tok, out_tok, finish_reason)

    @staticmethod
    def _call_with_backoff(fn, max_retries: int = 6):
        """Retry on 429/RESOURCE_EXHAUSTED and transient network errors with exponential backoff + jitter.
        Rides out rate limits and transient connection/DNS resolution hiccups."""
        import random
        import socket
        delay = 2.0
        for attempt in range(max_retries):
            try:
                return fn()
            except Exception as e:
                msg = str(e)
                is_rate_limit = ("429" in msg or "RESOURCE_EXHAUSTED" in msg
                                  or "exhausted" in msg.lower())
                is_net_err = ("11001" in msg or "getaddrinfo" in msg.lower()
                              or "connecterror" in msg.lower() or "connection" in msg.lower()
                              or "timeout" in msg.lower()
                              or isinstance(e, (socket.gaierror, ConnectionError, TimeoutError)))

                if not (is_rate_limit or is_net_err) or attempt == max_retries - 1:
                    if is_net_err:
                        raise ConnectionError(
                            "Network Error: Unable to reach Gemini API endpoint ([Errno 11001] getaddrinfo failed). "
                            "Please verify your internet connection, DNS/proxy settings, or API server accessibility."
                        ) from e
                    raise
                time.sleep(delay + random.uniform(0, 1))
                delay = min(delay * 2, 60.0)

    def _repair_json(self, model, broken):
        """One repair attempt: ask the same model to emit valid JSON only."""
        sysmsg = ("Fix the following into strictly valid JSON. "
                  "Preserve all content. Return ONLY the JSON.")
        if self.provider == "vertex_express":
            raw, i, o, _ = self._genai_chat(model, sysmsg, broken[:60000], 8000)
        else:
            raw, i, o, _ = self._openai_chat(model, sysmsg, broken[:60000], 8000)
        clean = _strip_fences(raw)
        try:
            return json.loads(clean, strict=False), (i, o)
        except json.JSONDecodeError:
            sanitized = re.sub(r'[\x00-\x1f]', lambda m: '\\n' if m.group(0) == '\n' else ('\\r' if m.group(0) == '\r' else ('\\t' if m.group(0) == '\t' else '')), clean)
            return json.loads(sanitized, strict=False), (i, o)

    def embed(self, texts):
        model = self.settings.models["embedding"]
        if self.provider == "vertex_express":
            out = []
            for t in texts:
                r = self._client.models.embed_content(model=model, contents=t)
                out.append(list(r.embeddings[0].values))
            self.ledger.add(CallRecord("embedding", model, 0, 0, 0.0, False, 0.0))
            return out
        resp = self._client.embeddings.create(model=model, input=texts)
        n_tok = getattr(resp.usage, "prompt_tokens", 0) or 0
        self.ledger.add(CallRecord("embedding", model, n_tok, 0, 0.0, False,
                                   _price(model, n_tok, 0)))
        return [item.embedding for item in resp.data]

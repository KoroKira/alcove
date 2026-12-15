"""Embedders for the RAG eval harness.

Two implementations behind the same ``embed(texts) -> list[list[float]]``
interface:

* ``HashingEmbedder`` — deterministic, dependency-free bag-of-words +
  character n-gram hashing. It exists so the eval runs identically in CI
  and on any laptop with no model service. It is a *proxy*: it rewards
  shared vocabulary and morphology, not true synonymy, so its
  semantic-only numbers are a floor, not an estimate of production
  quality.
* ``OllamaEmbedder`` — the real production path (nomic-embed-text via a
  local Ollama, same ``/api/embeddings`` call the MCP search uses). Use it
  locally to get numbers that mean something for embedding/fusion choices.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import urllib.request
from collections.abc import Sequence

from services.hybrid_search import fold

_WORD_RE = re.compile(r"[\w][\w\-./+]*", re.UNICODE)


class HashingEmbedder:
    """Signed feature hashing over folded words and character n-grams."""

    name = "hashing"

    def __init__(self, dim: int = 512) -> None:
        if dim <= 0:
            raise ValueError("dim must be positive")
        self.dim = dim

    def _features(self, text: str) -> list[tuple[str, float]]:
        feats: list[tuple[str, float]] = []
        for word in _WORD_RE.findall(fold(text)):
            word = word.strip("-./+")
            if len(word) < 2:
                continue
            feats.append((f"w:{word}", 1.0))
            # Character n-grams give partial credit for morphology
            # (ventiler/ventilation, souder/soudure) the way a real
            # embedding would, at a lower weight than whole words.
            padded = f"#{word}#"
            for n in (3, 4):
                for i in range(len(padded) - n + 1):
                    feats.append((f"c:{padded[i:i + n]}", 0.35))
        return feats

    def embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for feature, weight in self._features(text):
            digest = hashlib.md5(feature.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[idx] += sign * weight
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0:
            return vec
        return [v / norm for v in vec]

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed_one(t) for t in texts]


class OllamaEmbedder:
    """Production embedding model through a local Ollama instance."""

    name = "ollama"

    def __init__(self, url: str = "http://localhost:11434",
                 model: str = "nomic-embed-text", timeout: float = 30.0) -> None:
        self.url = url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self._cache: dict[str, list[float]] = {}

    def embed_one(self, text: str) -> list[float]:
        if text not in self._cache:
            body = json.dumps({"model": self.model, "prompt": text}).encode("utf-8")
            req = urllib.request.Request(
                f"{self.url}/api/embeddings", data=body,
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.load(resp)
            emb = payload.get("embedding")
            if not isinstance(emb, list) or not emb:
                raise RuntimeError(f"Ollama returned no embedding for model {self.model!r}")
            self._cache[text] = [float(v) for v in emb]
        return self._cache[text]

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed_one(t) for t in texts]

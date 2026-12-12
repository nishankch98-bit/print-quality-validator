"""Decision-model backends.

OllamaBackend calls Ollama's /v1/systemone endpoint (the TypeSafe / System One
contract) with Clef-Flash. MockBackend returns deterministic fake answers in the
same shape so the UI and Excel flow can be exercised without the model; every
result it produces is labelled as mock.
"""

from __future__ import annotations

import hashlib
import os
import random
import time
from typing import Any

import httpx


class BackendError(RuntimeError):
    pass


class OllamaBackend:
    name = "ollama"

    def __init__(self, host: str, model: str, timeout: float = 300.0, keep_alive: str = "2m"):
        self.host = host.rstrip("/")
        self.model = model
        self.keep_alive = keep_alive
        self.client = httpx.Client(timeout=timeout)

    def decide(self, state: Any, images: list[str], questions: dict) -> tuple[dict, float]:
        payload = {
            "model": self.model,
            "state": state,
            "questions": questions,
            "keep_alive": self.keep_alive,
        }
        if images:
            payload["images"] = images
        start = time.perf_counter()
        try:
            resp = self.client.post(f"{self.host}/v1/systemone", json=payload)
        except httpx.HTTPError as exc:
            raise BackendError(
                f"Could not reach Ollama at {self.host} ({exc.__class__.__name__}). "
                "Is the Ollama app running?"
            ) from exc
        elapsed_ms = (time.perf_counter() - start) * 1000
        if resp.status_code >= 400:
            raise BackendError(f"Ollama returned HTTP {resp.status_code}: {resp.text[:500]}")
        try:
            body = resp.json()
        except ValueError as exc:
            raise BackendError(f"Ollama returned non-JSON response: {resp.text[:300]}") from exc
        if "answers" not in body:
            raise BackendError(f"Response has no 'answers' field: {str(body)[:300]}")
        return body, elapsed_ms

    def health(self) -> dict:
        info: dict[str, Any] = {
            "backend": self.name,
            "host": self.host,
            "model": self.model,
            "reachable": False,
            "model_available": False,
            "digest": None,
            "ollama_version": None,
        }
        try:
            info["ollama_version"] = self.client.get(f"{self.host}/api/version", timeout=3).json().get("version")
            info["reachable"] = True
            tags = self.client.get(f"{self.host}/api/tags", timeout=5).json().get("models", [])
        except (httpx.HTTPError, ValueError) as exc:
            info["error"] = f"Ollama not reachable at {self.host}: {exc.__class__.__name__}"
            return info
        wanted = self.model if ":" in self.model else f"{self.model}:latest"
        for m in tags:
            if m.get("name") == wanted or m.get("model") == wanted:
                info["model_available"] = True
                info["digest"] = (m.get("digest") or "")[:12] or None
                info["size_gb"] = round(m.get("size", 0) / 1e9, 1)
                break
        if not info["model_available"]:
            info["error"] = f"Model '{wanted}' not pulled. Run: ollama pull {wanted}"
        info.update(self.loaded())
        info["keep_alive"] = self.keep_alive
        return info

    def _wanted(self) -> str:
        return self.model if ":" in self.model else f"{self.model}:latest"

    def loaded(self) -> dict:
        """Is the model currently held in memory (Ollama /api/ps)?"""
        try:
            running = self.client.get(f"{self.host}/api/ps", timeout=3).json().get("models", [])
        except (httpx.HTTPError, ValueError):
            return {"loaded": False}
        for m in running:
            if m.get("name") == self._wanted() or m.get("model") == self._wanted():
                return {
                    "loaded": True,
                    "memory_gb": round((m.get("size_vram") or m.get("size") or 0) / 1e9, 1),
                    "unloads_at": m.get("expires_at"),
                }
        return {"loaded": False}

    def unload(self) -> dict:
        """Free the model's memory now (same as `ollama stop`)."""
        try:
            self.client.post(f"{self.host}/api/generate",
                             json={"model": self._wanted(), "keep_alive": 0}, timeout=30)
        except httpx.HTTPError as exc:
            raise BackendError(f"Could not reach Ollama to unload the model: {exc.__class__.__name__}") from exc
        for _ in range(20):
            if not self.loaded()["loaded"]:
                return {"loaded": False}
            time.sleep(0.5)
        return self.loaded()


class MockBackend:
    """Deterministic fake answers. Same image + question always gives the same probability."""

    name = "mock"

    def __init__(self, model: str = "clef-flash (MOCK)"):
        self.model = model

    def decide(self, state: Any, images: list[str], questions: dict) -> tuple[dict, float]:
        start = time.perf_counter()
        seed_base = hashlib.sha256((images[0] if images else "").encode()).hexdigest()
        answers = {}
        for qid, q in questions.items():
            rng = random.Random(f"{seed_base}:{qid}")
            if q["type"] == "noul":
                # Skew towards confident answers so the UI shows a realistic spread.
                p = rng.random() ** 2 if rng.random() < 0.6 else 1 - rng.random() ** 2
                answers[qid] = {"type": "noul", "noul": round(p, 3)}
            elif q["type"] == "choice":
                opts = list(q["criteria"].keys())
                raw = [rng.random() ** 3 for _ in opts]
                total = sum(raw)
                probs = {o: round(r / total, 3) for o, r in zip(opts, raw)}
                best = max(probs, key=probs.get)
                answers[qid] = {
                    "type": "choice",
                    "choice": best,
                    "probabilities": probs,
                    "confidence": round(probs[best], 3),
                }
            elif q["type"] == "score":
                levels = q["criteria"]
                raw = [rng.random() for _ in levels]
                total = sum(raw)
                probs = {str(i): round(r / total, 3) for i, r in enumerate(raw)}
                answers[qid] = {
                    "type": "score",
                    "score": round(sum(i * p for i, p in enumerate(probs.values())), 3),
                    "probabilities": probs,
                    "legend": {str(i): lvl for i, lvl in enumerate(levels)},
                    "confidence": round(max(probs.values()), 3),
                }
        time.sleep(random.uniform(0.03, 0.12))  # simulate inference latency
        elapsed_ms = (time.perf_counter() - start) * 1000
        return {"model": self.model, "answers": answers, "usage": {"input_tokens": None, "output_tokens": None}}, elapsed_ms

    def health(self) -> dict:
        return {
            "backend": self.name,
            "model": self.model,
            "reachable": True,
            "model_available": True,
            "digest": None,
            "loaded": False,
            "warning": "MOCK MODE: results are random sample values, not model inference.",
        }

    def loaded(self) -> dict:
        return {"loaded": False}

    def unload(self) -> dict:
        return {"loaded": False}


def make_backend():
    kind = os.environ.get("CLEF_BACKEND", "ollama").lower()
    if kind == "mock":
        return MockBackend()
    return OllamaBackend(
        host=os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
        model=os.environ.get("CLEF_MODEL", "clef-flash:9b"),
        timeout=float(os.environ.get("CLEF_TIMEOUT_S", "300")),
        keep_alive=os.environ.get("CLEF_KEEP_ALIVE", "2m"),
    )

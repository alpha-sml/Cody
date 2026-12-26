from abc import ABC, abstractmethod
import math
import os
import re
import time
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ChoiceDecision(BaseModel):
    choice: Optional[str] = None
    confidence: float = 0.0
    abstained: bool = False
    probabilities: Dict[str, float] = Field(default_factory=dict)
    latency_ms: float = 0.0
    backend: str = ""


class BoolDecision(BaseModel):
    answer: Optional[bool] = None
    confidence: float = 0.0
    abstained: bool = False
    latency_ms: float = 0.0
    backend: str = ""


class ScoredItem(BaseModel):
    item: str
    score: float


def _tokenize(text: str) -> set[str]:
    return {
        t for t in re.findall(r"[a-zA-Z0-9_]{2,}", (text or "").lower())
        if t not in {"the", "and", "for", "with", "this", "that", "from", "into", "is", "are", "was", "not", "can"}
    }


def _softmax(scores: List[float], temperature: float = 0.5) -> List[float]:
    if not scores:
        return []
    scaled = [s / max(temperature, 1e-6) for s in scores]
    m = max(scaled)
    exps = [math.exp(x - m) for x in scaled]
    total = sum(exps) or 1.0
    return [e / total for e in exps]


class System1Backend(ABC):
    name: str = "base"

    @abstractmethod
    def choose(self, state_text: str, question: str, options: List[str]) -> Dict[str, float]:
        """Return calibrated probability distribution over options."""

    @abstractmethod
    def score(self, state_text: str, question: str, items: List[str]) -> List[ScoredItem]:
        """Return items scored in [0, 1] ordered descending."""

    @abstractmethod
    def verify_bool(self, state_text: str, proposition: str) -> float:
        """Return calibrated probability P(proposition is True) in [0, 1]."""


class CalibratedLocalBackend(System1Backend):
    """Zero-dependency fast calibrated scorer mirroring Laya's typed System 1 interface."""

    name = "calibrated_local"

    def choose(self, state_text: str, question: str, options: List[str]) -> Dict[str, float]:
        if not options:
            return {}
        state_toks = _tokenize(state_text)
        raw_scores: List[float] = []
        state_lower = (state_text or "").lower()
        for opt in options:
            opt_lower = opt.lower().replace("_", " ")
            opt_toks = _tokenize(opt_lower)
            overlap = len(state_toks & opt_toks) / max(len(opt_toks), 1)
            substr_bonus = 0.75 if opt_lower and opt_lower in state_lower else 0.0
            raw_scores.append(overlap + substr_bonus)

        # If nothing matched at all, return near-uniform distribution so System 1 abstains cleanly
        if max(raw_scores) == 0.0:
            u = 1.0 / len(options)
            return {opt: round(u, 4) for opt in options}

        probs = _softmax(raw_scores, temperature=0.35)
        return {opt: round(p, 4) for opt, p in zip(options, probs)}

    def score(self, state_text: str, question: str, items: List[str]) -> List[ScoredItem]:
        if not items:
            return []
        query_toks = _tokenize(f"{state_text} {question}")
        state_lower = (state_text or "").lower()
        results: List[ScoredItem] = []
        for item in items:
            base = os.path.basename(item).lower()
            stem = os.path.splitext(base)[0]
            item_toks = _tokenize(item.replace("/", " ").replace("_", " ").replace(".", " "))
            raw = 0.0
            if base and base in state_lower:
                raw += 1.0
            elif stem and len(stem) >= 3 and stem in state_lower:
                raw += 0.65
            if query_toks and item_toks:
                raw += 0.6 * (len(query_toks & item_toks) / max(len(item_toks), 1))
            # Squash to [0, 1]
            prob = round(min(1.0, max(0.0, raw / 1.6)), 4)
            results.append(ScoredItem(item=item, score=prob))
        results.sort(key=lambda x: x.score, reverse=True)
        return results

    def verify_bool(self, state_text: str, proposition: str) -> float:
        text = (state_text or "").lower()
        prop_toks = _tokenize(proposition)
        text_toks = _tokenize(text)
        if not text.strip():
            return 0.5
        neg_hits = sum(1 for w in ("error", "failed", "exception", "bug", "syntaxerror", "todo", "fixme") if w in text)
        pos_hits = len(prop_toks & text_toks) / max(len(prop_toks), 1)
        if "clean" in proposition.lower() or "valid" in proposition.lower() or "safe" in proposition.lower():
            score = 0.72 if neg_hits == 0 else max(0.1, 0.5 - 0.15 * neg_hits)
            return round(score, 4)
        return round(min(0.95, max(0.05, 0.35 + 0.5 * pos_hits)), 4)


class LayaDecisionBackend(System1Backend):
    """Adapter for the open-source Laya System 1 decision engine (HTTP endpoint or local `laya` package).

    Imports `laya` lazily so no hard dependency is required. Falls back cleanly to
    CalibratedLocalBackend when neither `LAYA_ENDPOINT` nor the `laya` package is available.
    """

    name = "laya"

    def __init__(self, endpoint: Optional[str] = None, fallback: Optional[System1Backend] = None):
        self.endpoint = (endpoint or os.environ.get("LAYA_ENDPOINT") or "").rstrip("/")
        self._fallback = fallback or CalibratedLocalBackend()
        self._sdk = None
        if not self.endpoint:
            try:
                import laya  # type: ignore[import-not-found]
                self._sdk = laya
            except ImportError:
                self._sdk = None

    def is_available(self) -> bool:
        return bool(self.endpoint) or self._sdk is not None

    def _call_http(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not self.endpoint:
            return None
        try:
            import requests
            resp = requests.post(f"{self.endpoint}/decide", json=payload, timeout=5)
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            return None
        return None

    def choose(self, state_text: str, question: str, options: List[str]) -> Dict[str, float]:
        if self.endpoint:
            data = self._call_http({"type": "choice", "state": state_text, "question": question, "options": options})
            if isinstance(data, dict) and isinstance(data.get("probabilities"), dict):
                return {str(k): float(v) for k, v in data["probabilities"].items()}
        if self._sdk is not None and hasattr(self._sdk, "choose"):
            try:
                res = self._sdk.choose(state=state_text, question=question, options=options)
                if isinstance(res, dict) and isinstance(res.get("probabilities"), dict):
                    return {str(k): float(v) for k, v in res["probabilities"].items()}
            except Exception:
                pass
        return self._fallback.choose(state_text, question, options)

    def score(self, state_text: str, question: str, items: List[str]) -> List[ScoredItem]:
        if self.endpoint:
            data = self._call_http({"type": "score", "state": state_text, "question": question, "items": items})
            if isinstance(data, dict) and isinstance(data.get("scores"), list):
                out = [ScoredItem(item=str(x["item"]), score=float(x["score"])) for x in data["scores"] if isinstance(x, dict)]
                out.sort(key=lambda x: x.score, reverse=True)
                return out
        return self._fallback.score(state_text, question, items)

    def verify_bool(self, state_text: str, proposition: str) -> float:
        if self.endpoint:
            data = self._call_http({"type": "bool", "state": state_text, "proposition": proposition})
            if isinstance(data, dict) and data.get("probability") is not None:
                return float(data["probability"])
        return self._fallback.verify_bool(state_text, proposition)


class System1DecisionEngine:
    """Fast non-autoregressive System 1 decision engine with calibrated abstention ('null' semantics).

    When confidence falls below `abstain_threshold`, returns `abstained=True` so callers
    escalate to System 2 (generative LLM reasoning).
    """

    def __init__(
        self,
        backend: Optional[System1Backend] = None,
        abstain_threshold: float = 0.55,
    ):
        self.backend: System1Backend = backend or CalibratedLocalBackend()
        self.abstain_threshold = abstain_threshold
        self._decisions = 0
        self._abstentions = 0
        self._total_latency_ms = 0.0

    def _record(self, latency_ms: float, abstained: bool) -> None:
        self._decisions += 1
        if abstained:
            self._abstentions += 1
        self._total_latency_ms += latency_ms

    def choose(self, state_text: str, question: str, options: List[str]) -> ChoiceDecision:
        if not options:
            return ChoiceDecision(abstained=True, backend=self.backend.name)
        start = time.perf_counter()
        probs = self.backend.choose(state_text, question, options)
        latency_ms = round((time.perf_counter() - start) * 1000.0, 3)
        if not probs:
            self._record(latency_ms, True)
            return ChoiceDecision(abstained=True, latency_ms=latency_ms, backend=self.backend.name)
        best_opt, best_prob = max(probs.items(), key=lambda kv: kv[1])
        abstained = best_prob < self.abstain_threshold
        self._record(latency_ms, abstained)
        return ChoiceDecision(
            choice=None if abstained else best_opt,
            confidence=round(float(best_prob), 4),
            abstained=abstained,
            probabilities=probs,
            latency_ms=latency_ms,
            backend=self.backend.name,
        )

    def score(self, state_text: str, question: str, items: List[str], top_k: Optional[int] = None) -> List[ScoredItem]:
        start = time.perf_counter()
        scored = self.backend.score(state_text, question, items)
        latency_ms = round((time.perf_counter() - start) * 1000.0, 3)
        self._record(latency_ms, False)
        return scored[:top_k] if top_k is not None else scored

    def verify_bool(self, state_text: str, proposition: str) -> BoolDecision:
        start = time.perf_counter()
        prob = max(0.0, min(1.0, float(self.backend.verify_bool(state_text, proposition))))
        latency_ms = round((time.perf_counter() - start) * 1000.0, 3)
        conf = max(prob, 1.0 - prob)
        abstained = conf < self.abstain_threshold
        self._record(latency_ms, abstained)
        return BoolDecision(
            answer=None if abstained else (prob >= 0.5),
            confidence=round(conf, 4),
            abstained=abstained,
            latency_ms=latency_ms,
            backend=self.backend.name,
        )

    def stats(self) -> Dict[str, Any]:
        avg = round(self._total_latency_ms / self._decisions, 3) if self._decisions > 0 else 0.0
        return {
            "backend": self.backend.name,
            "decisions": self._decisions,
            "abstentions": self._abstentions,
            "avg_latency_ms": avg,
        }


def build_decision_engine(engine_type: str = "local", abstain_threshold: float = 0.55) -> System1DecisionEngine:
    kind = (engine_type or "local").lower().strip()
    if kind == "laya":
        return System1DecisionEngine(backend=LayaDecisionBackend(), abstain_threshold=abstain_threshold)
    return System1DecisionEngine(backend=CalibratedLocalBackend(), abstain_threshold=abstain_threshold)

"""Zero-dependency Python 3.9+ HTTP client for jaredpalmer/kev `/v1/systemone`.

Hybrid Gated DeltaNet Isolation Contract
----------------------------------------
Current Qwen3.5 (0.8B/4B/9B) and Qwen3.8 (27B) backbones used by `jaredpalmer/kev`
are hybrid architectures containing Gated DeltaNet layers that ignore standard
attention masks (`kev.model.is_hybrid()`). Because block-causal attention masks
cannot isolate multiple questions inside one packed sequence on hybrid backbones,
`kev` routes hybrid multi-question batches through `is_hybrid()` / `forward_rows_batch()`
(independent rows reusing the cached state prefix).

To guarantee strict cross-question isolation at the client boundary regardless of
server configuration, `KevClient.system_one()` defaults to **one question per
independent HTTP request** (`one_question_per_request=True`). Each request sends
the shared `state` with exactly one entry in `questions`, allowing `kev.serve`'s
`PrefixCache` to reuse the state prefix while guaranteeing zero cross-question
bleed. Callers may explicitly pass `one_question_per_request=False` only when
deliberately exercising server-side `is_hybrid()` / `forward_rows_batch()` packing.

Score vs. Answer Confidence Contract (`[C-SCORE-CONFIDENCE]`)
-------------------------------------------------------------
For `score` primitives (e.g., `AH-05`, `GAS-09`), `score` is the expected ordinal
level / relevance value (`sum(i * p_i)`), whereas `answer_confidence` (`max(p)`)
and `entropy_confidence` (`1 - H(p)/log(K)`) measure the model's epistemic certainty
used for abstention gating (`abstain_threshold` in `[0.75, 0.85]`). They are ALWAYS
returned as distinct fields and never merged.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import sys
import time
from typing import Any, Callable, Mapping, Sequence
import urllib.error
import urllib.request

HYBRID_ISOLATION_NOTE = (
    "Qwen3.5/Qwen3.8 hybrid backbones include Gated DeltaNet layers that ignore "
    "attention masks; kev.model.is_hybrid() routes multi-question passes through "
    "forward_rows_batch() with independent rows, and KevClient defaults to "
    "one-question-per-row independent requests for strict isolation."
)

_VALID_QUESTION_TYPES = ("choice", "score", "noul")


class KevClientError(RuntimeError):
    """Base error for KevClient operations."""


class KevConnectionError(KevClientError):
    """Raised when the local kev.serve process cannot be reached."""


class KevHTTPError(KevClientError):
    """Raised when kev.serve returns a non-2xx HTTP status."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"Kev server returned HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class KevResponseError(KevClientError):
    """Raised when kev.serve returns malformed or incomplete response JSON."""


@dataclass(frozen=True)
class NormalizedAnswer:
    """Normalized System 1 answer with explicit separation of score and confidence."""

    question_id: str
    type: str
    answer_confidence: float
    entropy_confidence: float
    probabilities: dict[str, float]
    choice: str | None = None
    score: float | None = None
    noul: float | None = None
    raw_confidence: float | None = None
    legend: dict[str, str] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a clean JSON-compatible dictionary."""
        data = asdict(self)
        if self.type != "choice":
            data.pop("choice")
        if self.type != "score":
            data.pop("score")
            data.pop("legend")
        if self.type != "noul":
            data.pop("noul")
        return data


def _require_finite_float(val: Any, field_name: str) -> float:
    """Require a non-boolean numeric value that converts to a finite float."""
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise KevResponseError(f"Field {field_name!r} must be numeric, got {type(val).__name__}.")
    try:
        fv = float(val)
    except OverflowError as exc:
        raise KevResponseError(f"Field {field_name!r} overflowed float range.") from exc
    if not math.isfinite(fv):
        raise KevResponseError(f"Field {field_name!r} must be finite, got {val!r}.")
    return fv


def _require_unit_prob(val: Any, field_name: str) -> float:
    """Require a finite numeric probability/confidence value within [0.0, 1.0]."""
    fv = _require_finite_float(val, field_name)
    if not (0.0 <= fv <= 1.0):
        raise KevResponseError(f"Field {field_name!r} must be within [0.0, 1.0], got {fv!r}.")
    return fv


def _normalize_probs(values: Sequence[float]) -> list[float]:
    if not values:
        raise KevResponseError("Probability distribution cannot be empty.")
    validated = [_require_unit_prob(v, "probabilities") for v in values]
    total = sum(validated)
    if not math.isfinite(total) or total <= 0.0:
        raise KevResponseError("Probability distribution sum must be positive.")
    return [v / total for v in validated]


def compute_answer_confidence(probs: Sequence[float]) -> float:
    """Return max(p) on the normalized distribution (consistent with Laya answer_confidence)."""
    norm = _normalize_probs(probs)
    return round(max(norm), 6)


def compute_entropy_confidence(probs: Sequence[float]) -> float:
    """Return 1 - H(p)/log(K) in [0, 1]; 1.0 when K == 1 or deterministic, 0.0 at uniform."""
    norm = _normalize_probs(probs)
    k = len(norm)
    if k <= 1:
        return 1.0
    entropy = -sum(p * math.log(p) for p in norm if p > 0.0)
    normalized_entropy = entropy / math.log(k)
    return round(max(0.0, min(1.0, 1.0 - normalized_entropy)), 6)


def requires_row_isolation(model_card: Mapping[str, Any] | None) -> bool:
    """Return True when a kev model card indicates a hybrid Qwen3.5/Qwen3.8 DeltaNet backbone.

    Conservative default: returns True when backbone architecture is unknown.
    """
    if not model_card:
        return True
    if model_card.get("is_hybrid") is True:
        return True
    if model_card.get("is_hybrid") is False:
        return False
    base = str(model_card.get("base", "")).lower()
    run = str(model_card.get("run", "")).lower()
    if any(token in base for token in ("qwen3.5", "qwen3_5", "qwen3.8", "qwen3_8")):
        return True
    if any(token in run for token in ("kev-0.8b", "kev-4b", "kev-9b", "kev-27b")):
        return True
    return True


def normalize_answer(question_id: str, raw: Mapping[str, Any]) -> NormalizedAnswer:
    """Parse one `/v1/systemone` answer object and separate `score` from `answer_confidence`."""
    if not isinstance(raw, Mapping):
        raise KevResponseError(f"Answer for {question_id!r} must be a JSON object.")

    qtype = raw.get("type")
    if qtype not in _VALID_QUESTION_TYPES:
        raise KevResponseError(f"Unsupported answer type for {question_id!r}: {qtype!r}")

    raw_conf = (
        _require_unit_prob(raw["confidence"], "confidence")
        if raw.get("confidence") is not None
        else None
    )

    if qtype == "noul":
        if "noul" not in raw:
            raise KevResponseError(f"Missing numeric 'noul' field for {question_id!r}.")
        p_true = _require_unit_prob(raw["noul"], "noul")
        p_false = round(1.0 - p_true, 6)
        probs_map = {"false": p_false, "true": round(p_true, 6)}
        probs_seq = [p_false, p_true]
        ans_conf = (
            round(_require_unit_prob(raw["answer_confidence"], "answer_confidence"), 6)
            if raw.get("answer_confidence") is not None
            else compute_answer_confidence(probs_seq)
        )
        return NormalizedAnswer(
            question_id=question_id,
            type="noul",
            noul=round(p_true, 6),
            probabilities=probs_map,
            answer_confidence=ans_conf,
            entropy_confidence=compute_entropy_confidence(probs_seq),
            raw_confidence=raw_conf,
        )

    raw_probs = raw.get("probabilities")
    if not isinstance(raw_probs, Mapping) or not raw_probs:
        raise KevResponseError(f"Missing non-empty 'probabilities' map for {question_id!r}.")
    probs_map = {
        str(k): _require_unit_prob(v, f"probabilities[{k!r}]")
        for k, v in raw_probs.items()
    }
    probs_seq = list(probs_map.values())
    ent_conf = compute_entropy_confidence(probs_seq)
    ans_conf = (
        _require_unit_prob(raw["answer_confidence"], "answer_confidence")
        if raw.get("answer_confidence") is not None
        else compute_answer_confidence(probs_seq)
    )

    if qtype == "choice":
        choice_val = raw.get("choice")
        if not isinstance(choice_val, str) or not choice_val:
            raise KevResponseError(f"Missing 'choice' label for {question_id!r}.")
        if choice_val not in probs_map:
            raise KevResponseError(
                f"Choice {choice_val!r} for {question_id!r} not in probabilities keys."
            )
        return NormalizedAnswer(
            question_id=question_id,
            type="choice",
            choice=choice_val,
            probabilities=probs_map,
            answer_confidence=round(ans_conf, 6),
            entropy_confidence=ent_conf,
            raw_confidence=raw_conf,
        )

    # qtype == "score"
    if "score" not in raw:
        raise KevResponseError(f"Missing numeric 'score' field for {question_id!r}.")
    score_val = _require_finite_float(raw.get("score"), "score")
    if score_val < 0.0:
        raise KevResponseError(
            f"Field 'score' for {question_id!r} must be >= 0.0, got {score_val!r}."
        )
    raw_legend = raw.get("legend")
    legend = {str(k): str(v) for k, v in raw_legend.items()} if isinstance(raw_legend, Mapping) else None
    return NormalizedAnswer(
        question_id=question_id,
        type="score",
        score=round(score_val, 6),
        legend=legend,
        probabilities=probs_map,
        answer_confidence=round(ans_conf, 6),
        entropy_confidence=ent_conf,
        raw_confidence=raw_conf,
    )


def _validate_questions(questions: Mapping[str, Mapping[str, Any]]) -> None:
    if not isinstance(questions, Mapping) or not questions:
        raise ValueError("questions must be a non-empty mapping.")
    for qid, qspec in questions.items():
        if not isinstance(qid, str) or not qid:
            raise ValueError(f"Invalid question id: {qid!r}")
        if not isinstance(qspec, Mapping):
            raise ValueError(f"Question {qid!r} must be a mapping.")
        qtype = qspec.get("type")
        if qtype not in _VALID_QUESTION_TYPES:
            raise ValueError(f"Question {qid!r} has unsupported type {qtype!r}.")
        if qtype == "choice":
            criteria = qspec.get("criteria")
            if not isinstance(criteria, Mapping) or not criteria:
                raise ValueError(f"Choice question {qid!r} requires a non-empty criteria dict.")
        elif qtype == "score":
            criteria = qspec.get("criteria")
            if not isinstance(criteria, list) or not criteria:
                raise ValueError(f"Score question {qid!r} requires a non-empty criteria list.")


TransportFn = Callable[[str, str, dict[str, Any] | None, float], dict[str, Any]]


class KevClient:
    """HTTP client for local `jaredpalmer/kev` `/v1/systemone` servers.

    Defaults to `one_question_per_request=True` to guarantee per-question isolation
    on Qwen3.5/Qwen3.8 hybrid DeltaNet checkpoints (`is_hybrid()` / `forward_rows_batch()`).
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8008,
        *,
        model: str = "kev-latest",
        timeout: float = 60.0,
        one_question_per_request: bool = True,
        transport: TransportFn | None = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.base_url = f"http://{self.host}:{self.port}"
        self.model = model
        self.timeout = float(timeout)
        self.one_question_per_request = bool(one_question_per_request)
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._transport = transport or self._default_transport

    def _default_transport(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/json"}
        data: bytes | None = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                raw_body = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")
            except Exception:
                detail = str(exc.reason)
            raise KevHTTPError(exc.code, detail) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise KevConnectionError(f"Failed to connect to {url}: {exc}") from exc

        try:
            parsed = json.loads(raw_body)
        except json.JSONDecodeError as exc:
            raise KevResponseError(f"Invalid JSON from {url}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise KevResponseError(f"Expected JSON object from {url}, got {type(parsed).__name__}.")
        return parsed

    def models(self) -> list[dict[str, Any]]:
        """Query `GET /v1/models` and return the model card list."""
        body = self._transport("GET", "/v1/models", None, self.timeout)
        models = body.get("models")
        if not isinstance(models, list):
            raise KevResponseError("GET /v1/models response missing 'models' list.")
        return [dict(item) for item in models if isinstance(item, Mapping)]

    def health(self) -> dict[str, Any]:
        """Return summary metadata from `/v1/models` and verify hybrid isolation status."""
        cards = self.models()
        if not cards:
            raise KevResponseError("GET /v1/models returned an empty model list.")
        primary = cards[0]
        return {
            "status": "ok",
            "run": primary.get("run"),
            "base": primary.get("base"),
            "backend": primary.get("backend"),
            "device": primary.get("device"),
            "dtype": primary.get("dtype"),
            "temperature": primary.get("temperature"),
            "requires_row_isolation": requires_row_isolation(primary),
        }

    def system_one(
        self,
        state: Any,
        questions: Mapping[str, Mapping[str, Any]],
        *,
        model: str | None = None,
        one_question_per_request: bool | None = None,
    ) -> dict[str, Any]:
        """Execute typed System 1 questions against `/v1/systemone`.

        By default (`one_question_per_request=True`), sends one independent HTTP request
        per question so each question runs in its own isolated row against the shared
        state prefix.
        """
        _validate_questions(questions)
        use_per_row = (
            self.one_question_per_request
            if one_question_per_request is None
            else bool(one_question_per_request)
        )
        req_model = model or self.model

        t0 = time.perf_counter()
        normalized_answers: dict[str, dict[str, Any]] = {}
        total_input_tokens = 0
        total_output_tokens = 0
        server_latency_ms = 0.0
        request_count = 0

        if use_per_row:
            batches = [{qid: dict(qspec)} for qid, qspec in questions.items()]
            isolation_mode = "one_question_per_request"
        else:
            batches = [{qid: dict(qspec) for qid, qspec in questions.items()}]
            isolation_mode = "server_packed_rows_batch"

        for q_batch in batches:
            payload = {
                "state": state,
                "model": req_model,
                "questions": q_batch,
            }
            resp = self._transport("POST", "/v1/systemone", payload, self.timeout)
            request_count += 1
            raw_answers = resp.get("answers")
            if not isinstance(raw_answers, Mapping):
                raise KevResponseError("POST /v1/systemone response missing 'answers' object.")
            for qid in q_batch:
                if qid not in raw_answers:
                    raise KevResponseError(
                        f"POST /v1/systemone response missing answer for {qid!r}."
                    )
                normalized_answers[qid] = normalize_answer(qid, raw_answers[qid]).to_dict()

            usage = resp.get("usage")
            if isinstance(usage, Mapping):
                total_input_tokens += int(usage.get("input_tokens", 0) or 0)
                total_output_tokens += int(usage.get("output_tokens", 0) or 0)
            if isinstance(resp.get("latency_ms"), (int, float)):
                server_latency_ms += float(resp["latency_ms"])

        wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "model": req_model,
            "backend": "kev-http",
            "isolation_mode": isolation_mode,
            "hybrid_isolation_note": HYBRID_ISOLATION_NOTE,
            "request_count": request_count,
            "answers": normalized_answers,
            "usage": {
                "input_tokens": total_input_tokens,
                "output_tokens": total_output_tokens,
            },
            "server_latency_ms": round(server_latency_ms, 2),
            "wall_latency_ms": wall_ms,
        }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Call local kev.serve /v1/systemone with one-question-per-row isolation."
    )
    parser.add_argument("--host", default="127.0.0.1", help="Server host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8008, help="Server port (default: 8008)")
    parser.add_argument("--model", default="kev-latest", help="Model name field (default: kev-latest)")
    parser.add_argument("--timeout", type=float, default=60.0, help="HTTP timeout seconds")
    parser.add_argument(
        "--packed",
        action="store_true",
        help="Send all questions in one request (relies on server is_hybrid()/forward_rows_batch())",
    )
    parser.add_argument("--health", action="store_true", help="Check GET /v1/models and exit")
    parser.add_argument("--input", help="Path to JSON file containing {state, questions} (default: stdin)")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    client = KevClient(
        host=args.host,
        port=args.port,
        model=args.model,
        timeout=args.timeout,
        one_question_per_request=not args.packed,
    )

    try:
        if args.health:
            print(json.dumps(client.health(), ensure_ascii=False))
            return 0

        if args.input:
            raw_text = Path(args.input).read_text(encoding="utf-8")
        else:
            raw_text = sys.stdin.read()
        if not raw_text.strip():
            print("[ERROR] Empty JSON input; provide {state, questions} via --input or stdin.", file=sys.stderr)
            return 2

        payload = json.loads(raw_text)
        if not isinstance(payload, Mapping) or "state" not in payload or "questions" not in payload:
            print("[ERROR] Input JSON must be an object with 'state' and 'questions'.", file=sys.stderr)
            return 2

        result = client.system_one(payload["state"], payload["questions"])
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"[ERROR] Invalid request input: {exc}", file=sys.stderr)
        return 2
    except KevClientError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Validation pipeline: load checks, preprocess the screenshot, ask Clef, interpret answers, time everything."""

from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image

from .backends import BackendError

ROOT = Path(__file__).resolve().parent.parent
CHECKS_PATH = Path(os.environ.get("PQV_CHECKS", ROOT / "checks.json"))
HISTORY_DIR = CHECKS_PATH.parent / "checks_history"
DEFAULT_MAX_EDGE = int(os.environ.get("PQV_MAX_EDGE", "2048"))
MODES = ("joint", "per_check")
QUESTION_TYPES = ("noul", "choice", "score")
ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


# --------------------------------------------------------------------------- checks config


def validate_checks(cfg: Any) -> list[str]:
    """Return a list of human-readable problems; empty list means the config is usable."""
    errs: list[str] = []
    if not isinstance(cfg, dict):
        return ["Config must be a JSON object"]
    sc = cfg.get("state_context")
    if not isinstance(sc, (dict, str)) or not sc:
        errs.append("state_context must be a non-empty object or string")
    checks = cfg.get("checks")
    if not isinstance(checks, list) or not checks:
        return errs + ["checks must be a non-empty list"]
    if len(checks) > 64:
        errs.append("Clef accepts at most 64 questions per request")
    seen = set()
    for i, c in enumerate(checks):
        name = c.get("id") if isinstance(c, dict) else None
        where = f"Check {i + 1} ({name or 'no id'})"
        if not isinstance(c, dict):
            errs.append(f"{where}: must be an object")
            continue
        if not isinstance(name, str) or not ID_RE.match(name):
            errs.append(f"{where}: id must be 1-100 letters, digits, '_', '.' or '-'")
        elif name in seen:
            errs.append(f"{where}: duplicate id")
        seen.add(name)
        if not str(c.get("label", "")).strip():
            errs.append(f"{where}: label is empty")
        if not str(c.get("instructions", "")).strip():
            errs.append(f"{where}: question (instructions) is empty")
        t = c.get("threshold", 0.5)
        if not isinstance(t, (int, float)) or not 0 < t < 1:
            errs.append(f"{where}: threshold must be between 0 and 1")
        kind = c.get("type")
        crit = c.get("criteria")
        if kind not in QUESTION_TYPES:
            errs.append(f"{where}: type must be one of {', '.join(QUESTION_TYPES)}")
        elif kind == "noul" and crit is not None:
            if not isinstance(crit, dict) or set(crit) != {"true", "false"}:
                errs.append(f"{where}: yes/no criteria must have exactly 'true' and 'false'")
            elif not all(str(v or "").strip() for v in crit.values()):
                errs.append(f"{where}: 'true' and 'false' descriptions must not be empty")
        elif kind == "choice":
            if not isinstance(crit, dict) or not 2 <= len(crit) <= 26:
                errs.append(f"{where}: choice criteria need 2-26 options")
            else:
                flags = c.get("flag_options") or []
                if not flags or not set(flags) <= set(crit):
                    errs.append(f"{where}: flag_options must list at least one of {', '.join(crit)}")
        elif kind == "score":
            if not isinstance(crit, list) or not 2 <= len(crit) <= 10:
                errs.append(f"{where}: score criteria need 2-10 levels")
    return errs


def _hash(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()[:12]


def load_checks() -> dict:
    """Re-read on every call so checks.json can be tuned without restarting the server."""
    raw = CHECKS_PATH.read_bytes()
    cfg = json.loads(raw)
    errs = validate_checks(cfg)
    if errs:
        raise ValueError("checks.json is invalid: " + "; ".join(errs))
    cfg["sha256"] = _hash(raw)
    return cfg


def prepare_draft(cfg: dict) -> dict:
    """Validate an unsaved config sent from the Prompts tab."""
    errs = validate_checks(cfg)
    if errs:
        raise ValueError("Draft prompts are invalid: " + "; ".join(errs))
    draft = copy.deepcopy(cfg)
    draft.pop("sha256", None)
    draft["sha256"] = _hash(json.dumps(draft, sort_keys=True).encode())
    draft["version"] = "draft"
    return draft


def _next_version(current: str) -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    m = re.match(rf"^{today}\.(\d+)$", current or "")
    return f"{today}.{int(m.group(1)) + 1}" if m else f"{today}.1"


def save_checks(cfg: dict, note: str = "") -> dict:
    """Archive the current checks.json, then write cfg as the next version."""
    errs = validate_checks(cfg)
    if errs:
        raise ValueError("; ".join(errs))
    current = load_checks()
    HISTORY_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    (HISTORY_DIR / f"checks_{current['version']}_{stamp}.json").write_bytes(CHECKS_PATH.read_bytes())
    body = {k: v for k, v in copy.deepcopy(cfg).items() if k not in ("sha256", "version", "saved_at", "change_note")}
    for c in body["checks"]:
        c.pop("saved_threshold", None)
    new = {
        "version": _next_version(current.get("version", "")),
        "saved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "change_note": note.strip(),
        **body,
    }
    CHECKS_PATH.write_text(json.dumps(new, indent=2, ensure_ascii=False) + "\n")
    return load_checks()


def list_history() -> list[dict]:
    out = []
    for p in sorted(HISTORY_DIR.glob("checks_*.json"), reverse=True):
        try:
            cfg = json.loads(p.read_bytes())
        except ValueError:
            continue
        out.append({
            "file": p.name, "version": cfg.get("version"), "saved_at": cfg.get("saved_at"),
            "change_note": cfg.get("change_note", ""), "checks": len(cfg.get("checks", [])),
        })
    return out


def read_history(name: str) -> dict:
    if not re.fullmatch(r"checks_[A-Za-z0-9_.-]+\.json", name):
        raise ValueError("Invalid history file name")
    return json.loads((HISTORY_DIR / name).read_bytes())


def with_thresholds(cfg: dict, thresholds: dict | None) -> dict:
    """Copy of cfg with check thresholds replaced (used for slider values)."""
    out = copy.deepcopy(cfg)
    for c in out["checks"]:
        c["saved_threshold"] = c.get("threshold", 0.5)
        t = (thresholds or {}).get(c["id"])
        if isinstance(t, (int, float)) and 0 < t < 1:
            c["threshold"] = round(float(t), 4)
    return out


# --------------------------------------------------------------------------- image + request


def preprocess(data: bytes, max_edge: int = DEFAULT_MAX_EDGE) -> dict:
    """Decode the image, downscale only if it exceeds max_edge, and base64 it.

    Images that are already PNG/JPEG/WebP and within size are sent byte-for-byte,
    so blur/pixelation checks see exactly what the user uploaded.
    """
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as exc:  # noqa: BLE001 - Pillow raises many types
        raise ValueError("Not a readable PNG, JPEG or WebP image") from exc
    fmt = (img.format or "").upper()
    width, height = img.size
    resized = False
    if max_edge and max(width, height) > max_edge:
        scale = max_edge / max(width, height)
        img = img.convert("RGB").resize((round(width * scale), round(height * scale)), Image.LANCZOS)
        resized = True
    if resized or fmt not in ("PNG", "JPEG", "WEBP"):
        if img.mode not in ("RGB", "RGBA", "L"):
            img = img.convert("RGBA")
        buf = io.BytesIO()
        img.save(buf, "PNG")
        payload = buf.getvalue()
    else:
        payload = data
    return {
        "b64": base64.b64encode(payload).decode("ascii"),
        "width": width,
        "height": height,
        "sent_width": img.size[0],
        "sent_height": img.size[1],
        "resized": resized,
        "format": fmt,
        "sha256": hashlib.sha256(data).hexdigest()[:16],
    }


def build_state(cfg: dict, meta: dict, pre: dict) -> dict:
    sc = cfg["state_context"]
    state = dict(sc) if isinstance(sc, dict) else {"context": sc}
    product = {k: v for k, v in (("type", meta.get("product_type")), ("print_size", meta.get("print_size"))) if v}
    if product:
        state["product"] = product
    state["screenshot"] = {"width_px": pre["width"], "height_px": pre["height"]}
    return state


def build_question(check: dict) -> dict:
    q = {"type": check["type"], "instructions": check["instructions"]}
    if check.get("criteria") is not None:
        q["criteria"] = check["criteria"]
    return q


# --------------------------------------------------------------------------- answers


def interpret(check: dict, answer: dict | None) -> dict:
    """Turn a raw Clef answer into a Flag/Pass verdict with the probability that the issue is present."""
    out = {
        "id": check["id"],
        "label": check["label"],
        "type": check["type"],
        "threshold": check.get("threshold", 0.5),
        "probability": None,
        "verdict": "Error",
        "detail": None,
        # The definition that produced this answer, so the UI can explain it.
        "description": check.get("description", ""),
        "instructions": check["instructions"],
        "criteria": check.get("criteria"),
        "flag_options": check.get("flag_options"),
    }
    if not answer:
        out["detail"] = "No answer returned for this check"
        return out
    kind = answer.get("type", check["type"])
    if kind == "noul":
        p = answer.get("noul")
    elif kind == "choice":
        probs = answer.get("probabilities") or {}
        p = sum(float(probs.get(o, 0)) for o in check.get("flag_options", []))
        out["detail"] = {"choice": answer.get("choice"), "probabilities": probs, "confidence": answer.get("confidence")}
    elif kind == "score":
        # Normalise the probability-weighted level to 0..1; higher level = worse.
        levels = len(check.get("criteria") or []) or 2
        p = float(answer.get("score", 0)) / (levels - 1)
        out["detail"] = {"score": answer.get("score"), "probabilities": answer.get("probabilities")}
    else:
        out["detail"] = f"Unsupported answer type: {kind}"
        return out
    if p is None:
        out["detail"] = f"Answer missing probability: {answer}"
        return out
    p = max(0.0, min(1.0, float(p)))
    out["probability"] = round(p, 4)
    out["verdict"] = "Flag" if p >= out["threshold"] else "Pass"
    return out


def finalise(result: dict) -> dict:
    """Recompute flagged_count / overall / status from the per-check verdicts."""
    rows = result.get("results", [])
    if result.get("status") == "error" and not rows:
        return result
    flagged = [r for r in rows if r["verdict"] == "Flag"]
    errored = [r for r in rows if r["verdict"] == "Error"]
    result["flagged_count"] = len(flagged)
    result["overall"] = "Error" if errored and not flagged else ("Flag" if flagged else "Pass")
    if errored:
        result["status"] = "partial"
        result["error"] = f"{len(errored)} check(s) returned no usable answer"
    else:
        result["status"] = "ok"
    return result


def apply_thresholds(results: list[dict], thresholds: dict | None) -> list[dict]:
    """Re-score saved results with new thresholds without calling the model again."""
    out = copy.deepcopy(results)
    if not thresholds:
        return out
    for res in out:
        for r in res.get("results", []):
            t = thresholds.get(r["id"])
            if not isinstance(t, (int, float)) or not 0 < t < 1:
                continue
            r["threshold"] = round(float(t), 4)
            if r.get("probability") is not None:
                r["verdict"] = "Flag" if r["probability"] >= r["threshold"] else "Pass"
        if res.get("results"):
            finalise(res)
    return out


# --------------------------------------------------------------------------- pipeline


def run_validation(
    backend,
    data: bytes,
    filename: str,
    meta: dict | None = None,
    mode: str = "joint",
    max_edge: int = DEFAULT_MAX_EDGE,
    cfg: dict | None = None,
) -> dict:
    """Run every check against one screenshot. Never raises: errors are returned in the result."""
    meta = meta or {}
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    cfg = cfg or load_checks()
    checks = cfg["checks"]
    t0 = time.perf_counter()
    result: dict[str, Any] = {
        "filename": filename,
        "product_type": meta.get("product_type") or "",
        "print_size": meta.get("print_size") or "",
        "mode": mode,
        "backend": backend.name,
        "model": backend.model,
        "checks_version": cfg.get("version"),
        "checks_sha256": cfg["sha256"],
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": "ok",
        "error": None,
        "results": [],
        "timings": {},
        "usage": {},
    }
    try:
        pre = preprocess(data, max_edge)
    except ValueError as exc:
        result.update(status="error", error=str(exc))
        result["timings"] = {"total_ms": round((time.perf_counter() - t0) * 1000, 1)}
        return result
    t1 = time.perf_counter()
    result.update(
        width=pre["width"], height=pre["height"],
        sent_width=pre["sent_width"], sent_height=pre["sent_height"],
        resized=pre["resized"], image_sha256=pre["sha256"],
    )
    state = build_state(cfg, meta, pre)
    answers: dict[str, dict] = {}
    per_check_ms: dict[str, float] = {}
    input_tokens = 0
    calls = 0
    try:
        if mode == "joint":
            body, ms = backend.decide(state, [pre["b64"]], {c["id"]: build_question(c) for c in checks})
            answers = body.get("answers", {})
            input_tokens = (body.get("usage") or {}).get("input_tokens") or 0
            inference_ms = ms
            calls = 1
        else:
            inference_ms = 0.0
            for c in checks:
                body, ms = backend.decide(state, [pre["b64"]], {c["id"]: build_question(c)})
                answers.update(body.get("answers", {}))
                input_tokens += (body.get("usage") or {}).get("input_tokens") or 0
                per_check_ms[c["id"]] = round(ms, 1)
                inference_ms += ms
                calls += 1
    except BackendError as exc:
        result.update(status="error", error=str(exc))
        result["timings"] = {
            "preprocess_ms": round((t1 - t0) * 1000, 1),
            "total_ms": round((time.perf_counter() - t0) * 1000, 1),
        }
        return result
    t2 = time.perf_counter()
    for c in checks:
        r = interpret(c, answers.get(c["id"]))
        if c["id"] in per_check_ms:
            r["inference_ms"] = per_check_ms[c["id"]]
        result["results"].append(r)
    t3 = time.perf_counter()
    result["timings"] = {
        "preprocess_ms": round((t1 - t0) * 1000, 1),
        "inference_ms": round(inference_ms, 1),
        "postprocess_ms": round((t3 - t2) * 1000, 1),
        "total_ms": round((t3 - t0) * 1000, 1),
        "model_calls": calls,
    }
    result["usage"] = {"input_tokens": input_tokens or None}
    return finalise(result)


def warmup(backend) -> float:
    """Load the model into memory so the first real result is not inflated by load time."""
    img = Image.new("RGB", (64, 64), "white")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    _, ms = backend.decide(
        "Warm-up request.",
        [base64.b64encode(buf.getvalue()).decode("ascii")],
        {"warm": {"type": "noul", "instructions": "Is the image entirely white?"}},
    )
    return round(ms, 1)

"""FastAPI server for the Print Quality Validator POC.

Run:  ./run.sh            (live Clef-Flash via Ollama)
      CLEF_BACKEND=mock ./run.sh   (UI/Excel testing without the model)
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from pqv.backends import BackendError, make_backend
from pqv.core import (
    DEFAULT_MAX_EDGE, MODES, ROOT, apply_thresholds, list_history, load_checks, prepare_draft,
    read_history, run_validation, save_checks, warmup, with_thresholds,
)
from pqv.excel import parse_manifest, results_xlsx, suggest_thresholds, summarise, template_xlsx

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

backend = make_backend()
app = FastAPI(title="Print Quality Validator")


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/health")
def health():
    info = backend.health()
    cfg = load_checks()
    info.update(checks_version=cfg.get("version"), checks_sha256=cfg["sha256"],
                check_count=len(cfg["checks"]), max_edge=DEFAULT_MAX_EDGE)
    return info


@app.get("/api/model")
def model_state():
    return backend.loaded()


@app.post("/api/model/stop")
def model_stop():
    try:
        return backend.unload()
    except BackendError as exc:
        raise HTTPException(502, str(exc)) from exc


# ------------------------------------------------------------------ prompts / checks


@app.get("/api/checks")
def checks():
    return load_checks()


@app.post("/api/checks")
def checks_save(payload: dict = Body(...)):
    """Save a new version of checks.json (prompts and/or thresholds). The old one is archived."""
    cfg = payload.get("config")
    if not isinstance(cfg, dict):
        raise HTTPException(400, "Body must be {config: {...}, note: '...'}")
    return save_checks(cfg, payload.get("note") or "")


@app.get("/api/checks/history")
def checks_history():
    return list_history()


@app.get("/api/checks/history/{name}")
def checks_history_file(name: str):
    try:
        return read_history(name)
    except FileNotFoundError as exc:
        raise HTTPException(404, "No such version") from exc


# ------------------------------------------------------------------ validation


@app.post("/api/warmup")
def do_warmup():
    try:
        return {"warmup_ms": warmup(backend)}
    except BackendError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.post("/api/validate")
def validate(
    file: UploadFile = File(...),
    product_type: str = Form(""),
    print_size: str = Form(""),
    mode: str = Form("joint"),
    checks_json: str = Form(""),
):
    """Validate one screenshot. checks_json (optional) runs unsaved draft prompts instead of checks.json."""
    if mode not in MODES:
        raise HTTPException(400, f"mode must be one of {MODES}")
    data = file.file.read()
    if not data:
        raise HTTPException(400, "Empty file")
    cfg = None
    if checks_json.strip():
        try:
            cfg = prepare_draft(json.loads(checks_json))
        except json.JSONDecodeError as exc:
            raise HTTPException(400, f"checks_json is not valid JSON: {exc}") from exc
    return run_validation(
        backend, data, file.filename or "upload",
        {"product_type": product_type, "print_size": print_size}, mode=mode, cfg=cfg,
    )


# ------------------------------------------------------------------ batch / Excel


@app.post("/api/manifest")
def manifest(file: UploadFile = File(...)):
    try:
        return parse_manifest(file.file.read(), load_checks())
    except Exception as exc:  # noqa: BLE001 - surface any parse error to the user
        raise HTTPException(400, f"Could not read manifest: {exc}") from exc


@app.post("/api/summary")
def summary(payload: dict = Body(...)):
    """Batch metrics. Optional `thresholds` {check_id: 0..1} re-scores results with slider values."""
    th = payload.get("thresholds")
    return summarise(apply_thresholds(payload.get("results", []), th), with_thresholds(load_checks(), th))


@app.post("/api/suggest-thresholds")
def suggest(payload: dict = Body(...)):
    return suggest_thresholds(payload.get("results", []), load_checks())


@app.post("/api/export")
def export(payload: dict = Body(...)):
    results = payload.get("results", [])
    if not results:
        raise HTTPException(400, "No results to export")
    th = payload.get("thresholds")
    cfg = with_thresholds(load_checks(), th)
    meta = _run_meta(payload.get("run_meta") or {})
    if th:
        changed = {c["id"]: c["threshold"] for c in cfg["checks"] if c["threshold"] != c["saved_threshold"]}
        meta["thresholds_changed_from_saved"] = json.dumps(changed) if changed else "none"
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    return Response(
        results_xlsx(apply_thresholds(results, th), cfg, meta), media_type=XLSX,
        headers={"Content-Disposition": f'attachment; filename="pqv_results_{stamp}.xlsx"'},
    )


@app.get("/api/template.xlsx")
def template():
    return Response(
        template_xlsx(load_checks()), media_type=XLSX,
        headers={"Content-Disposition": 'attachment; filename="pqv_manifest_template.xlsx"'},
    )


def _run_meta(extra: dict) -> dict:
    h = backend.health()
    meta = {
        "exported_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "backend": backend.name,
        "model": backend.model,
        "model_digest": h.get("digest"),
        "ollama_host": getattr(backend, "host", None),
        "ollama_version": h.get("ollama_version"),
        "max_edge_px": DEFAULT_MAX_EDGE,
    }
    meta.update({k: v for k, v in extra.items() if k not in meta})
    return meta


@app.exception_handler(ValueError)
def value_error(_, exc: ValueError):
    return JSONResponse({"detail": str(exc)}, status_code=400)

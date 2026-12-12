"""Excel I/O: dataset manifest template, manifest parsing, scoring against labels, results workbook."""

from __future__ import annotations

import io
from pathlib import PurePath
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

FLAG_FILL = PatternFill("solid", fgColor="F8D7DA")
PASS_FILL = PatternFill("solid", fgColor="D4EDDA")
ERR_FILL = PatternFill("solid", fgColor="FFF3CD")
MISMATCH_FILL = PatternFill("solid", fgColor="F5C2C7")
HEADER_FILL = PatternFill("solid", fgColor="1F2937")
HEADER_FONT = Font(bold=True, color="FFFFFF")

FLAG_WORDS = {"flag", "fail", "issue", "yes", "y", "true", "1", "unintentional", "x"}
PASS_WORDS = {"pass", "ok", "no", "n", "false", "0", "intentional", "none", "-"}


def normalise_label(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip().lower()
    if s == "":
        return None
    if s in FLAG_WORDS:
        return "Flag"
    if s in PASS_WORDS:
        return "Pass"
    raise ValueError(f"Unrecognised label '{value}'. Use Flag or Pass.")


def basename(name: str) -> str:
    return PurePath(str(name).replace("\\", "/")).name.strip().lower()


# --------------------------------------------------------------------------- template


def template_xlsx(cfg: dict) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Manifest"
    headers = ["filename", "product_type", "print_size", "notes"] + [f"expected_{c['id']}" for c in cfg["checks"]]
    ws.append(headers)
    ws.append(
        ["business_card_front.png", "Business card", "3.5 x 2 in", "White strip on right edge"]
        + ["Flag" if c["id"] in ("unintended_white_lines", "border_intent", "insufficient_bleed") else "Pass" for c in cfg["checks"]]
    )
    _style_header(ws, len(headers))
    dv = DataValidation(type="list", formula1='"Flag,Pass"', allow_blank=True)
    dv.error = "Use Flag or Pass (leave blank if not labelled)"
    ws.add_data_validation(dv)
    first, last = get_column_letter(5), get_column_letter(len(headers))
    dv.add(f"{first}2:{last}1000")
    for i, h in enumerate(headers, start=1):
        ws.column_dimensions[get_column_letter(i)].width = max(14, len(h) + 2)
    ws.freeze_panes = "B2"

    info = wb.create_sheet("How to use")
    rows = [
        ["Print Quality Validator - dataset manifest"],
        [],
        ["1. One row per screenshot. 'filename' must match the uploaded image file name (case-insensitive, folder ignored)."],
        ["2. product_type and print_size are optional context passed to the model."],
        ["3. expected_* columns are your ground-truth labels: Flag = the issue IS present, Pass = it is NOT. Leave blank if unsure."],
        ["4. For expected_border_intent: Flag = unintentional border; Pass = no border or an intentional one."],
        ["5. Upload this file with the images in the Batch tab (or use batch.py). The results workbook scores the model against these labels."],
        [],
        ["Check id", "Label", "Question asked to Clef-Flash"],
    ] + [[c["id"], c["label"], c["instructions"]] for c in cfg["checks"]]
    for r in rows:
        info.append(r)
    info["A1"].font = Font(bold=True, size=14)
    for cell in info[9]:
        cell.font = Font(bold=True)
    info.column_dimensions["A"].width = 28
    info.column_dimensions["B"].width = 36
    info.column_dimensions["C"].width = 120
    return _save(wb)


# --------------------------------------------------------------------------- manifest


def parse_manifest(data: bytes, cfg: dict) -> dict:
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb["Manifest"] if "Manifest" in wb.sheetnames else wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise ValueError("Manifest is empty")
    headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
    if "filename" not in headers:
        raise ValueError("Manifest needs a 'filename' column in the first row")
    idx = {h: i for i, h in enumerate(headers) if h}
    check_ids = [c["id"] for c in cfg["checks"]]
    unknown = [h for h in headers if h.startswith("expected_") and h[len("expected_"):] not in check_ids]
    out, problems = [], []
    for n, row in enumerate(rows[1:], start=2):
        get = lambda k: row[idx[k]] if k in idx and idx[k] < len(row) else None  # noqa: E731
        fname = get("filename")
        if fname is None or str(fname).strip() == "":
            continue
        expected = {}
        for cid in check_ids:
            try:
                expected[cid] = normalise_label(get(f"expected_{cid}"))
            except ValueError as exc:
                problems.append(f"Row {n}, expected_{cid}: {exc}")
                expected[cid] = None
        out.append({
            "filename": str(fname).strip(),
            "key": basename(fname),
            "product_type": str(get("product_type") or "").strip(),
            "print_size": str(get("print_size") or "").strip(),
            "notes": str(get("notes") or "").strip(),
            "expected": expected,
        })
    if unknown:
        problems.append(f"Ignored columns with no matching check: {', '.join(unknown)}")
    keys = [r["key"] for r in out]
    dupes = sorted({k for k in keys if keys.count(k) > 1})
    if dupes:
        problems.append(f"Duplicate filenames (last row wins): {', '.join(dupes)}")
    return {"rows": out, "warnings": problems}


# --------------------------------------------------------------------------- scoring


def _pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 1)


def _confusion(pairs: list[tuple[str, str]]) -> dict:
    tp = sum(1 for p, e in pairs if p == "Flag" and e == "Flag")
    fp = sum(1 for p, e in pairs if p == "Flag" and e == "Pass")
    tn = sum(1 for p, e in pairs if p == "Pass" and e == "Pass")
    fn = sum(1 for p, e in pairs if p == "Pass" and e == "Flag")
    n = tp + fp + tn + fn
    prec = tp / (tp + fp) if tp + fp else None
    rec = tp / (tp + fn) if tp + fn else None
    f1 = 2 * prec * rec / (prec + rec) if prec and rec else (0.0 if prec == 0 or rec == 0 else None)
    return {
        "n": n, "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "accuracy": round((tp + tn) / n, 4) if n else None,
        "precision": round(prec, 4) if prec is not None else None,
        "recall": round(rec, 4) if rec is not None else None,
        "f1": round(f1, 4) if f1 is not None else None,
    }


def _by_check(results: list[dict], cid: str) -> list[tuple[dict, dict]]:
    out = []
    for res in results:
        for r in res.get("results", []):
            if r["id"] == cid:
                out.append((res, r))
    return out


def summarise(results: list[dict], cfg: dict) -> dict:
    ok = [r for r in results if r.get("status") in ("ok", "partial")]
    inf = [r["timings"]["inference_ms"] for r in ok if r.get("timings", {}).get("inference_ms") is not None]
    tot = [r["timings"]["total_ms"] for r in ok if r.get("timings", {}).get("total_ms") is not None]

    def stats(v):
        return {
            "n": len(v),
            "mean_ms": round(sum(v) / len(v), 1) if v else None,
            "p50_ms": _pct(v, 0.5), "p95_ms": _pct(v, 0.95),
            "min_ms": round(min(v), 1) if v else None, "max_ms": round(max(v), 1) if v else None,
            "sum_ms": round(sum(v), 1) if v else None,
        }

    per_check = []
    for c in cfg["checks"]:
        items = _by_check(ok, c["id"])
        flagged = sum(1 for _, r in items if r["verdict"] == "Flag")
        pairs = [
            (r["verdict"], (res.get("expected") or {}).get(c["id"]))
            for res, r in items
            if r["verdict"] in ("Flag", "Pass") and (res.get("expected") or {}).get(c["id"]) in ("Flag", "Pass")
        ]
        per_check.append({
            "id": c["id"], "label": c["label"], "threshold": c.get("threshold", 0.5),
            "evaluated": len(items), "flagged": flagged, "labelled": len(pairs),
            **_confusion(pairs),
        })
    labelled_pairs = [
        (row["verdict"], row_exp)
        for pc in cfg["checks"]
        for res, row in _by_check(ok, pc["id"])
        if row["verdict"] in ("Flag", "Pass")
        and (row_exp := (res.get("expected") or {}).get(pc["id"])) in ("Flag", "Pass")
    ]
    return {
        "images": len(results),
        "succeeded": len(ok),
        "failed": len(results) - len(ok),
        "flagged_images": sum(1 for r in ok if r.get("overall") == "Flag"),
        "inference": stats(inf),
        "total": stats(tot),
        "per_check": per_check,
        "overall_labelled": _confusion(labelled_pairs),
    }


def threshold_sweep(results: list[dict], cfg: dict) -> list[dict]:
    rows = []
    for c in cfg["checks"]:
        pts = [
            (r["probability"], (res.get("expected") or {}).get(c["id"]))
            for res, r in _by_check(results, c["id"])
            if r.get("probability") is not None and (res.get("expected") or {}).get(c["id"]) in ("Flag", "Pass")
        ]
        if not pts:
            continue
        for t100 in range(5, 100, 5):
            t = t100 / 100
            m = _confusion([("Flag" if p >= t else "Pass", e) for p, e in pts])
            rows.append({"check_id": c["id"], "label": c["label"], "threshold": t, **m})
    return rows


def suggest_thresholds(results: list[dict], cfg: dict, min_labels: int = 30) -> dict:
    """Per check, the threshold that best matches the labels.

    Maximises F1 when the labelled set contains at least one Flag, otherwise accuracy.
    When several thresholds tie, the middle of the tied range is used, so the cut sits
    between the two classes rather than hugging one of them.
    """
    out = {}
    for c in cfg["checks"]:
        pts = [
            (r["probability"], (res.get("expected") or {}).get(c["id"]))
            for res, r in _by_check(results, c["id"])
            if r.get("probability") is not None and (res.get("expected") or {}).get(c["id"]) in ("Flag", "Pass")
        ]
        if not pts:
            continue
        positives = sum(1 for _, e in pts if e == "Flag")
        metric = "f1" if positives else "accuracy"

        def score(t):
            m = _confusion([("Flag" if p >= t else "Pass", e) for p, e in pts])
            return (m[metric] or 0.0, m["accuracy"] or 0.0), m

        grid = [t / 100 for t in range(5, 96)]
        scored = [(t, *score(t)) for t in grid]
        best_key = max(s[1] for s in scored)
        tied = [t for t, k, _ in scored if k == best_key]
        pick = tied[len(tied) // 2]
        _, best = score(pick)
        current = c.get("threshold", 0.5)
        _, cur = score(current)
        # If the best-F1 threshold would lower accuracy, the labels can't separate this check;
        # recommend keeping the current threshold instead of a misleading "improvement".
        keep = (best["accuracy"] or 0) < (cur["accuracy"] or 0)
        out[c["id"]] = {
            "label": c["label"], "threshold": current if keep else pick, "best_f1_threshold": pick,
            "keep_current": keep, "current": current, "labelled": len(pts),
            "positives": positives, "metric": metric,
            "accuracy": cur["accuracy"] if keep else best["accuracy"], "f1": cur["f1"] if keep else best["f1"],
            "current_accuracy": cur["accuracy"], "current_f1": cur["f1"],
            "tied_range": [tied[0], tied[-1]],
            "warning": f"Only {len(pts)} labelled images - treat as a starting point" if len(pts) < min_labels else None,
        }
    return out


# --------------------------------------------------------------------------- results workbook


def results_xlsx(results: list[dict], cfg: dict, run_meta: dict) -> bytes:
    summary = summarise(results, cfg)
    wb = Workbook()

    # Summary
    ws = wb.active
    ws.title = "Summary"
    ws.append(["Print Quality Validator - batch results"])
    ws["A1"].font = Font(bold=True, size=14)
    if run_meta.get("backend") == "mock":
        ws.append(["MOCK MODE - these are random sample values, NOT model inference. Do not use for evaluation."])
        ws["A2"].font = Font(bold=True, color="C00000")
    ws.append([])
    ws.append(["Images", summary["images"], "Succeeded", summary["succeeded"], "Failed", summary["failed"],
               "Images with >=1 flag", summary["flagged_images"]])
    ws.append([])
    ws.append(["Timing (ms)", "n", "mean", "p50", "p95", "min", "max", "sum"])
    _style_header(ws, 8, row=ws.max_row)
    for name, key in (("Model inference per image", "inference"), ("End-to-end per image", "total")):
        s = summary[key]
        ws.append([name, s["n"], s["mean_ms"], s["p50_ms"], s["p95_ms"], s["min_ms"], s["max_ms"], s["sum_ms"]])
    if run_meta.get("warmup_ms") is not None:
        ws.append(["Model warm-up (excluded above)", 1, run_meta["warmup_ms"]])
    ws.append([])
    hdr = ["Check", "Threshold", "Evaluated", "Flagged", "Labelled", "TP", "FP", "TN", "FN",
           "Accuracy", "Precision", "Recall", "F1"]
    ws.append(hdr)
    _style_header(ws, len(hdr), row=ws.max_row)
    for pc in summary["per_check"]:
        ws.append([pc["label"], pc["threshold"], pc["evaluated"], pc["flagged"], pc["labelled"],
                   pc["tp"], pc["fp"], pc["tn"], pc["fn"], pc["accuracy"], pc["precision"], pc["recall"], pc["f1"]])
        for col in (10, 11, 12, 13):
            ws.cell(ws.max_row, col).number_format = "0.0%"
    o = summary["overall_labelled"]
    ws.append(["All checks (micro)", "", "", "", o["n"], o["tp"], o["fp"], o["tn"], o["fn"],
               o["accuracy"], o["precision"], o["recall"], o["f1"]])
    for col in range(1, 14):
        ws.cell(ws.max_row, col).font = Font(bold=True)
    for col in (10, 11, 12, 13):
        ws.cell(ws.max_row, col).number_format = "0.0%"
    ws.append([])
    ws.append(["Positive class = Flag (issue present). Accuracy columns are blank when no rows are labelled for that check."])
    ws.append(["Probability is Clef's estimate that the issue is present. It is not calibrated; use the Threshold sweep sheet to tune thresholds in checks.json."])
    ws.column_dimensions["A"].width = 34
    for col in "BCDEFGHIJKLM":
        ws.column_dimensions[col].width = 12

    # Results (one row per image)
    wr = wb.create_sheet("Results")
    checks = cfg["checks"]
    base_cols = ["filename", "product_type", "print_size", "notes", "status", "error", "overall", "flagged_count",
                 "width_px", "height_px", "sent_to_model_px", "mode", "preprocess_ms", "inference_ms",
                 "total_ms", "model_calls", "input_tokens"]
    check_cols = []
    for c in checks:
        check_cols += [f"{c['id']} prob", f"{c['id']} verdict", f"{c['id']} expected", f"{c['id']} match"]
        if c["type"] == "choice":
            check_cols.append(f"{c['id']} choice")
        if any(r.get("mode") == "per_check" for r in results):
            check_cols.append(f"{c['id']} ms")
    headers = base_cols + check_cols
    wr.append(headers)
    _style_header(wr, len(headers))
    for res in results:
        t = res.get("timings", {})
        row = [
            res.get("filename"), res.get("product_type"), res.get("print_size"), res.get("notes", ""),
            res.get("status"), res.get("error"), res.get("overall"), res.get("flagged_count"),
            res.get("width"), res.get("height"),
            f"{res.get('sent_width')}x{res.get('sent_height')}" if res.get("sent_width") else None,
            res.get("mode"), t.get("preprocess_ms"), t.get("inference_ms"), t.get("total_ms"),
            t.get("model_calls"), (res.get("usage") or {}).get("input_tokens"),
        ]
        by_id = {r["id"]: r for r in res.get("results", [])}
        exp = res.get("expected") or {}
        fills = []
        for c in checks:
            r = by_id.get(c["id"], {})
            e = exp.get(c["id"])
            v = r.get("verdict")
            match = None if e is None or v not in ("Flag", "Pass") else (v == e)
            row += [r.get("probability"), v, e, match]
            fills.append((len(row) - 2, v))
            if match is False:
                fills.append((len(row), "mismatch"))
            if c["type"] == "choice":
                row.append((r.get("detail") or {}).get("choice") if isinstance(r.get("detail"), dict) else None)
            if any(x.get("mode") == "per_check" for x in results):
                row.append(r.get("inference_ms"))
        wr.append(row)
        rn = wr.max_row
        overall_col = base_cols.index("overall") + 1
        _fill_verdict(wr.cell(rn, overall_col), res.get("overall"))
        for col, v in fills:
            if v == "mismatch":
                wr.cell(rn, col).fill = MISMATCH_FILL
            else:
                _fill_verdict(wr.cell(rn, col), v)
    for i, h in enumerate(headers, start=1):
        wr.column_dimensions[get_column_letter(i)].width = min(40, max(10, len(h) + 2))
        if h.endswith(" prob"):
            for cell in wr.iter_cols(min_col=i, max_col=i, min_row=2):
                for c in cell:
                    c.number_format = "0.0%"
    wr.freeze_panes = "B2"
    wr.auto_filter.ref = wr.dimensions

    # Threshold sweep
    sweep = threshold_sweep(results, cfg)
    wsw = wb.create_sheet("Threshold sweep")
    sh = ["check_id", "label", "threshold", "n", "tp", "fp", "tn", "fn", "accuracy", "precision", "recall", "f1"]
    wsw.append(sh)
    _style_header(wsw, len(sh))
    for r in sweep:
        wsw.append([r[k] for k in sh])
    if not sweep:
        wsw.append(["No labelled rows - add expected_* labels in the manifest to get a threshold sweep."])
    wsw.column_dimensions["A"].width = 28
    wsw.column_dimensions["B"].width = 34
    wsw.auto_filter.ref = wsw.dimensions

    # Run info + checks used
    wi = wb.create_sheet("Run info")
    for k, v in run_meta.items():
        wi.append([k, str(v) if isinstance(v, (dict, list)) else v])
    wi.append(["checks_version (saved prompts)", cfg.get("version")])
    wi.append(["checks_sha256", cfg.get("sha256")])
    used = sorted({str(r.get("checks_version")) for r in results if r.get("checks_version")})
    wi.append(["prompt versions in these results", ", ".join(used)])
    wi.append([])
    wi.append(["Check id", "Label", "Type", "Threshold used", "Saved default", "Question", "Criteria"])
    _style_header(wi, 7, row=wi.max_row)
    for c in checks:
        wi.append([c["id"], c["label"], c["type"], c.get("threshold", 0.5), c.get("saved_threshold", c.get("threshold", 0.5)),
                   c["instructions"], str(c.get("criteria"))])
    wi.column_dimensions["A"].width = 28
    wi.column_dimensions["B"].width = 34
    wi.column_dimensions["F"].width = 100
    for row in wi.iter_rows():
        for cell in row:
            cell.alignment = Alignment(wrap_text=False, vertical="top")
    return _save(wb)


def _fill_verdict(cell, verdict):
    if verdict == "Flag":
        cell.fill = FLAG_FILL
    elif verdict == "Pass":
        cell.fill = PASS_FILL
    elif verdict == "Error":
        cell.fill = ERR_FILL


def _style_header(ws, ncols: int, row: int = 1):
    for col in range(1, ncols + 1):
        cell = ws.cell(row, col)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT


def _save(wb: Workbook) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

#!/usr/bin/env python3
"""Run the validator over a folder of screenshots and write an Excel results workbook.

Examples
  python batch.py --images dataset/ --out results.xlsx
  python batch.py --images dataset/ --manifest dataset/manifest.xlsx --out results.xlsx
  python batch.py --template manifest.xlsx          # write a blank manifest template
  CLEF_BACKEND=mock python batch.py --images dataset/   # dry run without the model
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

from pqv.backends import BackendError, make_backend
from pqv.core import DEFAULT_MAX_EDGE, MODES, load_checks, run_validation, warmup
from pqv.excel import parse_manifest, results_xlsx, summarise, template_xlsx

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--images", type=Path, help="Folder of screenshots (searched recursively)")
    ap.add_argument("--manifest", type=Path, help="Optional .xlsx manifest with context and expected labels")
    ap.add_argument("--out", type=Path, help="Output .xlsx (default: pqv_results_<timestamp>.xlsx)")
    ap.add_argument("--mode", choices=MODES, default="joint")
    ap.add_argument("--max-edge", type=int, default=DEFAULT_MAX_EDGE, help="Downscale longest edge above this (px)")
    ap.add_argument("--no-warmup", action="store_true")
    ap.add_argument("--only-manifest", action="store_true", help="Process only images listed in the manifest")
    ap.add_argument("--template", type=Path, help="Write a blank manifest template to this path and exit")
    args = ap.parse_args()

    cfg = load_checks()
    if args.template:
        args.template.write_bytes(template_xlsx(cfg))
        print(f"Wrote manifest template: {args.template}")
        return 0
    if not args.images or not args.images.is_dir():
        ap.error("--images must be an existing folder")

    images = sorted(p for p in args.images.rglob("*") if p.suffix.lower() in IMAGE_EXT and p.is_file())
    rows = {}
    if args.manifest:
        parsed = parse_manifest(args.manifest.read_bytes(), cfg)
        rows = {r["key"]: r for r in parsed["rows"]}
        for w in parsed["warnings"]:
            print(f"! {w}")
        present = {p.name.lower() for p in images}
        for r in parsed["rows"]:
            if r["key"] not in present:
                print(f"! Manifest row has no image: {r['filename']}")
        if args.only_manifest:
            images = [p for p in images if p.name.lower() in rows]
    if not images:
        print("No images found.")
        return 1

    backend = make_backend()
    health = backend.health()
    if backend.name == "mock":
        print("!! MOCK MODE: results are random sample values, not model inference.")
    elif not health.get("model_available"):
        print(f"!! {health.get('error')}")
        return 2
    print(f"Model: {backend.model} ({backend.name}) digest={health.get('digest')} | checks {cfg['version']} "
          f"({len(cfg['checks'])}) | mode={args.mode} | {len(images)} image(s)")

    warm_ms = None
    if not args.no_warmup:
        try:
            warm_ms = warmup(backend)
            print(f"Warm-up: {warm_ms:.0f} ms (excluded from timings)")
        except BackendError as exc:
            print(f"!! Warm-up failed: {exc}")
            return 2

    results = []
    start = time.perf_counter()
    for i, path in enumerate(images, 1):
        m = rows.get(path.name.lower(), {})
        res = run_validation(
            backend, path.read_bytes(), path.name,
            {"product_type": m.get("product_type"), "print_size": m.get("print_size")},
            mode=args.mode, max_edge=args.max_edge,
        )
        res["expected"] = m.get("expected", {})
        res["notes"] = m.get("notes", "")
        results.append(res)
        t = res["timings"]
        flags = ", ".join(r["label"] for r in res["results"] if r["verdict"] == "Flag") or "none"
        status = res["status"] if res["status"] != "ok" else res["overall"]
        print(f"[{i}/{len(images)}] {path.name}: {status} | inference {t.get('inference_ms', 0):.0f} ms, "
              f"total {t.get('total_ms', 0):.0f} ms | flags: {flags}" + (f" | {res['error']}" if res["error"] else ""))
    wall_ms = (time.perf_counter() - start) * 1000

    s = summarise(results, cfg)
    print(f"\nDone: {s['succeeded']}/{s['images']} ok, {s['flagged_images']} with >=1 flag, "
          f"wall {wall_ms / 1000:.1f} s | inference p50 {s['inference']['p50_ms']} ms, p95 {s['inference']['p95_ms']} ms")
    for pc in s["per_check"]:
        acc = f"acc {pc['accuracy']:.0%} (n={pc['labelled']})" if pc["accuracy"] is not None else "unlabelled"
        print(f"  {pc['label']:<38} flagged {pc['flagged']:>3}/{pc['evaluated']:<3} {acc}")

    out = args.out or Path(f"pqv_results_{datetime.now():%Y-%m-%d_%H%M}.xlsx")
    meta = {
        "source": "batch.py", "backend": backend.name, "model": backend.model, "model_digest": health.get("digest"),
        "ollama_host": getattr(backend, "host", None), "ollama_version": health.get("ollama_version"),
        "mode": args.mode, "max_edge_px": args.max_edge, "warmup_ms": warm_ms,
        "batch_wall_ms": round(wall_ms), "images_dir": str(args.images.resolve()),
        "manifest": str(args.manifest) if args.manifest else "",
    }
    out.write_bytes(results_xlsx(results, cfg, meta))
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

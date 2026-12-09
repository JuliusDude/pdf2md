"""Command line interface: convert many PDFs in parallel."""
from __future__ import annotations

import argparse
import glob
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from tempfile import NamedTemporaryFile

from .control import ConversionCancelled, ConversionControl
from .converter import Options, convert
from .ocr import AUTO_LANGUAGE, FORCE_DETECT, SCAN_QUALITIES

_worker_control: ConversionControl | None = None


def _init_worker(control: ConversionControl) -> None:
    global _worker_control
    _worker_control = control


def _collect(inputs: list[str], recursive: bool) -> list[Path]:
    found: list[Path] = []
    for raw in inputs:
        p = Path(raw)
        if p.is_dir():
            pattern = "**/*" if recursive else "*"
            found.extend(sorted(f for f in p.glob(pattern) if f.is_file() and f.suffix.lower() == ".pdf"))
        elif p.is_file():
            found.append(p)
        else:  # glob pattern (Windows shells don't expand them)
            matches = map(Path, glob.glob(raw, recursive=True))
            found.extend(sorted(p for p in matches if p.suffix.lower() == ".pdf" and p.is_file()))
    unique, seen = [], set()
    for f in found:
        key = os.path.normcase(str(f.resolve()))
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return unique


def _plan(files: list[Path], out_dir: str | None) -> list[tuple[Path, Path, str]]:
    """Pick output folder + unique stem for every input."""
    plans, used = [], set()
    for f in files:
        folder = Path(out_dir) if out_dir else f.parent
        stem, i = f.stem, 2
        while os.path.normcase(str((folder / f"{stem}.md").resolve())) in used:
            stem, i = f"{f.stem}_{i}", i + 1
        used.add(os.path.normcase(str((folder / f"{stem}.md").resolve())))
        plans.append((f, folder, stem))
    return plans


def _worker_count(job_count: int, requested: int = 0) -> int:
    workers = max(1, min(requested or (os.cpu_count() or 1), job_count))
    return min(workers, 61) if sys.platform == "win32" else workers


def _write_atomic(path: Path, data: bytes) -> None:
    draft = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            draft = Path(stream.name)
            stream.write(data)
        draft.replace(path)
    finally:
        if draft is not None:
            draft.unlink(missing_ok=True)


def _work(job: tuple[Path, Path, str, Options], control: ConversionControl | None = None) -> dict:
    src, folder, stem, opts = job
    t0 = time.perf_counter()
    control = control or _worker_control
    checkpoint = control.checkpoint if control else None
    try:
        res = convert(src, opts, name=stem, checkpoint=checkpoint)
        if checkpoint:
            checkpoint()
        # Publish the Markdown after its referenced assets are available.
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f"{stem}.md"
        for rel, data in res.assets.items():
            target = folder / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            _write_atomic(target, data)
        _write_atomic(out, res.markdown.encode("utf-8"))
        return {"src": str(src), "out": str(out), "ok": True,
                "report": res.report.as_dict(), "secs": time.perf_counter() - t0}
    except ConversionCancelled:
        return {"src": str(src), "ok": False, "cancelled": True, "error": "Cancelled"}
    except Exception as exc:  # noqa: BLE001
        return {"src": str(src), "ok": False, "error": f"{type(exc).__name__}: {exc}",
                "secs": time.perf_counter() - t0}


def _print_result(i: int, n: int, r: dict, quiet: bool) -> None:
    name = Path(r["src"]).name
    if not r["ok"]:
        print(f"[{i}/{n}] FAIL {name}: {r['error']}")
        return
    if quiet:
        return
    rep = r["report"]
    extra = []
    if rep["ocr_pages"]:
        extra.append(f"OCR {len(rep['ocr_pages'])}p")
    if rep["tables"]:
        extra.append(f"{rep['tables']} tables")
    if rep["images"]:
        extra.append(f"{rep['images']} images")
    info = ", ".join([f"{rep['pages']} pages", *extra, f"fidelity {rep['fidelity']:.1f}%"])
    print(f"[{i}/{n}] OK   {name} -> {r['out']} ({info}) {r['secs']:.2f}s")
    for w in rep["warnings"]:
        print(f"         ! {w}")


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles
    except Exception:
        pass

    ap = argparse.ArgumentParser(prog="pdf2md", description="Convert PDF files to clean Markdown.")
    ap.add_argument("inputs", nargs="+", help="PDF files, folders or glob patterns")
    ap.add_argument("-o", "--output", help="output folder (default: next to each PDF)")
    ap.add_argument("-r", "--recursive", action="store_true", help="search folders recursively")
    ap.add_argument("-j", "--jobs", type=int, default=0, help="parallel workers (default: CPU count)")
    ap.add_argument("--ocr", choices=["auto", "off", "force", FORCE_DETECT], default="auto",
                    help="when to run OCR: automatically on scans, never, or on every page")
    ap.add_argument("--ocr-lang", default=AUTO_LANGUAGE,
                    help="auto detects English, Hindi, and Kannada; or specify codes such as eng+kan")
    ap.add_argument("--ocr-dpi", type=int, default=300)
    ap.add_argument("--ocr-quality", choices=SCAN_QUALITIES, default="quick",
                    help="deep compares two OCR passes at different settings")
    ap.add_argument("--keep-headers", action="store_true", help="keep running headers/footers/page numbers")
    ap.add_argument("--no-tables", action="store_true", help="disable table detection")
    ap.add_argument("--no-columns", action="store_true", help="disable multi-column detection")
    ap.add_argument("--images", action="store_true", help="export embedded images to <name>_assets/")
    ap.add_argument("--page-markers", action="store_true", help="insert <!-- page N --> comments")
    ap.add_argument("--password", help="password for encrypted PDFs")
    ap.add_argument("-q", "--quiet", action="store_true", help="only print failures and the summary")
    args = ap.parse_args(argv)

    files = _collect(args.inputs, args.recursive)
    if not files:
        print("No PDF files found.", file=sys.stderr)
        return 2

    opts = Options(
        ocr=args.ocr, ocr_language=args.ocr_lang, ocr_dpi=args.ocr_dpi, ocr_quality=args.ocr_quality,
        remove_headers=not args.keep_headers, tables=not args.no_tables,
        detect_columns=not args.no_columns, images=args.images,
        page_markers=args.page_markers, password=args.password,
    )
    jobs = [(src, folder, stem, opts) for src, folder, stem in _plan(files, args.output)]
    workers = _worker_count(len(jobs), args.jobs)

    t0 = time.perf_counter()
    results: list[dict] = []
    if workers == 1:
        for i, job in enumerate(jobs, 1):
            r = _work(job)
            results.append(r)
            _print_result(i, len(jobs), r, args.quiet)
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_work, job) for job in jobs]
            for i, fut in enumerate(as_completed(futures), 1):
                r = fut.result()
                results.append(r)
                _print_result(i, len(jobs), r, args.quiet)

    ok = sum(r["ok"] for r in results)
    print(f"\nConverted {ok}/{len(results)} file(s) in {time.perf_counter() - t0:.1f}s.")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""
SiPh density & area engines — KLayout-plugin edition (v2).

cv2-free (KLayout ships numpy + Pillow but not OpenCV). Two density modes:

  * EXACT per-tile  -- continuous polygon area inside each requested tile.
                       Aligned grids use KLayout analytical area rasterization.
  * RASTER heatmap  -- rasterize + windowed box filter. Fast overview of the
                       density distribution, but COARSE: sub-pixel features are
                       over-counted (use a smaller um/px, or the Exact mode, for
                       defensible numbers).

Both modes support an edge bias (region.size(bias_dbu) before clipping).

Large layouts are handled with ``begin_shapes_rec_touching(layer, box)``: the
hierarchical shape iterator is bbox-pruned, so a slab/tile only materializes the
shapes it actually needs instead of the whole-wafer region.
"""


from .precision import PreparedGeometry, axis_edges, load_raw


def _import_pya():
    try:
        import pya  # noqa: F401
        return pya
    except Exception:
        import klayout.db as pya
        return pya


def _box_to_dbu(pya, xmin_um, ymin_um, xmax_um, ymax_um, dbu):
    return pya.Box(int(round(xmin_um / dbu)), int(round(ymin_um / dbu)),
                   int(round(xmax_um / dbu)), int(round(ymax_um / dbu)))


def _load_shapes(pya, layout, top_cell, layers, clip_box_dbu=None):
    """Load the given layers' shapes into a flat Region (NOT yet merged). If
    ``clip_box_dbu`` is given, only shapes touching that box are pulled in
    (hierarchical prune) — essential for big layouts.

    This is the ONLY step that touches the live ``layout``/``top_cell``: the
    recursive iterator is fully consumed inside ``region.insert(...)``, so once
    this function returns the Region owns its own copy of the geometry and is
    completely independent of the view. Everything afterwards (``merge``,
    ``& box``, ``.area()``) is pure Region math — which is what makes it safe to
    pump paint events during the slow merge and per-tile loop without risking
    concurrent access to the live layout."""
    region = pya.Region()
    for l, d in layers:
        li = layout.layer(l, d)
        if clip_box_dbu is not None:
            region.insert(top_cell.begin_shapes_rec_touching(li, clip_box_dbu))
        else:
            region.insert(top_cell.begin_shapes_rec(li))
    return region


def _build_region(pya, layout, top_cell, layers, clip_box_dbu=None):
    """Merged region of the given layers. If ``clip_box_dbu`` (a pya.Box in dbu)
    is given, only shapes touching that box are pulled in (hierarchical prune) —
    essential for big layouts. Shapes may still extend beyond the box, so callers
    that need strictly in-box geometry must intersect with the box afterwards."""
    region = _load_shapes(pya, layout, top_cell, layers, clip_box_dbu)
    region.merge()
    return region


# --------------------------------------------------------------------------- #
# Raster (fast, approximate) density
# --------------------------------------------------------------------------- #

def _box_blur(mask, kw, kh):
    """Separable centered box filter (mean over kw x kh window) — matches cv2.blur
    (centered anchor + BORDER_REFLECT_101). float32, low peak memory."""
    import numpy as np
    m = mask
    H, W = m.shape
    kw = min(max(1, kw), W)
    kh = min(max(1, kh), H)
    if kw > 1:
        pl = kw // 2
        pr = kw - 1 - pl
        mp = np.pad(m, ((0, 0), (pl, pr)), mode="reflect")
        cs = np.cumsum(mp, axis=1, dtype=np.float32)
        cs = np.concatenate([np.zeros((mp.shape[0], 1), np.float32), cs], axis=1)
        m = (cs[:, kw:kw + W] - cs[:, 0:W]) / float(kw)
    if kh > 1:
        pt = kh // 2
        pb = kh - 1 - pt
        mp = np.pad(m, ((pt, pb), (0, 0)), mode="reflect")
        cs = np.cumsum(mp, axis=0, dtype=np.float32)
        cs = np.concatenate([np.zeros((1, mp.shape[1]), np.float32), cs], axis=0)
        m = (cs[kh:kh + H, :] - cs[0:H, :]) / float(kh)
    return m.astype(np.float32, copy=False)


def _density_slab(pya, layout, top_cell, dbu, layers_list, full_bbox,
                  y0, y1, window, step, bias_um, pixel_res, max_canvas_total,
                  margin):
    """Rasterize + blur + downsample one horizontal slab (cv2-free)."""
    import numpy as np
    from PIL import Image, ImageDraw

    xmin, ymin, xmax, ymax = full_bbox
    wx, wy = window
    sx, sy = step

    cy0 = max(ymin, y0 - margin)
    cy1 = min(ymax, y1 + margin)
    # hierarchical clip: only pull shapes touching the (extended) slab box.
    # NOTE: no merge -- rasterizing overlapping polygons with the same fill is a
    # union by construction, so the (expensive) merge is redundant here and was
    # making Fast mode hang on large layouts. Holes are still drawn per polygon.
    touch_box = _box_to_dbu(pya, xmin, cy0, xmax, cy1, dbu)
    region = _load_shapes(pya, layout, top_cell, layers_list, clip_box_dbu=touch_box)
    # restrict to the extended slab (huge shapes get clipped here)
    region = region & pya.Region(touch_box)
    if bias_um != 0.0:
        bdbu = int(round(bias_um / dbu))
        if bdbu != 0:
            region.size(bdbu)
            region = region & pya.Region(touch_box)  # keep bias inside the slab box

    ext_w = xmax - xmin
    ext_h = y1 - y0
    pr = pixel_res
    if max_canvas_total and ext_w > 0 and ext_h > 0:
        pr = max(pr, ((ext_w * ext_h) / max_canvas_total) ** 0.5)
    wpx = max(1, int(round(ext_w / pr)))
    hpx = max(1, int(round(ext_h / pr)))

    img = Image.new("L", (wpx, hpx), 0)
    draw = ImageDraw.Draw(img)
    inv_pr = 1.0 / pr
    for poly in region.each():
        hull = [((pt.x * dbu - xmin) * inv_pr, (pt.y * dbu - y0) * inv_pr)
                for pt in poly.each_point_hull()]
        if len(hull) >= 3:
            draw.polygon(hull, fill=255)
        for hi in range(poly.holes()):
            hole = [((pt.x * dbu - xmin) * inv_pr, (pt.y * dbu - y0) * inv_pr)
                    for pt in poly.each_point_hole(hi)]
            if len(hole) >= 3:
                draw.polygon(hole, fill=0)
    canvas = np.asarray(img, dtype=np.uint8)

    win_wpx = max(1, int(round(wx / pr)))
    win_hpx = max(1, int(round(wy / pr)))
    dens = _box_blur(canvas.astype(np.float32) * (1.0 / 255.0), win_wpx, win_hpx)
    step_xpx = max(1, int(round(sx / pr)))
    step_ypx = max(1, int(round(sy / pr)))
    return dens[::step_ypx, ::step_xpx].copy()


def _compute_density_raster(pya, layout, top_cell, dbu, layers_list, bbox,
                            window, step, bias_um=0.0, pixel_res=1.0,
                            n_tiles=None, max_canvas_total=80e6,
                            progress_callback=None):
    import numpy as np
    xmin, ymin, xmax, ymax = bbox
    wx, wy = window
    sx, sy = step
    ext_w = xmax - xmin
    ext_h = ymax - ymin
    if ext_w <= 0 or ext_h <= 0:
        raise ValueError("Empty calculation bbox: %s" % (bbox,))
    if n_tiles is None:
        est = (ext_w / pixel_res) * (ext_h / pixel_res)
        n_tiles = max(1, int(np.ceil(est / max_canvas_total)))
    n_tiles = max(1, int(n_tiles))
    y_edges = np.linspace(ymin, ymax, n_tiles + 1)
    margin = max(wx, wy) / 2.0 + abs(bias_um) + 2.0 * pixel_res
    if progress_callback:
        try:
            progress_callback(1)
        except Exception:
            pass
    subs = []
    for i in range(n_tiles):
        y0 = float(y_edges[i]); y1 = float(y_edges[i + 1])
        sub = _density_slab(pya, layout, top_cell, dbu, layers_list,
                            (xmin, ymin, xmax, ymax), y0, y1,
                            (wx, wy), (sx, sy), bias_um, pixel_res,
                            max_canvas_total, margin)
        subs.append(sub)
        if progress_callback:
            try:
                progress_callback(int(100 * (i + 1) / n_tiles))
            except Exception:
                pass
    return np.vstack(subs) if subs else np.zeros((1, 1), np.float32)


def compute_density_raster_from_layout(layout, top_cell, dbu, layers_list, bbox,
                                       window, step, bias_um=0.0, pixel_res=1.0,
                                       n_tiles=None, max_canvas_total=80e6,
                                       progress_callback=None):
    """FAST (approximate) density heatmap from a live layout."""
    pya = _import_pya()
    return _compute_density_raster(pya, layout, top_cell, dbu, layers_list, bbox,
                                   window, step, bias_um=bias_um, pixel_res=pixel_res,
                                   n_tiles=n_tiles, max_canvas_total=max_canvas_total,
                                   progress_callback=progress_callback)


def compute_density_raster(gds_path, layers_list, bbox, window, step,
                           pixel_res=1.0, bias_um=0.0, n_tiles=None,
                           max_canvas_total=80e6, progress_callback=None):
    pya = _import_pya()
    lay = pya.Layout(); lay.read(gds_path)
    return _compute_density_raster(pya, lay, lay.top_cell(), lay.dbu, layers_list,
                                   bbox, window, step, bias_um=bias_um,
                                   pixel_res=pixel_res, n_tiles=n_tiles,
                                   max_canvas_total=max_canvas_total,
                                   progress_callback=progress_callback)


# --------------------------------------------------------------------------- #
# Exact per-tile density (ground truth, any feature size)
# --------------------------------------------------------------------------- #

def tile_edges(bbox, tile_w, tile_h, dbu=None):
    """Actual tile boundaries in µm, including any partial last row/column."""
    import numpy as np
    x0, y0, x1, y1 = bbox
    return np.asarray(axis_edges(x0, x1, tile_w)), np.asarray(axis_edges(y0, y1, tile_h))


def compute_density_tiles_from_region(raw, dbu, bbox, tile_w, tile_h, bias_um=0.0,
                                      progress_callback=None, cancel_check=None):
    import numpy as np
    x, y = tile_edges(bbox, tile_w, tile_h)
    geometry = PreparedGeometry(raw, round(bias_um / dbu))
    def progress(fraction):
        _area_cb(progress_callback, round(100 * fraction), "computing density tiles…")
    rows, _ = geometry.tile_rows(x / dbu, y / dbu, progress, cancel_check)
    return np.asarray(rows, dtype=np.float64)


def compute_density_tiles_exact_from_layout(layout, top_cell, dbu, layers_list,
                                            bbox, tile_w, tile_h, bias_um=0.0,
                                            progress_callback=None,
                                            cancel_check=None, skip_clip=True):
    raw = _load_area_raw(_import_pya(), layout, top_cell, dbu, layers_list, bbox, bias_um)
    return compute_density_tiles_from_region(raw, dbu, bbox, tile_w, tile_h,
                                             bias_um, progress_callback, cancel_check)


def compute_density_tiles_exact(gds_path, layers_list, bbox, tile_w, tile_h,
                                bias_um=0.0, progress_callback=None):
    pya = _import_pya()
    lay = pya.Layout(); lay.read(gds_path)
    return compute_density_tiles_exact_from_layout(
        lay, lay.top_cell(), lay.dbu, layers_list, bbox, tile_w, tile_h,
        bias_um=bias_um, progress_callback=progress_callback)


# --------------------------------------------------------------------------- #
# Parallel exact density (one subprocess per row-slab) -- real CPU scaling.
# klayout.db holds the GIL, so Python threads cannot parallelize Region ops.
# Each slab runs in its own process (own GIL) that re-opens the file into an
# isolated Layout, so there is no concurrent access to the live view. The
# per-tile math is identical to compute_density_tiles_from_region; results are
# byte-for-byte the same as the single-process path.
# --------------------------------------------------------------------------- #
import os as _os
import sys as _sys
import json as _json
import pickle as _pickle
import base64 as _base64
import math as _math
import shutil as _shutil
import subprocess as _subprocess
import glob as _glob
import tempfile as _tempfile

_WIN_NO_WINDOW = 0x08000000   # CREATE_NO_WINDOW (suppress console popups on Windows)


# Both runtimes import the same geometry kernel. Specs and results are stored
# in job-local files since the KLayout GUI host has no reliable stdout pipe.
_WORKER_SRC = r'''
import sys
from density.precision import run_worker_files

spec_path = globals().get("siph_spec") or sys.argv[1]
result_path = globals().get("siph_result") or sys.argv[2]
run_worker_files(spec_path, result_path)
'''


def _proc_has_klayout(exe):
    """True if interpreter `exe` can `import klayout.db`. MUST run with a clean
    env (_clean_worker_env): when this probe runs from inside KLayout the child
    inherits KLayout's PYTHONPATH pointing at its bundled python3.11 stdlib, and
    a different interpreter (e.g. python3.13) then fails at `import` with a site/
    stdlib mismatch -- so without a clean env the probe falsely returns False and
    every user without a cached _klayout_python.txt silently falls back to
    single-core."""
    try:
        kw = dict(capture_output=True, timeout=20, env=_clean_worker_env())
        if _os.name == "nt":
            kw["creationflags"] = _WIN_NO_WINDOW
        r = _subprocess.run([exe, "-c", "import klayout.db"], **kw)
        return r.returncode == 0
    except Exception:
        return False


_worker_runtime = None


def find_klayout_python(force=False):
    """Find a worker runtime, preferring lightweight Python + klayout.db."""
    global _worker_runtime
    if not force and _worker_runtime and _os.path.isfile(_worker_runtime):
        return _worker_runtime
    cands = []
    se = getattr(_sys, "executable", "") or ""
    if getattr(_sys, "frozen", False):
        from drc_workflow import _klayout_executable
        try:
            _worker_runtime = str(_klayout_executable())
        except FileNotFoundError:
            _worker_runtime = se
        return _worker_runtime
    if se and "klayout" not in _os.path.basename(se).lower():
        cands.append(se)
    for name in ("python", "python3", "py"):
        try:
            w = _shutil.which(name)
            if w:
                cands.append(w)
        except Exception:
            pass
    local = _os.environ.get("LOCALAPPDATA", "")
    home = _os.path.expanduser("~")
    patterns = []
    # shared copy first (all users share one identical environment here)
    patterns.append(r"C:\Users\Public\KLayoutTools\Python3*\python.exe")
    if local:
        patterns.append(_os.path.join(local, "Programs", "Python", "Python3*", "python.exe"))
    patterns += [
        _os.path.join(home, "miniconda3", "python.exe"),
        _os.path.join(home, "anaconda3", "python.exe"),
        _os.path.join(home, "AppData", "Local", "Programs", "Python", "Python3*", "python.exe"),
        r"C:\Python3*\python.exe",
        r"C:\ProgramData\miniconda3\python.exe",
        r"C:\ProgramData\anaconda3\python.exe",
    ]
    for pat in patterns:
        for p in _glob.glob(pat):
            cands.append(p)
    seen = set()
    for c in cands:
        cl = c.lower()
        if cl in seen or "klayout" in _os.path.basename(c).lower():
            continue
        seen.add(cl)
        if _proc_has_klayout(c):
            _worker_runtime = c
            return c
    if "klayout" in _os.path.basename(se).lower() and _os.path.isfile(se):
        _worker_runtime = se
        return se
    return None


def _row_slab_edges(ny, n_workers):
    n_workers = max(1, min(n_workers, ny if ny > 0 else 1))
    base = ny // n_workers
    extra = ny % n_workers
    edges = []
    r = 0
    for i in range(n_workers):
        cnt = base + (1 if i < extra else 0)
        edges.append((r, r + cnt))
        r += cnt
    return edges


def _default_workers():
    """Worker process count: all cores minus 2 (one for KLayout, one for the OS)
    = 'max out the CPU but leave a little headroom', capped at 40."""
    # Each KLayout or frozen child loads a geometry runtime. Keep memory
    # bounded on many-core machines when using either heavyweight backend.
    limit = 4 if getattr(_sys, "frozen", False) or (_worker_runtime and
        "klayout" in _os.path.basename(_worker_runtime).lower()) else 40
    return max(1, min((_os.cpu_count() or 2) - 2, limit))


def _write_worker_script(tmp_dir):
    """Write _WORKER_SRC to a .py file in tmp_dir. The worker is run by PATH
    (python worker.py ...) rather than `python -c <code>`, because the long -c
    string was getting mangled on the command line when spawned from inside
    KLayout, leaving empty result files."""
    path = _os.path.join(tmp_dir, "_siph_worker.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write("import sys\nsys.path.insert(0, %r)\n" % _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
        f.write(_WORKER_SRC)
    return path


def _clean_worker_env():
    """Child env with PYTHONPATH / PYTHONHOME / PYTHONSTARTUP removed.

    KLayout sets PYTHONPATH/PYTHONHOME to its BUNDLED python3.11 stdlib. A worker
    running under a DIFFERENT interpreter (e.g. python3.13) inherits those and
    then imports the 3.11 stdlib -> crashes at `import json`
    (``.../KLayout/lib/python3.11/json/__init__.py ... from .decoder import ...``).
    klayout.db lives in the worker python's OWN site-packages, so it is still
    found once PYTHONPATH is gone. PATH is intentionally kept (klayout.db's DLLs
    may need it)."""
    env = _os.environ.copy()
    for k in list(env.keys()):
        if k.upper() in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"):
            del env[k]
    return env


def _launch_slab(py, worker_py, spec, spec_path, result_path):
    """Write spec to spec_path and spawn ONE worker subprocess that runs
    worker_py with (spec_path, result_path) as argv. stderr is captured to a file
    so a worker that dies before writing its result file still yields a
    diagnostic. The child env is cleaned (see _clean_worker_env) so the worker
    uses its OWN stdlib, not KLayout's bundled one. Must be called on the
    GUI/main thread."""
    with open(spec_path, "w", encoding="utf-8") as f:
        _json.dump(spec, f)
    try:
        open(result_path, "w", encoding="utf-8").close()   # pre-create so callers can always read
    except Exception:
        pass
    kw = dict(stdout=_subprocess.DEVNULL, env=_clean_worker_env())
    if _os.name == "nt":
        kw["creationflags"] = _WIN_NO_WINDOW
    frozen = getattr(_sys, "frozen", False)
    self_worker = frozen and _os.path.normcase(_os.path.abspath(py)) == _os.path.normcase(_sys.executable)
    if self_worker:
        cmd = [py, "--layoutcheck-worker", spec_path, result_path]
    elif frozen or "klayout" in _os.path.basename(py).lower():
        # -b starts KLayout headlessly with its bundled Python, and does not
        # execute user macros. -rd variables are provided in the macro globals.
        cmd = [py, "-b", "-rd", "siph_spec=" + spec_path, "-rd",
               "siph_result=" + result_path, "-r", worker_py]
    else:
        cmd = [py, worker_py, spec_path, result_path]
    # Polling a worker before draining a pipe deadlocks when KLayout or a
    # dependency writes more than the pipe buffer. A seekable file lets the
    # worker finish even when it emits many diagnostics.
    stderr = _tempfile.TemporaryFile()
    try:
        if frozen and not self_worker and _os.name == "nt":
            import ctypes
            bundle = _os.path.normcase(_sys._MEIPASS)
            env = kw["env"]
            for name in ("QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "QML2_IMPORT_PATH"):
                env.pop(name, None)
            env["PATH"] = _os.pathsep.join(part for part in env.get("PATH", "").split(_os.pathsep)
                                         if part and _os.path.normcase(part) != bundle
                                         and not _os.path.normcase(part).startswith(bundle + _os.sep))
            ctypes.windll.kernel32.SetDllDirectoryW(None)
            try:
                proc = _subprocess.Popen(cmd, stderr=stderr, **kw)
            finally:
                ctypes.windll.kernel32.SetDllDirectoryW(_sys._MEIPASS)
        else:
            proc = _subprocess.Popen(cmd, stderr=stderr, **kw)
    except BaseException:
        stderr.close()
        raise
    proc.stderr = stderr
    return proc


def _read_slab_result(result_path):
    """Return (kind, payload): kind in {'OK','ERR','ALIVE',''}; payload is the
    base64 blob (OK) or a traceback / notice (ERR/ALIVE/missing)."""
    try:
        with open(result_path, "r", encoding="utf-8", errors="replace") as f:
            kind = f.readline().strip()
            rest = f.read()
        return kind, rest
    except Exception as e:
        return "", "(no result file: %s)" % e


def _read_stderr(proc):
    """Best-effort read of a finished worker's captured stderr (for diagnostics)."""
    try:
        if proc.stderr is None:
            return ""
        proc.stderr.seek(0)
        data = proc.stderr.read(8192)
        if isinstance(data, bytes):
            data = data.decode("utf-8", "replace")
        return (data or "").strip()
    except Exception:
        return ""


def _make_slab_spec(path, cellname, layers, bbox, tile_w, tile_h, bias, r0, r1):
    return {"path": path, "cellname": cellname or "",
            "layers": [[int(l), int(d)] for (l, d) in layers],
            "bbox": [float(v) for v in bbox], "tile_w": float(tile_w),
            "tile_h": float(tile_h), "bias_um": float(bias or 0.0),
            "row0": int(r0), "row1": int(r1)}


def _decode_slab(b64_text):
    """Decode a worker's base64-pickled slab payload."""
    return _pickle.loads(_base64.b64decode(b64_text))


def _store_density_slab(out, proc, r0, r1, result_path):
    """Publish the rows only if this worker returned its entire assigned slab."""
    import numpy as np
    kind, payload = _read_slab_result(result_path)
    if kind != "OK" or proc.returncode != 0:
        detail = payload.strip() if kind == "ERR" else ""
        stderr = _read_stderr(proc)
        raise RuntimeError(f"Density worker rows {r0}–{r1} (exit {proc.returncode}): "
                           + (detail + "\n" + stderr).strip()[:1000])
    result = _decode_slab(payload)
    data = np.asarray(result["data"], dtype=out.dtype)
    if (result["row0"] != r0 or result["row1"] != r1 or
            data.shape != (r1 - r0, out.shape[1]) or not np.isfinite(data).all()):
        raise ValueError(f"Incomplete density result for rows {r0}–{r1}")
    out[r0:r1] = data


def _clean_density_workers(procs, tmp):
    for proc, *_ in procs:
        if proc.poll() is None:
            proc.terminate()
    for proc, *_ in procs:
        try:
            proc.wait(timeout=2)
        except _subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        if proc.stderr is not None:
            proc.stderr.close()
    _shutil.rmtree(tmp, ignore_errors=True)


def compute_density_tiles_exact_parallel(path, cellname, layers_list, bbox,
                                         tile_w, tile_h, bias_um=0.0,
                                         n_workers=None, progress_callback=None,
                                         cancel_check=None, python_exe=None):
    """Parallel EXACT tile density: one subprocess per row-slab. BLOCKING.

    Kept for the file-based API / headless use. The KLayout dialog does NOT use
    this (it drives _launch_slab from a QTimer on the main thread instead, see
    dialogs.py), because spawning subprocesses from a worker thread inside
    KLayout is unreliable. Polls every 50 ms (time.sleep releases the GIL).
    Returns the full (ny, nx) float64 matrix, identical to
    compute_density_tiles_exact_from_layout."""
    import numpy as np
    import time

    py = python_exe or find_klayout_python()
    if not py:
        raise RuntimeError("No external Python with klayout.db found for parallel compute.")

    xmin, ymin, xmax, ymax = bbox
    nx = max(1, int(_math.ceil((xmax - xmin) / tile_w - 1e-9)))
    ny = max(1, int(_math.ceil((ymax - ymin) / tile_h - 1e-9)))
    if n_workers is None:
        n_workers = _default_workers()
    n_workers = max(1, min(n_workers, ny))

    def _cb(p, label=None):
        if progress_callback:
            try:
                progress_callback(p, label)
            except Exception:
                try:
                    progress_callback(p)
                except Exception:
                    pass

    _cb(1, "launching %d workers…" % n_workers)
    edges = [e for e in _row_slab_edges(ny, n_workers) if e[1] > e[0]]
    tmp = _tempfile.mkdtemp(prefix="siph_par_")
    procs = []
    try:
        worker_py = _write_worker_script(tmp)
        for i, (r0, r1) in enumerate(edges):
            spec = _make_slab_spec(path, cellname, layers_list, bbox, tile_w, tile_h,
                                   bias_um, r0, r1)
            sp = _os.path.join(tmp, "s%d.json" % i)
            rp = _os.path.join(tmp, "r%d.json" % i)
            p = _launch_slab(py, worker_py, spec, sp, rp)
            procs.append((p, r0, r1, rp))

        out = np.zeros((ny, nx), np.float64)
        remaining = list(procs)
        n_slabs = len(procs)
        _cb(5, "computing on %d cores…" % n_slabs)
        while remaining:
            if cancel_check and cancel_check():
                raise RuntimeError("cancelled")
            still = []
            for (p, r0, r1, rp) in remaining:
                if p.poll() is None:
                    still.append((p, r0, r1, rp))
                    continue
                _store_density_slab(out, p, r0, r1, rp)
            remaining = still
            done_slabs = n_slabs - len(remaining)
            _cb(5 + int(95 * done_slabs / max(1, n_slabs)),
                "computing %d / %d slabs…" % (done_slabs, n_slabs))
            if remaining:
                time.sleep(0.05)
        _cb(100, "done")
        return out
    finally:
        _clean_density_workers(procs, tmp)


# --------------------------------------------------------------------------- #
# Area ratio (exact) + coverage (exact) + single-window exact (cross-check)
# --------------------------------------------------------------------------- #




def _area_bbox(top_cell, dbu, bbox):
    """Return a validated area-analysis bbox in micrometres."""
    if bbox is None:
        bb = top_cell.bbox()
        bbox = (bb.left * dbu, bb.bottom * dbu,
                bb.right * dbu, bb.top * dbu)
    bbox = tuple(float(v) for v in bbox)
    if len(bbox) != 4 or bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
        raise ValueError("Empty calculation bbox: %s" % (bbox,))
    return bbox


def area_visual_tile_size(bbox, dbu, max_cells=16384, min_rows=None):
    """Choose a near-square exact-tile grid for area visualization.

    The grid is capped by ``max_cells`` and by the number of database units in
    each dimension, so even tiny ranges never produce zero-width tile boxes.
    Total area remains exact: the grid only controls how finely the result is
    visualized and how work is divided between processes.
    """
    xmin, ymin, xmax, ymax = tuple(float(v) for v in bbox)
    width = xmax - xmin; height = ymax - ymin
    if width <= 0 or height <= 0:
        raise ValueError("Empty calculation bbox: %s" % (bbox,))
    max_cells = max(1, int(max_cells))
    aspect = width / height
    nx = max(1, int((_math.sqrt(max_cells * aspect))))
    ny = max(1, int(max_cells // nx))
    # Rounded DBU edges must remain strictly increasing.
    max_nx = max(1, int(round(width / dbu)))
    max_ny = max(1, int(round(height / dbu)))
    nx = min(nx, max_nx)
    ny = min(ny, max_ny)
    if min_rows is None:
        min_rows = _default_workers()
    min_rows = min(max(1, int(min_rows)), max_ny, max_cells)
    if ny < min_rows:
        ny = min_rows
        nx = min(max_nx, max(1, max_cells // ny))
    return width / nx, height / ny, nx, ny


def _area_cb(progress_callback, value, label=None):
    if not progress_callback:
        return
    try:
        progress_callback(value, label)
    except Exception:
        try:
            progress_callback(value)
        except Exception:
            pass


def _load_area_raw(pya, layout, top_cell, dbu, layers, bbox, bias_um):
    return load_raw(pya, layout, top_cell, layers, bbox, dbu, round(bias_um / dbu))


def compute_area_tiles_from_regions(raw_target, raw_base, dbu, bbox,
                                    tile_w, tile_h, bias_um=0.0,
                                    progress_callback=None, cancel_check=None):
    import numpy as np
    x, y = tile_edges(bbox, tile_w, tile_h)
    same = raw_target is raw_base
    bias = round(bias_um / dbu)
    groups = 1 if same else 2
    def group(raw, index):
        def progress(fraction):
            _area_cb(progress_callback, round(100 * (index + fraction) / groups),
                     "computing area tiles…")
        return PreparedGeometry(raw, bias).tile_rows(x/dbu, y/dbu, progress, cancel_check)
    target, ta = group(raw_target, 0)
    base, ba = (target, ta) if same else group(raw_base, 1)
    return dict(target_matrix=np.asarray(target), base_matrix=np.asarray(base),
                target_area=ta * dbu**2, base_area=ba * dbu**2,
                ratio=100 * ta / ba if ba else 0.0, tile_w=tile_w, tile_h=tile_h)


def compute_area_tiles_from_layout(layout, top_cell, dbu, target_layers,
                                   base_layers, bbox=None, bias_um=0.0,
                                   tile_w=None, tile_h=None,
                                   progress_callback=None,
                                   cancel_check=None):
    """Single-process exact tiled area calculation from a live layout."""
    pya = _import_pya()
    bbox = _area_bbox(top_cell, dbu, bbox)
    if tile_w is None or tile_h is None:
        tile_w, tile_h, _nx, _ny = area_visual_tile_size(bbox, dbu)
    _area_cb(progress_callback, 1, "loading target shapes…")
    raw_target = _load_area_raw(pya, layout, top_cell, dbu, target_layers,
                                bbox, bias_um)
    target_key = sorted(set((int(l), int(d)) for l, d in target_layers))
    base_key = sorted(set((int(l), int(d)) for l, d in base_layers))
    if target_key == base_key:
        raw_base = raw_target
    else:
        _area_cb(progress_callback, 2, "loading base shapes…")
        raw_base = _load_area_raw(pya, layout, top_cell, dbu, base_layers,
                                  bbox, bias_um)
    return compute_area_tiles_from_regions(
        raw_target, raw_base, dbu, bbox, tile_w, tile_h,
        bias_um=bias_um, progress_callback=progress_callback,
        cancel_check=cancel_check)


def _write_area_worker_script(tmp_dir):
    return _write_worker_script(tmp_dir)


def _make_area_slab_spec(path, cellname, target_layers, base_layers, bbox,
                         tile_w, tile_h, bias, r0, r1):
    return {
        "path": path,
        "cellname": cellname or "",
        "target_layers": [[int(l), int(d)] for l, d in target_layers],
        "base_layers": [[int(l), int(d)] for l, d in base_layers],
        "bbox": [float(v) for v in bbox],
        "tile_w": float(tile_w),
        "tile_h": float(tile_h),
        "bias_um": float(bias or 0.0),
        "row0": int(r0),
        "row1": int(r1),
    }


def compute_area_tiles_parallel(path, cellname, target_layers, base_layers,
                                bbox, tile_w, tile_h, bias_um=0.0,
                                n_workers=None, progress_callback=None,
                                cancel_check=None, python_exe=None):
    """Blocking multi-process exact area calculation for headless callers."""
    import numpy as np
    import time

    py = python_exe or find_klayout_python()
    if not py:
        raise RuntimeError("No external Python with klayout.db found for parallel compute.")
    xmin, ymin, xmax, ymax = tuple(float(v) for v in bbox)
    if xmax <= xmin or ymax <= ymin or tile_w <= 0 or tile_h <= 0:
        raise ValueError("Invalid bbox or area tile size")
    nx = max(1, int(_math.ceil((xmax - xmin) / tile_w - 1e-9)))
    ny = max(1, int(_math.ceil((ymax - ymin) / tile_h - 1e-9)))
    if n_workers is None:
        n_workers = _default_workers()
    edges = [v for v in _row_slab_edges(ny, n_workers) if v[1] > v[0]]
    tmp = _tempfile.mkdtemp(prefix="siph_area_par_")
    worker_py = _write_area_worker_script(tmp)
    procs = []
    try:
        _area_cb(progress_callback, 1, "launching %d workers…" % len(edges))
        for i, (r0, r1) in enumerate(edges):
            spec = _make_area_slab_spec(
                path, cellname, target_layers, base_layers, bbox,
                tile_w, tile_h, bias_um, r0, r1)
            spec_path = _os.path.join(tmp, "s%d.json" % i)
            result_path = _os.path.join(tmp, "r%d.json" % i)
            proc = _launch_slab(py, worker_py, spec, spec_path, result_path)
            procs.append((proc, r0, r1, result_path))

        target = np.zeros((ny, nx), np.float64)
        base = np.zeros((ny, nx), np.float64)
        target_area_dbu2 = 0
        base_area_dbu2 = 0
        result_dbu = None
        remaining = list(procs)
        errors = []
        while remaining:
            if cancel_check and cancel_check():
                for proc, _r0, _r1, _rp in remaining:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                raise RuntimeError("cancelled")
            still = []
            for proc, r0, r1, result_path in remaining:
                if proc.poll() is None:
                    still.append((proc, r0, r1, result_path))
                    continue
                err = _read_stderr(proc)
                try:
                    if proc.stderr is not None:
                        proc.stderr.close()
                except Exception:
                    pass
                kind, payload = _read_slab_result(result_path)
                if kind != "OK":
                    detail = (payload or "").strip()
                    if not detail or detail == "ALIVE":
                        detail = "worker did not finish (rc=%s). stderr: %s" % (
                            proc.returncode, (err or "(empty)")[:400])
                    errors.append("rows %d-%d: %s" % (r0, r1, detail[:500]))
                    continue
                try:
                    obj = _decode_slab(payload.strip())
                    tm = np.asarray(obj["target"], dtype=np.float64)
                    bm = np.asarray(obj["base"], dtype=np.float64)
                    if tm.shape != (r1 - r0, nx) or bm.shape != tm.shape:
                        raise ValueError("unexpected result shape %s / %s" %
                                         (tm.shape, bm.shape))
                    target[r0:r1, :] = tm
                    base[r0:r1, :] = bm
                    worker_dbu = float(obj["dbu"])
                    if result_dbu is None:
                        result_dbu = worker_dbu
                    elif abs(result_dbu - worker_dbu) > 1e-15:
                        raise ValueError("worker DBU mismatch")
                    target_area_dbu2 += float(obj["target_area_dbu2"])
                    base_area_dbu2 += float(obj["base_area_dbu2"])
                except Exception as exc:
                    errors.append("rows %d-%d decode: %s" % (r0, r1, exc))
            remaining = still
            done = len(procs) - len(remaining)
            _area_cb(progress_callback, 5 + int(95 * done / max(1, len(procs))),
                     "computing %d / %d slabs…" % (done, len(procs)))
            if remaining:
                time.sleep(0.05)
        if errors:
            raise RuntimeError("Area worker failure:\n" + "\n".join(errors[:3]))
        if result_dbu is None:
            raise RuntimeError("Area workers returned no DBU")
        factor = result_dbu * result_dbu
        ta = target_area_dbu2 * factor
        ba = base_area_dbu2 * factor
        ratio = (ta / ba * 100.0) if ba > 0 else 0.0
        _area_cb(progress_callback, 100, "done")
        return dict(target_matrix=target, base_matrix=base,
                    target_area=ta, base_area=ba, ratio=ratio,
                    tile_w=float(tile_w), tile_h=float(tile_h))
    finally:
        for proc, _r0, _r1, _rp in procs:
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=1)
                except Exception:
                    pass
            try:
                if proc.stderr is not None:
                    proc.stderr.close()
            except Exception:
                pass
        _shutil.rmtree(tmp, ignore_errors=True)

def compute_area_ratio_from_layout(layout, top_cell, dbu, target_layers,
                                   base_layers, bbox=None, bias_um=0.0,
                                   progress_callback=None, return_regions=False):
    bbox = _area_bbox(top_cell, dbu, bbox)
    db = _import_pya()
    target = _load_area_raw(db, layout, top_cell, dbu, target_layers, bbox, bias_um)
    same = sorted(set(map(tuple, target_layers))) == sorted(set(map(tuple, base_layers)))
    base = target if same else _load_area_raw(db, layout, top_cell, dbu, base_layers, bbox, bias_um)
    return area_ratio_from_regions(target, base, dbu, bbox, bias_um,
                                   progress_callback, return_regions)


def compute_area_ratio(gds_path, target_layers, base_layers, bbox=None,
                       bias_um=0.0, progress_callback=None, return_regions=False):
    pya = _import_pya()
    lay = pya.Layout(); lay.read(gds_path)
    if progress_callback:
        progress_callback(10)
    return compute_area_ratio_from_layout(lay, lay.top_cell(), lay.dbu,
                                          target_layers, base_layers, bbox=bbox,
                                          bias_um=bias_um, progress_callback=progress_callback,
                                          return_regions=return_regions)


def area_ratio_from_regions(raw_target, raw_base, dbu, bbox, bias_um=0.0,
                            progress_callback=None, return_regions=False):
    bias = round(bias_um / dbu)
    bounds = tuple(v / dbu for v in bbox)
    target = PreparedGeometry(raw_target, bias).area(*bounds) * dbu**2
    base = target if raw_target is raw_base else PreparedGeometry(raw_base, bias).area(*bounds) * dbu**2
    _area_cb(progress_callback, 100, "done")
    values = target, base, 100 * target / base if base else 0.0
    if return_regions:
        # Optional drawing outlines must use KLayout grid geometry; scalar
        # measurements above retain fractional tile and polygon intersections.
        db = _import_pya()
        clip = db.Region(_box_to_dbu(db, *bbox, dbu))
        def outline(raw):
            region = raw.merged()
            return (region.sized(bias) if bias else region) & clip
        return (*values, outline(raw_target), outline(raw_base), dbu)
    return values


def coverage_from_matrix(matrix, bbox, tile_w, tile_h):
    """Overall coverage (%) implied by an EXACT per-tile density matrix,
    accounting for partial edge tiles. For an exact matrix this equals the true
    region coverage -- computed in O(tiles) numpy with zero extra Region work,
    so it never blocks the UI."""
    import numpy as np
    m = np.asarray(matrix, dtype=np.float64)
    ny, nx = m.shape if m.ndim == 2 else (0, 0)
    if nx == 0 or ny == 0:
        return 0.0
    xmin, ymin, xmax, ymax = bbox
    lefts = xmin + np.arange(nx) * tile_w
    twr = np.clip(np.minimum(lefts + tile_w, xmax) - lefts, 0.0, None)
    tops = ymin + np.arange(ny) * tile_h
    thr = np.clip(np.minimum(tops + tile_h, ymax) - tops, 0.0, None)
    tile_area = np.outer(thr, twr)
    tot = float(tile_area.sum())
    if tot <= 0:
        return 0.0
    return 100.0 * float((m * tile_area).sum() / tot)


def exact_coverage(layout, top_cell, dbu, layers_list, bbox, bias_um=0.0):
    bbox = _area_bbox(top_cell, dbu, bbox)
    raw = _load_area_raw(_import_pya(), layout, top_cell, dbu, layers_list, bbox, bias_um)
    bounds = tuple(v / dbu for v in bbox)
    geom = PreparedGeometry(raw, round(bias_um / dbu))
    return geom.area(*bounds) / ((bounds[2] - bounds[0]) * (bounds[3] - bounds[1]))


def exact_window_density_from_layout(layout, top_cell, dbu, layers_list,
                                     cx, cy, win_w, win_h, bias_um=0.0, region=None):
    bbox = (cx - win_w / 2, cy - win_h / 2, cx + win_w / 2, cy + win_h / 2)
    if region is None:
        return exact_coverage(layout, top_cell, dbu, layers_list, bbox, bias_um)
    # The optional region, as in the original API, is already biased.
    bounds = tuple(v / dbu for v in bbox)
    return PreparedGeometry(region).area(*bounds) / ((win_w / dbu) * (win_h / dbu))


def exact_window_density(gds_path, layers_list, cx, cy, win_w, win_h, bias_um=0.0):
    pya = _import_pya()
    lay = pya.Layout(); lay.read(gds_path)
    return exact_window_density_from_layout(lay, lay.top_cell(), lay.dbu, layers_list,
                                            cx, cy, win_w, win_h, bias_um=bias_um)


# ---- backward-friendly aliases (older dialogs/tests used these names) ---- ---
compute_density_map_from_layout = compute_density_raster_from_layout
compute_density_map = compute_density_raster

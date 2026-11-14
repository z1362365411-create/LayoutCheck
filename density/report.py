# -*- coding: utf-8 -*-
"""
PDF / PNG export for the SiPh density & area tools.

Uses matplotlib's NON-INTERACTIVE Agg backend only (offscreen rendering). The
interactive Qt5Agg FigureCanvas crashes inside KLayout (0xc0000005), but Agg
savefig is a separate, Qt-free code path and is safe (verified). matplotlib is
imported lazily here and forced to Agg so it never touches Qt.
"""
import io
from datetime import datetime
from functools import wraps


def _report_fonts(render):
    @wraps(render)
    def with_fonts(*args, **kwargs):
        import matplotlib
        with matplotlib.rc_context({"font.sans-serif": ["Microsoft YaHei", "SimHei", "DejaVu Sans"],
                                    "pdf.fonttype": 42}):
            return render(*args, **kwargs)
    return with_fonts


def _agg():
    """Force Agg and return (Figure, PdfPages, patches, np)."""
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_pdf import PdfPages
    import matplotlib.patches as patches
    import numpy as np
    return Figure, PdfPages, patches, np


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _style_table(table, header_color):
    table.auto_set_font_size(False)
    table.set_fontsize(9)
    table.scale(1.0, 1.9)
    for (row, col), cell in table.get_celld().items():
        cell.set_edgecolor("#cbd5e1")
        if col == 0:
            cell.set_text_props(weight="bold", color=header_color)
            cell.set_facecolor("#f8fafc")
        else:
            cell.set_facecolor("#ffffff")
            cell.set_text_props(color="#334155")


# --------------------------------------------------------------------------- #
# Density
# --------------------------------------------------------------------------- #

def _density_figure(matrix, extent, gds_name, layers, window, step, bbox,
                    bias_um, avg, mx, mn, cov, mode_note):
    from .engines import tile_edges
    Figure, _PdfPages, _patches, np = _agg()
    extent = tuple(extent)  # (xmin, xmax, ymin, ymax)
    fig = Figure(figsize=(8.27, 11.69))
    fig.text(0.08, 0.93, "GDS Layer Density Analysis Report",
             fontsize=18, fontweight="bold", color="#1e3a8a")
    fig.text(0.08, 0.905, "_" * 82, fontsize=10, color="#94a3b8", fontweight="bold")
    fig.text(0.08, 0.86, "GDS File:  %s" % gds_name, fontsize=11, color="#1e293b")
    fig.text(0.08, 0.835, "Analysis Time:  %s" % _now(), fontsize=9, color="#64748b")
    fig.text(0.08, 0.81, "Mode:  %s" % mode_note, fontsize=9, color="#64748b")

    ax = fig.add_axes([0.12, 0.40, 0.76, 0.36])
    xe, ye = tile_edges(bbox, *step)
    im = ax.pcolormesh(xe, ye, matrix, shading="flat", cmap="Reds", vmin=0, vmax=1, rasterized=True)
    ax.set_aspect("equal")
    cbar = fig.colorbar(im, ax=ax, pad=0.03)
    cbar.set_label("Pattern Density (0.0 - 1.0)", fontsize=9, color="#1e293b")
    cbar.ax.tick_params(labelsize=8)
    ax.set_title("Density Heatmap", pad=12, fontsize=12, fontweight="bold", color="#1e3a8a")
    ax.tick_params(labelsize=8)
    ax.set_xlabel("X (um)", fontsize=9, color="#475569")
    ax.set_ylabel("Y (um)", fontsize=9, color="#475569")
    ax.grid(True, linestyle="--", alpha=0.3, color="#94a3b8")

    layers_str = ", ".join("(%d,%d)" % (l, d) for l, d in layers)
    rows = [
        ["Layers", layers_str],
        ["Mode", mode_note],
        ["Layer Bias / edge", "%g um" % bias_um],
        ["Window", "%g x %g um" % (window[0], window[1])],
        ["Step", "%g x %g um" % (step[0], step[1])],
        ["Range", "X:[%g, %g]  Y:[%g, %g] um" % (bbox[0], bbox[2], bbox[1], bbox[3])],
        ["Tile mean / max / min", "%.8g%% / %.8g%% / %.8g%%" % (avg, mx, mn)],
        ["Overall coverage", "%.9g%%" % cov],
    ]
    ax_t = fig.add_axes([0.08, 0.07, 0.84, 0.24]); ax_t.axis("off")
    t = ax_t.table(cellText=rows, colWidths=[0.32, 0.68], cellLoc="left", loc="center")
    _style_table(t, "#1e3a8a")
    fig.text(0.5, 0.035, "LayoutCheck · Layer Density",
             fontsize=8, color="#94a3b8", ha="center")
    return fig


@_report_fonts
def export_density_pdf(path, matrix, extent, gds_name, layers, window, step,
                       bbox, bias_um=0.0, avg=0.0, mx=0.0, mn=0.0, cov=0.0,
                       mode_note=""):
    _Figure, PdfPages, _p, _np = _agg()
    fig = _density_figure(matrix, extent, gds_name, layers, window, step, bbox,
                          bias_um, avg, mx, mn, cov, mode_note)
    with PdfPages(path) as pdf:
        pdf.savefig(fig, dpi=300)


@_report_fonts
def save_density_png(path, matrix, extent, gds_name, layers, window, step,
                     bbox, bias_um=0.0, avg=0.0, mx=0.0, mn=0.0, cov=0.0,
                     mode_note="", dpi=200):
    _Figure, _Pdf, _p, _np = _agg()
    fig = _density_figure(matrix, extent, gds_name, layers, window, step, bbox,
                          bias_um, avg, mx, mn, cov, mode_note)
    fig.savefig(path, dpi=dpi)


# --------------------------------------------------------------------------- #
# Area ratio
# --------------------------------------------------------------------------- #

@_report_fonts
def export_area_pdf(path, gds_name, target_layers, base_layers, target_area,
                    base_area, ratio, bbox, bias_um=0.0,
                    target_region=None, base_region=None, dbu=None, extent=None,
                    max_polys=4000, target_matrix=None, base_matrix=None,
                    tile_size=None):
    Figure, PdfPages, patches, np = _agg()
    fig = Figure(figsize=(8.27, 11.69))
    fig.text(0.08, 0.93, "GDS Layer Area Ratio Report",
             fontsize=18, fontweight="bold", color="#0f766e")
    fig.text(0.08, 0.905, "_" * 82, fontsize=10, color="#94a3b8", fontweight="bold")
    fig.text(0.08, 0.86, "GDS File:  %s" % gds_name, fontsize=11, color="#1e293b")
    fig.text(0.08, 0.835, "Analysis Time:  %s" % _now(), fontsize=9, color="#64748b")

    have_maps = (target_matrix is not None and base_matrix is not None
                 and extent is not None)
    have_geo = (not have_maps and target_region is not None
                and base_region is not None and dbu and extent is not None)
    if have_maps:
        target_matrix = np.asarray(target_matrix, dtype=float)
        base_matrix = np.asarray(base_matrix, dtype=float)
        if (target_matrix.ndim != 2 or base_matrix.shape != target_matrix.shape
                or target_matrix.size == 0):
            raise ValueError("Invalid target/base area coverage matrices")
        ax_target = fig.add_axes([0.08, 0.44, 0.37, 0.34])
        ax_base = fig.add_axes([0.53, 0.44, 0.37, 0.34])
        if tile_size is not None:
            from .engines import tile_edges
            xe, ye = tile_edges(bbox, *tile_size)
        else:
            xe = np.linspace(extent[0], extent[1], target_matrix.shape[1] + 1)
            ye = np.linspace(extent[2], extent[3], target_matrix.shape[0] + 1)
        im = ax_target.pcolormesh(xe, ye, target_matrix, cmap="Oranges",
                                  shading="flat", vmin=0, vmax=1, rasterized=True)
        ax_base.pcolormesh(xe, ye, base_matrix, cmap="Blues",
                           shading="flat", vmin=0, vmax=1, rasterized=True)
        for axis, title in ((ax_target, "Target coverage"),
                            (ax_base, "Base coverage")):
            axis.set_aspect("equal", adjustable="box")
            axis.set_title(title, pad=9, fontsize=10, fontweight="bold",
                           color="#0f766e")
            axis.set_xlabel("X (um)", fontsize=8)
            axis.set_ylabel("Y (um)", fontsize=8)
            axis.tick_params(labelsize=7)
        cbar = fig.colorbar(im, ax=[ax_target, ax_base], fraction=0.025, pad=0.025)
        cbar.set_label("Exact tile coverage (0-100%)", fontsize=8)
        cbar.ax.tick_params(labelsize=7)
    elif have_geo:
        ax = fig.add_axes([0.12, 0.40, 0.76, 0.36])
        n = 0
        for poly in base_region.each():
            if n > max_polys:
                break
            pts = np.array([[pt.x * dbu, pt.y * dbu] for pt in poly.each_point_hull()])
            if len(pts) >= 3:
                ax.add_patch(patches.Polygon(pts, closed=True, facecolor="#1e3a8a",
                                             edgecolor="blue", alpha=0.3))
            n += 1
        n = 0
        for poly in target_region.each():
            if n > max_polys:
                break
            pts = np.array([[pt.x * dbu, pt.y * dbu] for pt in poly.each_point_hull()])
            if len(pts) >= 3:
                ax.add_patch(patches.Polygon(pts, closed=True, facecolor="#ea580c",
                                             edgecolor="red", alpha=0.5))
            n += 1
        ax.set_xlim(extent[0], extent[1]); ax.set_ylim(extent[2], extent[3])
        ax.set_aspect("equal", adjustable="box")
        ax.set_title("Layer Area Schematic (blue=base, orange=target)",
                     pad=12, fontsize=11, fontweight="bold", color="#0f766e")
    else:
        # bar chart fallback
        ax = fig.add_axes([0.15, 0.55, 0.7, 0.30])
        ax.bar(["Target", "Base"], [target_area, base_area],
               color=["#ea580c", "#1e3a8a"], alpha=0.8)
        ax.set_ylabel("Area (um^2)")
        ax.set_title("Target vs Base Area", fontsize=12, fontweight="bold", color="#0f766e")
    if not have_maps:
        ax.tick_params(labelsize=8)
        ax.grid(True, linestyle="--", alpha=0.3)

    t_str = ", ".join("(%d,%d)" % (l, d) for l, d in target_layers)
    b_str = ", ".join("(%d,%d)" % (l, d) for l, d in base_layers)
    rows = [
        ["Target Layers", t_str],
        ["Base Layers", b_str],
        ["Layer Bias / edge", "%g um" % bias_um],
        ["Target Area", "%.12g um^2" % target_area],
        ["Base Area", "%.12g um^2" % base_area],
        ["Area Ratio (Target/Base)", ("%.10g %%" % ratio) if base_area else "n/a"],
        ["Range", "X:[%g, %g]  Y:[%g, %g] um" % (bbox[0], bbox[2], bbox[1], bbox[3])],
    ]
    if tile_size is not None:
        rows.insert(3, ["Exact map tile", "%g x %g um" %
                        (tile_size[0], tile_size[1])])
    ax_t = fig.add_axes([0.08, 0.08, 0.84, 0.24]); ax_t.axis("off")
    t = ax_t.table(cellText=rows, colWidths=[0.34, 0.66], cellLoc="left", loc="center")
    _style_table(t, "#0f766e")
    fig.text(0.5, 0.035, "LayoutCheck · Area Ratio · KLayout Region area",
             fontsize=8, color="#94a3b8", ha="center")
    with PdfPages(path) as pdf:
        pdf.savefig(fig, dpi=300)


def figure_to_png_bytes(fig):
    """Render an Agg figure to PNG bytes (for clipboard)."""
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    buf.seek(0)
    return buf.getvalue()

"""Map rendering (matplotlib + web tiles). Every map shows the search ring and the site id box."""
from __future__ import annotations

import logging
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from shapely.geometry import Point  # noqa: E402
from shapely.plotting import plot_polygon  # noqa: E402

from .geo import to_webm, m, to_utm  # noqa: E402

log = logging.getLogger("da")
try:
    import contextily as cx
    TILE_DIR = Path(__file__).resolve().parents[1] / "data" / "tiles"
    TILE_DIR.mkdir(parents=True, exist_ok=True)
    cx.set_cache_dir(str(TILE_DIR))
except Exception:  # noqa: BLE001
    cx = None

DISP_COLOR = {"Pursue": "#2e9d4f", "Unresolved": "#f2b705", "Do not pursue": "#d9412b"}
ZONE_PALETTE = ["#8dd3c7", "#ffffb3", "#bebada", "#fb8072", "#80b1d3", "#fdb462", "#b3de69", "#fccde5",
                "#d9d9d9", "#bc80bd", "#ccebc5", "#ffed6f", "#a6cee3", "#fb9a99", "#cab2d6"]


def _poly(ax, g, **kw):
    if g.is_empty:
        return
    gs = g.geoms if hasattr(g, "geoms") else [g]
    for p in gs:
        if p.geom_type == "Polygon":
            plot_polygon(p, ax=ax, add_points=False, **kw)


def _frame(ctx, title, extent_ft=None):
    fig, ax = plt.subplots(figsize=(8.2, 7.2), dpi=130)
    c = ctx.center_utm
    r = m(extent_ft) if extent_ft else m(ctx.row.radius_ft) * 1.25
    box = to_webm(Point(c.x - r, c.y - r)), to_webm(Point(c.x + r, c.y + r))
    ax.set_xlim(box[0].x, box[1].x)
    ax.set_ylim(box[0].y, box[1].y)
    ax.set_aspect("equal")
    ax.set_axis_off()
    ax.set_title(title, fontsize=11, loc="left")
    ax.text(0.01, 0.99, f"{ctx.row.opp_id}\nFA#: {ctx.row.fa_number}\nSearch Radius: {ctx.row.radius_ft:,.0f}'",
            transform=ax.transAxes, va="top", ha="left", fontsize=8,
            bbox=dict(boxstyle="round", fc="white", ec="#333", alpha=0.9), zorder=50)
    return fig, ax


def _ring(ctx, ax, color="#ff2d2d"):
    _poly(ax, to_webm(ctx.ring_utm), facecolor="none", edgecolor=color, linewidth=2.2, zorder=30)
    cp = to_webm(ctx.center_utm)
    ax.plot(cp.x, cp.y, marker="+", color=color, markersize=12, mew=2, zorder=31)


def _basemap(ax, source, note_list):
    if cx is None:
        note_list.append("basemap library unavailable")
        return
    try:
        cx.add_basemap(ax, source=source, crs="EPSG:3857", attribution_size=5, zoom="auto")
    except Exception as e:  # noqa: BLE001
        note_list.append(f"basemap tiles failed: {e}")
        log.warning("basemap failed: %s", e)


def _save(fig, path):
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return str(path)


def _scale(ax, ctx, length_ft=1000):
    c = ctx.center_utm
    a = to_webm(Point(c.x, c.y)); b = to_webm(Point(c.x + m(length_ft), c.y))
    x0, x1 = ax.get_xlim(); y0, y1 = ax.get_ylim()
    sx, sy = x0 + (x1 - x0) * 0.05, y0 + (y1 - y0) * 0.05
    ax.plot([sx, sx + (b.x - a.x)], [sy, sy], color="black", lw=3, zorder=60)
    ax.text(sx, sy + (y1 - y0) * 0.012, f"{length_ft:,} ft", fontsize=7, zorder=60,
            bbox=dict(fc="white", ec="none", alpha=0.7, pad=1))
    ax.annotate("N", xy=(0.96, 0.93), xytext=(0.96, 0.85), xycoords="axes fraction", ha="center", fontsize=9,
                arrowprops=dict(arrowstyle="-|>", color="black"), zorder=60)


def _letters(ax, ctx, small=False):
    many = len(ctx.results) > 60
    for r in ctx.results:
        if r.in_ring_acres < 0.05 and many:
            continue
        p = to_webm(r.in_ring.representative_point())
        ax.text(p.x, p.y, r.letter, fontsize=5 if (many or small) else 9, fontweight="bold", ha="center",
                va="center", color="black", zorder=40,
                bbox=dict(boxstyle="round,pad=0.12", fc="white", ec="none", alpha=0.8))


def render_all(ctx, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    notes: list[str] = []
    ctx.map_notes = notes
    sb = 1000 if ctx.row.radius_ft >= 1500 else 500
    maps = {}
    providers = cx.providers if cx else None

    # site (aerial)
    fig, ax = _frame(ctx, "Site Map - aerial overview")
    _basemap(ax, providers.Esri.WorldImagery if providers else None, notes)
    _ring(ctx, ax); _scale(ax, ctx, sb)
    maps["site"] = _save(fig, out_dir / "site_aerial.png")

    # street
    fig, ax = _frame(ctx, "Street Map")
    _basemap(ax, providers.Esri.WorldStreetMap if providers else None, notes)
    _ring(ctx, ax); _scale(ax, ctx, sb)
    maps["street"] = _save(fig, out_dir / "street.png")

    # topo
    fig, ax = _frame(ctx, "Topo Map")
    _basemap(ax, providers.Esri.WorldTopoMap if providers else None, notes)
    _ring(ctx, ax); _scale(ax, ctx, sb)
    if ctx.elev:
        lo = min(e[2] for e in ctx.elev); hi = max(e[2] for e in ctx.elev)
        ax.text(0.99, 0.01, f"USGS 3DEP samples in ring: {lo:,.0f}-{hi:,.0f} ft (range {hi - lo:,.0f} ft)",
                transform=ax.transAxes, ha="right", va="bottom", fontsize=7, bbox=dict(fc="white", alpha=0.85))
    maps["topo"] = _save(fig, out_dir / "topo.png")

    # parcels
    fig, ax = _frame(ctx, "Parcel Map - letters match the parcel table; shading = disposition")
    _basemap(ax, providers.Esri.WorldImagery if providers else None, notes)
    many = len(ctx.results) > 60
    for r in ctx.results:
        g = to_webm(r.geom)
        _poly(ax, to_webm(r.in_ring), facecolor=DISP_COLOR.get(r.disposition, "#999"), alpha=0.35, edgecolor="none", zorder=10)
        _poly(ax, g, facecolor="none", edgecolor="white", linewidth=0.6, zorder=11)
    _letters(ax, ctx)
    for r in ctx.results:
        if r.candidate_pt is not None and r.disposition == "Pursue":
            q = to_webm(r.candidate_pt)
            ax.plot(q.x, q.y, marker="^", color="#0b5", markersize=5, markeredgecolor="black", zorder=41)
    _ring(ctx, ax); _scale(ax, ctx, sb)
    ax.legend(handles=[Patch(fc=c, alpha=0.6, label=k) for k, c in DISP_COLOR.items()] +
              [Line2D([], [], marker="^", color="w", markerfacecolor="#0b5", markeredgecolor="black",
                      label="closest buildable point")], loc="lower right", fontsize=7, framealpha=0.9)
    maps["parcels"] = _save(fig, out_dir / "parcels.png")

    # zoning
    fig, ax = _frame(ctx, "Zoning Map - jurisdictions and districts intersecting the ring")
    _basemap(ax, providers.Esri.WorldGrayCanvas if providers else None, notes)
    codes = sorted({z["props"].get("zoningcode") for z in ctx.county_zoning} |
                   {z["props"].get("Zoning") for z in ctx.cb_zoning} - {None})
    col = {c: ZONE_PALETTE[i % len(ZONE_PALETTE)] for i, c in enumerate(codes)}
    handles = []
    # county zoning only outside cities, CB zoning inside CB
    for z in ctx.county_zoning:
        _poly(ax, to_webm(z["geom_utm"]), facecolor=col.get(z["props"].get("zoningcode"), "#ccc"), alpha=0.55,
              edgecolor="#555", linewidth=0.4, zorder=5)
    for z in ctx.cb_zoning:
        _poly(ax, to_webm(z["geom_utm"]), facecolor=col.get(z["props"].get("Zoning"), "#ccc"), alpha=0.65,
              edgecolor="#333", linewidth=0.4, zorder=6)
    for f in ctx.municipal:
        _poly(ax, to_webm(f["geom_utm"]), facecolor="none", edgecolor="#6a00a8", linewidth=2.0, linestyle="--", zorder=8)
    for r in ctx.results:
        _poly(ax, to_webm(r.geom), facecolor="none", edgecolor="#222", linewidth=0.35, zorder=9)
    _letters(ax, ctx, small=True)
    for z in ctx.county_zoning + ctx.cb_zoning:
        code = z["props"].get("zoningcode") or z["props"].get("Zoning")
        inter = z["geom_utm"].intersection(ctx.ring_utm.buffer(m(ctx.row.radius_ft) * 0.2))
        if not inter.is_empty and inter.area > (ctx.ring_utm.area * 0.01):
            p = to_webm(inter.representative_point())
            ax.text(p.x, p.y, code, fontsize=8, fontweight="bold", ha="center", color="#111",
                    bbox=dict(fc="white", ec="#555", alpha=0.8, pad=1), zorder=35)
    for c in codes:
        handles.append(Patch(fc=col[c], alpha=0.6, label=c))
    handles.append(Line2D([], [], color="#6a00a8", lw=2, ls="--", label="municipal boundary"))
    _ring(ctx, ax); _scale(ax, ctx, sb)
    ax.legend(handles=handles, loc="lower right", fontsize=7, ncol=2, framealpha=0.9)
    maps["zoning"] = _save(fig, out_dir / "zoning.png")

    # towers: ring and 2-mile
    for key, ext, title in (("towers_ring", None, "Search Ring with existing ASR Towers"),
                            ("towers_2mi", 10560 * 1.08, "Search Ring and 2-Mile Radius with existing ASR Towers")):
        fig, ax = _frame(ctx, title, ext)
        _basemap(ax, providers.Esri.WorldImagery if providers else None, notes)
        if key == "towers_2mi":
            _poly(ax, to_webm(ctx.center_utm.buffer(m(10560), 128)), facecolor="none", edgecolor="yellow",
                  linewidth=1.5, linestyle="--", zorder=29)
        for t in ctx.towers:
            p = to_webm(to_utm(Point(t["lon"], t["lat"])))
            ax.plot(p.x, p.y, marker="o", color="#00e5ff", markersize=6, markeredgecolor="black", zorder=45)
            ax.text(p.x, p.y, f" {t['reg']}\n {t['overall_agl_ft']}'", fontsize=6, color="white", zorder=46,
                    bbox=dict(fc="black", alpha=0.5, pad=0.5, ec="none"))
        _ring(ctx, ax); _scale(ax, ctx, 2000 if key == "towers_2mi" else sb)
        maps[key] = _save(fig, out_dir / f"{key}.png")

    # flood
    fig, ax = _frame(ctx, "Flood Plain Map (FEMA NFHL)")
    _basemap(ax, providers.Esri.WorldImagery if providers else None, notes)
    fcol = {"A": "#1f78b4", "AE": "#1f78b4", "AO": "#1f78b4", "AH": "#1f78b4", "X": "#ffd27f"}
    for f in ctx.flood:
        z = f["props"].get("FLD_ZONE") or ""
        sub = f["props"].get("ZONE_SUBTY") or ""
        colr = "#a6cee3" if (z == "X" and "0.2" in sub) else fcol.get(z, "#cccccc")
        if z == "X" and "0.2" not in sub:
            continue  # minimal hazard - leave unshaded
        _poly(ax, to_webm(f["geom_utm"]), facecolor=colr, alpha=0.55, edgecolor="#08306b", linewidth=0.4, zorder=8)
    _ring(ctx, ax); _scale(ax, ctx, sb)
    ax.legend(handles=[Patch(fc="#1f78b4", alpha=0.6, label="SFHA (1% annual chance: A/AE/AO/AH)"),
                       Patch(fc="#a6cee3", alpha=0.6, label="0.2% annual chance (shaded X)"),
                       Patch(fc="none", ec="none", label="unshaded = Zone X minimal hazard / unmapped")],
              loc="lower right", fontsize=7, framealpha=0.9)
    maps["flood"] = _save(fig, out_dir / "flood.png")

    # wetlands
    fig, ax = _frame(ctx, "Wetlands Map (USFWS NWI)")
    _basemap(ax, providers.Esri.WorldImagery if providers else None, notes)
    wcol = {}
    for f in ctx.wetlands:
        t = f["props"].get("WETLAND_TYPE") or "Wetland"
        wcol.setdefault(t, ZONE_PALETTE[len(wcol) % len(ZONE_PALETTE)])
        _poly(ax, to_webm(f["geom_utm"]), facecolor=wcol[t], alpha=0.7, edgecolor="#004", linewidth=0.4, zorder=8)
    _ring(ctx, ax); _scale(ax, ctx, sb)
    if wcol:
        ax.legend(handles=[Patch(fc=c, alpha=0.7, label=k) for k, c in wcol.items()], loc="lower right", fontsize=7)
    else:
        ax.text(0.5, 0.03, "No NWI wetlands mapped within the ring", transform=ax.transAxes, ha="center",
                fontsize=8, bbox=dict(fc="white", alpha=0.85))
    maps["wetlands"] = _save(fig, out_dir / "wetlands.png")
    return maps

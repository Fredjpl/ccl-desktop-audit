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


def _frame(ctx, title, extent_ft=None, bounds_utm=None):
    """bounds_utm (minx, miny, maxx, maxy) zooms to an area (detail maps); otherwise a square around the ring."""
    fig, ax = plt.subplots(figsize=(8.2, 7.2), dpi=130)
    if bounds_utm:
        x0, y0, x1, y1 = bounds_utm
        cx_, cy_, r = (x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0) / 2 * 1.08
    else:
        c = ctx.center_utm
        cx_, cy_ = c.x, c.y
        r = m(extent_ft) if extent_ft else m(ctx.row.radius_ft) * 1.25
    box = to_webm(Point(cx_ - r, cy_ - r)), to_webm(Point(cx_ + r, cy_ + r))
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


def _zoom(ax, source):
    """contextily's automatic zoom, capped at the provider's deepest level. Small rings (e.g. 740 ft) ask for zoom 17,
    which Esri's grey canvas does not have: contextily then warns and the tiles can come back blank."""
    from pyproj import Transformer
    x0, x1 = ax.get_xlim(); y0, y1 = ax.get_ylim()
    t = Transformer.from_crs(3857, 4326, always_xy=True)
    w, s_ = t.transform(x0, y0); e, n = t.transform(x1, y1)
    z = cx.tile._calculate_zoom(w, s_, e, n)
    return int(min(z, (source or {}).get("max_zoom", 19)))


def _basemap(ax, source, note_list):
    if cx is None:
        note_list.append("basemap library unavailable")
        return
    try:
        from . import profile
        with profile.stage("basemap tiles"):
            cx.add_basemap(ax, source=source, crs="EPSG:3857", attribution_size=5, zoom=_zoom(ax, source))
    except Exception as e:  # noqa: BLE001
        note_list.append(f"basemap tiles failed: {e}")
        log.warning("basemap failed: %s", e)


def _save(fig, path):
    from . import profile
    with profile.stage(f"draw + save {Path(path).name}"):
        fig.tight_layout()
        fig.savefig(path, bbox_inches="tight")
        plt.close(fig)
    return str(path)


def _scale(ax, ctx, length_ft=1000):
    c = ctx.center_utm
    a = to_webm(Point(c.x, c.y)); b = to_webm(Point(c.x + m(length_ft), c.y))
    x0, x1 = ax.get_xlim(); y0, y1 = ax.get_ylim()
    sx, sy = x0 + (x1 - x0) * 0.05, y0 + (y1 - y0) * 0.05
    ax.plot([sx, sx + (b.x - a.x)], [sy, sy], color="black", lw=3, zorder=60, gid="scale")
    ax.text(sx, sy + (y1 - y0) * 0.012, f"{length_ft:,} ft", fontsize=7, zorder=60,
            bbox=dict(fc="white", ec="none", alpha=0.7, pad=1))
    ax.annotate("N", xy=(0.96, 0.93), xytext=(0.96, 0.85), xycoords="axes fraction", ha="center", fontsize=9,
                arrowprops=dict(arrowstyle="-|>", color="black"), zorder=60)


class Labeller:
    """Places map labels without overlap. Labels are offered in priority order; one that would overlap an
    already placed label (or a reserved box such as the legend) is skipped and counted, never drawn on top."""

    def __init__(self, fig, ax):
        fig.canvas.draw()                      # fixes the axes transform (equal aspect) before measuring text
        self.fig, self.ax = fig, ax
        self.r = fig.canvas.get_renderer()
        self.boxes, self.skipped = [], []
        for ln in ax.lines:   # the scale bar is a line, not text; keep labels off it
            if ln.get_gid() == "scale":
                self.reserve(ln)

    def reserve(self, artist, pad=1.05):
        self.boxes.append(artist.get_window_extent(self.r).expanded(pad, pad))

    def text(self, x, y, s, key=None, pad=1.15, **kw):
        t = self.ax.text(x, y, s, **kw)
        bb = t.get_window_extent(self.r).expanded(pad, pad)
        ax_bb = self.ax.get_window_extent(self.r)
        inside = ax_bb.x0 <= bb.x0 and bb.x1 <= ax_bb.x1 and ax_bb.y0 <= bb.y0 and bb.y1 <= ax_bb.y1
        if not inside or any(bb.overlaps(b) for b in self.boxes):
            t.remove()
            self.skipped.append(key if key is not None else s)
            return None
        self.boxes.append(bb)
        return t


LETTER_STYLE = dict(fontsize=7.5, fontweight="bold", ha="center", va="center", color="black", zorder=40,
                    bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="#333", lw=0.3, alpha=0.9))
DISP_ORDER = {"Pursue": 0, "Unresolved": 1, "Do not pursue": 2}


def _letter_anchors(ctx, results, view=None):
    """One label per landlord (letter): placed on that landlord's largest in-ring piece inside the view, at its
    pole of inaccessibility. Ordered Pursue first, then by size, so small lots lose when space runs out."""
    from shapely.ops import polylabel
    best = {}
    for r in results:
        g = r.in_ring if view is None else r.in_ring.intersection(view)
        if g.is_empty:
            continue
        parts = list(g.geoms) if hasattr(g, "geoms") else [g]
        parts = [q for q in parts if q.geom_type == "Polygon"]
        if not parts:
            continue
        big = max(parts, key=lambda q: q.area)
        cur = best.get(r.letter)
        rank = (DISP_ORDER.get(r.disposition, 3), -big.area)
        if cur is None or rank < cur[0]:
            best[r.letter] = (rank, big, r)
    out = []
    for letter, (rank, big, r) in sorted(best.items(), key=lambda kv: kv[1][0]):
        try:
            pt = polylabel(big, tolerance=1.0)
        except Exception:  # noqa: BLE001
            pt = big.representative_point()
        out.append((letter, to_webm(pt), r))
    return out


def _place_letters(lab, ctx, results, only=None, view=None, fontsize=None):
    style = dict(LETTER_STYLE, **({"fontsize": fontsize} if fontsize else {}))
    for letter, p, r in _letter_anchors(ctx, results, view):
        if only and r.disposition not in only:
            continue
        lab.text(p.x, p.y, letter, key=letter, pad=1.05, **style)


def _caption(ax, text):
    """A note under the map frame (not on it), so it never hides map content or the tile attribution."""
    ax.text(0.0, -0.012, text, transform=ax.transAxes, ha="left", va="top", fontsize=7, style="italic")


def _skip_note(ax, n, what, where="the parcel table"):
    if n:
        _caption(ax, f"{n} {what} omitted where they would overlap other labels - see {where}.")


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

    # parcels (overview, plus a detail map where small lots crowd the overview)
    maps["parcels"], crowded = _parcel_map(ctx, out_dir / "parcels.png", providers, notes, sb)
    if len(crowded) >= 8:
        from shapely.ops import unary_union
        area = unary_union([r.in_ring for r in ctx.results if r.letter in set(crowded)])
        maps["parcels_detail"], _ = _parcel_map(ctx, out_dir / "parcels_detail.png", providers, notes,
                                                sb // 2 if sb > 250 else sb, bounds=area.bounds)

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
    for c in codes:
        handles.append(Patch(fc=col[c], alpha=0.6, label=c))
    handles.append(Line2D([], [], color="#6a00a8", lw=2, ls="--", label="municipal boundary"))
    _ring(ctx, ax); _scale(ax, ctx, sb)
    leg = ax.legend(handles=handles, loc="lower right", fontsize=7, ncol=2, framealpha=0.9)
    lab = Labeller(fig, ax)
    lab.reserve(leg)
    for t in ax.texts:
        lab.reserve(t)
    # district codes first (the point of this map), then letters of Pursue parcels only
    seen = set()
    for z in sorted(ctx.county_zoning + ctx.cb_zoning, key=lambda z: -z["geom_utm"].intersection(ctx.ring_utm).area):
        code = z["props"].get("zoningcode") or z["props"].get("Zoning")
        inter = z["geom_utm"].intersection(ctx.ring_utm)
        if inter.is_empty or inter.area < ctx.ring_utm.area * 0.01 or code in seen:
            continue
        p = to_webm(inter.representative_point())
        if lab.text(p.x, p.y, code, fontsize=9, fontweight="bold", ha="center", va="center", color="#111", zorder=35,
                    bbox=dict(fc="white", ec="#555", alpha=0.9, pad=1.5)):
            seen.add(code)
    for f in ctx.municipal:   # cities with no public zoning layer (e.g. Oakland): say so on the map
        name = (f["props"].get("City") or "").strip()
        if not name or "COUNCIL BLUFFS" in name.upper():
            continue
        inter = f["geom_utm"].intersection(ctx.ring_utm)
        if inter.is_empty or inter.area < ctx.ring_utm.area * 0.01:
            continue
        p = to_webm(inter.representative_point())
        lab.text(p.x, p.y, f"{name.title()}" + chr(10) + "no public zoning map", fontsize=8.5, fontweight="bold", ha="center",
                 va="center", color="#4a0080", zorder=35, bbox=dict(fc="white", ec="#6a00a8", alpha=0.9, pad=2))
    lab.skipped.clear()
    _place_letters(lab, ctx, ctx.results, only={"Pursue"})
    _caption(ax, "Letters mark Pursue parcels only (same letters as the parcel table). Grey = no district layer.")
    maps["zoning"] = _save(fig, out_dir / "zoning.png")

    # towers: ring and 2-mile
    for key, ext, title in (("towers_ring", None, "Search Ring with existing ASR Towers"),
                            ("towers_2mi", 10560 * 1.08, "Search Ring and 2-Mile Radius with existing ASR Towers")):
        fig, ax = _frame(ctx, title, ext)
        _basemap(ax, providers.Esri.WorldImagery if providers else None, notes)
        if key == "towers_2mi":
            _poly(ax, to_webm(ctx.center_utm.buffer(m(10560), 128)), facecolor="none", edgecolor="yellow",
                  linewidth=1.5, linestyle="--", zorder=29)
        pts = []
        for t in ctx.towers:
            p = to_webm(to_utm(Point(t["lon"], t["lat"])))
            ax.plot(p.x, p.y, marker="o", color="#00e5ff", markersize=6, markeredgecolor="black", zorder=45)
            pts.append((t, p))
        _ring(ctx, ax); _scale(ax, ctx, 2000 if key == "towers_2mi" else sb)
        lab = Labeller(fig, ax)
        for tx in ax.texts:
            lab.reserve(tx)
        for t, p in sorted(pts, key=lambda tp: tp[0]["dist_ft"]):
            lab.text(p.x, p.y, f" {t['reg']} ({t['overall_agl_ft']}')", key=t["reg"], fontsize=6.5, color="white",
                     ha="left", va="bottom", zorder=46, bbox=dict(fc="black", alpha=0.6, pad=0.8, ec="none"))
        _skip_note(ax, len(lab.skipped), "tower labels")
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


def _parcel_map(ctx, path, providers, notes, sb, bounds=None):
    """Parcel map with non-overlapping letters. Returns (path, letters that did not fit)."""
    from shapely.geometry import box as sbox
    detail = bounds is not None
    title = ("Parcel Map - detail of the crowded area (letters match the parcel table)" if detail else
             "Parcel Map - letters match the parcel table; shading = disposition")
    fig, ax = _frame(ctx, title, bounds_utm=bounds)
    _basemap(ax, providers.Esri.WorldImagery if providers else None, notes)
    for r in ctx.results:
        _poly(ax, to_webm(r.in_ring), facecolor=DISP_COLOR.get(r.disposition, "#999"), alpha=0.35, edgecolor="none", zorder=10)
        _poly(ax, to_webm(r.geom), facecolor="none", edgecolor="white", linewidth=0.6, zorder=11)
    for r in ctx.results:
        if r.candidate_pt is not None and r.disposition == "Pursue":
            q = to_webm(r.candidate_pt)
            ax.plot(q.x, q.y, marker="^", color="#0b5", markersize=5, markeredgecolor="black", zorder=41)
    _ring(ctx, ax); _scale(ax, ctx, sb)
    leg = ax.legend(handles=[Patch(fc=c, alpha=0.6, label=k) for k, c in DISP_COLOR.items()] +
                    [Line2D([], [], marker="^", color="w", markerfacecolor="#0b5", markeredgecolor="black",
                            label="closest buildable point"),
                     Line2D([], [], marker="*", color="w", markerfacecolor="#ffd400", markeredgecolor="black",
                            markersize=11, label="primary pursuit candidate")],
                    loc="lower right", fontsize=7, framealpha=0.9)
    lab = Labeller(fig, ax)
    lab.reserve(leg)
    for t in ax.texts:
        lab.reserve(t)
    # primary pursuit candidates first: star + "#rank letter - landlord", trying several label positions
    from matplotlib.transforms import offset_copy
    top = {x["letter"]: x for x in (getattr(ctx, "ranking", None) or [])[:3]}
    stars = []
    for r in ctx.results:
        x = top.get(r.letter)
        if x and r.pin == x["pin"] and r.candidate_pt is not None:
            q = to_webm(r.candidate_pt)
            lab.reserve(ax.plot(q.x, q.y, marker="*", color="#ffd400", markersize=14, markeredgecolor="black",
                                zorder=45)[0], pad=1.0)
            stars.append((x, q))
    for x, q in sorted(stars, key=lambda s: s[0]["rank"]):
        for dx, dy, ha, va in ((9, 0, "left", "center"), (-9, 0, "right", "center"), (9, 9, "left", "bottom"),
                               (9, -9, "left", "top"), (-9, 9, "right", "bottom"), (-9, -9, "right", "top"),
                               (20, 18, "left", "bottom"), (20, -18, "left", "top")):
            tr = offset_copy(ax.transData, fig=fig, x=dx, y=dy, units="points")
            if lab.text(q.x, q.y, f"#{x['rank']} {x['letter']} - {x['owner'][:26]}", key=x["letter"], pad=1.05,
                        transform=tr, fontsize=7, fontweight="bold", zorder=46, ha=ha, va=va,
                        bbox=dict(boxstyle="round,pad=0.2", fc="#ffd400", ec="black", lw=0.5)):
                break
            lab.skipped.pop()
        else:
            lab.skipped.append(x["letter"])
    view = sbox(*bounds) if detail else None
    _place_letters(lab, ctx, ctx.results, view=view, fontsize=6.5 if detail else None)
    crowded = [k for k in lab.skipped if k not in top]
    _skip_note(ax, len(crowded), "small-lot letters",
               "the detail map and the parcel table" if (not detail and len(crowded) >= 8) else "the parcel table")
    return _save(fig, path), crowded

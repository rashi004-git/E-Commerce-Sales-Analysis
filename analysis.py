"""E-Commerce Sales Analysis pipeline: SQLite -> SQL queries -> KPIs, CSV files, 6 charts.

Usage:
    python analysis.py                # build ecommerce.db if missing, then analyse
    python analysis.py --rebuild-db   # recreate ecommerce.db from database.sql first
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch, Patch
from matplotlib.ticker import FuncFormatter, MaxNLocator

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "ecommerce.db"
SCHEMA_PATH = BASE_DIR / "database.sql"
QUERIES_PATH = BASE_DIR / "queries.sql"
CHARTS_DIR = BASE_DIR / "charts"
OUTPUTS_DIR = BASE_DIR / "outputs"

EXPECTED_QUERIES = [
    "kpi_overview",
    "monthly_revenue",
    "top_customers",
    "top_products",
    "category_performance",
    "order_status_summary",
    "rfm_segments",
]
QUERY_MARKER = re.compile(r"^--\s*@query:\s*([A-Za-z_][A-Za-z0-9_]*)\s*$")

# ---------------------------------------------------------------------------
# Visual identity
# ---------------------------------------------------------------------------
PAPER = "#F7F4EE"
CARD = "#FFFDF9"
INK = "#17212B"
MUTED = "#64707D"
GRID = "#DDD8CE"
TEAL = "#0E7C7B"
TEAL_DARK = "#0B4F55"
TEAL_SOFT = "#9BC9C3"
ORANGE = "#E76F2E"
GOLD = "#E0A526"
BLUE = "#355C7D"
ROSE = "#B24C63"
SAGE = "#7A9E7E"
RED = "#B8493B"
HIBERNATE = "#9A8C98"

CATEGORY_COLORS = {
    "Electronics": TEAL,
    "Fashion": ORANGE,
    "Home & Kitchen": BLUE,
    "Beauty": ROSE,
    "Sports": GOLD,
    "Books": SAGE,
}
STATUS_COLORS = {
    "Delivered": TEAL,
    "Shipped": BLUE,
    "Processing": GOLD,
    "Cancelled": RED,
    "Returned": ROSE,
}
SEGMENT_COLORS = {
    "Champions": TEAL_DARK,
    "Loyal Customers": TEAL,
    "Potential Loyalists": SAGE,
    "New Customers": BLUE,
    "At Risk": ORANGE,
    "Hibernating": HIBERNATE,
}

plt.rcParams.update(
    {
        "figure.facecolor": PAPER,
        "savefig.facecolor": PAPER,
        "axes.facecolor": PAPER,
        "font.family": "DejaVu Sans",
        "font.size": 10,
        "text.color": INK,
        "axes.edgecolor": GRID,
        "axes.labelcolor": MUTED,
        "axes.titlecolor": INK,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.unicode_minus": False,
        "xtick.color": MUTED,
        "ytick.color": MUTED,
        "legend.labelcolor": INK,
    }
)


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------
def inr_compact(value: float, symbol: str = "₹") -> str:
    """Compact Indian currency label for chart callouts: ₹12.34L, ₹1.02Cr, ₹45.0K."""
    value = float(value)
    sign = "-" if value < 0 else ""
    amount = abs(value)
    if amount >= 1e7:
        return f"{sign}{symbol}{amount / 1e7:.2f}Cr"
    if amount >= 1e5:
        return f"{sign}{symbol}{amount / 1e5:.1f}L"
    if amount >= 1e3:
        return f"{sign}{symbol}{amount / 1e3:.1f}K"
    return f"{sign}{symbol}{amount:,.0f}"


def inr_full(value: float, decimals: int = 0, symbol: str = "Rs ") -> str:
    """Indian-grouped amount for console/README output (ASCII-safe by default)."""
    value = float(value)
    sign = "-" if value < 0 else ""
    num = f"{abs(value):.{decimals}f}"
    whole, _, frac = num.partition(".")
    if len(whole) > 3:
        last3, rest = whole[-3:], whole[:-3]
        groups = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        whole = ",".join(groups + [last3])
    return f"{sign}{symbol}{whole}" + (f".{frac}" if decimals else "")


# ---------------------------------------------------------------------------
# Layout helpers
# ---------------------------------------------------------------------------
def add_header(fig, title: str, subtitle: str, x: float = 0.052) -> None:
    fig.text(x, 0.957, title, fontsize=22, fontweight="bold", color=INK, ha="left", va="top")
    fig.text(x, 0.902, subtitle, fontsize=10.4, color=MUTED, ha="left", va="top")


def add_footer(fig, left: str, right: str = "Currency: INR  ·  Snapshot: 31 Dec 2025") -> None:
    fig.add_artist(
        Line2D([0.052, 0.948], [0.077, 0.077], transform=fig.transFigure, color="#D7D1C6", lw=0.8, zorder=1)
    )
    fig.text(0.052, 0.047, left, fontsize=8.2, color=MUTED, ha="left", va="center")
    fig.text(0.948, 0.047, right, fontsize=8.2, color=MUTED, ha="right", va="center")


def add_insight_panel(
    fig,
    heading: str,
    items: list[tuple[str, str, str]],
    *,
    x: float = 0.77,
    w: float = 0.185,
    top: float = 0.79,
    accent: str = ORANGE,
) -> None:
    step = 0.175
    h = 0.24 + step * (len(items) - 1)
    y = top - h
    aspect = fig.get_figwidth() / fig.get_figheight()
    inner_inches = (w - 2 * 0.017) * fig.get_figwidth()
    wrap_chars = max(22, int(inner_inches / 0.07))

    shadow = FancyBboxPatch(
        (x + 0.004, y - 0.010), w, h,
        boxstyle="round,pad=0,rounding_size=0.014", mutation_aspect=aspect,
        transform=fig.transFigure, facecolor="#1C2430", alpha=0.07, edgecolor="none", zorder=0.4,
    )
    card = FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0,rounding_size=0.014", mutation_aspect=aspect,
        transform=fig.transFigure, facecolor=CARD, edgecolor="#E3DDD2", linewidth=1.0, zorder=0.5,
    )
    fig.add_artist(shadow)
    fig.add_artist(card)

    pad = 0.017
    fig.text(
        x + pad, y + h - 0.034, heading.upper(),
        fontsize=8.4, fontweight="bold", color=accent, ha="left", va="top", zorder=3,
    )
    fig.add_artist(
        Line2D(
            [x + pad, x + pad + 0.028], [y + h - 0.056, y + h - 0.056],
            color=accent, lw=2.2, transform=fig.transFigure, zorder=3, solid_capstyle="round",
        )
    )
    cursor = y + h - 0.088
    for label, value, note in items:
        fig.text(x + pad, cursor, label, fontsize=8.9, color=MUTED, ha="left", va="top", zorder=3)
        fig.text(
            x + pad, cursor - 0.038, value,
            fontsize=16.8, fontweight="bold", color=INK, ha="left", va="top", zorder=3,
        )
        if note:
            wrapped = "\n".join(textwrap.wrap(note, width=wrap_chars))
            fig.text(
                x + pad, cursor - 0.083, wrapped,
                fontsize=8.4, color=MUTED, ha="left", va="top", zorder=3, linespacing=1.25,
            )
        cursor -= step


def save_chart(fig, filename: str) -> Path:
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    path = CHARTS_DIR / filename
    fig.savefig(path, dpi=160)
    plt.close(fig)
    return path


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------
def chart_monthly_revenue(df: pd.DataFrame) -> Path:
    data = df.copy()
    data["period"] = pd.to_datetime(data["month"] + "-01")
    data["year"] = data["period"].dt.year

    fig = plt.figure(figsize=(13.2, 7.4))
    ax = fig.add_axes([0.065, 0.132, 0.66, 0.628])

    x = np.arange(len(data))
    rev_lakh = data["revenue"].to_numpy(dtype=float) / 1e5
    roll_lakh = data["rolling_3m_revenue"].to_numpy(dtype=float) / 1e5
    years = sorted(data["year"].unique())
    year_colors = {years[0]: TEAL_SOFT, years[-1]: TEAL}
    bar_colors = [year_colors[int(y)] for y in data["year"]]

    ax.bar(x, rev_lakh, width=0.68, color=bar_colors, zorder=2)
    ax.plot(x, roll_lakh, color=ORANGE, lw=2.5, zorder=5)
    ax.scatter(x, roll_lakh, s=22, color=CARD, edgecolors=ORANGE, linewidths=1.6, zorder=6)

    top_limit = max(rev_lakh.max(), roll_lakh.max()) * 1.30
    ax.set_ylim(0, top_limit)
    ax.set_xlim(-0.65, len(data) - 0.35)
    tick_step = 1.0 if top_limit <= 6 else 2.0 if top_limit <= 12 else 4.0
    ax.set_yticks(np.arange(0, top_limit + tick_step * 0.01, tick_step))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"₹{v:.0f}L"))
    ax.grid(axis="y", color=GRID, lw=0.9, alpha=0.85, zorder=0)
    ax.set_axisbelow(True)
    for side in ("left", "bottom"):
        ax.spines[side].set_visible(False)
    ax.tick_params(axis="both", length=0, labelsize=9.2, colors=MUTED, pad=6)

    tick_idx = list(range(0, len(data), 3))
    if tick_idx[-1] != len(data) - 1:
        if (len(data) - 1) - tick_idx[-1] < 2:
            tick_idx[-1] = len(data) - 1
        else:
            tick_idx.append(len(data) - 1)
    ax.set_xticks(tick_idx)
    ax.set_xticklabels([data.loc[i, "period"].strftime("%b '%y") for i in tick_idx])

    peak_i = int(rev_lakh.argmax())
    peak_x, peak_y = float(x[peak_i]), float(rev_lakh[peak_i])
    peak_row = data.iloc[peak_i]
    label_y = min(top_limit * 0.94, peak_y + top_limit * 0.17)
    if peak_x >= len(data) * 0.4:
        text_x, ha = peak_x - 6.0, "left"
    else:
        text_x, ha = peak_x + 0.7, "left"
    ax.annotate(
        f"Peak: {peak_row['period'].strftime('%b %Y')}  ·  {inr_compact(peak_row['revenue'])}",
        xy=(peak_x, peak_y),
        xytext=(text_x, label_y),
        ha=ha,
        va="center",
        fontsize=9.3,
        fontweight="bold",
        color=INK,
        bbox=dict(boxstyle="round,pad=0.42", fc=CARD, ec="#E1DBD0", lw=0.9),
        arrowprops=dict(arrowstyle="-|>", color=INK, lw=1.0, shrinkA=6, shrinkB=7,
                        connectionstyle="arc3,rad=-0.2"),
        zorder=8,
    )

    handles = [
        Patch(facecolor=year_colors[years[0]], label=str(years[0])),
        Patch(facecolor=year_colors[years[-1]], label=str(years[-1])),
        Line2D([0], [0], color=ORANGE, lw=2.5, marker="o", ms=6, mfc=CARD, mec=ORANGE, mew=1.6,
               label="3-month rolling avg"),
    ]
    ax.legend(
        handles=handles, loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=3, frameon=False,
        fontsize=9.3, handlelength=1.3, handletextpad=0.55, columnspacing=1.8, borderaxespad=0.3,
    )

    prev_year, last_year = int(years[-2]), int(years[-1])
    by_year = data.groupby("year")["revenue"].sum()
    growth = (by_year[last_year] / by_year[prev_year] - 1.0) * 100.0
    add_insight_panel(
        fig,
        "At a glance",
        [
            (
                f"{last_year} vs {prev_year} revenue",
                f"{growth:+.1f}%",
                f"{inr_compact(by_year[prev_year])} → {inr_compact(by_year[last_year])}",
            ),
            (
                "Peak month",
                peak_row["period"].strftime("%b %Y"),
                f"{inr_compact(peak_row['revenue'])} · {int(peak_row['order_count'])} recognised orders",
            ),
            (
                "Average month",
                inr_compact(data["revenue"].mean()),
                f"across {len(data)} months",
            ),
        ],
        x=0.765, w=0.19,
    )

    start = data["period"].iloc[0].strftime("%b %Y")
    end = data["period"].iloc[-1].strftime("%b %Y")
    add_header(
        fig,
        "Monthly Revenue Trend",
        f"Recognised revenue by month with 3-month rolling average  ·  {start} – {end}",
    )
    add_footer(
        fig,
        "Bars: monthly recognised revenue  ·  Line: 3-month rolling average  ·  Delivered + Shipped orders only",
    )
    return save_chart(fig, "01_monthly_revenue_trend.png")


def chart_category_mix(df: pd.DataFrame) -> Path:
    data = df.sort_values("category_rank").reset_index(drop=True)
    total_rev = float(data["revenue"].sum())
    colors = [CATEGORY_COLORS.get(c, TEAL) for c in data["category"]]

    fig = plt.figure(figsize=(12.8, 7.4))
    ax = fig.add_axes([0.055, 0.115, 0.40, 0.665])
    ax.pie(
        data["revenue"], colors=colors, startangle=90, counterclock=False, radius=1.0,
        wedgeprops=dict(width=0.32, edgecolor=PAPER, linewidth=3.5),
    )
    ax.text(0, 0.20, "TOTAL REVENUE", ha="center", va="center", fontsize=8.6, fontweight="bold", color=MUTED)
    ax.text(0, 0.00, inr_compact(total_rev), ha="center", va="center", fontsize=25, fontweight="bold", color=INK)
    ax.text(0, -0.20, "Delivered + Shipped", ha="center", va="center", fontsize=8.6, color=MUTED)

    lax = fig.add_axes([0.50, 0.115, 0.46, 0.665])
    lax.set_xlim(0, 1)
    lax.set_ylim(0, 1)
    lax.axis("off")
    n = len(data)
    step = 0.97 / n
    for i, row in data.iterrows():
        y = 0.975 - i * step
        color = CATEGORY_COLORS.get(row["category"], TEAL)
        lax.scatter([0.018], [y - 0.050], s=125, color=color, edgecolors="none", zorder=3, clip_on=False)
        lax.text(0.065, y, row["category"], fontsize=12.4, fontweight="bold", color=INK, va="top", ha="left")
        lax.text(
            0.065, y - 0.078,
            f"{int(row['units_sold']):,} units  ·  {row['profit_margin_pct']:.1f}% gross margin",
            fontsize=8.8, color=MUTED, va="top", ha="left",
        )
        lax.text(1.0, y, inr_compact(row["revenue"]), fontsize=14.2, fontweight="bold", color=INK, va="top", ha="right")
        lax.text(1.0, y - 0.078, f"{row['revenue_share_pct']:.1f}% of revenue",
                 fontsize=9.1, color=MUTED, va="top", ha="right")
        if i < n - 1:
            sep_y = y - step + 0.020
            lax.plot([0.0, 1.0], [sep_y, sep_y], color="#E1DBD0", lw=0.9, zorder=1)

    top = data.iloc[0]
    top2_share = data.nlargest(2, "revenue")["revenue"].sum() / total_rev * 100.0
    add_header(
        fig,
        "Revenue by Category",
        "Share of recognised revenue, with units sold and gross margin for each category",
    )
    add_footer(
        fig,
        f"Top category: {top['category']} at {top['revenue_share_pct']:.1f}%  ·  Top 2 categories = {top2_share:.1f}% of revenue",
    )
    return save_chart(fig, "02_revenue_by_category.png")


def chart_top_products(df: pd.DataFrame, total_revenue: float) -> Path:
    data = df.sort_values("product_rank", ascending=False).reset_index(drop=True)
    y = np.arange(len(data))
    rev_lakh = data["revenue"].to_numpy(dtype=float) / 1e5
    colors = [CATEGORY_COLORS.get(c, TEAL) for c in data["category"]]

    fig = plt.figure(figsize=(13.6, 7.5))
    ax = fig.add_axes([0.245, 0.10, 0.50, 0.66])
    ax.barh(y, rev_lakh, height=0.64, color=colors, zorder=3)

    xmax = float(rev_lakh.max())
    ax.set_xlim(0, xmax * 1.46)
    ax.set_ylim(-0.6, len(data) - 0.4)
    ax.set_yticks(y)
    ax.set_yticklabels([f"{int(r.product_rank)}.  {r.product_name}" for r in data.itertuples()])
    ax.tick_params(axis="y", length=0, labelsize=10.1, colors=INK, pad=10)
    ax.tick_params(axis="x", bottom=False, labelbottom=False)
    for side in ("left", "bottom"):
        ax.spines[side].set_visible(False)

    for yi, row in enumerate(data.itertuples()):
        ax.text(
            rev_lakh[yi] + xmax * 0.015, yi,
            f"{inr_compact(row.revenue)}  ·  {int(row.units_sold):,} units",
            va="center", ha="left", fontsize=9.3, color=INK,
        )

    present = [c for c in CATEGORY_COLORS if c in set(data["category"])]
    handles = [Patch(facecolor=CATEGORY_COLORS[c], label=c) for c in present]
    ax.legend(
        handles=handles, loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=len(handles), frameon=False,
        fontsize=8.8, handlelength=1.0, handleheight=0.8, handletextpad=0.5, columnspacing=1.5,
        borderaxespad=0.3,
    )

    top10_rev = float(data["revenue"].sum())
    top10_share = top10_rev / float(total_revenue) * 100.0
    leader = data.loc[data["product_rank"].idxmin()]
    top3_rev = float(data.nsmallest(3, "product_rank")["revenue"].sum())
    add_insight_panel(
        fig,
        "Portfolio lens",
        [
            ("Top 10 share of revenue", f"{top10_share:.1f}%", f"{inr_compact(top10_rev)} of {inr_compact(total_revenue)}"),
            ("Leader's revenue share", f"{leader['revenue_share_pct']:.1f}%", str(leader["product_name"])),
            ("Top 3 concentration", f"{top3_rev / float(total_revenue) * 100:.1f}%", f"{inr_compact(top3_rev)} from 3 products"),
        ],
        x=0.77, w=0.185,
    )

    add_header(
        fig,
        "Top 10 Products by Revenue",
        "Ranked on recognised revenue  ·  Bar colour indicates category  ·  Units sold shown beside revenue",
    )
    add_footer(
        fig,
        "Top 10 products by recognised revenue  ·  Gross margin uses product cost price  ·  Units = quantities sold",
    )
    return save_chart(fig, "03_top_10_products.png")


def chart_top_customers(df: pd.DataFrame, total_revenue: float) -> Path:
    data = df.sort_values("customer_rank", ascending=False).reset_index(drop=True)
    y = np.arange(len(data))
    rev_lakh = data["lifetime_revenue"].to_numpy(dtype=float) / 1e5
    colors = [ORANGE if rank <= 3 else TEAL for rank in data["customer_rank"]]

    fig = plt.figure(figsize=(13.6, 7.5))
    ax = fig.add_axes([0.245, 0.10, 0.50, 0.66])
    ax.barh(y, rev_lakh, height=0.64, color=colors, zorder=3)

    xmax = float(rev_lakh.max())
    ax.set_xlim(0, xmax * 1.44)
    ax.set_ylim(-0.6, len(data) - 0.4)
    ax.set_yticks([])
    ax.tick_params(axis="x", bottom=False, labelbottom=False)
    for side in ("left", "bottom"):
        ax.spines[side].set_visible(False)

    ytrans = ax.get_yaxis_transform()
    for yi, row in enumerate(data.itertuples()):
        ax.text(-0.018, yi + 0.16, f"{int(row.customer_rank)}.  {row.customer_name}",
                transform=ytrans, ha="right", va="center", fontsize=10.4, fontweight="bold",
                color=INK, clip_on=False)
        ax.text(-0.018, yi - 0.25, f"{row.city}, {row.state}",
                transform=ytrans, ha="right", va="center", fontsize=8.3, color=MUTED, clip_on=False)
        ax.text(
            rev_lakh[yi] + xmax * 0.015, yi,
            f"{inr_compact(row.lifetime_revenue)}  ·  {int(row.total_orders)} orders",
            va="center", ha="left", fontsize=9.3, color=INK,
        )

    handles = [
        Patch(facecolor=ORANGE, label="Top 3 customers"),
        Patch(facecolor=TEAL, label="Ranks 4–10"),
    ]
    ax.legend(
        handles=handles, loc="lower left", bbox_to_anchor=(0.0, 1.0), ncol=2, frameon=False,
        fontsize=8.8, handlelength=1.0, handleheight=0.8, handletextpad=0.5, columnspacing=1.6,
        borderaxespad=0.3,
    )

    top10_rev = float(data["lifetime_revenue"].sum())
    leader = data.loc[data["customer_rank"].idxmin()]
    top3_rev = float(data.nsmallest(3, "customer_rank")["lifetime_revenue"].sum())
    add_insight_panel(
        fig,
        "Customer lens",
        [
            ("Top 10 share of revenue", f"{top10_rev / float(total_revenue) * 100:.1f}%", f"{inr_compact(top10_rev)} of {inr_compact(total_revenue)}"),
            ("Leader", inr_compact(leader["lifetime_revenue"]), f"{leader['customer_name']} · {int(leader['total_orders'])} orders"),
            ("Top 3 share of revenue", f"{top3_rev / float(total_revenue) * 100:.1f}%", f"{inr_compact(top3_rev)} from 3 customers"),
        ],
        x=0.77, w=0.185,
    )

    add_header(
        fig,
        "Top 10 Customers by Lifetime Revenue",
        "Based on Delivered + Shipped orders  ·  Ranks 1–3 highlighted  ·  City and state shown under each name",
    )
    add_footer(
        fig,
        "Lifetime recognised revenue per customer  ·  Avg order value = revenue ÷ recognised orders  ·  Delivered + Shipped only",
    )
    return save_chart(fig, "04_top_10_customers.png")


def chart_order_status(df: pd.DataFrame, total_orders_kpi: int) -> Path:
    data = df.iloc[::-1].reset_index(drop=True)
    y = np.arange(len(data))
    counts = data["order_count"].to_numpy(dtype=float)
    colors = [STATUS_COLORS.get(s, MUTED) for s in data["status"]]

    fig = plt.figure(figsize=(12.8, 7.4))
    ax = fig.add_axes([0.17, 0.135, 0.565, 0.625])
    ax.barh(y, counts, height=0.62, color=colors, zorder=3)

    cmax = float(counts.max())
    ax.set_xlim(0, cmax * 1.50)
    ax.set_yticks(y)
    ax.set_yticklabels(list(data["status"]))
    ax.tick_params(axis="y", length=0, labelsize=11, colors=INK, pad=8)
    ax.tick_params(axis="x", length=0, labelsize=8.8, colors=MUTED, pad=5)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=5, integer=True))
    ax.xaxis.grid(True, color=GRID, lw=0.9, alpha=0.85, zorder=0)
    ax.set_axisbelow(True)
    ax.set_xlabel("Number of orders (all statuses)", fontsize=8.8, color=MUTED, labelpad=7)
    for side in ("left", "bottom"):
        ax.spines[side].set_visible(False)

    for yi, row in enumerate(data.itertuples()):
        ax.text(
            row.order_count + cmax * 0.012, yi,
            f"{int(row.order_count):,} orders  ·  {row.order_share_pct:.1f}%  ·  {inr_compact(row.order_value)}",
            va="center", ha="left", fontsize=9.3, color=INK,
        )

    total_orders = int(data["order_count"].sum())
    total_value = float(data["order_value"].sum())
    recognized = data[data["recognized_flag"] == 1]
    excluded = data[data["recognized_flag"] == 0]
    rec_orders = int(recognized["order_count"].sum())
    excluded_value = float(excluded["order_value"].sum())
    cancel_return = data[data["status"].isin(["Cancelled", "Returned"])]
    cancel_return_orders = int(cancel_return["order_count"].sum())
    add_insight_panel(
        fig,
        "Fulfilment lens",
        [
            ("Orders recognised", f"{rec_orders:,}  ·  {rec_orders / total_orders * 100:.1f}%", "Delivered + Shipped orders"),
            ("Revenue not recognised", inr_compact(excluded_value), f"{excluded_value / total_value * 100:.1f}% of total order value"),
            ("Cancelled + returned", f"{cancel_return_orders:,} orders", f"{cancel_return_orders / total_orders * 100:.1f}% of all orders excluded"),
        ],
        x=0.765, w=0.19, accent=RED,
    )

    add_header(
        fig,
        "Order Status Breakdown",
        f"All {total_orders_kpi:,} orders by count and order value  ·  Only Delivered + Shipped orders feed recognised revenue",
    )
    add_footer(
        fig,
        "Order value = quantity × unit price × (1 − discount)  ·  Labels: orders · order share · order value",
    )
    return save_chart(fig, "05_order_status_breakdown.png")


def chart_rfm_segments(df: pd.DataFrame) -> Path:
    data = df.sort_values("revenue", ascending=True).reset_index(drop=True)
    y = np.arange(len(data))
    rev_lakh = data["revenue"].to_numpy(dtype=float) / 1e5
    colors = [SEGMENT_COLORS.get(s, MUTED) for s in data["segment"]]

    fig = plt.figure(figsize=(13.2, 7.5))
    ax = fig.add_axes([0.215, 0.11, 0.54, 0.65])
    ax.barh(y, rev_lakh, height=0.62, color=colors, zorder=3)

    xmax = float(rev_lakh.max())
    ax.set_xlim(0, xmax * 1.50)
    ax.set_ylim(-0.6, len(data) - 0.4)
    ax.set_yticks([])
    ax.tick_params(axis="x", bottom=False, labelbottom=False)
    for side in ("left", "bottom"):
        ax.spines[side].set_visible(False)

    ytrans = ax.get_yaxis_transform()
    for yi, row in enumerate(data.itertuples()):
        ax.text(-0.018, yi + 0.16, row.segment,
                transform=ytrans, ha="right", va="center", fontsize=10.4, fontweight="bold",
                color=INK, clip_on=False)
        ax.text(-0.018, yi - 0.25, f"{int(row.customers)} customers  ·  avg {row.avg_orders:.1f} orders",
                transform=ytrans, ha="right", va="center", fontsize=8.3, color=MUTED, clip_on=False)
        ax.text(
            rev_lakh[yi] + xmax * 0.015, yi,
            f"{inr_compact(row.revenue)}  ·  {row.revenue_share_pct:.1f}% of revenue",
            va="center", ha="left", fontsize=9.3, color=INK,
        )

    hi = data[data["segment"].isin(["Champions", "Loyal Customers"])]
    hi_rev_share = float(hi["revenue"].sum()) / float(data["revenue"].sum()) * 100.0
    hi_cust_share = float(hi["customers"].sum()) / float(data["customers"].sum()) * 100.0
    at_risk = data[data["segment"] == "At Risk"]
    new = data[data["segment"] == "New Customers"]
    ar_rev = float(at_risk["revenue"].sum()) if len(at_risk) else 0.0
    ar_customers = int(at_risk["customers"].sum()) if len(at_risk) else 0
    ar_days = float(at_risk["avg_recency_days"].iloc[0]) if len(at_risk) else 0.0
    new_customers = int(new["customers"].sum()) if len(new) else 0
    new_rev_share = float(new["revenue_share_pct"].sum()) if len(new) else 0.0
    new_cust_share = float(new["customer_share_pct"].sum()) if len(new) else 0.0

    add_insight_panel(
        fig,
        "What stands out",
        [
            ("Champions + Loyal", f"{hi_rev_share:.1f}%", f"of revenue from {hi_cust_share:.1f}% of customers"),
            ("At-risk revenue", inr_compact(ar_rev), f"{ar_customers} customers · {ar_days:.0f} days since last order"),
            ("New customer segment", f"{new_customers} customers", f"{new_rev_share:.1f}% of revenue · {new_cust_share:.1f}% of customers"),
        ],
        x=0.775, w=0.18,
    )

    add_header(
        fig,
        "Customer Value Segments (RFM)",
        "Recognised revenue by RFM segment  ·  R = recency, F = frequency, M = monetary (each scored 1–5)",
    )
    add_footer(
        fig,
        "RFM scores 1–5 via NTILE(5) on recency, frequency and monetary value  ·  Snapshot: 31 Dec 2025  ·  Recognised orders only",
    )
    return save_chart(fig, "06_customer_rfm_segments.png")


# ---------------------------------------------------------------------------
# Database + query pipeline
# ---------------------------------------------------------------------------
def ensure_database(rebuild: bool = False) -> bool:
    if DB_PATH.exists() and not rebuild:
        return False
    if not SCHEMA_PATH.exists():
        raise FileNotFoundError(f"Missing {SCHEMA_PATH.name}; cannot build the database.")
    if DB_PATH.exists():
        DB_PATH.unlink()
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()
    return True


def load_queries(path: Path = QUERIES_PATH) -> dict[str, str]:
    if not path.exists():
        raise FileNotFoundError(f"Missing {path.name}.")
    queries: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []

    def flush() -> None:
        if current is None:
            return
        if current in queries:
            raise ValueError(f"Duplicate query name in queries.sql: {current}")
        sql = "\n".join(buffer).strip()
        sql = re.sub(r";\s*$", "", sql).strip()
        if not sql:
            raise ValueError(f"Query '{current}' is empty.")
        queries[current] = sql

    for line in path.read_text(encoding="utf-8").splitlines():
        match = QUERY_MARKER.match(line.strip())
        if match:
            flush()
            current = match.group(1)
            buffer = []
        elif current is not None:
            buffer.append(line)
    flush()
    return queries


def run_queries(queries: dict[str, str]) -> dict[str, pd.DataFrame]:
    conn = sqlite3.connect(DB_PATH)
    try:
        return {name: pd.read_sql_query(sql, conn) for name, sql in queries.items()}
    finally:
        conn.close()


def export_csvs(results: dict[str, pd.DataFrame]) -> dict[str, Path]:
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    for name, frame in results.items():
        path = OUTPUTS_DIR / f"{name}.csv"
        frame.to_csv(path, index=False, encoding="utf-8")
        paths[name] = path
    return paths


# ---------------------------------------------------------------------------
# Console / README summary
# ---------------------------------------------------------------------------
def format_table(
    df: pd.DataFrame,
    columns: list[tuple[str, str]],
    *,
    money: tuple[str, ...] = (),
    pct: tuple[str, ...] = (),
    signed_pct: tuple[str, ...] = (),
    counts: tuple[str, ...] = (),
) -> str:
    table = pd.DataFrame(index=df.index)
    for column, label in columns:
        series = df[column]
        if column in money:
            values = series.map(lambda v: inr_full(v, 0))
        elif column in pct:
            values = series.map(lambda v: f"{float(v):.1f}%")
        elif column in signed_pct:
            values = series.map(lambda v: "-" if pd.isna(v) else f"{float(v):+.1f}%")
        elif column in counts:
            values = series.map(lambda v: f"{int(v):,}")
        else:
            values = series.astype(str)
        table[label] = values
    return table.to_string(index=False)


def build_report(results: dict[str, pd.DataFrame], chart_paths: dict[str, Path]) -> str:
    kpi = results["kpi_overview"].iloc[0]
    monthly = results["monthly_revenue"]
    customers = results["top_customers"]
    products = results["top_products"]
    categories = results["category_performance"]
    status = results["order_status_summary"]
    rfm = results["rfm_segments"]

    total_revenue = float(kpi["total_revenue"])
    lines: list[str] = []
    add = lines.append

    add("=" * 88)
    add(" E-COMMERCE SALES ANALYSIS - SUMMARY REPORT")
    add(" Snapshot: 31 Dec 2025  |  Currency: INR  |  Database: ecommerce.db")
    add("=" * 88)
    add("")

    # 1. KPIs
    add("1. KPI OVERVIEW")
    add("   Recognised revenue = Delivered + Shipped orders only; line revenue is net of discount.")
    add("-" * 88)
    add(f"   Total revenue            {inr_full(total_revenue, 2)}")
    add(f"   Gross profit             {inr_full(kpi['gross_profit'], 2)}  ({kpi['gross_margin_pct']:.2f}% margin)")
    add(
        f"   Orders                   {int(kpi['total_orders']):,} placed  |  "
        f"{int(kpi['recognized_orders']):,} recognised  |  "
        f"{int(kpi['total_orders']) - int(kpi['recognized_orders']):,} excluded"
    )
    add(
        f"   Customers                {int(kpi['active_customers']):,} active of {int(kpi['total_customers']):,}  |  "
        f"{kpi['repeat_customer_rate_pct']:.1f}% repeat rate"
    )
    add(f"   Average order value      {inr_full(kpi['avg_order_value'], 2)}")
    add(f"   Units sold               {int(kpi['units_sold']):,}  ({kpi['avg_units_per_order']:.2f} units per recognised order)")
    add(f"   Average discount         {kpi['avg_discount_pct']:.2f}% of list value")
    add("")

    # 2. Monthly
    add("2. MONTHLY REVENUE")
    add("-" * 88)
    m = monthly.copy()
    m["year"] = m["month"].str[:4]
    years = sorted(m["year"].unique())
    by_year = m.groupby("year")["revenue"].sum()
    peak = m.loc[m["revenue"].idxmax()]
    peak_mom = "-" if pd.isna(peak["mom_growth_pct"]) else f"{peak['mom_growth_pct']:+.2f}% MoM"
    add(f"   Peak month: {peak['month']} with {inr_full(peak['revenue'], 2)} from {int(peak['order_count'])} recognised orders ({peak_mom}).")
    if len(years) >= 2:
        prev_year, last_year = years[-2], years[-1]
        growth = (by_year[last_year] / by_year[prev_year] - 1.0) * 100.0
        add(f"   {last_year} revenue: {inr_full(by_year[last_year], 2)} ({growth:+.1f}% vs {prev_year}'s {inr_full(by_year[prev_year], 2)}).")
    add("")
    add(format_table(
        m,
        [
            ("month", "Month"), ("order_count", "Orders"), ("units_sold", "Units"),
            ("revenue", "Revenue"), ("gross_profit", "Gross profit"), ("mom_growth_pct", "MoM growth"),
            ("rolling_3m_revenue", "3-mo rolling avg"), ("cumulative_revenue", "Cumulative revenue"),
        ],
        money=("revenue", "gross_profit", "rolling_3m_revenue", "cumulative_revenue"),
        signed_pct=("mom_growth_pct",),
        counts=("order_count", "units_sold"),
    ))
    add("")

    # 3. Customers
    add("3. TOP 10 CUSTOMERS BY LIFETIME REVENUE")
    add("-" * 88)
    top10_cust_rev = float(customers["lifetime_revenue"].sum())
    top3_cust_rev = float(customers.nsmallest(3, "customer_rank")["lifetime_revenue"].sum())
    leader_c = customers.loc[customers["customer_rank"].idxmin()]
    add(
        f"   Top 10 customers = {top10_cust_rev / total_revenue * 100:.1f}% of recognised revenue "
        f"({inr_full(top10_cust_rev, 2)}); top 3 = {top3_cust_rev / total_revenue * 100:.1f}%."
    )
    add(
        f"   Leader: {leader_c['customer_name']} ({leader_c['city']}) with "
        f"{inr_full(leader_c['lifetime_revenue'], 2)} from {int(leader_c['total_orders'])} recognised orders."
    )
    add("")
    add(format_table(
        customers,
        [
            ("customer_rank", "Rank"), ("customer_name", "Customer"), ("city", "City"),
            ("total_orders", "Orders"), ("lifetime_revenue", "Lifetime revenue"),
            ("avg_order_value", "Avg order value"), ("revenue_share_pct", "Share"),
            ("cumulative_revenue_share_pct", "Cumulative"),
        ],
        money=("lifetime_revenue", "avg_order_value"),
        pct=("revenue_share_pct", "cumulative_revenue_share_pct"),
        counts=("total_orders",),
    ))
    add("")

    # 4. Products
    add("4. TOP 10 PRODUCTS BY REVENUE")
    add("-" * 88)
    top10_prod_rev = float(products["revenue"].sum())
    leader_p = products.loc[products["product_rank"].idxmin()]
    add(
        f"   Top 10 of 36 products = {top10_prod_rev / total_revenue * 100:.1f}% of recognised revenue; "
        f"leader {leader_p['product_name']} alone = {leader_p['revenue_share_pct']:.1f}%."
    )
    add("")
    add(format_table(
        products,
        [
            ("product_rank", "Rank"), ("product_name", "Product"), ("category", "Category"),
            ("units_sold", "Units"), ("revenue", "Revenue"), ("profit_margin_pct", "Margin"),
            ("revenue_share_pct", "Share"), ("cumulative_revenue_share_pct", "Cumulative"),
        ],
        money=("revenue",),
        pct=("profit_margin_pct", "revenue_share_pct", "cumulative_revenue_share_pct"),
        counts=("units_sold",),
    ))
    add("")

    # 5. Categories
    add("5. CATEGORY PERFORMANCE")
    add("-" * 88)
    top_cat = categories.loc[categories["category_rank"].idxmin()]
    best_margin = categories.loc[categories["profit_margin_pct"].idxmax()]
    add(
        f"   Largest category: {top_cat['category']} with {inr_full(top_cat['revenue'], 2)} "
        f"({top_cat['revenue_share_pct']:.1f}% share, {top_cat['profit_margin_pct']:.1f}% margin)."
    )
    add(
        f"   Highest margin: {best_margin['category']} at {best_margin['profit_margin_pct']:.1f}% "
        f"on {inr_full(best_margin['revenue'], 2)} revenue."
    )
    add("   Note: one order can contain products from several categories, so category order counts overlap.")
    add("")
    add(format_table(
        categories,
        [
            ("category_rank", "Rank"), ("category", "Category"), ("units_sold", "Units"),
            ("revenue", "Revenue"), ("gross_profit", "Gross profit"), ("profit_margin_pct", "Margin"),
            ("revenue_share_pct", "Share"),
        ],
        money=("revenue", "gross_profit"),
        pct=("profit_margin_pct", "revenue_share_pct"),
        counts=("units_sold",),
    ))
    add("")

    # 6. Order status
    add("6. ORDER STATUS SUMMARY")
    add("-" * 88)
    total_orders = int(status["order_count"].sum())
    total_value = float(status["order_value"].sum())
    recognized = status[status["recognized_flag"] == 1]
    excluded = status[status["recognized_flag"] == 0]
    rec_orders = int(recognized["order_count"].sum())
    add(
        f"   Recognised: {rec_orders:,} orders ({rec_orders / total_orders * 100:.1f}%) worth "
        f"{inr_full(recognized['order_value'].sum(), 2)}."
    )
    add(
        f"   Not recognised: {int(excluded['order_count'].sum()):,} orders worth "
        f"{inr_full(excluded['order_value'].sum(), 2)} ({excluded['order_value'].sum() / total_value * 100:.1f}% of order value)."
    )
    add("")
    add(format_table(
        status,
        [
            ("status", "Status"), ("order_count", "Orders"), ("order_share_pct", "Order share"),
            ("order_value", "Order value"), ("value_share_pct", "Value share"),
            ("avg_order_value", "Avg order value"), ("recognized_flag", "Recognised"),
        ],
        money=("order_value", "avg_order_value"),
        pct=("order_share_pct", "value_share_pct"),
        counts=("order_count",),
    ))
    add("")

    # 7. RFM
    add("7. RFM CUSTOMER SEGMENTS")
    add("-" * 88)
    hi = rfm[rfm["segment"].isin(["Champions", "Loyal Customers"])]
    at_risk = rfm[rfm["segment"] == "At Risk"]
    new = rfm[rfm["segment"] == "New Customers"]
    add(
        f"   Champions + Loyal Customers: {int(hi['customers'].sum())} customers "
        f"({hi['customer_share_pct'].sum():.1f}% of base) generate {hi['revenue_share_pct'].sum():.1f}% of revenue."
    )
    if len(at_risk):
        add(
            f"   At Risk: {int(at_risk['customers'].sum())} customers and {inr_full(at_risk['revenue'].sum(), 2)} revenue "
            f"({at_risk['revenue_share_pct'].sum():.1f}%) with no recognised order for ~{at_risk['avg_recency_days'].iloc[0]:.0f} days on average."
        )
    if len(new):
        add(
            f"   New Customers: {int(new['customers'].sum())} recent, low-frequency buyers contributing "
            f"{new['revenue_share_pct'].sum():.1f}% of revenue."
        )
    add("")
    add(format_table(
        rfm,
        [
            ("segment", "Segment"), ("customers", "Customers"), ("revenue", "Revenue"),
            ("avg_customer_value", "Avg customer value"), ("avg_orders", "Avg orders"),
            ("avg_recency_days", "Avg days idle"), ("revenue_share_pct", "Revenue share"),
            ("customer_share_pct", "Customer share"),
        ],
        money=("revenue", "avg_customer_value"),
        pct=("revenue_share_pct", "customer_share_pct"),
        counts=("customers",),
    ))
    add("")

    # Outputs
    add("OUTPUT FILES")
    add("-" * 88)
    add("   Charts:")
    for path in chart_paths.values():
        add(f"     - {path.relative_to(BASE_DIR).as_posix()}")
    add("   Query results (CSV):")
    for name in results:
        add(f"     - outputs/{name}.csv")
    add("     - outputs/analysis_summary.txt")
    add("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the E-Commerce Sales Analysis pipeline.")
    parser.add_argument(
        "--rebuild-db",
        action="store_true",
        help="Recreate ecommerce.db from database.sql before running the analysis.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    built = ensure_database(rebuild=args.rebuild_db)
    print(f"{'Built' if built else 'Using existing'} database: {DB_PATH.name}")

    queries = load_queries()
    missing = [name for name in EXPECTED_QUERIES if name not in queries]
    if missing:
        raise SystemExit(f"queries.sql is missing required query block(s): {', '.join(missing)}")

    results = run_queries(queries)
    export_csvs(results)

    kpi = results["kpi_overview"].iloc[0]
    chart_paths = {
        "monthly": chart_monthly_revenue(results["monthly_revenue"]),
        "category": chart_category_mix(results["category_performance"]),
        "products": chart_top_products(results["top_products"], float(kpi["total_revenue"])),
        "customers": chart_top_customers(results["top_customers"], float(kpi["total_revenue"])),
        "status": chart_order_status(results["order_status_summary"], int(kpi["total_orders"])),
        "rfm": chart_rfm_segments(results["rfm_segments"]),
    }

    report = build_report(results, chart_paths)
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    summary_path = OUTPUTS_DIR / "analysis_summary.txt"
    summary_path.write_text(report + "\n", encoding="utf-8")

    print()
    print(report)


if __name__ == "__main__":
    main()

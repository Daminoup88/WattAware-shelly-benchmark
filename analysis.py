"""
Post-collection analysis: snap measured Shelly data to DB estimated entries,
compute deltas, and display comparison graphs.
"""

import sqlite3
from datetime import datetime, timezone
from typing import List, Tuple

import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import numpy as np

DB_PATH = r""

COMPONENT_TABLES = ["cpu_data", "gpu_data", "ram_data", "disk_data", "network_data"]


def _datetime_to_epoch_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def _epoch_ms_to_datetime(epoch_ms: int) -> datetime:
    return datetime.fromtimestamp(epoch_ms / 1000.0)


def _snap_shelly_to_timestamps(
    shelly_data: List[Tuple[datetime, float]],
    db_timestamps_ms: List[int],
) -> List[float]:
    """
    Snap Shelly step-function data to the DB per-second timestamps.

    The Shelly plug does not send a value every second — the last received
    value holds until a new one arrives (step function).  For each DB
    timestamp we find the latest Shelly reading at or before that time.

    Returns a list of measured power values aligned 1-to-1 with
    *db_timestamps_ms*.  Entries before the first Shelly reading are
    filled with the first available value.
    """
    if not shelly_data:
        return [0.0] * len(db_timestamps_ms)

    shelly_epochs = [(_datetime_to_epoch_ms(dt), power) for dt, power in shelly_data]
    shelly_epochs.sort(key=lambda x: x[0])

    shelly_times = np.array([t for t, _ in shelly_epochs])
    shelly_powers = np.array([p for _, p in shelly_epochs])
    db_times = np.array(db_timestamps_ms)

    # For each db timestamp, find the index of the last shelly reading <= that timestamp
    indices = np.searchsorted(shelly_times, db_times, side="right") - 1
    # Clamp to valid range (before first reading → use first value)
    indices = np.clip(indices, 0, len(shelly_powers) - 1)
    return shelly_powers[indices].tolist()


def fetch_db_data(start_ms: int, end_ms: int):
    """
    Fetch all per-second DB entries between *start_ms* and *end_ms*.

    Returns:
        timestamps_ms   - list of epoch-ms values
        estimated_total - list of estimated total power (W)
        components      - dict mapping component name → list of power (W)
    """
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    c.execute(
        """
        SELECT t.timestamp, td.total_power_watts
        FROM timestamp t
        JOIN total_data td ON t.id = td.timestamp_id
        WHERE t.period_type = 1
          AND t.timestamp BETWEEN ? AND ?
        ORDER BY t.timestamp
        """,
        (start_ms, end_ms),
    )
    rows = c.fetchall()
    if not rows:
        conn.close()
        return [], [], {}

    timestamps_ms = [r[0] for r in rows]
    estimated_total = [r[1] for r in rows]

    # Also fetch the timestamp ids for the component queries
    c.execute(
        """
        SELECT t.id, t.timestamp
        FROM timestamp t
        WHERE t.period_type = 1
          AND t.timestamp BETWEEN ? AND ?
        ORDER BY t.timestamp
        """,
        (start_ms, end_ms),
    )
    id_rows = c.fetchall()
    id_to_idx = {row[0]: i for i, row in enumerate(id_rows)}
    n = len(id_rows)

    components = {}
    for table in COMPONENT_TABLES:
        powers = [0.0] * n
        c.execute(
            f"""
            SELECT cd.timestamp_id, cd.total_power_watts
            FROM {table} cd
            JOIN timestamp t ON t.id = cd.timestamp_id
            WHERE t.period_type = 1
              AND t.timestamp BETWEEN ? AND ?
            ORDER BY t.timestamp
            """,
            (start_ms, end_ms),
        )
        for tid, pw in c.fetchall():
            if tid in id_to_idx:
                powers[id_to_idx[tid]] = pw if pw is not None else 0.0
        components[table.replace("_data", "")] = powers

    conn.close()
    return timestamps_ms, estimated_total, components


def _compute_metrics(measured: np.ndarray, estimated: np.ndarray) -> dict:
    """Return a dict of regression/error metrics comparing measured to estimated."""
    delta = measured - estimated

    # Pearson r
    if np.std(measured) == 0 or np.std(estimated) == 0:
        r = float("nan")
    else:
        r = float(np.corrcoef(measured, estimated)[0, 1])

    # R²  (how well estimated explains measured variance)
    ss_res = float(np.sum(delta ** 2))
    ss_tot = float(np.sum((measured - np.mean(measured)) ** 2))
    r2 = float(1 - ss_res / ss_tot) if ss_tot != 0 else float("nan")

    rmse = float(np.sqrt(np.mean(delta ** 2)))
    mae = float(np.mean(np.abs(delta)))

    nonzero = measured != 0
    mape = float(np.mean(np.abs(delta[nonzero] / measured[nonzero])) * 100) if nonzero.any() else float("nan")

    bias = float(np.mean(delta))
    std_delta = float(np.std(delta))

    # Normalised RMSE (as % of mean measured)
    mean_measured = float(np.mean(measured))
    nrmse = (rmse / mean_measured * 100) if mean_measured != 0 else float("nan")

    return {
        "Pearson r":    r,
        "R²":           r2,
        "RMSE (W)":     rmse,
        "NRMSE (%)":    nrmse,
        "MAE (W)":      mae,
        "MAPE (%)":     mape,
        "Bias (W)":     bias,
        "Std Δ (W)":    std_delta,
    }


def analyze_and_plot(shelly_data: List[Tuple[datetime, float]]) -> None:
    """
    Main entry-point called after data collection.

    1. Determines the measurement window from the Shelly data.
    2. Queries matching per-second DB entries.
    3. Snaps measured values to DB timestamps.
    4. Computes error/regression metrics and prints them.
    5. Shows all comparison graphs in one combined figure.
    """
    if not shelly_data:
        print("No Shelly data collected — nothing to analyse.")
        return

    start_dt = shelly_data[0][0]
    end_dt = shelly_data[-1][0]
    start_ms = _datetime_to_epoch_ms(start_dt)
    end_ms = _datetime_to_epoch_ms(end_dt)

    print(f"Measurement window: {start_dt:%H:%M:%S} → {end_dt:%H:%M:%S}  "
          f"({(end_ms - start_ms) / 1000:.0f} s)")

    timestamps_ms, estimated_total, components = fetch_db_data(start_ms, end_ms)

    if not timestamps_ms:
        print("No matching per-second entries found in the database for this window.")
        return

    print(f"Matched {len(timestamps_ms)} DB entries.")

    measured = np.array(_snap_shelly_to_timestamps(shelly_data, timestamps_ms))
    estimated = np.array(estimated_total)
    times = [_epoch_ms_to_datetime(t) for t in timestamps_ms]

    # --- Metrics ---
    metrics = _compute_metrics(measured, estimated)
    print("\n=== Estimation model scores ===")
    for name, value in metrics.items():
        print(f"  {name:<14} {value:+.4f}" if not np.isnan(value) else f"  {name:<14} n/a")
    print()

    # --- Layout: 3 rows × 3 cols via GridSpec ---
    # Row 0 (full width): total comparison + residuals (twin axis)
    # Rows 1-2: 5 component subplots + 1 metrics text box
    comp_names = list(components.keys())   # cpu, gpu, ram, disk, network
    date_fmt = mdates.DateFormatter("%H:%M:%S")

    fig = plt.figure(figsize=(19, 13))
    fig.suptitle(
        f"Power estimation vs measurement  —  "
        f"{start_dt:%H:%M:%S} → {end_dt:%H:%M:%S}",
        fontsize=13, fontweight="bold",
    )
    gs = fig.add_gridspec(3, 3, hspace=0.55, wspace=0.35,
                          top=0.93, bottom=0.06, left=0.07, right=0.97)

    # ── Top panel: total estimated vs measured ──────────────────────────────
    ax_top = fig.add_subplot(gs[0, :])
    ax_top.plot(times, estimated, label="Estimated (DB)", linewidth=0.9, color="tab:blue")
    ax_top.plot(times, measured,  label="Measured (Shelly)", linewidth=0.9,
                alpha=0.85, color="tab:orange")
    ax_top.set_ylabel("Power (W)")
    ax_top.set_title(
        f"Total Power   "
        f"r = {metrics['Pearson r']:+.3f}   "
        f"R² = {metrics['R²']:.3f}   "
        f"RMSE = {metrics['RMSE (W)']:.2f} W   "
        f"Bias = {metrics['Bias (W)']:+.2f} W   "
        f"MAPE = {metrics['MAPE (%)']:.1f} %"
    )
    ax_top.legend(loc="upper right", fontsize=8)
    ax_top.grid(True, alpha=0.25)
    # residuals on a twin y-axis
    ax_res = ax_top.twinx()
    deltas = measured - estimated
    ax_res.fill_between(times, deltas, alpha=0.18, color="tab:red", label="Δ (meas-est)")
    ax_res.axhline(0, color="tab:red", linewidth=0.6, linestyle="--")
    ax_res.set_ylabel("Δ (W)", color="tab:red", fontsize=8)
    ax_res.tick_params(axis="y", labelcolor="tab:red", labelsize=7)
    ax_res.legend(loc="upper left", fontsize=7)
    ax_top.xaxis.set_major_formatter(date_fmt)

    # ── Component subplots (rows 1-2, cols 0-2, positions 0-4) ─────────────
    comp_positions = [(1, 0), (1, 1), (1, 2), (2, 0), (2, 1)]
    for (row, col), comp_name in zip(comp_positions, comp_names):
        ax = fig.add_subplot(gs[row, col])
        ax.plot(times, components[comp_name], linewidth=0.9,
                label=f"{comp_name} (estimated)", color="tab:blue")
        ax.set_ylabel("Power (W)", fontsize=8)
        ax.set_title(comp_name.upper(), fontsize=9)
        ax.legend(loc="upper right", fontsize=7)
        ax.grid(True, alpha=0.25)
        ax.xaxis.set_major_formatter(date_fmt)
        ax.tick_params(axis="x", labelsize=7, rotation=30)
        ax.tick_params(axis="y", labelsize=7)

    # ── Metrics text box (row 2, col 2) ────────────────────────────────────
    ax_txt = fig.add_subplot(gs[2, 2])
    ax_txt.axis("off")
    lines = ["Model scores (total)", "─" * 22]
    for name, value in metrics.items():
        lines.append(f"{name:<14}  {'n/a' if np.isnan(value) else f'{value:+.4f}'}")
    ax_txt.text(
        0.08, 0.95, "\n".join(lines),
        transform=ax_txt.transAxes,
        va="top", ha="left",
        fontsize=8.5,
        fontfamily="monospace",
        bbox=dict(boxstyle="round,pad=0.5", facecolor="#f5f5f5", edgecolor="#aaaaaa"),
    )

    plt.show()

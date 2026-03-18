"""
Software-only benchmark — runs WattSeal.exe for a fixed duration, then
analyses per-process and total power from the WattAware database.
"""

import subprocess
import time
from datetime import datetime
from io import StringIO
from pathlib import Path
import re
import shutil
import sqlite3

import matplotlib.cm as cm
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
from rich.box import MINIMAL_DOUBLE_HEAD
from rich.console import Console
from rich.table import Table

from benchmark.db import (
    datetime_to_epoch_ms,
    epoch_ms_to_datetime,
    fetch_component_averages,
    fetch_process_averages_with_usage,
    fetch_total_timeseries,
    fetch_process_timeseries,
)

console = Console()

MAX_PROCESS_BARS = 15


def run_software_benchmark(config: dict, duration: int, run_name: str) -> None:
    """
    Software benchmark flow:
    1. Validate paths
    2. Launch WattSeal.exe --background
    3. Passive wait for *duration* seconds
    4. Terminate WattSeal
    5. Query DB for process averages and total time series
    6. Print summary and plot results
    """
    exe_path = Path(config["wattseal_exe_path"])
    default_db_path = exe_path.parent / "power_monitoring.db"
    db_path = Path(config.get("db_path") or default_db_path)
    safe_run_name = _sanitize_run_name(run_name)
    output_dir = _get_output_dir(safe_run_name)
    output_dir.mkdir(parents=True, exist_ok=True)
    plot_path = output_dir / f"{safe_run_name}.png"

    print(f"Using database: {db_path}")
    console.print(f"Output folder: {output_dir}")

    if not exe_path.is_file():
        console.print(f"[red]WattSeal.exe not found:[/red] {exe_path}")
        raise SystemExit(1)

    # -- Launch --
    start_dt = datetime.now()
    start_ms = datetime_to_epoch_ms(start_dt)

    console.print(f"Launching [bold]{exe_path.name}[/bold] --background ...")
    process = subprocess.Popen(
        [str(exe_path), "--background"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    managed_pid = process.pid
    console.print(f"Started (PID {process.pid}).  Measuring for {duration}s ...")

    # -- Passive wait --
    elapsed = 0
    step = min(600, duration)
    try:
        while elapsed < duration:
            chunk = min(step, duration - elapsed)
            time.sleep(chunk)
            elapsed += chunk
            mins, secs = divmod(elapsed, 60)
            hours, mins = divmod(mins, 60)
            console.print(
                f"  [{elapsed}/{duration}s]  {hours:02d}:{mins:02d}:{secs:02d} elapsed",
                highlight=False,
            )
    except KeyboardInterrupt:
        console.print("[yellow]Interrupted early. Analysing collected data ...[/yellow]")

    # -- Stop WattSeal --
    end_dt = datetime.now()
    end_ms = datetime_to_epoch_ms(end_dt)

    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        console.print("WattSeal stopped.")
    else:
        console.print(f"[yellow]WattSeal exited early (code {process.returncode}).[/yellow]")

    _force_stop_process_by_id(managed_pid)

    console.print(f"Measurement window: {start_dt:%H:%M:%S} -> {end_dt:%H:%M:%S}")

    
    if not Path(db_path).is_file():
        console.print(f"[red]Database not found:[/red] {db_path}")
        raise SystemExit(1)

    # -- Query DB --
    process_metrics = fetch_process_averages_with_usage(db_path, start_ms, end_ms)
    component_metrics = fetch_component_averages(db_path, start_ms, end_ms)
    total_ts_ms, total_watts = fetch_total_timeseries(db_path, start_ms, end_ms)
    process_ts = fetch_process_timeseries(db_path, start_ms, end_ms)

    if not total_ts_ms:
        _checkpoint_database(db_path)
        _archive_database_artifacts(db_path, output_dir, managed_pid)
        console.print("[red]No DB entries found for this measurement window.[/red]")
        return

    process_avgs, total_avg = _print_and_export_software_summary(
        benchmark_name=safe_run_name,
        output_dir=output_dir,
        duration_seconds=duration,
        entry_count=len(total_ts_ms),
        total_watts=total_watts,
        process_metrics=process_metrics,
        component_metrics=component_metrics,
        title="Software Benchmark Results",
    )

    _checkpoint_database(db_path)
    _archive_database_artifacts(db_path, output_dir, managed_pid)

    # -- Plot --
    _plot_software_results(
        process_avgs,
        process_ts,
        total_ts_ms,
        total_watts,
        total_avg,
        start_dt,
        end_dt,
        plot_path,
    )


def _sanitize_run_name(run_name: str) -> str:
    raw = (run_name or "").strip()
    if not raw:
        raw = "software_run"
    sanitized = re.sub(r'[<>:"/\\|?*]', "_", raw)
    sanitized = re.sub(r"\s+", "_", sanitized).strip("._")
    return sanitized or "software_run"


def _get_output_dir(run_name: str) -> Path:
    project_root = Path(__file__).resolve().parents[1]
    return project_root / "results" / run_name


def _build_process_rows(
    process_metrics: dict[str, dict[str, float]]
) -> list[tuple[str, str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str, str]] = []
    for name, metrics in process_metrics.items():
        rows.append(
            (
                name,
                f"{metrics['power_watts']:.2f}",
                f"{metrics['cpu_usage_percent']:.2f}",
                f"{metrics['gpu_usage_percent']:.2f}",
                f"{metrics['ram_usage_percent']:.2f}",
                f"{metrics['disk_mb_s']:.3f}",
            )
        )
    return rows


def _build_component_rows(
    component_metrics: dict[str, dict[str, float]]
) -> list[tuple[str, str, str]]:
    cpu = component_metrics["cpu"]
    gpu = component_metrics["gpu"]
    ram = component_metrics["ram"]
    disk = component_metrics["disk"]

    disk_read = disk["read_mb_s"]
    disk_write = disk["write_mb_s"]
    disk_total = disk_read + disk_write

    return [
        ("CPU", f"{cpu['power_watts']:.2f}", f"{cpu['usage_percent']:.2f}%"),
        (
            "GPU",
            f"{gpu['power_watts']:.2f}",
            f"GPU {gpu['usage_percent']:.2f}% | VRAM {gpu['vram_usage_percent']:.2f}%",
        ),
        ("RAM", f"{ram['power_watts']:.2f}", f"{ram['usage_percent']:.2f}%"),
        (
            "DISK",
            f"{disk['power_watts']:.2f}",
            f"R {disk_read:.2f} MB/s | W {disk_write:.2f} MB/s | T {disk_total:.2f} MB/s",
        ),
    ]


def _make_process_table(rows: list[tuple[str, str, str, str, str, str]]) -> Table:
    table = Table(title="Per-Process Averages", box=MINIMAL_DOUBLE_HEAD)
    table.add_column("Process", style="cyan")
    table.add_column("Power (W)", justify="right", style="green")
    table.add_column("CPU (%)", justify="right")
    table.add_column("GPU (%)", justify="right")
    table.add_column("RAM (%)", justify="right")
    table.add_column("Disk (MB/s)", justify="right")
    for row in rows:
        table.add_row(*row)
    return table


def _make_component_table(rows: list[tuple[str, str, str]]) -> Table:
    table = Table(title="Component Averages", box=MINIMAL_DOUBLE_HEAD)
    table.add_column("Component", style="cyan")
    table.add_column("Power (W)", justify="right", style="green")
    table.add_column("Usage", justify="left")
    for row in rows:
        table.add_row(*row)
    return table


def _export_summary_txt(
    benchmark_name: str,
    output_dir: Path,
    title: str,
    duration_seconds: int,
    entry_count: int,
    total_avg: float,
    component_rows: list[tuple[str, str, str]],
    process_rows: list[tuple[str, str, str, str, str, str]],
) -> Path:
    report_path = output_dir / f"{benchmark_name}.txt"
    h, m = divmod(duration_seconds, 3600)
    m, s = divmod(m, 60)

    report_console = Console(record=True, width=180, file=StringIO())
    report_console.rule(f"[bold]{title}[/bold]")
    report_console.print(f"Benchmark: {benchmark_name}")
    report_console.print(f"Duration: {duration_seconds}s ({h}h {m}m {s}s)")
    report_console.print(f"DB entries matched: {entry_count}")
    report_console.print(f"Total average power: {total_avg:.2f} W")
    report_console.print(_make_component_table(component_rows))
    report_console.print(_make_process_table(process_rows))

    report_path.write_text(report_console.export_text(), encoding="utf-8")
    return report_path


def _print_and_export_software_summary(
    benchmark_name: str,
    output_dir: Path,
    duration_seconds: int,
    entry_count: int,
    total_watts: list[float],
    process_metrics: dict[str, dict[str, float]],
    component_metrics: dict[str, dict[str, float]],
    title: str,
) -> tuple[dict[str, float], float]:
    total_avg = float(np.mean(total_watts))
    process_avgs = {
        name: metrics["power_watts"] for name, metrics in process_metrics.items()
    }

    process_rows = _build_process_rows(process_metrics)
    component_rows = _build_component_rows(component_metrics)

    console.print()
    console.rule(f"[bold]{title}[/bold]")
    h, m = divmod(duration_seconds, 3600)
    m, s = divmod(m, 60)
    console.print(f"Duration: {duration_seconds}s ({h}h {m}m {s}s)")
    console.print(f"DB entries matched: {entry_count}")
    console.print(f"Total average power: [bold]{total_avg:.1f} W[/bold]")
    console.print(_make_component_table(component_rows))
    console.print(_make_process_table(process_rows))

    report_path = _export_summary_txt(
        benchmark_name=benchmark_name,
        output_dir=output_dir,
        title=title,
        duration_seconds=duration_seconds,
        entry_count=entry_count,
        total_avg=total_avg,
        component_rows=component_rows,
        process_rows=process_rows,
    )
    console.print(f"Saved report: {report_path}")

    return process_avgs, total_avg


def _force_stop_process_by_id(pid: int) -> None:
    try:
        if subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True).returncode == 0:
            console.print(f"Force-stopped process PID {pid}")
    except Exception:
        pass


def _checkpoint_database(db_path: Path) -> None:
    if not db_path.exists():
        return
    try:
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()
    except sqlite3.Error:
        # If checkpoint fails, keep best-effort behavior and continue.
        pass


def _move_db_with_retries(db_path: Path, dst: Path, managed_pid: int | None) -> None:
    if dst.exists():
        dst.unlink()

    last_error: Exception | None = None
    for attempt in range(6):
        try:
            shutil.move(str(db_path), str(dst))
            return
        except PermissionError as exc:
            last_error = exc
            if managed_pid is not None:
                _force_stop_process_by_id(managed_pid)
            time.sleep(0.25 * (attempt + 1))

    try:
        shutil.copy2(str(db_path), str(dst))
        console.print("[yellow]DB was still locked; copied instead of moved.[/yellow]")
        return
    except OSError:
        pass

    raise RuntimeError(
        f"Could not archive database because it is still locked: {db_path}"
    ) from last_error


def _delete_side_file(path: Path, managed_pid: int | None) -> None:
    for attempt in range(4):
        try:
            if path.exists():
                path.unlink()
                console.print(f"Deleted: {path.name}")
            return
        except PermissionError:
            if managed_pid is not None:
                _force_stop_process_by_id(managed_pid)
            time.sleep(0.2 * (attempt + 1))


def _archive_database_artifacts(db_path: Path, output_dir: Path, managed_pid: int | None) -> None:
    if db_path.exists():
        dst = output_dir / db_path.name
        _move_db_with_retries(db_path, dst, managed_pid)
        console.print(f"Archived: {db_path.name} -> {output_dir.name}/")

    for suffix in ("-shm", "-wal", ".collector.lock"):
        _delete_side_file(Path(f"{db_path}{suffix}"), managed_pid)


def _get_db_bounds_ms(db_path: Path) -> tuple[int, int] | None:
    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    c.execute(
        """
        SELECT MIN(t.timestamp), MAX(t.timestamp)
        FROM timestamp t
        JOIN total_data td ON td.timestamp_id = t.id
        WHERE t.period_type = 1
        """
    )
    row = c.fetchone()
    conn.close()
    if not row or row[0] is None or row[1] is None:
        return None
    return int(row[0]), int(row[1])


def list_saved_software_databases() -> list[Path]:
    project_root = Path(__file__).resolve().parents[1]
    return sorted(
        project_root.glob("results/*/power_monitoring.db"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )


def render_saved_software_benchmark(db_path: Path, output_png: Path) -> None:
    if not db_path.is_file():
        raise SystemExit(f"Database not found: {db_path}")

    bounds = _get_db_bounds_ms(db_path)
    if not bounds:
        raise SystemExit(f"No usable period_type=1 rows found in: {db_path}")

    start_ms, end_ms = bounds
    start_dt = epoch_ms_to_datetime(start_ms)
    end_dt = epoch_ms_to_datetime(end_ms)

    process_metrics = fetch_process_averages_with_usage(db_path, start_ms, end_ms)
    component_metrics = fetch_component_averages(db_path, start_ms, end_ms)
    total_ts_ms, total_watts = fetch_total_timeseries(db_path, start_ms, end_ms)
    process_ts = fetch_process_timeseries(db_path, start_ms, end_ms)

    if not total_ts_ms:
        raise SystemExit("No total_data entries found in selected database.")

    duration = max((end_ms - start_ms) // 1000, 0)
    console.print(f"Source DB: {db_path}")
    process_avgs, total_avg = _print_and_export_software_summary(
        benchmark_name=output_png.stem,
        output_dir=output_png.parent,
        duration_seconds=duration,
        entry_count=len(total_ts_ms),
        total_watts=total_watts,
        process_metrics=process_metrics,
        component_metrics=component_metrics,
        title="Saved Software Benchmark Replot",
    )

    _plot_software_results(
        process_avgs,
        process_ts,
        total_ts_ms,
        total_watts,
        total_avg,
        start_dt,
        end_dt,
        output_png,
    )


def _plot_software_results(
    process_averages: dict[str, float],
    process_timeseries: dict[str, list[tuple[int, float]]],
    total_timestamps_ms: list[int],
    total_watts: list[float],
    total_avg: float,
    start_dt: datetime,
    end_dt: datetime,
    output_png: Path,
) -> None:
    """Combined chart: total + per-process power over time, and per-process average bars."""
    times = [epoch_ms_to_datetime(t) for t in total_timestamps_ms]
    date_fmt = mdates.DateFormatter("%H:%M:%S")

    # Pick top processes by average power for the time-series overlay
    sorted_procs = sorted(process_averages.items(), key=lambda x: x[1], reverse=True)
    top_names = [name for name, _ in sorted_procs[:MAX_PROCESS_BARS]]
    color_map = {name: cm.tab20(i / max(len(top_names), 1)) for i, name in enumerate(top_names)}

    fig, (ax_time, ax_bars) = plt.subplots(
        2, 1, figsize=(14, 10),
        gridspec_kw={"height_ratios": [1, 1.2], "hspace": 0.4},
    )
    fig.suptitle(
        f"Software Benchmark  \u2014  {start_dt:%H:%M:%S} \u2192 {end_dt:%H:%M:%S}",
        fontsize=13, fontweight="bold",
    )

    # ── Top: total + per-process time series ──
    ax_time.plot(times, total_watts, linewidth=1.2, color="black", label="Total", zorder=10)
    ax_time.axhline(total_avg, color="tab:red", linestyle="--", linewidth=0.8,
                    label=f"Average: {total_avg:.1f} W")

    for proc_name in top_names:
        ts_data = process_timeseries.get(proc_name, [])
        if not ts_data:
            continue
        proc_times = [epoch_ms_to_datetime(t) for t, _ in ts_data]
        proc_watts = [w for _, w in ts_data]
        ax_time.plot(proc_times, proc_watts, linewidth=0.7, alpha=0.7,
                     color=color_map[proc_name], label=proc_name)

    ax_time.set_ylabel("Power (W)")
    ax_time.set_title("Power Consumption Over Time")
    ax_time.legend(loc="upper right", fontsize=7, ncol=2)
    ax_time.grid(True, alpha=0.25)
    ax_time.xaxis.set_major_formatter(date_fmt)

    # ── Bottom: per-process average bars ──
    display_procs = list(sorted_procs)
    if len(display_procs) > MAX_PROCESS_BARS:
        top = display_procs[:MAX_PROCESS_BARS]
        other_vals = [v for _, v in display_procs[MAX_PROCESS_BARS:]]
        top.append(("Other", sum(other_vals) / len(other_vals)))
        display_procs = top

    names = [n for n, _ in reversed(display_procs)]
    values = [v for _, v in reversed(display_procs)]
    colors = [color_map.get(n, "tab:gray") for n in names]

    bars = ax_bars.barh(names, values, color=colors, edgecolor="white", linewidth=0.5)
    ax_bars.axvline(total_avg, color="tab:red", linestyle="--", linewidth=0.8,
                    label=f"Total avg: {total_avg:.1f} W")
    ax_bars.bar_label(bars, fmt="%.1f W", padding=3, fontsize=8)
    ax_bars.set_xlabel("Average Power (W)")
    ax_bars.set_title("Per-Process Average Power")
    ax_bars.legend(loc="lower right")
    ax_bars.grid(True, axis="x", alpha=0.25)

    fig.savefig(output_png, dpi=150, bbox_inches="tight")
    console.print(f"Saved graph: {output_png}")
    plt.show()

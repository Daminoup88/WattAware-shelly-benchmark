"""
CLI entry point — Typer app with plug and software benchmark commands.
"""

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Optional

import typer

app = typer.Typer(
    name="benchmark",
    help="WattAware power benchmarking tool.",
)


@app.command()
def plug(
    duration: int = typer.Option(600, help="Collection duration in seconds."),
    db_path: Optional[str] = typer.Option(None, help="Override database path."),
):
    """Full PC benchmark with Shelly plug power validation."""
    from benchmark.config import get_config
    from benchmark.plug import run_plug_benchmark

    cfg = get_config(require=["plug_ip", "db_path"])
    if db_path:
        cfg["db_path"] = db_path
    asyncio.run(run_plug_benchmark(cfg, duration))


@app.command()
def software(
    duration: int = typer.Option(3600, help="Measurement duration in seconds."),
    db_path: Optional[str] = typer.Option(None, help="Override database path."),
    name: Optional[str] = typer.Option(None, "--name", "-n", help="Benchmark run name used for output folder and graph file."),
    timestamp_suffix: bool = typer.Option(
        True,
        "--timestamp-suffix/--no-timestamp-suffix",
        help="Append YYYYMMDD_HHMMSS to the benchmark name.",
    ),
):
    """Software-only benchmark (1 hour, no plug required)."""
    from benchmark.config import get_config
    from benchmark.software import run_software_benchmark

    cfg = get_config(require=["wattseal_exe_path"])
    if db_path:
        cfg["db_path"] = db_path
    run_name = name or typer.prompt("Benchmark name", default="software_run")
    if timestamp_suffix:
        run_name = f"{run_name}_{datetime.now():%Y%m%d_%H%M%S}"
    run_software_benchmark(cfg, duration, run_name)


@app.command()
def software_replot(
    db_path: Optional[str] = typer.Option(None, help="Path to a saved benchmark .db file."),
    index: Optional[int] = typer.Option(None, "--index", "-i", help="Select saved DB by index from the interactive list."),
):
    """Recompute and display software benchmark plot from a saved database."""
    from benchmark.software import list_saved_software_databases, render_saved_software_benchmark

    selected_db: Optional[Path]

    if db_path:
        selected_db = Path(db_path)
    else:
        saved = list_saved_software_databases()
        if not saved:
            raise SystemExit("No saved benchmark databases found.")

        typer.echo("Saved benchmark databases:")
        for idx, candidate in enumerate(saved, start=1):
            mtime = datetime.fromtimestamp(candidate.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            typer.echo(f"  {idx}. {candidate.parent.name} ({mtime})")

        selected_index = index or typer.prompt("Select benchmark index", type=int, default=1)
        if selected_index < 1 or selected_index > len(saved):
            raise SystemExit("Invalid benchmark index.")
        selected_db = saved[selected_index - 1]

    output_png = selected_db.parent / f"{selected_db.parent.name}.png"
    render_saved_software_benchmark(selected_db, output_png)

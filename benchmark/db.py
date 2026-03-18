"""
Shared database access layer for the WattAware SQLite database.
"""

import sqlite3
from datetime import datetime, timezone
from typing import Dict, List, Tuple

COMPONENT_TABLES = ["cpu_data", "gpu_data", "ram_data", "disk_data", "network_data"]


def datetime_to_epoch_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def epoch_ms_to_datetime(epoch_ms: int) -> datetime:
    return datetime.fromtimestamp(epoch_ms / 1000.0)


def fetch_total_and_components(
    db_path: str, start_ms: int, end_ms: int
) -> Tuple[List[int], List[float], Dict[str, List[float]]]:
    """
    Fetch per-second total_data + component table power for a time window.

    Returns:
        timestamps_ms:   list of epoch-ms values
        estimated_total: list of estimated total power (W)
        components:      dict mapping component name -> list of power (W)
    """
    conn = sqlite3.connect(db_path)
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

    components: Dict[str, List[float]] = {}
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


def fetch_process_averages(db_path: str, start_ms: int, end_ms: int) -> Dict[str, float]:
    """
    Fetch per-process average watts over a time window from process_data.

    Returns:
        dict mapping app_name -> average watts, sorted descending.
    """
    process_metrics = fetch_process_averages_with_usage(db_path, start_ms, end_ms)
    return {name: metrics["power_watts"] for name, metrics in process_metrics.items()}


def fetch_process_averages_with_usage(
    db_path: str, start_ms: int, end_ms: int
) -> Dict[str, Dict[str, float]]:
    """
    Fetch per-process average power and usage metrics over a time window.

    Missing process rows at a given timestamp are treated as zeros by dividing
    each process sum by the total number of period_type=1 timestamps in range.

    Returns:
        dict mapping app_name -> {
            power_watts, cpu_usage_percent, gpu_usage_percent,
            ram_usage_percent, disk_mb_s
        }
        sorted descending by power_watts.
    """
    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    seconds_in_window = (end_ms - start_ms) / 1000.0
    if seconds_in_window <= 0:
        conn.close()
        return {}

    c.execute(
        """
        SELECT
            pd.app_name,
            SUM(COALESCE(pd.process_power_watts, 0.0)) / ?   AS avg_power_watts,
            SUM(COALESCE(pd.process_cpu_usage, 0.0)) / ?     AS avg_cpu_usage,
            SUM(COALESCE(pd.process_gpu_usage, 0.0)) / ?     AS avg_gpu_usage,
            SUM(COALESCE(pd.process_mem_usage, 0.0)) / ?     AS avg_ram_usage,
            SUM(COALESCE(pd.read_bytes_per_sec, 0.0) +
                COALESCE(pd.written_bytes_per_sec, 0.0)) / ? AS avg_disk_bps
        FROM process_data pd
        JOIN timestamp t ON t.id = pd.timestamp_id
        WHERE t.period_type = 1
          AND t.timestamp BETWEEN ? AND ?
          AND pd.app_name IS NOT NULL
          AND TRIM(pd.app_name) <> ''
        GROUP BY pd.app_name
        ORDER BY avg_power_watts DESC
        """,
        (seconds_in_window, seconds_in_window, seconds_in_window, seconds_in_window, seconds_in_window, start_ms, end_ms),
    )

    result: Dict[str, Dict[str, float]] = {}
    for row in c.fetchall():
        result[row[0]] = {
            "power_watts": row[1],
            "cpu_usage_percent": row[2],
            "gpu_usage_percent": row[3],
            "ram_usage_percent": row[4],
            "disk_mb_s": row[5] / (1024 * 1024), 
        }

    conn.close()
    return result


def fetch_component_averages(
    db_path: str, start_ms: int, end_ms: int
) -> Dict[str, Dict[str, float]]:
    """
    Fetch component-level average power and usage over a time window.

    This uses SQL AVG over existing rows in each component table.
    """
    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    c.execute(
        """
        SELECT
            AVG(COALESCE(cd.total_power_watts, 0.0)),
            AVG(COALESCE(cd.usage_percent, 0.0))
        FROM cpu_data cd
        JOIN timestamp t ON t.id = cd.timestamp_id
        WHERE t.period_type = 1
          AND t.timestamp BETWEEN ? AND ?
        """,
        (start_ms, end_ms),
    )
    cpu_row = c.fetchone() or (0.0, 0.0)

    c.execute(
        """
        SELECT
            AVG(COALESCE(gd.total_power_watts, 0.0)),
            AVG(COALESCE(gd.usage_percent, 0.0)),
            AVG(COALESCE(gd.vram_usage_percent, 0.0))
        FROM gpu_data gd
        JOIN timestamp t ON t.id = gd.timestamp_id
        WHERE t.period_type = 1
          AND t.timestamp BETWEEN ? AND ?
        """,
        (start_ms, end_ms),
    )
    gpu_row = c.fetchone() or (0.0, 0.0, 0.0)

    c.execute(
        """
        SELECT
            AVG(COALESCE(rd.total_power_watts, 0.0)),
            AVG(COALESCE(rd.usage_percent, 0.0))
        FROM ram_data rd
        JOIN timestamp t ON t.id = rd.timestamp_id
        WHERE t.period_type = 1
          AND t.timestamp BETWEEN ? AND ?
        """,
        (start_ms, end_ms),
    )
    ram_row = c.fetchone() or (0.0, 0.0)

    c.execute(
        """
        SELECT
            AVG(COALESCE(dd.total_power_watts, 0.0)),
            AVG(COALESCE(dd.read_usage_mb_s, 0.0)),
            AVG(COALESCE(dd.write_usage_mb_s, 0.0))
        FROM disk_data dd
        JOIN timestamp t ON t.id = dd.timestamp_id
        WHERE t.period_type = 1
          AND t.timestamp BETWEEN ? AND ?
        """,
        (start_ms, end_ms),
    )
    disk_row = c.fetchone() or (0.0, 0.0, 0.0)

    conn.close()

    return {
        "cpu": {
            "power_watts": cpu_row[0] if cpu_row[0] is not None else 0.0,
            "usage_percent": cpu_row[1] if cpu_row[1] is not None else 0.0,
        },
        "gpu": {
            "power_watts": gpu_row[0] if gpu_row[0] is not None else 0.0,
            "usage_percent": gpu_row[1] if gpu_row[1] is not None else 0.0,
            "vram_usage_percent": gpu_row[2] if gpu_row[2] is not None else 0.0,
        },
        "ram": {
            "power_watts": ram_row[0] if ram_row[0] is not None else 0.0,
            "usage_percent": ram_row[1] if ram_row[1] is not None else 0.0,
        },
        "disk": {
            "power_watts": disk_row[0] if disk_row[0] is not None else 0.0,
            "read_mb_s": disk_row[1] if disk_row[1] is not None else 0.0,
            "write_mb_s": disk_row[2] if disk_row[2] is not None else 0.0,
        },
    }


def fetch_total_timeseries(
    db_path: str, start_ms: int, end_ms: int
) -> Tuple[List[int], List[float]]:
    """
    Fetch per-second total_power_watts time series.

    Returns:
        timestamps_ms: list of epoch-ms values
        total_watts:   list of total power (W)
    """
    conn = sqlite3.connect(db_path)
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
    conn.close()

    if not rows:
        return [], []

    return [r[0] for r in rows], [r[1] for r in rows]


def fetch_process_timeseries(
    db_path: str, start_ms: int, end_ms: int
) -> Dict[str, List[Tuple[int, float]]]:
    """
    Fetch per-process power time series for the top consumers.

    Returns:
        dict mapping app_name -> list of (epoch_ms, watts) tuples.
    """
    conn = sqlite3.connect(db_path)
    c = conn.cursor()

    c.execute(
        """
        SELECT pd.app_name, t.timestamp, pd.process_power_watts
        FROM process_data pd
        JOIN timestamp t ON t.id = pd.timestamp_id
        WHERE t.period_type = 1
          AND t.timestamp BETWEEN ? AND ?
        ORDER BY t.timestamp
        """,
        (start_ms, end_ms),
    )

    result: Dict[str, List[Tuple[int, float]]] = {}
    for app_name, ts, pw in c.fetchall():
        result.setdefault(app_name, []).append((ts, pw if pw is not None else 0.0))

    conn.close()
    return result

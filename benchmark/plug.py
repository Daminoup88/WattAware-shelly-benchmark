"""
Plug benchmark — full PC benchmark with Shelly plug power validation.
"""

import asyncio
import socket
from datetime import datetime

import matplotlib.pyplot as plt

from benchmark.shelly import Shelly
from benchmark import mqtt
from benchmark.analysis import analyze_and_plot


def _get_local_ip() -> str:
    """Get the local IP address of the machine."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(("8.8.8.8", 80))
    ip = s.getsockname()[0]
    s.close()
    return ip


def _initialize_shelly(shelly: Shelly) -> None:
    """Initialize the Shelly Gen3 S plug MQTT connection."""
    local_ip = _get_local_ip()
    print("Local IP Address:", local_ip)
    mqtt_server = f'{local_ip}:{mqtt.mqtt_port}'
    status = shelly.get_status(0)
    print("Current Status: ", status)
    config = shelly.get_mqtt_config()
    print("Current MQTT Config:", config)
    shelly.setup_mqtt(mqtt_server, mqtt.mqtt_client_id)


async def run_plug_benchmark(config: dict, duration: int) -> None:
    """
    Full plug benchmark flow:
    1. Initialize Shelly plug (HTTP API)
    2. Install/update MQTT publishing script
    3. Start local Mosquitto broker
    4. Collect MQTT power data for *duration* seconds
    5. Plot raw power time series
    6. Run DB comparison analysis
    """
    shelly_ip = config["plug_ip"]
    db_path = config["db_path"]

    shelly = Shelly(shelly_ip)
    _initialize_shelly(shelly)
    mqtt.initialize_mqtt_script(shelly)

    try:
        asyncio.create_task(mqtt.run_mqtt_server())
        await mqtt.collect_plug_data(duration)
    except KeyboardInterrupt:
        print("Interrupted by user")

    print("Preparing data...")
    times = [t for t, p in mqtt.shelly_data]
    powers = [p for t, p in mqtt.shelly_data]
    plt.plot(times, powers)
    plt.xlabel("Time")
    plt.ylabel("Power (W)")
    plt.title("Shelly Plug Power Consumption")
    plt.show()

    # Compare measured Shelly data against DB estimates
    analyze_and_plot(mqtt.shelly_data, db_path)

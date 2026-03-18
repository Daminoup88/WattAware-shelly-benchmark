"""
MQTT helper module for the benchmark script.

This module contains the MQTT configuration, helper functions to manage
the Shelly script that publishes MQTT messages, a Mosquitto server
launcher, and the async collector that subscribes to the Shelly topic.
"""

import json
import asyncio
from asyncio import CancelledError
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import List, Tuple
import paho.mqtt.client as paho_mqtt
from benchmark.shelly import Shelly

_PROJECT_ROOT = Path(__file__).parent.parent
_SHELLY_MQTT_SCRIPT = _PROJECT_ROOT / "mqtt_publish.js"
_MOSQUITTO_CONFIG = _PROJECT_ROOT / "mosquitto-local.conf"

mqtt_broker = "localhost"
mqtt_port = 1883
mqtt_client_id = "ThePlug"
mqtt_topic = f"{mqtt_client_id}/power"

shelly_data: List[Tuple[datetime, float]] = []


def initialize_mqtt_script(shelly: Shelly) -> None:
    """Ensure the Shelly has the MQTT publishing script installed."""
    try:
        with open(_SHELLY_MQTT_SCRIPT, "r") as f:
            script_code = f.read()
    except FileNotFoundError:
        print(f"Script file not found: {_SHELLY_MQTT_SCRIPT}. Please ensure it exists in the project folder.")
        return
    shelly.ensure_script_installed("Mqtt_publish", script_code)


async def run_mqtt_server() -> None:
    """Start a local mosquitto broker to receive the Shelly messages."""
    mosq = shutil.which("mosquitto")
    if not mosq:
        print("Mosquitto broker not found in PATH. Please install mosquitto or ensure 'mosquitto' is on your PATH.")
        return

    try:
        process = subprocess.Popen([mosq, '-p', str(mqtt_port), '-c', str(_MOSQUITTO_CONFIG)])
    except OSError as e:
        print(f"Failed to start mosquitto: {e}")
        return

    print("MQTT server started on port", mqtt_port)
    try:
        while True:
            await asyncio.sleep(1)
    except CancelledError:
        print("Shutting down MQTT server...")
    finally:
        try:
            process.terminate()
            process.wait(timeout=5)
        except Exception:
            try:
                process.kill()
            except Exception:
                pass
        print("MQTT server stopped.")


def _on_connect(client, userdata, flags, reason_code, properties):
    client.subscribe(mqtt_topic)


def _on_subscribe(client, userdata, mid, reason_code_list, properties):
    if reason_code_list[0].is_failure:
        print(f"Broker rejected you subscription: {reason_code_list[0]}")
    else:
        print(f"Broker granted the following QoS: {reason_code_list[0].value}")


def _on_message(client, userdata, msg):
    try:
        power = json.loads(msg.payload.decode()).get("power")
    except Exception:
        power = None

    if userdata and isinstance(userdata, dict):
        first_event = userdata.get("connect_event")
        loop = userdata.get("loop")
        if first_event and loop and power is not None:
            loop.call_soon_threadsafe(first_event.set)

    shelly_data.append((datetime.now(), power))
    print(f"{msg.topic} {str(power)} W")


async def collect_plug_data(benchmark_duration: int):
    """
    Connect to the broker, subscribe and collect messages for a duration.
    Args:
        benchmark_duration (int): Duration in seconds to collect data.
    """
    loop = asyncio.get_running_loop()
    first_message_received = asyncio.Event()

    client = paho_mqtt.Client(paho_mqtt.CallbackAPIVersion.VERSION2)
    client.user_data_set({"connect_event": first_message_received, "loop": loop})
    client.on_connect = _on_connect
    client.on_message = _on_message
    client.on_subscribe = _on_subscribe
    try:
        client.connect(mqtt_broker, mqtt_port, 60)
    except Exception as e:
        print(f"Failed to connect to MQTT broker {mqtt_broker}:{mqtt_port}: {e}")
        return

    client.loop_start()

    print("Establishing connection to the plug...")
    try:
        await first_message_received.wait()
    except CancelledError:
        print("Connection to the plug failed")
        client.loop_stop()
        client.disconnect()
        return

    print(f"Connection established. Collecting data for {benchmark_duration} seconds...")
    try:
        await asyncio.sleep(benchmark_duration)
    except CancelledError:
        print("Data collection interrupted.")
    finally:
        client.loop_stop()
        client.disconnect()
        print("Data collection completed.")

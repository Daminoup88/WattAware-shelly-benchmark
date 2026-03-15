"""
Script to benchmark a power consumption estimation app with a Shelly Gen3 S plug via MQTT.
"""

import asyncio
from datetime import datetime
import matplotlib.pyplot as plt
from shelly import Shelly
import mqtt
from analysis import analyze_and_plot

benchmark_duration = 600

def get_shelly_ip() -> str:
    """
    Retrieve the Shelly Gen3 S plug IP address from a save file or from the user.
    """
    saved_shelly_ip = None
    try:
        with open("ip.txt", "r") as f:
            saved_shelly_ip = f.read().strip()
    except FileNotFoundError:
        pass
    shelly_ip = input(f"Enter the Shelly Gen3 S plug IP address (default: {saved_shelly_ip}): ") or saved_shelly_ip
    if shelly_ip and shelly_ip != saved_shelly_ip:
        with open("ip.txt", "w") as f:
            f.write(shelly_ip)
    return shelly_ip

def get_local_ip() -> str:
    """
    Get the local IP address of the machine.
    """
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(("8.8.8.8", 80))
    ip = s.getsockname()[0]
    s.close()
    return ip



def initialize_shelly(shelly: Shelly) -> None:
    """
    Initialize the Shelly Gen3 S plug by setting the MQTT server to the local machine's IP and rebooting the plug.

    Args:
        shelly (Shelly): The Shelly device instance.
    """
    local_ip = get_local_ip()
    print("Local IP Address:", local_ip)
    mqtt_server = f'{local_ip}:{mqtt.mqtt_port}'
    status = shelly.get_status(0)
    print("Current Status: ", status)
    config = shelly.get_mqtt_config()
    print("Current MQTT Config:", config)
    shelly.setup_mqtt(mqtt_server, mqtt.mqtt_client_id)



async def main():
    shelly_ip = get_shelly_ip()
    if not shelly_ip:
        print("Shelly IP address is required.")
        exit(1)
    shelly = Shelly(shelly_ip)
    initialize_shelly(shelly)
    mqtt.initialize_mqtt_script(shelly)
    try:
        asyncio.create_task(mqtt.run_mqtt_server())
        benchmark_task = asyncio.create_task(mqtt.collect_plug_data(benchmark_duration))
        await benchmark_task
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
    analyze_and_plot(mqtt.shelly_data)

if __name__ == "__main__":
    asyncio.run(main())
# WattAware Shelly Benchmark

## Purpose

Small utility to benchmark a power estimation app using a Shelly Gen3 S plug. It collects MQTT power reports, plots power over time and computes the difference between the estimation and the Shelly measurements.

The project automatically installs a script on the Shelly plug to publish power measurements over MQTT at a regular interval. It sets up the connection to a local Mosquitto MQTT broker, collects the data for a specified duration, and then generates a plot and statistics.

## Setup

1. Install Python dependencies:
```sh
   pip install -r requirements.txt
```

2. Ensure Mosquitto is installed and available on your PATH (the benchmark will try to launch it automatically).

3. Run the benchmark.

### Full plug benchmark (Shelly + DB estimate comparison)
```sh
python -m benchmark plug
```

### Software-only benchmark (WattSeal + DB)
```sh
python -m benchmark software
```

When running the software benchmark, you can customize the output folder name using `--name` (default is `software_run`) and the duration with `--duration`.

By default, benchmark outputs (reports + plots) are written under `results/<run_name>/`.

4. Enter the IP address of your Shelly Gen3 S plug when prompted (plug benchmark only).
   To set up the plug without the app, you can connect to its wifi network (ShellyPlugSG3-...), connect to http://192.168.33.1/ and add your wifi credentials in the settings. Once the plug is connected, copy the IPv4 address and paste it in the benchmark terminal.

Notes:
- MQTT settings (broker, port, client id, topic, and duration) are in `mqtt.py` and can be adjusted there.
- The Shelly script used to publish MQTT messages is `mqtt_publish.js` and is installed on the device by the benchmark.

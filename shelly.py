"""
Simple module to communicate with Shelly Gen 3 S plugs over HTTP API.
"""

import json
import requests
from typing import List, Dict, Optional

class Shelly:
    """
    Convenience wrapper around the Shelly HTTP RPC API.

    This class centralizes HTTP requests and provides helpers for scripts and MQTT configuration.
    """

    def __init__(self, ip_address: str):
        self.ip_address = ip_address

    def _url(self, endpoint: str) -> str:
        """
        Construct the full URL for a given API endpoint.

        Args:
            endpoint (str): The API endpoint.
        Returns:
            str: The full URL.
        """
        return f"http://{self.ip_address}/{endpoint}"

    def http_get(self, endpoint: str, params: Optional[dict] = None) -> dict:
        """
        Perform an HTTP GET request to the Shelly device and return parsed JSON.

        Args:
            endpoint (str): The API endpoint.
            params (Optional[dict]): Query parameters for the request.
        Returns:
            dict: Parsed JSON response on success, or an empty dict on failure.
        """
        url = self._url(endpoint)
        try:
            resp = requests.get(url, params=params, timeout=10)
            resp.raise_for_status()
            try:
                return resp.json()
            except ValueError:
                return {}
        except requests.RequestException as e:
            return {}

    def http_post(self, endpoint: str, json_payload: Optional[dict] = None, params: Optional[dict] = None) -> dict:
        """
        Perform an HTTP POST request to the Shelly device and return parsed JSON.

        Args:
            endpoint (str): The API endpoint.
            json_payload (Optional[dict]): JSON payload for the request.
            params (Optional[dict]): Query parameters for the request.
        Returns:
            dict: Parsed JSON response on success, or an empty dict on failure.
        """
        url = self._url(endpoint)
        try:
            resp = requests.post(url, json=json_payload, params=params, timeout=10)
            resp.raise_for_status()
            try:
                return resp.json()
            except ValueError:
                print(f"Non-JSON response from {url}")
                return {}
        except requests.RequestException as e:
            print(f"HTTP POST error for {url!r} params={params} payload={json_payload}: {e}")
            return {}

    def list_scripts(self) -> List[Dict]:
        return self.http_get("rpc/Script.List").get("scripts", [])

    def get_script_code(self, script_id: str) -> str:
        """
        Get the javascript code of a script by its ID.

        Args:
            script_id (str): The ID of the script.
        Returns:
            str: The script code.
        """
        return self.http_get("rpc/Script.GetCode", params={"id": script_id}).get("data", "")

    def create_script(self, name: str) -> Optional[str]:
        """
        Create a new script with the given name.
        
        Args:
            name (str): The name of the script.
        Returns:
            Optional[str]: The ID of the created script, or None if creation failed.
        """
        return self.http_get("rpc/Script.Create", params={"name": name}).get("id")

    def stop_script(self, script_id: str) -> dict:
        """
        Stop a script by its ID.
        
        Args:
            script_id (str): The ID of the script.
        Returns:
            dict: The response from the Shelly device.
        """
        return self.http_get("rpc/Script.Stop", params={"id": script_id})

    def put_script_code(self, script_id: str, code: str) -> dict:
        """
        Update the code of a script by its ID.
        
        Args:
            script_id (str): The ID of the script.
            code (str): The new script javascript code.
        Returns:
            dict: The response from the Shelly device.
        """
        return self.http_get("rpc/Script.PutCode", params={"id": script_id, "code": code})

    def set_script_config(self, script_id: str, config: dict) -> dict:
        """
        Set the configuration of a script by its ID.
        
        Args:
            script_id (str): The ID of the script.
            config (dict): The configuration dictionary.
        Returns:
            dict: The response from the Shelly device.
        """
        return self.http_get("rpc/Script.SetConfig", params={"id": script_id, "config": json.dumps(config)})

    def start_script(self, script_id: str) -> dict:
        """
        Start a script by its ID.

        Args:
            script_id (str): The ID of the script.
        Returns:
            dict: The response from the Shelly device.
        """
        return self.http_get("rpc/Script.Start", params={"id": script_id})

    def get_status(self, id: int = 0) -> dict:
        """
        Get the status of the switch.
        
        Args:
            id (int): The switch ID (default is 0).
        Returns:
            dict: The status of the switch.
        """
        return self.http_get("rpc/Switch.GetStatus", params={"id": id})

    def get_mqtt_config(self) -> dict:
        """
        Get the current MQTT configuration.
        
        Returns:
            dict: The MQTT configuration.
        """
        return self.http_get("rpc/MQTT.GetConfig")

    def set_mqtt_config(self, config: dict) -> dict:
        """
        Set the MQTT configuration.

        Args:
            config (dict): The MQTT configuration to set.
        Returns:
            dict: The response from the Shelly device.
        """
        return self.http_post("rpc/MQTT.SetConfig", json_payload=config)

    def reboot(self) -> dict:
        """
        Reboot the Shelly device.

        Returns:
            dict: The response from the Shelly device.
        """
        return self.http_post("rpc/Shelly.Reboot")

    def ensure_script_installed(self, name: str, code: str) -> None:
        """
        Create or update a script called `name` with `code`, enable and start it.

        Args:
            name (str): The script name in the Shelly.
            code (str): The script JavaScript code.
        """
        scripts = self.list_scripts()
        script_id = None
        for script in scripts:
            if script.get("name") == name:
                print(f"{name} script already installed.")
                script_id = script.get("id")
                current_code = self.get_script_code(script_id)
                if current_code == code:
                    print(f"{name} script is up to date.")
                    return
                break

        if script_id is None:
            script_id = self.create_script(name)
            if not script_id:
                return

        # Stop if running, update the code, enable and start
        stopped = self.stop_script(script_id)
        if not stopped:
            print(f"Warning: stopping script {script_id} returned unexpected response: {stopped}")
        res = self.put_script_code(script_id, code)
        print("Set Script Code Response:", res)
        res = self.set_script_config(script_id, {"enable": True})
        print("Enable Script Response:", res)
        if isinstance(res, dict) and res.get("restart_required"):
            print("Reboot required, rebooting Shelly...")
            self.reboot()
        res = self.start_script(script_id)
        print("Start Script Response:", res)

    def setup_mqtt(self, server: str, client_id: str, enable: bool = True) -> dict:
        """
        Set the Shelly MQTT server/client_id and reboot if required.

        Args:
            server (str): The MQTT server address, typically in the form "host:port".
            client_id (str): The MQTT client id to use.
            enable (bool): Whether to enable MQTT (default True).
        Returns:
            dict: The response from setting the configuration, or an empty dict on failure.
        """
        cfg = self.get_mqtt_config()
        if cfg.get("server") == server and cfg.get("client_id") == client_id and cfg.get("enable") == enable:
            print("MQTT server is already set correctly.")
            return cfg
        mqtt_config = {"config": {"server": server, "enable": enable, "client_id": client_id}}
        res = self.set_mqtt_config(mqtt_config)
        print("Set MQTT Config Response:", res)
        if isinstance(res, dict) and res.get("restart_required"):
            print("Reboot required, rebooting Shelly...")
            self.reboot()
        return res

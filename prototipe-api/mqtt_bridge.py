"""Teruskan telemetri MQTT dari EMQX ke API maket."""

from argparse import ArgumentParser
from datetime import datetime, timezone
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import paho.mqtt.client as mqtt


TOPIC = "uas/maket/telemetry"
THRESHOLD_TOPIC = "uas/maket/maket-wifi/thresholds"


def on_connect(client, _data, _flags, reason, _properties):
    if reason.is_failure:
        print(f"MQTT ditolak: {reason}", flush=True)
        return
    client.subscribe(TOPIC)
    print(f"MQTT tersambung, berlangganan {TOPIC}", flush=True)


def on_message(client, api, message):
    try:
        if len(message.payload) > 8192:
            raise ValueError("telemetri melebihi 8192 byte")
        sample = json.loads(message.payload)
        if not isinstance(sample, dict):
            raise ValueError("telemetri harus berupa objek")
        sample["sampled_at"] = datetime.now(timezone.utc).isoformat()
        api_url, ingest_key = api
        headers = {"Content-Type": "application/json"}
        if ingest_key:
            headers["X-Maket-Telemetry"] = ingest_key
        request = Request(api_url, data=json.dumps(sample).encode(), headers=headers)
        with urlopen(request, timeout=3) as response:
            result = json.load(response)
            if result["alert_created"]:
                print(f"Peringatan MQTT: {sample['device_id']}", flush=True)
            if command := result.get("alarm_command"):
                payload = "alarm:{revision}:{event}:{action}".format(**command)
                if client.publish(THRESHOLD_TOPIC, payload, qos=1).rc != mqtt.MQTT_ERR_SUCCESS:
                    print("Pengiriman kontrol alarm akan dicoba lagi.", flush=True)
            desired = result.get("thresholds_desired")
            if desired:
                payload = "{revision}:{warning_tenths}:{danger_tenths}".format(**desired)
                if client.publish(THRESHOLD_TOPIC, payload, qos=1).rc != mqtt.MQTT_ERR_SUCCESS:
                    print("Pengiriman ambang akan dicoba lagi pada telemetri berikutnya.", flush=True)
    except (ValueError, HTTPError, OSError, RecursionError) as error:
        print(f"Telemetri MQTT gagal: {error}", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("cert_dir", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--api", default="http://127.0.0.1:8765/api/telemetry")
    parser.add_argument("--ingest-token-file", type=Path)
    args = parser.parse_args()
    ingest_key = args.ingest_token_file.read_text().strip() if args.ingest_token_file else None
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="uas-maket-api",
                         userdata=(args.api, ingest_key))
    client.tls_set(args.cert_dir / "ca.crt", args.cert_dir / "bridge.crt",
                   args.cert_dir / "bridge.key")
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect_async(args.host, 8883)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    main()

"""Kirim status simulasi dari CSV ESP32 yang sedang direkam."""

import argparse
import csv
from collections import deque
from datetime import datetime, timedelta, timezone
import json
from math import ceil
from pathlib import Path
from statistics import median
import time
from urllib.request import Request, urlopen

from joblib import load


# shortcut: Ambang pilot untuk menunjukkan alarm gerak. Uji dengan kontrol
# gangguan sebelum menggunakan pola gerak untuk klasifikasi.
RAIN_WET_ADC = 2924
GYRO_WARNING_DPS = 2.0
GYRO_DANGER_DPS = 10.0
DANGER_HOLD = timedelta(seconds=5)
MODEL_PATH = Path(__file__).resolve().parents[1] / 'data-primer/pelatihan/model_soil.joblib'


def samples(rows, device, model):
    adc = deque(maxlen=10)
    danger_until = datetime.min.replace(tzinfo=timezone.utc)
    last_time = danger_until
    previous_ms = None
    previous_wet = False
    wet_ms = dry_count = 0
    for row in rows:
        stamp = datetime.fromisoformat(row['diterima_host_wib'])
        if stamp < last_time or stamp - last_time > timedelta(seconds=2):
            adc.clear()
            previous_ms = None
            danger_until = datetime.min.replace(tzinfo=timezone.utc)
        last_time = stamp
        if row['jenis'] == 'adc':
            adc.append((stamp, int(row['esp_ms']), int(row['soil_adc_gpio34']),
                        int(row['rain_adc_gpio35'])))
            continue
        if row['jenis'] != 'puncak_gyro':
            continue

        window = [reading for reading in adc if stamp - reading[0] <= timedelta(seconds=1)]
        if len(window) < 8 or any(not 80 <= b[1]-a[1] <= 150 for a, b in zip(window, window[1:])):
            continue
        soil = round(median(r[2] for r in window))
        rain = round(median(r[3] for r in window))
        now_ms = window[-1][1]
        step = now_ms - previous_ms if previous_ms is not None else -1
        if not 0 <= step <= 3000:
            wet_ms = dry_count = 0
            previous_wet = False
        wet = rain < RAIN_WET_ADC
        if wet:
            if previous_wet:
                wet_ms = min(120000, wet_ms + step)
            dry_count = 0
        else:
            dry_count += 1
            if dry_count >= 3:
                wet_ms = 0
        previous_wet, previous_ms = wet, now_ms
        soil_index = ceil(100 * (4095 - soil) / 4095)
        soil_condition, = model.predict([[soil_index]])
        if soil_condition == 'kering-angin':
            soil_condition = 'kering'
        gyro = {axis: float(row[f'gyro_{axis}_dps']) for axis in 'xyz'}
        peak_dps = max(map(abs, gyro.values()))
        if peak_dps >= GYRO_DANGER_DPS:
            danger_until = stamp + DANGER_HOLD

        status = 'aman'
        if stamp < danger_until:
            status = 'bahaya'
        elif peak_dps >= GYRO_WARNING_DPS or wet_ms >= 120000 or soil_condition == 'basah':
            status = 'waspada'
        yield {'device_id': device, 'sampled_at': stamp.isoformat(), 'simulation': True,
               'status': status, 'sensors': {'soil_adc': soil, 'soil_condition': soil_condition,
                                             'rain_adc': rain, 'rain_wet_seconds': wet_ms // 1000, 'gyro_dps': gyro}}


def follow(stream):
    while True:
        position = stream.tell()
        line = stream.readline()
        if line.endswith('\n'):
            yield line
        else:
            stream.seek(position)
            time.sleep(0.1)


def send(recording, port, follow_live):
    model = load(MODEL_PATH)
    with recording.open(encoding='utf-8', newline='') as source:
        if follow_live:
            fields = next(csv.reader([source.readline()]))
            source.seek(0, 2)
            rows = csv.DictReader(follow(source), fieldnames=fields)
        else:
            rows = csv.DictReader(source)
        device = 'maket-langsung' if follow_live else 'maket-rekaman'
        for sample in samples(rows, device, model):
            request = Request(f'http://127.0.0.1:{port}/api/telemetry',
                              data=json.dumps(sample).encode(),
                              headers={'Content-Type': 'application/json'})
            with urlopen(request, timeout=3) as response:
                result = json.load(response)
            if result['alert_created']:
                print(sample['sampled_at'], 'Bahaya simulasi', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rekaman', type=Path)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--langsung', action='store_true', help='Hanya baca baris baru dari perekam aktif.')
    args = parser.parse_args()
    try:
        send(args.rekaman, args.port, args.langsung)
    except KeyboardInterrupt:
        pass
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f'Pengirim maket berhenti: {error}\n')

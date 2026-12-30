# CivicTwin-R — Wokwi Simulations

## Files

- `diagram.json` — Circuit diagram (ESP32 DevKit + HC-SR04 ultrasonic sensor + Alert LED)
- `wokwi.toml` — Points Wokwi at the compiled firmware

The canonical firmware is `firmware/esp32/src/main.ino`. The circuit uses
an HC-SR04 because Wokwi has no JSN-SR04T. The `wokwi` build changes the blind zone
to match and tags every reading `WOKWI_SIMULATED`. It simulates `node_01`; build with
`-DNODE_SELECT=2` for `node_02`.

## Simulated rain indicator

The circuit includes a `wokwi-potentiometer` as a controllable, uncalibrated
stand-in for an analog rain sensor. Its signal connects directly to the ESP32:

```text
potentiometer SIG -> ESP32 VP / GPIO 36
```

| Potentiometer pin | ESP32 connection |
|---|---|
| `VCC` | `3V3` |
| `GND` | `GND` |
| `SIG` | `VP` / GPIO 36 (ADC1 input) |

To demonstrate different conditions, turn the potentiometer through its range:

- Low setting: dry demonstration
- Middle setting: light or moderate rain demonstration
- High setting: heavy rain demonstration

The firmware publishes:

- `rain_sensor_raw`: ADC count from `0` to `4095`
- `rain_indicator_pct`: normalized indicator from `0` to `100`

This is an uncalibrated simulated indicator only. It is not rainfall in
millimetres, millimetres per hour, or an observation from Chennai. Wokwi
telemetry retains `WOKWI_SIMULATED` and the
`rain_indicator_uncalibrated` quality flag.

## How to Run

Use the [Wokwi extension for VS Code](https://docs.wokwi.com/vscode/getting-started):

```bash
pio run -d firmware/esp32 -e wokwi
```

Then open `firmware/wokwi/diagram.json` and start the simulation.

## Simulating Water Levels

Click the HC-SR04 and move its distance slider. The probe is 75 cm above the floor of a 50 cm tank, so
level = 75 cm − distance.

| Distance | Level | |
|---|---|---|
| 75 cm | 0 cm | Empty |
| 50 cm | 25 cm, 50 % | Start |
| 40 cm | 35 cm, 70 % | Warning, LED blinks |
| 32.5 cm | 42.5 cm, 85 % | Critical, LED steady |
| 25 cm | 50 cm, 100 % | Full |

Alarms clear 3 % below their threshold. The firmware takes the median of five pings every 5 seconds.
These are prototype thresholds, not flood warning levels for Chennai.

## MQTT Connectivity

Without `secrets.h` the firmware joins the simulator network `Wokwi-GUEST` and connects to
`host.wokwi.internal:1883`, which is this computer when the Wokwi private gateway is running.
Do not point it at a public broker or expose the local one. With no broker, the median filter,
thresholds and LED still work and readings are buffered.

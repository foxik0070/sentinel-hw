# Sentinel HW
![sentinel-hw](hw.png)
![License: MIT](https://img.shields.io/badge/License-MIT-cyan.svg)
![Python](https://img.shields.io/badge/python-3.13%2B-blue)
![Platform](https://img.shields.io/badge/platform-Raspberry%20Pi%20Zero%202W-red)
![Port](https://img.shields.io/badge/port-5055-lightgrey)

**Physical monitoring robot for server infrastructure.**

Sentinel HW is a Raspberry Pi Zero 2 W-based hardware device that displays the current state of [Sentinel Commander](https://github.com/foxik0070/Sentinel) through animated OLED eyes, NeoPixel LEDs, buzzer alerts, and a web UI. It polls the Sentinel REST API and reacts physically to incidents.

---

## Features

| Component | Behaviour |
|---|---|
| **OLED display** | Animated eyes — expression changes per incident severity |
| **NeoPixel LED ring** | 8 LEDs, each independently configurable per category/severity |
| **Buzzer** | Audio alerts on CRITICAL state |
| **Vibration motor** | Haptic feedback on critical incidents |
| **Touch sensor** | Acknowledge / snooze via physical touch |
| **Motion radar** | IDLE mode when no presence detected → dims display + LEDs |
| **Light sensor** | Auto-brightness based on ambient light |
| **TTS (optional)** | Voice announcements via espeak or Piper + MAX98357A |
| **Web UI** | Full configuration panel at port 5055 |

---

## Hardware

| Component | Model |
|---|---|
| SBC | Raspberry Pi Zero 2 W |
| Display | 320×240 SPI TFT (ILI9341 or compatible) |
| LEDs | NeoPixel ring × 8 (WS2812B) |
| Buzzer | Active buzzer, GPIO |
| Motor | Vibration motor, GPIO |
| Touch | Capacitive touch sensor, GPIO |
| Radar | RCWL-0516 microwave presence sensor |
| Light | BH1750 I2C ambient light sensor |
| TTS amp | MAX98357A I2S (optional) |

Wiring diagram: see [WIRING.md](WIRING.md).

---

## Quick Start

### Install

```bash
git clone https://github.com/foxik0070/sentinel-hw /opt/sentinel-hw
cd /opt/sentinel-hw
sudo bash install.sh
cp config.yaml.example config.yaml
# Edit config.yaml — set sentinel_api.url and api_key
```

### Configure

```yaml
sentinel_api:
  enabled: true
  url: "http://192.168.1.100:5050"
  api_key: "CHANGE_ME"          # generate in Sentinel web UI → API Keys

hardware:
  display:
    enabled: true
    eye_type: oval              # oval or round
  leds:
    enabled: true
    brightness: 0.3
  buzzer:
    enabled: true
  radar:
    enabled: true
```

### Run

```bash
systemctl enable --now sentinel-hw
```

Web UI: `http://<pi-ip>:5055`

---

## Incident States

| State | Eyes | LEDs | Buzzer |
|---|---|---|---|
| `idle` | Closed / dim | Off | — |
| `ok` | Happy | Green | — |
| `infra` | Neutral | Yellow | — |
| `agent` | Alert | Orange | — |
| `root` | Wide | Red | — |
| `security` | Angry | Red flash | Beep |
| `boot` | Loading animation | Cycle | — |

---

## Testing Without Hardware

```bash
python tests/run_local.py    # simulation mode, no GPIO required
```

---

## Documentation

Full documentation: **https://sentinel-docs.example.com**

---

## Related

- [Sentinel Commander](https://github.com/foxik0070/Sentinel) — backend server

---

## License

MIT — see [LICENSE](LICENSE). Copyright © 2026 foxik0070.

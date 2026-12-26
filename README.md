# Sentinel HW

![Sentinel HW](assets/banner.gif)
![sentinel-hw](hw.png)
![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-cyan.svg)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![Platform](https://img.shields.io/badge/platform-Raspberry%20Pi%20Zero%202W-red)
![Port](https://img.shields.io/badge/port-5055-lightgrey)

**Physical monitoring robot for server infrastructure.**

Sentinel HW is a Raspberry Pi Zero 2 W-based hardware device that displays the current state of [Sentinel Commander](https://github.com/foxik0070/Sentinel-Commander) through animated OLED eyes, NeoPixel LEDs, buzzer alerts, and a web UI. It polls the Sentinel REST API and reacts physically to incidents.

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

Wiring diagram: see [WIRING.md](WIRING.md); bill of materials and enclosure: [HARDWARE.md](HARDWARE.md).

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
  url: "https://sentinel.example.org"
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

Web UI: `http://<pi-ip>:5055` (`https://` when TLS is switched on, see below)

### Web UI security

- **Login.** There is no default password: until `web_ui.username` and a password are set, nobody can log in. Store the password as a **hash**:
  `python3 hwtool.py hash-password` asks for it twice and prints the line `web_ui.password_hash: scrypt$...` for the config (no extra module; a bcrypt hash
  `$2b$...` as in Sentinel is accepted too). A readable `web_ui.password` still works for older installations, is logged as a warning and is replaced by a hash
  as soon as you change the password in the UI. A new password needs at least 10 characters. Five failed attempts from one address lock it for five minutes.
- **Secrets stay on the device.** The page never receives the API key, the token or the password hash (it shows `********`; leaving it unchanged keeps the value),
  and the exported configuration has none of them either. The configuration file is written with mode `0600`.
- **Changes are protected twice:** the cookie is `SameSite=Strict` and every change must carry the CSRF token of the page.
- **HTTPS (optional).** `python3 hwtool.py make-cert` writes a self-signed certificate next to the configuration (`tls/`); then set
  `web_ui.tls: {enabled: true, cert: ..., key: ...}`. If TLS is enabled but the files are missing, the web UI does **not** start (it never falls back to plain HTTP).
  `web_ui.host` sets the address to listen on (default `0.0.0.0`).
- **Look.** The page uses the same themes as Sentinel (auto, dark, light, midnight, terminal, sepia, contrast); the switch is in the header and is remembered in the browser.
- **Version.** `VERSION` (calendar versioning) is shown in the header and sent to Sentinel with every heartbeat, so you see which version a device runs.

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

- [Sentinel Commander](https://github.com/foxik0070/Sentinel-Commander) — backend server

---

## License

[PolyForm Noncommercial 1.0.0](LICENSE). You may use, study and modify the software for any noncommercial purpose (personal use, research, education, public institutions). Commercial use, including selling it or offering it as a paid service, requires written permission from the author.

Contributions are welcome as pull requests; the author decides what is merged.

Copyright © 2026 foxik0070.

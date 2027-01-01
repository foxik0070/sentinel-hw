# Sentinel HW

![Sentinel HW](assets/banner.gif)
![sentinel-hw](hw.png)
![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-cyan.svg)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![Platform](https://img.shields.io/badge/platform-Raspberry%20Pi%20Zero%202W-red)
![Port](https://img.shields.io/badge/port-5055-lightgrey)

A small robot on a Raspberry Pi Zero 2 W that shows the state of [Sentinel Commander](https://github.com/foxik0070/Sentinel-Commander) with eyes on a display, lights, sound and vibration. Every 30 seconds it asks the REST API of Sentinel for findings. It changes nothing there; it only sends a sign of life when you give it a token.

---

## Features

| Component | Behaviour |
|---|---|
| **Display** | Animated eyes; the look follows the kind of the worst incident |
| **NeoPixel LED ring** | 8 LEDs, each can react to other kinds of incidents |
| **Buzzer** | A sound for every new incident, another one for security and for root |
| **Vibration motor** | A short buzz with every new incident |
| **Touch sensor** | Closes the notification of a new incident, switches the screens (incidents are acknowledged in Sentinel) |
| **Motion radar** | IDLE mode when no presence detected → dims display + LEDs |
| **Light sensor** | Auto-brightness based on ambient light |
| **TTS (optional)** | Voice announcements via espeak or Piper + MAX98357A |
| **Web UI** | Full configuration panel at port 5055 |

---

## Hardware

| Component | Model |
|---|---|
| SBC | Raspberry Pi Zero 2 W |
| Display | 320×240 SPI TFT (ST7789) |
| LEDs | NeoPixel ring × 8 (WS2812B) |
| Buzzer | Passive buzzer (KY-006), PWM GPIO |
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
install -m 600 -o "$USER" config.yaml.example config.yaml   # it will hold the API key: readable by its owner only
# Edit config.yaml — set sentinel_api.url and api_key
```

### Configure

```yaml
sentinel_api:
  enabled: true
  url: "https://sentinel.example.org"
  api_key: "CHANGE_ME"          # in Sentinel: Settings → REST API keys, scope read
  # ca_bundle: /opt/sentinel-hw/tls/sentinel.crt   # for a server with its own certificate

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

A key with the scope `read` never sees findings of the ROOT channel (root logins): the robot then has no `root` state.
Use a key with the scope `read:root` if the robot should show them.

### Run

```bash
systemctl enable --now sentinel-hw
```

Web UI: `http://<pi-ip>:5055` (`https://` when TLS is switched on, see below)

- **Settings file.** `config.yaml` of the working directory, otherwise the one next to the program; `python3 sentinel.py -c <file>` names another one.
- **Applying a change.** The page shows when the saved settings differ from the running ones; under systemd the button *Restart and apply* restarts the service.
- **Connection test.** The Connection tab tries the saved address, certificate, key and sign of life and says what fails.

### Web UI security

- **Login.** There is no default password: until `web_ui.username` and a password are set, nobody can log in. Store the password as a **hash**:
  `python3 hwtool.py hash-password` asks for it twice and prints the line `web_ui.password_hash: scrypt$...` for the config (no extra module; a bcrypt hash
  `$2b$...` as in Sentinel is accepted too). A readable `web_ui.password` still works for older installations, is logged as a warning and is replaced by a hash
  as soon as you change the password in the UI. A new password needs at least 10 characters. Five failed attempts from one address lock it for five minutes.
- **Secrets stay on the device.** The page never receives the API key, the token or the password hash (it shows `********`; leaving it unchanged keeps the value),
  and the exported configuration has none of them either. The configuration file is written with mode `0600`.
- **The current password** is asked for when the web user, the password or the address of Sentinel changes. A new login ends the other sessions; every session
  ends after 12 hours. The page writes only the settings it has fields for; `web_ui.host`, `web_ui.tls`, `password_hash`, `ca_bundle`, `piper_model` and
  `monitoring` are set in the file.
- **Changes are protected twice:** the cookie is `SameSite=Strict` and every change must carry the CSRF token of the page.
- **HTTPS (optional).** `python3 hwtool.py make-cert` writes a self-signed certificate next to the configuration (`tls/`); then set
  `web_ui.tls: {enabled: true, cert: ..., key: ...}`. If TLS is enabled but the files are missing, the web UI does **not** start (it never falls back to plain HTTP).
  `web_ui.host` sets the address to listen on (default `0.0.0.0`).
- **Look.** The page uses the same themes as Sentinel (auto, dark, light, midnight, terminal, sepia, contrast); the switch is in the header and is remembered in the browser.
- **Version.** `VERSION` (calendar versioning) is shown in the header and sent to Sentinel with every heartbeat, so you see which version a device runs.

---

## Incident States

| State | When | Eyes | Colour of the lights |
|---|---|---|---|
| `idle` | no finding and nobody near | without a glint | dark blue |
| `ok` | no finding | open | green |
| `infra` | a finding of infrastructure | narrowed | yellow |
| `agent` | a finding of an agent | narrowed | orange |
| `root` | a finding of root logins | angry | orange-red |
| `security` | a security finding | angry | red |
| `offline` | Sentinel does not answer | open | purple |
| `boot` | starting | open | light blue |

The worst state wins: security, root, agent, infrastructure. In quiet hours (`dnd` in the configuration) a new incident makes no sound and no vibration.
What is already there when the service starts is shown but not announced. With `behavior.calm_acknowledged: true` an acknowledged finding is shown dimmed and raises no alarm.

Which new findings make a sound (buzzer, vibration, voice) is set by `behavior.sound_min_severity` (`medium`, `high`, `critical`; empty = all); with
`dnd.critical: true` a critical one sounds also in quiet hours. With `behavior.signal_connection: true` the robot also says when Sentinel stops
answering (three polls) and when it answers again. The texts on the display and the announcements are Czech or English (`device.language`).

The overview page can show the picture of the display without walking to the device. `device.log_level: debug` (in the file) adds details to the log.

---

## Limits

- It shows findings, it cannot resolve or acknowledge them. That is done in Sentinel.
- The service runs as an ordinary user with a restricted unit (own directory, GPIO, SPI, I2C and sound devices only). The NeoPixel library drives the ring over PWM/DMA, which normally needs root: without it the log says `leds init failed` and everything else works.
- There is no package: installation and updates are from this repository (`git pull`, then restart the service).
- Whoever can hold the device can read its card, including the API key. Give the key the scope `read` only and revoke it in Sentinel when the device is lost.

---

## Testing Without Hardware

```bash
python tests/run_local.py    # simulation mode, no GPIO required
```

---

## Documentation

The documentation is built into Sentinel (book icon in the top bar, package `sentinel-docs`), page *HW Robot*.

---

## Related

- [Sentinel Commander](https://github.com/foxik0070/Sentinel-Commander) — backend server

---

## License

[PolyForm Noncommercial 1.0.0](LICENSE). You may use, study and modify the software for any noncommercial purpose (personal use, research, education, public institutions). Commercial use, including selling it or offering it as a paid service, requires written permission from the author.

Contributions are welcome as pull requests; the author decides what is merged.

Copyright © 2026 foxik0070.

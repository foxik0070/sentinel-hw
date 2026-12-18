# Change history

## 2026.12.003

- **Web UI:** the table of failed logins is bounded (1000 addresses), so it cannot grow without limit; a warning at startup when the UI listens on plain HTTP on a non-loopback address.

## 2026.12.002

From now on the device has a version (the file `VERSION`, calendar versioning like the other components); older entries are dated.

- **Security of the web UI:** the password is stored as a hash (`python3 hwtool.py hash-password`; scrypt, no extra module; a bcrypt hash is accepted too); the page no longer receives the API key, the token or the password hash and the exported configuration has none of them; the configuration file is written with mode `0600`; every change must carry the CSRF token; a new login starts a new session; the needless cross-origin header on the live data is gone; optional HTTPS (`python3 hwtool.py make-cert`, never silently replaced by plain HTTP) and `web_ui.host`.
- **Look:** the web UI and the login page use the themes of Sentinel (auto, dark, light, midnight, terminal, sepia, contrast), the colours come from CSS variables, and a switch sits in the header.
- **Version** in the header, on the login page and in the heartbeat to Sentinel.
- **Removed:** `chat_service.py` (an unused copy of the Sentinel server; 1 990 lines) and the stray `resume.sh`.
- The README states Python 3.9 or newer (the code uses nothing newer; tested on 3.10).

## 2026-12-16 — Security audit: no default API key

- `chat_service.py` (a copy that nothing imports) accepted the fixed string `CHANGE_ME` as a superadmin API key when none was configured. A missing key now disables key authentication, and a configured one is compared in constant time.

## 2026-12-14 — Web UI in Czech and English

- The web UI and the login page switch between Czech and English (button in the header, the choice is remembered). Server messages are in English; what the robot says and shows on its display is unchanged.

## 2026-12-12 — Code in English

- Code, comments and developer documentation in English.

## 2026-12-11 — License

- License changed to PolyForm Noncommercial 1.0.0 (was MIT).

## 2026-12-08 — First public version

- Physical status indicator for Sentinel on a Raspberry Pi Zero 2 W: LED ring, display, buzzer, vibration motor, touch, radar and light sensors; web UI and an optional heartbeat to Sentinel.
- When Sentinel cannot be reached the robot shows "offline" (violet) instead of green.

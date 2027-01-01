# Change history

## 2027.01.002

### Security

- Logging out ends the session on the device too: a copy of the cookie no longer works.
- With TLS, one connection that sends nothing no longer blocks the web page for everybody.

### Fixes

- The device no longer stays green when it stops getting answers: data older than three intervals plus the timeout are a
  lost connection, an answer that drips is given up, and a wrong `interval` or `timeout` no longer stops the polling.
- A display, LED or buzzer that fails at start no longer stops the program.
- Times of quiet hours without quotes (`22:00`) or without minutes work; a wrong one is logged and the default used.
- The metrics screen marks old numbers.
- Two saves of the settings at once no longer lose one of them.
- A section of the settings of a wrong type ends with a message, not a traceback.

## 2027.01.001

### Fixes

- An answer without a list of findings (another service at the address, a changed format) is a lost connection, not "no
  incidents": the device no longer lights green for it.
- An empty section in `config.yaml` (`behavior:`, `leds:` with nothing under it) no longer stops the service.
- A wrong target of the fallback monitoring (no `name`, no address, a wrong value) no longer ends the monitoring: the state
  does not freeze.

## 2026.12.008

### Improvements

- The web page shows the picture of the display on demand.
- The name of the device and the token of the sign of life can be set on the web page.
- The log level can be set (`device.log_level`). A refused or failing sign of life and failing metrics are warnings, said when
  they start instead of staying hidden.
- Colours of the web page follow the theme; the offline and boot states have their own.

## 2026.12.007

### Fixes

- `/api/logs?n=abc` and a CSRF header with non-ASCII characters are answered properly instead of error 500.
- Settings of single LEDs and the times of quiet hours are checked when saved; a wrong time no longer switches quiet hours off unnoticed.

## 2026.12.006

### Improvements

- Texts of the display and the voice in Czech or English (`device.language`).
- The web page shows that saved settings wait for a restart and restarts the service.
- A connection test names what fails: address, TLS, key, sign of life.
- Sounds from a chosen severity, critical ones in quiet hours too, and a signal for a lost and restored connection (all off by default).
- A missing or broken settings file is reported in words; it is looked for next to the program too; `-c` names another one.
- A setting written by two cards is no longer put back by the next save.
- The labels in the list of incidents on the display are readable.

### Security

- The web UI asks for the current password to change the login or the address of Sentinel; a new login ends the other
  sessions and every session ends after 12 hours.
- The web UI stores only known settings with sound values. Answers are not cached, no referrer is sent.
- A text for the voice can no longer be taken as an option of espeak; its length and the queue are limited.
- `sentinel_api.ca_bundle` for a server with its own certificate.
- The systemd unit is restricted (no new privileges, no capabilities, read-only system, only the GPIO, SPI, I2C and sound
  devices). Install the new unit with `sudo bash install.sh`.
- An ended session sends the page to the login; settings that were not loaded are never saved.

### Fixes

- Piper speaks the whole sentence and leaves no process behind.
- Without a light sensor the set brightness is used.
- After a restart the incidents already there are not announced again.
- `behavior.calm_acknowledged` (off by default): acknowledged findings are dimmed and raise no alarm.
- The fallback monitoring lists only the targets that failed, with their names.
- A flash of the LED ring is no longer overwritten by the state colours.
- A failing driver no longer ends the program; a hung one is restarted by systemd (install the new unit).
- The LED ring lights up for the states of the fallback monitoring.
- A touch during a notification stays on the list of incidents.
- Saving the sensor card keeps zeros and stores pins as numbers; configurations damaged by it are repaired when read.
- The display gets the SPI chip-select number for `cs_pin` 8 or 7.
- The application starts on Python 3.9 again.
- State and log colours work in the dark themes; every saved card is confirmed.
- An outage of Sentinel is shown as such, with the age of the data, instead of "no incidents".

### Performance

- The light sensor is read once a second, the ring is written only when it changes and at half the rate when all is calm.
- Requests of the web page are not logged one by one.
- One kept connection to Sentinel; the request whose answer nobody read is gone.
- Fonts are kept in memory and only a changed frame is sent to the display.

## 2026.12.005

### Security

- The API key and the device token are not sent on when the server answers with a redirect.
- Changing the address of Sentinel in the web UI needs the API key typed again; the device token is removed with the
  old address.

## 2026.12.004

### Security

- Log lines, findings and messages are shown in the web UI as plain text, and the pages carry a content security policy.
- The limit of failed logins holds for parallel attempts too.
- The installer keeps `config.yaml` readable by its owner only; a file open to others is reported at start.

### Changes

- Without a connection to Sentinel and without own checks the device shows "offline" instead of green.
- An empty room dims the device only when nothing is wrong.

### Improvements

- Do not disturb and the settings of the eyes take effect (after a restart of the service, as all settings).

### Fixes

- Saving the LED card no longer breaks the settings; a file damaged this way is repaired when it is read.
- The settings are replaced as a whole, a power cut during saving does not destroy them.
- A finding without a host no longer stops the device; a user name with accents can sign in.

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

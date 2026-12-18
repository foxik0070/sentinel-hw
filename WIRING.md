# Sentinel HW – Wiring diagram

---

## GPIO header Raspberry Pi Zero 2 W

```
                        +-----+-----+
                  3.3V  | 1   | 2   |  5V
          SDA I2C GPIO2 | 3   | 4   |  5V
          SCL I2C GPIO3 | 5   | 6   |  GND
                        | 7   | 8   |
                   GND  | 9   | 10  |
                        | 11  | 12  |  GPIO18 ← NeoPixel DIN (without TTS)
               GPIO27 ← | 13  | 14  |  GND
               GPIO22 ← | 15  | 16  |
                  3.3V  | 17  | 18  | → GPIO24
         SPI MOSI GPIO10| 19  | 20  |  GND
                        | 21  | 22  | → GPIO25
         SPI CLK GPIO11 | 23  | 24  |  GPIO8
                   GND  | 25  | 26  |
                        | 27  | 28  |
                        | 29  | 30  |  GND
                        | 31  | 32  |  GPIO12 ← NeoPixel DIN (with TTS!)
         PWM1   GPIO13 ←| 33  | 34  |  GND
         I2S LRC GPIO19 | 35  | 36  | → GPIO16
               GPIO26 ← | 37  | 38  |
                   GND  | 39  | 40  |  GPIO21 I2S DIN (TTS)
                        +-----+-----+

  ←  = output from the RPi       →  = input to the RPi
```

---

## ST7789 display (2.0" IPS, SPI)

```
 Display pin          RPi pin / GPIO
 ─────────────────────────────────────
 VCC        ───────   Pin  1  (3.3V)
 GND        ───────   Pin  6  (GND)
 SCL        ───────   Pin 23  (GPIO11 / SPI_CLK)
 SDA        ───────   Pin 19  (GPIO10 / SPI_MOSI)
 RES        ───────   Pin 22  (GPIO25)
 DC         ───────   Pin 18  (GPIO24)
 CS         ───────   Pin 24  (GPIO8  / SPI_CE0)
 BLK        ───────   Pin 15  (GPIO22)
```

---

## WS2812B LED ring (8× NeoPixel)

```
 WS2812B pin          RPi pin / GPIO
 ─────────────────────────────────────
 5V         ───────   Pin  2  (5V)     ⚠ MUST be 5V, not 3.3V!
 GND        ───────   Pin  6  (GND)
 DIN        ───────   Pin 12  (GPIO18)   ← without TTS
            or    ─   Pin 32  (GPIO12)   ← with TTS (GPIO18 taken by I2S)
```

> The DIN signal from the RPi (3.3V logic) is usually accepted by the WS2812B.
> For full reliability a 74AHCT125 level shifter (3.3V → 5V) can be added.

---

## KY-006 buzzer (passive)

```
 KY-006 pin           RPi pin / GPIO
 ─────────────────────────────────────
 VCC  (+)   ───────   Pin  1  (3.3V)
 GND  (-)   ───────   Pin  6  (GND)
 SIG        ───────   Pin 33  (GPIO13 / PWM1)
```

---

## Vibration motor (ERM module)

```
 Motor module         RPi pin / GPIO
 ─────────────────────────────────────
 VCC        ───────   Pin  1  (3.3V)
 GND        ───────   Pin  6  (GND)
 SIG        ───────   Pin 37  (GPIO26)
```

---

## TTP223 touch sensor (capacitive)

```
 TTP223 pin           RPi pin / GPIO
 ─────────────────────────────────────
 VCC        ───────   Pin  1  (3.3V)
 GND        ───────   Pin  6  (GND)
 SIG        ───────   Pin 36  (GPIO16)
```

> Mounting: glue it to the inside of the enclosure's top wall.
> Maximum wall thickness above the sensor: **3 mm** (PETG/PLA).

---

## RCWL-0516 motion radar

```
 RCWL-0516 pin        RPi pin / GPIO
 ─────────────────────────────────────
 VIN (3V3)  ───────   Pin  2  (5V)    ⚠ Requires 5V, not 3.3V!
 GND        ───────   Pin  6  (GND)
 OUT        ───────   Pin 13  (GPIO27)
 (CDS, CDIV unused)
```

> The radar works through PETG/PLA walls – no cut-out in the enclosure is needed.
> Recommended position: anywhere inside the enclosure, ideally behind the front wall.

---

## BH1750 light sensor (I2C)

```
 BH1750 pin           RPi pin / GPIO
 ─────────────────────────────────────
 VCC        ───────   Pin  1  (3.3V)
 GND        ───────   Pin  6  (GND)
 SDA        ───────   Pin  3  (GPIO2  / I2C_SDA)
 SCL        ───────   Pin  5  (GPIO3  / I2C_SCL)
 ADDR       ───────   GND     → I2C address 0x23
```

> Mounting: behind a 3 mm hole in the front wall of the enclosure (centre).

---

## TTS – MAX98357A I2S DAC + amplifier (optional)

**Prerequisite:** move the NeoPixel from GPIO18 (Pin 12) to GPIO12 (Pin 32)!
In `config.yaml` uncomment `pin: 12` and comment out `pin: 18` in the `leds` section.

```
 MAX98357A pin        RPi pin / GPIO
 ─────────────────────────────────────
 VIN        ───────   Pin  1  (3.3V)
 GND        ───────   Pin  6  (GND)
 BCLK       ───────   Pin 12  (GPIO18 / I2S_CLK)
 LRC        ───────   Pin 35  (GPIO19 / I2S_LRCLK)
 DIN        ───────   Pin 40  (GPIO21 / I2S_DOUT)
 SD         ───────   Pin  1  (3.3V)   ← always on (mono L+R)

 MAX98357A → Speaker
 OUT+       ───────   Speaker (+)
 OUT−       ───────   Speaker (−)
```

Speaker: **4Ω / 2–3W / 40–50 mm diameter**

### Enabling I2S in the OS

Add to `/boot/firmware/config.txt` (Bookworm) or `/boot/config.txt`:

```
dtparam=i2s=on
dtoverlay=hifiberry-dac
```

Reboot. Test:
```bash
speaker-test -c 2 -t wav
```

---

## Overview of all pins

```
 Pin  BCM     Function        Component
 ─────────────────────────────────────────────
  1   3.3V                    VCC: Display, TTP223, BH1750, Buzzer, Motor
  2   5V                      VCC: WS2812B, RCWL-0516
  3   GPIO2   I2C SDA         BH1750 SDA
  5   GPIO3   I2C SCL         BH1750 SCL
  6   GND                     Common ground
 12   GPIO18  PWM0/I2S_BCLK   WS2812B DIN (without TTS) | I2S BCLK (with TTS)
 13   GPIO27                  RCWL-0516 OUT
 15   GPIO22                  Display BLK (backlight)
 18   GPIO24                  Display DC
 19   GPIO10  SPI MOSI        Display SDA
 22   GPIO25                  Display RES
 23   GPIO11  SPI CLK         Display SCL
 24   GPIO8   SPI CE0         Display CS
 32   GPIO12  PWM0            WS2812B DIN (only with TTS)
 33   GPIO13  PWM1            Buzzer SIG
 35   GPIO19  I2S LRCLK       MAX98357A LRC (only with TTS)
 36   GPIO16                  TTP223 SIG
 37   GPIO26                  Motor SIG
 40   GPIO21  I2S DOUT        MAX98357A DIN (only with TTS)
```

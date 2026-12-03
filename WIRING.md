# Sentinel HW – Schéma zapojení

---

## GPIO header Raspberry Pi Zero 2 W

```
                        +-----+-----+
                  3.3V  | 1   | 2   |  5V
          SDA I2C GPIO2 | 3   | 4   |  5V
          SCL I2C GPIO3 | 5   | 6   |  GND
                        | 7   | 8   |
                   GND  | 9   | 10  |
                        | 11  | 12  |  GPIO18 ← NeoPixel DIN (bez TTS)
               GPIO27 ← | 13  | 14  |  GND
               GPIO22 ← | 15  | 16  |
                  3.3V  | 17  | 18  | → GPIO24
         SPI MOSI GPIO10| 19  | 20  |  GND
                        | 21  | 22  | → GPIO25
         SPI CLK GPIO11 | 23  | 24  |  GPIO8
                   GND  | 25  | 26  |
                        | 27  | 28  |
                        | 29  | 30  |  GND
                        | 31  | 32  |  GPIO12 ← NeoPixel DIN (s TTS!)
         PWM1   GPIO13 ←| 33  | 34  |  GND
         I2S LRC GPIO19 | 35  | 36  | → GPIO16
               GPIO26 ← | 37  | 38  |
                   GND  | 39  | 40  |  GPIO21 I2S DIN (TTS)
                        +-----+-----+

  ←  = výstup z RPi       →  = vstup do RPi
```

---

## Displej ST7789 (2.0" IPS, SPI)

```
 Displej pin          RPi pin / GPIO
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

## LED kruh WS2812B (8× NeoPixel)

```
 WS2812B pin          RPi pin / GPIO
 ─────────────────────────────────────
 5V         ───────   Pin  2  (5V)     ⚠ NUTNĚ 5V, ne 3.3V!
 GND        ───────   Pin  6  (GND)
 DIN        ───────   Pin 12  (GPIO18)   ← bez TTS
            nebo  ─   Pin 32  (GPIO12)   ← s TTS (GPIO18 obsazen I2S)
```

> Signál DIN z RPi (3.3V logika) obvykle WS2812B přijme.
> Pro plnou spolehlivost lze vložit 74AHCT125 level-shifter (3.3V → 5V).

---

## Bzučák KY-006 (pasivní)

```
 KY-006 pin           RPi pin / GPIO
 ─────────────────────────────────────
 VCC  (+)   ───────   Pin  1  (3.3V)
 GND  (-)   ───────   Pin  6  (GND)
 SIG        ───────   Pin 33  (GPIO13 / PWM1)
```

---

## Vibrační motorek (modul s ERM)

```
 Motor modul          RPi pin / GPIO
 ─────────────────────────────────────
 VCC        ───────   Pin  1  (3.3V)
 GND        ───────   Pin  6  (GND)
 SIG        ───────   Pin 37  (GPIO26)
```

---

## Dotykový senzor TTP223 (kapacitní)

```
 TTP223 pin           RPi pin / GPIO
 ─────────────────────────────────────
 VCC        ───────   Pin  1  (3.3V)
 GND        ───────   Pin  6  (GND)
 SIG        ───────   Pin 36  (GPIO16)
```

> Montáž: přilepit z vnitřní strany horní stěny krabičky.
> Maximální tloušťka stěny nad senzorem: **3 mm** (PETG/PLA).

---

## Radar pohybu RCWL-0516

```
 RCWL-0516 pin        RPi pin / GPIO
 ─────────────────────────────────────
 VIN (3V3)  ───────   Pin  2  (5V)    ⚠ Vyžaduje 5V, ne 3.3V!
 GND        ───────   Pin  6  (GND)
 OUT        ───────   Pin 13  (GPIO27)
 (CDS, CDIV nevyužity)
```

> Radar funguje skrz PETG/PLA stěny – žádný výřez v krabičce není potřeba.
> Doporučená pozice: kdekoli uvnitř krabičky, ideálně za přední stěnou.

---

## Světelný senzor BH1750 (I2C)

```
 BH1750 pin           RPi pin / GPIO
 ─────────────────────────────────────
 VCC        ───────   Pin  1  (3.3V)
 GND        ───────   Pin  6  (GND)
 SDA        ───────   Pin  3  (GPIO2  / I2C_SDA)
 SCL        ───────   Pin  5  (GPIO3  / I2C_SCL)
 ADDR       ───────   GND     → I2C adresa 0x23
```

> Montáž: za 3mm otvorem v přední stěně krabičky (střed).

---

## TTS – MAX98357A I2S DAC+zesilovač (volitelné)

**Podmínka:** přesuň NeoPixel z GPIO18 (Pin 12) na GPIO12 (Pin 32)!
V `config.yaml` odkomentuj `pin: 12` a zakomentuj `pin: 18` v sekci `leds`.

```
 MAX98357A pin        RPi pin / GPIO
 ─────────────────────────────────────
 VIN        ───────   Pin  1  (3.3V)
 GND        ───────   Pin  6  (GND)
 BCLK       ───────   Pin 12  (GPIO18 / I2S_CLK)
 LRC        ───────   Pin 35  (GPIO19 / I2S_LRCLK)
 DIN        ───────   Pin 40  (GPIO21 / I2S_DOUT)
 SD         ───────   Pin  1  (3.3V)   ← trvale zapnuto (mono L+R)

 MAX98357A → Reproduktor
 OUT+       ───────   Reproduktor (+)
 OUT−       ───────   Reproduktor (−)
```

Reproduktor: **4Ω / 2–3W / průměr 40–50 mm**

### Aktivace I2S v OS

Přidej do `/boot/firmware/config.txt` (Bookworm) nebo `/boot/config.txt`:

```
dtparam=i2s=on
dtoverlay=hifiberry-dac
```

Restartuj. Test:
```bash
speaker-test -c 2 -t wav
```

---

## Přehled všech pinů

```
 Pin  BCM     Funkce          Komponenta
 ─────────────────────────────────────────────
  1   3.3V                    VCC: Displej, TTP223, BH1750, Bzučák, Motor
  2   5V                      VCC: WS2812B, RCWL-0516
  3   GPIO2   I2C SDA         BH1750 SDA
  5   GPIO3   I2C SCL         BH1750 SCL
  6   GND                     Společná zem
 12   GPIO18  PWM0/I2S_BCLK   WS2812B DIN (bez TTS) | I2S BCLK (s TTS)
 13   GPIO27                  RCWL-0516 OUT
 15   GPIO22                  Displej BLK (podsvícení)
 18   GPIO24                  Displej DC
 19   GPIO10  SPI MOSI        Displej SDA
 22   GPIO25                  Displej RES
 23   GPIO11  SPI CLK         Displej SCL
 24   GPIO8   SPI CE0         Displej CS
 32   GPIO12  PWM0            WS2812B DIN (pouze s TTS)
 33   GPIO13  PWM1            Bzučák SIG
 35   GPIO19  I2S LRCLK       MAX98357A LRC (pouze s TTS)
 36   GPIO16                  TTP223 SIG
 37   GPIO26                  Motor SIG
 40   GPIO21  I2S DOUT        MAX98357A DIN (pouze s TTS)
```

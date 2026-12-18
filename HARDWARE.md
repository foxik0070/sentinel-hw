# Sentinel – HW

This document contains the complete hardware and software design of the physical Sentinel monitoring robot. The robot provides physical feedback on the state of the server cluster.

## Hardware bill of materials
- Microcomputer:
  - Raspberry Pi Zero 2 W
  - MicroSD card
  - 5V/2.5A power supply
- Display:
  - Colour IPS display 2.0" 320x240 px, ST7789 controller, SPI interface (version with a broken-out CS pin)
- Light:
  - Smart RGB LED ring (8x WS2812B NeoPixel)
- Sound:
  - Passive buzzer module (KY-006)
- Haptics:
  - Vibration motor module
- Inputs:
  - Capacitive touch sensor (TTP223)
  - Microwave motion radar (RCWL-0516)
  - I2C light intensity sensor (BH1750)

## Pin wiring (Pinout)
All components are connected directly to the GPIO pins of the Raspberry Pi Zero 2 W.

### Power
- 5V (Pin 2 / 4)
  - LED ring (WS2812B)
  - Radar (RCWL-0516)
- 3.3V (Pin 1 / 17)
  - Display (VCC)
  - Touch sensor (TTP223)
  - Light sensor (BH1750)
  - Buzzer
  - Motor
- GND (Pins 6, 9, 14, 20...)
  - Common ground for all modules

### Data and control pins
- Display (SPI):
  - SCL -> GPIO 11 (Pin 23)
  - SDA -> GPIO 10 (Pin 19)
  - CS  -> GPIO 8 (Pin 24)
  - RES -> GPIO 25 (Pin 22)
  - DC  -> GPIO 24 (Pin 18)
  - BLK -> GPIO 22 (Pin 15)
- Light sensor (I2C):
  - SDA -> GPIO 2 (Pin 3)
  - SCL -> GPIO 3 (Pin 5)
- Actuators (Outputs):
  - LED ring (DIN) -> GPIO 18 / PWM0 (Pin 12)
  - Buzzer (SIG) -> GPIO 13 / PWM1 (Pin 33)
- Motor (SIG) -> GPIO 26 (Pin 37)
  - Sensors (Inputs):
  - Touch TTP223 (SIG) -> GPIO 16 (Pin 36)
  - Radar RCWL (OUT) -> GPIO 27 (Pin 13)

## 3D model design (Enclosure)
The enclosure is designed as a vertical watchtower with these key elements:
- Display orientation
Landscape (320x240), which allows drawing wide eyes.
- Crown (Top wall)
 The TTP223 sensor is glued on the inside. The top wall must not be thicker than 3 mm so the capacitive sensor works through the plastic (reacts to stroking/tapping).
- Front panel:
  - Upper part
Cut-out for the 2.0" display.
  - Middle part
Small 3 mm hole for the BH1750 light sensor.
  - Lower part
Horizontal slot printed from a 0.4 mm layer of white/transparent filament. It acts as a diffuser for the LED ring hidden behind it.
- Interior
The RCWL-0516 radar can be placed anywhere inside; its waves pass through ordinary PETG filament.
- Cooling
The back wall must have ribbing to dissipate heat from the RPi.

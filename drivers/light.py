import smbus2

_ADDR = 0x23
_CONT_HIGH_RES = 0x10  # continuous measurement, 1 lux resolution


class LightSensor:
    def __init__(self, cfg):
        self._bus = smbus2.SMBus(cfg.get('i2c_bus', 1))
        self._bus.write_byte(_ADDR, _CONT_HIGH_RES)

    def read_lux(self) -> float:
        data = self._bus.read_i2c_block_data(_ADDR, _CONT_HIGH_RES, 2)
        return (data[0] << 8 | data[1]) / 1.2

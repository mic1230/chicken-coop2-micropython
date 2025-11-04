# sensor.py
import time
from machine import I2C

SHT3X_I2C_ADDR   = 0x44
SHT3X_CMD_MEASURE = b'\x24\x0B'

class SHT3x:
    def __init__(self, i2c, addr=SHT3X_I2C_ADDR):
        self.i2c = i2c
        self.addr = addr

    def read_temperature_humidity(self):
        self.i2c.writeto(self.addr, SHT3X_CMD_MEASURE)
        time.sleep_ms(15)
        raw_data = self.i2c.readfrom(self.addr, 6)
        raw_temp = (raw_data[0] << 8) | raw_data[1]
        raw_hum  = (raw_data[3] << 8) | raw_data[4]
        temp_c   = -45 + (175 * (raw_temp / 65535))
        humidity = 100 * (raw_hum / 65535)
        return temp_c, humidity

def get_sensor_readings():
    try:
        from machine import Pin, I2C  # can also do this at the top of file
        i2c = I2C(0, scl=Pin(23), sda=Pin(22), freq=100000)
        sensor = SHT3x(i2c)
        temperature, humidity = sensor.read_temperature_humidity()
        return temperature, humidity
    except Exception as e:
        print("Error reading/publishing SHT3x data:", e)


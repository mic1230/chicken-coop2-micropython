from machine import deepsleep, Pin, WDT, ADC, I2C
import time
import network
import esp32
import machine
from onewire import OneWire
from ds18x20 import DS18X20
from umqtt.simple import MQTTClient
import ubinascii

################################################################################
# Hardware Setup
################################################################################

# Relay pins for door control
relay1 = Pin(19, Pin.OUT)  # Controls open
relay1.on()  # Relays are active low; on = off
relay2 = Pin(17, Pin.OUT)  # Controls close
relay2.on()

# Watchdog timer (100 seconds)
wdt = WDT(timeout=100_000)

# Default deep sleep time (20 seconds)
sleep_time_ms = 20_000

# Dallas DS18B20 temperature sensors on pin 20
ow = OneWire(Pin(20))
ds = DS18X20(ow)
battery_temp_addr = ubinascii.unhexlify('28a5355704e13c93')
greenhouse_temp_addr = ubinascii.unhexlify('2866115704e13cb2')

# Battery voltage ADC on pin 1 (ADC1)
adc = ADC(Pin(1))
adc.atten(ADC.ATTN_11DB)  # Full range: 3.3V

################################################################################
# Door Logic
################################################################################

def set_door_position(pos):
    """Save door position to file."""
    try:
        with open("door.txt", "w") as f:
            f.write(pos)
    except Exception as e:
        print("Error writing door position:", e)
        mqtt_send(f"Error writing door position: {e}", "homebridge/from/set/log")

def get_door_position():
    """Read door position from file, default to 'closed'."""
    try:
        with open("door.txt", "r") as f:
            state = f.readline().strip()
        return state if state in ['opened', 'closed'] else 'closed'
    except OSError:
        return 'closed'

def open_door():
    """Open the door if closed."""
    current = get_door_position()
    if current == 'closed':
        relay1.off()
        time.sleep(50)  # Time to fully open
        relay1.on()
        set_door_position('opened')
        print("Door opened")
        mqtt_send("ON", "homebridge/from/set/garage/door")
        mqtt_send("Door opened", "homebridge/from/set/log")
        return 'opened'
    else:
        print("Door already open")
        mqtt_send("ON", "homebridge/from/set/garage/door")
        return current

def close_door():
    """Close the door if open."""
    current = get_door_position()
    if current == 'opened':
        relay2.off()
        time.sleep(50)  # Time to fully close
        relay2.on()
        set_door_position('closed')
        print("Door closed")
        mqtt_send("OFF", "homebridge/from/set/garage/door")
        mqtt_send("Door closed", "homebridge/from/set/log")
        return 'closed'
    else:
        print("Door already closed")
        mqtt_send("OFF", "homebridge/from/set/garage/door")
        return current

################################################################################
# Sensor Readings
################################################################################

def get_sensor_readings():
    """Read temperature and battery voltage."""
    try:
        # Read temperatures
        ds.convert_temp()
        time.sleep_ms(750)  # Wait for conversion
        battery_temp = ds.read_temp(battery_temp_addr)
        greenhouse_temp = ds.read_temp(greenhouse_temp_addr)
    except Exception as e:
        print("Error reading temperature sensors:", e)
        mqtt_send(f"Error reading temperature sensors: {e}", "homebridge/from/set/log")
        battery_temp = greenhouse_temp = None

    try:
        # Read battery voltage
        adc_val = adc.read()
        # Convert ADC (0-4095) to voltage (0-3.3V), adjust for voltage divider
        # Divider: 10k/(10k+2k) = 0.8333, so Vbat = Vadc / 0.8333
        voltage = (adc_val / 4095.0) * 3.3 / 0.8333
    except Exception as e:
        print("Error reading battery voltage:", e)
        mqtt_send(f"Error reading battery voltage: {e}", "homebridge/from/set/log")
        voltage = None

    return battery_temp, greenhouse_temp, voltage

################################################################################
# Wi-Fi and MQTT Setup
################################################################################

def wifi_connect():
    """Connect to the strongest available Wi-Fi network with internet access."""
    import socket

    WIFI_NETWORKS = [
        {"ssid": "RPMOLDOVA_EXT", "password": "Mi22021987"},
        {"ssid": "Mircea's Wi-Fi Network", "password": "Mi22021987"}
    ]
    PING_ADDRESS = "8.8.8.8"
    MAX_RETRIES = 3
    SLEEP_TIME = 1000 * 60 * 60

    def check_internet():
        try:
            s = socket.socket()
            s.settimeout(5)
            s.connect((PING_ADDRESS, 53))
            s.close()
            return True
        except Exception as e:
            print(f"Internet check failed: {e}")
            mqtt_send(f"Internet check failed: {e}", "homebridge/from/set/log")
            return False

    station = network.WLAN(network.STA_IF)
    station.active(True)
    station.config(txpower=8)
    print("WiFi TX power set to:", station.config('txpower'), "dBm")

    print("Scanning for Wi-Fi networks...")
    available_networks = []
    try:
        networks = station.scan()
        for net in networks:
            ssid = net[0].decode()
            rssi = net[3]
            for wifi in WIFI_NETWORKS:
                if ssid == wifi["ssid"]:
                    available_networks.append({"ssid": ssid, "rssi": rssi, "password": wifi["password"]})
    except Exception as e:
        print(f"Wi-Fi scan failed: {e}")
        mqtt_send(f"Wi-Fi scan failed: {e}", "homebridge/from/set/log")
        station.active(False)
        return False

    if not available_networks:
        print("No configured Wi-Fi networks found.")
        mqtt_send("No configured Wi-Fi networks found", "homebridge/from/set/log")
        station.active(False)
        return False

    available_networks.sort(key=lambda x: x["rssi"], reverse=True)
    print(f"Available networks: {[net['ssid'] + ' (' + str(net['rssi']) + ' dBm)' for net in available_networks]}")

    for attempt in range(MAX_RETRIES):
        primary_net = available_networks[0]
        print(f"Attempt {attempt + 1}/{MAX_RETRIES}: Connecting to {primary_net['ssid']}...")
        station.connect(primary_net["ssid"], primary_net["password"])
        for _ in range(10):
            if station.isconnected():
                print(f"Connected to {primary_net['ssid']}")
                if check_internet():
                    print("Internet connection confirmed.")
                    return True
                else:
                    print("No internet access. Disconnecting...")
                    station.disconnect()
                    break
            time.sleep(5)
        if not station.isconnected():
            print(f"Failed to connect to {primary_net['ssid']}.")

    print(f"All connection attempts failed. Deep sleeping for {SLEEP_TIME / 1000 / 3600:.1f} hours...")
    mqtt_send(f"All connection attempts failed. Deep sleeping", "homebridge/from/set/log")
    station.active(False)
    machine.deepsleep(SLEEP_TIME)
    return False

def mqtt_send(message, topic, qos=1, retain=True):
    """Publish a message to an MQTT topic."""
    MQTT_BROKER = "10.0.1.142"
    MQTT_PORT = 1883
    MQTT_CLIENTID = "greenhouse_client"
    MQTT_USER = "mic1230"
    MQTT_PASSWORD = "22021987"

    try:
        client = MQTTClient(MQTT_CLIENTID, MQTT_BROKER, port=MQTT_PORT,
                            user=MQTT_USER, password=MQTT_PASSWORD)
        client.connect()
        client.publish(topic, str(message), qos, retain)
        client.disconnect()
    except Exception as e:
        print(f"Error during MQTT send to {topic}: {e}")
        # Avoid recursive MQTT send in case of error
        try:
            client = MQTTClient(MQTT_CLIENTID, MQTT_BROKER, port=MQTT_PORT,
                                user=MQTT_USER, password=MQTT_PASSWORD)
            client.connect()
            client.publish("homebridge/from/set/log", f"Error during MQTT send to {topic}: {e}", 1, True)
            client.disconnect()
        except:
            pass

################################################################################
# Boot Process
################################################################################

# Connect to Wi-Fi
wifi_connect()

# MQTT configuration for Homebridge
MQTT_BROKER = "10.0.1.142"
MQTT_PORT = 1883
MQTT_CLIENT_ID = "greenhouse_client"
MQTT_USER = "mic1230"
MQTT_PASSWORD = "22021987"
MQTT_SUB_TOPIC = "homebridge/to/set/garage/door"

received_message = None

def mqtt_callback(topic, msg):
    """Handle incoming MQTT messages."""
    global received_message
    topic_str = topic.decode()
    msg_str = msg.decode()
    print(f"Received message from {topic_str}: {msg_str}")
    if topic_str == MQTT_SUB_TOPIC:
        received_message = msg_str
        print(f"Command received: {received_message}")

# Initialize MQTT client
client = MQTTClient(
    client_id=MQTT_CLIENT_ID,
    server=MQTT_BROKER,
    user=MQTT_USER,
    password=MQTT_PASSWORD,
    port=MQTT_PORT
)

client.set_callback(mqtt_callback)
try:
    client.connect()
    print("Connected to MQTT broker")
    client.subscribe(MQTT_SUB_TOPIC, 1)
    print(f"Subscribed to {MQTT_SUB_TOPIC}")
    mqtt_send(f"Subscribed to {MQTT_SUB_TOPIC}", "homebridge/from/set/log")
except Exception as e:
    print("Error connecting/subscribing to MQTT:", e)
    mqtt_send(f"Error connecting/subscribing to MQTT: {e}", "homebridge/from/set/log")

# Publish initial door state
current_state = get_door_position()
mqtt_send("ON" if current_state == "opened" else "OFF", "homebridge/from/set/garage/door")

# Read and publish sensor data
battery_temp, greenhouse_temp, voltage = get_sensor_readings()
if battery_temp is not None:
    mqtt_send(round(battery_temp, 2), "homebridge/from/set/temperature/battery")
if greenhouse_temp is not None:
    mqtt_send(round(greenhouse_temp, 2), "homebridge/from/set/temperature/greenhouse")
if voltage is not None:
    mqtt_send(round(voltage, 2), "homebridge/from/set/battery/voltage")

# Check for commands (wait up to 5 seconds)
max_attempts = 5
while max_attempts > 0:
    try:
        client.check_msg()
    except Exception as e:
        print("Error checking MQTT messages:", e)
        mqtt_send(f"Error checking MQTT messages: {e}", "homebridge/from/set/log")
    if received_message is not None:
        break
    time.sleep(1)
    max_attempts -= 1

# Handle received command
if received_message:
    target_state = "opened" if received_message == "ON" else "closed"
    current_state = get_door_position()
    if target_state == current_state:
        print(f"No action needed. Door already {current_state}")
        mqtt_send(f"No action needed. Door already {current_state}", "homebridge/from/set/log")
    else:
        print(f"Executing command: {received_message}")
        mqtt_send(f"Executing command: {received_message}", "homebridge/from/set/log")
        if received_message == "ON":
            open_door()
        elif received_message == "OFF":
            close_door()
else:
    print("No command received")
    mqtt_send("No command received", "homebridge/from/set/log")

# Clean up and go to deep sleep
print(f"Going to sleep for {sleep_time_ms} ms")
mqtt_send(f"Going to sleep for {sleep_time_ms} ms", "homebridge/from/set/log")
try:
    client.disconnect()
except:
    pass

time.sleep(0.1)
if sleep_time_ms > 0:
    deepsleep(sleep_time_ms)

wdt.feed()  # In case deep sleep is disabled
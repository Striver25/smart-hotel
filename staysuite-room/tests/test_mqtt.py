"""End to end over a real MQTT broker (runs when Mosquitto is installed): a stand-in for Zigbee2MQTT publishes
its device list and states; StaySuite Room must find the devices and send commands back on the /set topics."""
import json
import shutil
import socket
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from staysuite_room.bus import SIM_ROOM
from staysuite_room.config import Settings
from staysuite_room.main import create_app
from tests.conftest import H, STAFF, SECRET, event, send

MOSQUITTO = shutil.which("mosquitto") or ("/usr/sbin/mosquitto" if shutil.os.path.exists("/usr/sbin/mosquitto") else None)
pytestmark = pytest.mark.skipif(not MOSQUITTO, reason="Mosquitto not installed")


def wait(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def broker(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    conf = tmp_path / "m.conf"
    conf.write_text(f"listener {port} 127.0.0.1\nallow_anonymous true\n")
    p = subprocess.Popen([MOSQUITTO, "-c", str(conf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert wait(lambda: socket.socket().connect_ex(("127.0.0.1", port)) == 0)
    yield port
    p.terminate()
    p.wait()


def test_real_mqtt_round_trip(tmp_path, broker):
    import paho.mqtt.client as mqtt
    z2m = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="fake-z2m")
    got = []
    z2m.on_message = lambda c, u, m: got.append((m.topic, json.loads(m.payload)))
    z2m.connect("127.0.0.1", broker)
    z2m.subscribe("zigbee2mqtt/+/+/+/set")
    z2m.loop_start()
    listing = [{"friendly_name": f"room/201/{slug}", "definition": {"vendor": "Tuya", "model": model, "exposes": ex}}
               for slug, model, ex, _ in SIM_ROOM]
    # Zigbee2MQTT keeps its device list as a retained message
    z2m.publish("zigbee2mqtt/bridge/devices", json.dumps(listing), qos=1, retain=True).wait_for_publish()

    s = Settings(bus="mqtt", mqtt_host="127.0.0.1", mqtt_port=broker, webhook_secret=SECRET,
                 staff_api_key=STAFF, db_path=str(tmp_path / "room.db"))
    app = create_app(s, background=False)
    with TestClient(app) as c:
        assert wait(lambda: len(app.state.svc.devices("201")) == 8)
        assert wait(lambda: c.get("/health").json()["connected"])
        z2m.publish("zigbee2mqtt/room/201/ac", json.dumps({"system_mode": "off", "local_temperature": 29.5}))
        assert wait(lambda: c.get("/api/rooms", headers=H).json()[0]["temperature"] == 29.5)

        send(c, event("m1", "reservation.checked_in", res="R2001", room="201"))
        assert wait(lambda: ("zigbee2mqtt/room/201/ac/set",
                             {"system_mode": "cool", "occupied_cooling_setpoint": 24}) in got)
        assert ("zigbee2mqtt/room/201/curtain/set", {"state": "OPEN"}) in got
        assert ("zigbee2mqtt/room/201/bedside/set", {"state_l2": "ON"}) in got
    z2m.loop_stop()
    z2m.disconnect()

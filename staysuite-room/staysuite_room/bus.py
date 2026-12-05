"""Connection to the devices.

MqttBus   Zigbee2MQTT through an MQTT broker (Mosquitto on the StaySuite server).
SimBus    A built-in stand-in for Zigbee2MQTT with simulated rooms, so the whole system can be tested and
          demonstrated before any hardware is installed. It speaks exactly the same topics and messages.

Both deliver every Zigbee2MQTT message to one handler: handler(topic, payload) with payload parsed from JSON.
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Callable

log = logging.getLogger("staysuite.room.bus")
Handler = Callable[[str, object], None]


class Bus:
    connected = False

    def __init__(self, base: str):
        self.base = base
        self.handler: Handler = lambda t, p: None

    def start(self, handler: Handler) -> None:
        self.handler = handler

    def stop(self) -> None:
        pass

    def publish(self, topic: str, payload: dict) -> None:
        raise NotImplementedError

    def set_device(self, friendly: str, payload: dict) -> None:
        self.publish(f"{self.base}/{friendly}/set", payload)

    def refresh(self) -> None:
        """Ask Zigbee2MQTT for its device list again (after an installer renames devices)."""


class OffBus(Bus):
    def publish(self, topic, payload):
        log.info("no device bus; dropped %s", topic)


class MqttBus(Bus):
    def __init__(self, base: str, host: str, port: int, user: str = "", password: str = ""):
        super().__init__(base)
        import paho.mqtt.client as mqtt          # only needed with real hardware
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="staysuite-room")
        if user:
            self.client.username_pw_set(user, password)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.host, self.port = host, port

    def start(self, handler):
        super().start(handler)
        self.client.connect_async(self.host, self.port, keepalive=30)
        self.client.loop_start()                 # reconnects by itself

    def stop(self):
        self.client.loop_stop()
        self.client.disconnect()

    def _on_connect(self, client, userdata, flags, reason, props=None):
        self.connected = not reason.is_failure
        if self.connected:
            client.subscribe(f"{self.base}/#")
            log.info("connected to MQTT %s:%s", self.host, self.port)
        else:
            log.error("MQTT connection refused: %s", reason)

    def _on_disconnect(self, client, userdata, flags, reason, props=None):
        self.connected = False
        log.warning("MQTT disconnected: %s", reason)

    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload) if msg.payload else None
        except ValueError:
            payload = msg.payload.decode(errors="replace")
        try:
            self.handler(msg.topic, payload)
        except Exception:
            log.exception("handling %s failed", msg.topic)

    def publish(self, topic, payload):
        self.client.publish(topic, json.dumps(payload), qos=1)

    def refresh(self):
        self.publish(f"{self.base}/bridge/request/devices", {})


# --- simulator ---------------------------------------------------------------------------------------------
def _light(dimmable: bool = True) -> dict:
    feats = [{"name": "state", "property": "state", "type": "binary"}]
    if dimmable:
        feats.append({"name": "brightness", "property": "brightness", "type": "numeric", "value_max": 254})
    return {"type": "light", "features": feats}


SIM_ROOM = [
    # (device name, vendor/model, exposes, starting state)
    ("ceiling-light", "Tuya TS0501B", [_light()], {"state": "OFF", "brightness": 0}),
    ("bedside", "Tuya TS0012", [
        {"type": "switch", "endpoint": "l1", "features": [{"name": "state", "property": "state_l1"}]},
        {"type": "switch", "endpoint": "l2", "features": [{"name": "state", "property": "state_l2"}]}],
     {"state_l1": "OFF", "state_l2": "OFF"}),
    ("curtain", "Tuya TS0601_cover", [{"type": "cover", "features": [
        {"name": "state", "property": "state"}, {"name": "position", "property": "position"}]}], {"position": 0}),
    ("ac", "Tuya TS0601_fan_coil", [{"type": "climate", "features": [
        {"name": "system_mode", "property": "system_mode", "values": ["off", "cool", "fan_only"]},
        {"name": "occupied_cooling_setpoint", "property": "occupied_cooling_setpoint", "value_min": 16,
         "value_max": 30},
        {"name": "local_temperature", "property": "local_temperature"}]}],
     {"system_mode": "off", "occupied_cooling_setpoint": 26, "local_temperature": 30}),
    ("balcony-door", "Tuya TS0203", [{"type": "binary", "property": "contact"},
                                     {"type": "numeric", "property": "battery"}], {"contact": True, "battery": 87}),
    ("card", "Generic dry-contact input", [{"type": "binary", "property": "contact"}], {"contact": True}),
    ("presence", "Tuya ZY-M100", [{"type": "binary", "property": "occupancy"}], {"occupancy": False}),
]


class SimBus(Bus):
    """Simulated Zigbee2MQTT. Rooms come from RM_SIM_ROOMS; each gets the devices in SIM_ROOM."""

    connected = True

    def __init__(self, base: str, rooms: list[str]):
        super().__init__(base)
        self.lock = threading.RLock()
        self.devices: dict[str, dict] = {}       # friendly -> {"definition":..., "state":...}
        for room in rooms:
            self._add(room)
        self.sent: list[tuple[str, dict]] = []   # every command, for tests

    def _add(self, room: str) -> None:
        for slug, model, exposes, state in SIM_ROOM:
            vendor, _, mod = model.partition(" ")
            self.devices[f"room/{room}/{slug}"] = {
                "definition": {"vendor": vendor, "model": mod or model, "exposes": exposes}, "state": dict(state)}

    def add_room(self, room: str) -> None:
        """Simulate an installer adding a room's devices in Zigbee2MQTT."""
        self._add(room)
        self.refresh()
        for slug, *_ in SIM_ROOM:
            self._emit(f"room/{room}/{slug}")

    def start(self, handler):
        super().start(handler)
        self.refresh()
        for friendly, d in list(self.devices.items()):
            self._emit(friendly)
            self.handler(f"{self.base}/{friendly}/availability", {"state": "online"})

    def refresh(self):
        listing = [{"friendly_name": f, "type": "Router", "supported": True, "definition": d["definition"]}
                   for f, d in self.devices.items()]
        self.handler(f"{self.base}/bridge/devices", listing)

    def _emit(self, friendly: str) -> None:
        self.handler(f"{self.base}/{friendly}", dict(self.devices[friendly]["state"]))

    def publish(self, topic, payload):
        with self.lock:
            self.sent.append((topic, payload))
            prefix = f"{self.base}/"
            if not (topic.startswith(prefix) and topic.endswith("/set")):
                return
            friendly = topic[len(prefix):-4]
            d = self.devices.get(friendly)
            if not d:
                return
            st = d["state"]
            for k, v in payload.items():
                if k == "state" and "position" in st and v in ("OPEN", "CLOSE", "STOP"):
                    if v != "STOP":
                        st["position"] = 100 if v == "OPEN" else 0
                elif k == "ir_code_to_send":
                    st["last_ir_code"] = v
                else:
                    st[k] = v
            self._emit(friendly)

    def trigger(self, friendly: str, payload: dict) -> None:
        """A sensor changes: card in/out, door open/closed, someone seen."""
        with self.lock:
            self.devices[friendly]["state"].update(payload)
            self._emit(friendly)

    def go_offline(self, friendly: str) -> None:
        self.handler(f"{self.base}/{friendly}/availability", {"state": "offline"})

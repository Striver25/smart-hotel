"""Room devices: found from Zigbee2MQTT's device list, and turned into commands it understands.

Naming rule for installers: in Zigbee2MQTT give every device the friendly name
    room/<room number>/<device name>        e.g. room/101/ceiling-light, room/101/curtain, room/101/card
StaySuite Room picks the device up by itself and works out what it is from what the device can do:

    light     dimmable or on/off light            curtain   curtain or blind motor
    switch    relay / wall switch (shown as light) climate  AC controller or fan-coil thermostat
    ir_ac     IR blaster for a split AC (needs its codes learned once, see docs/SMART-ROOM.md)
    door      balcony door / window contact       card      key-card holder at the room door
    presence  motion or mmWave presence sensor

Multi-gang wall switches become one device per button: "Ceiling light 1", "Ceiling light 2".
"""
from __future__ import annotations

from dataclasses import dataclass, field

GUEST_KINDS = ("light", "switch", "curtain", "climate", "ir_ac")     # what guests may control
SENSOR_KINDS = ("door", "card", "presence")
SETPOINT_PROPS = ("occupied_cooling_setpoint", "current_heating_setpoint", "occupied_heating_setpoint")


@dataclass
class Found:
    topic: str              # unique key: friendly name, plus "#l1" for a gang of a multi-gang switch
    room: str
    name: str
    kind: str
    model: str = ""
    meta: dict = field(default_factory=dict)


def pretty(slug: str) -> str:
    s = slug.replace("-", " ").replace("_", " ").strip()
    return s[:1].upper() + s[1:] if s else "Device"


def parse_name(friendly: str) -> tuple[str, str] | None:
    """room/101/ceiling-light -> ("101", "ceiling-light"). Anything else is not a room device."""
    parts = friendly.split("/")
    if len(parts) != 3 or parts[0] != "room" or not parts[1] or not parts[2]:
        return None
    return parts[1], parts[2]


def _features(expose: dict) -> list[dict]:
    return expose.get("features") or []


def discover(bridge_devices: list[dict]) -> list[Found]:
    """Map Zigbee2MQTT's bridge/devices list to room devices."""
    out: list[Found] = []
    for d in bridge_devices:
        parsed = parse_name(d.get("friendly_name", ""))
        definition = d.get("definition") or {}
        if not parsed or not definition:
            continue
        room, slug = parsed
        friendly, model = d["friendly_name"], f"{definition.get('vendor', '')} {definition.get('model', '')}".strip()
        exposes = definition.get("exposes") or []
        props = {e.get("property") for e in exposes if e.get("property")}
        gangs = [e for e in exposes if e.get("type") in ("light", "switch")]
        meta_common = {"battery": "battery" in props}

        if len(gangs) > 1 or (gangs and gangs[0].get("endpoint")):
            for i, e in enumerate(gangs, 1):
                ep = e.get("endpoint") or f"l{i}"
                state = next((f["property"] for f in _features(e) if f.get("name") == "state"), f"state_{ep}")
                bri = next((f for f in _features(e) if f.get("name") == "brightness"), None)
                out.append(Found(f"{friendly}#{ep}", room, f"{pretty(slug)} {i}", "light" if e["type"] == "light" else "switch",
                                 model, {**meta_common, "endpoint": ep, "state_prop": state,
                                         "brightness_prop": bri["property"] if bri else None,
                                         "brightness_max": (bri or {}).get("value_max", 254)}))
            continue
        if gangs:
            e = gangs[0]
            bri = next((f for f in _features(e) if f.get("name") == "brightness"), None)
            out.append(Found(friendly, room, pretty(slug), "light" if e["type"] == "light" else "switch", model,
                             {**meta_common, "state_prop": "state", "brightness_prop": bri["property"] if bri else None,
                              "brightness_max": (bri or {}).get("value_max", 254)}))
            continue
        cover = next((e for e in exposes if e.get("type") == "cover"), None)
        if cover:
            has_pos = any(f.get("property") == "position" for f in _features(cover))
            out.append(Found(friendly, room, pretty(slug), "curtain", model, {**meta_common, "position": has_pos}))
            continue
        climate = next((e for e in exposes if e.get("type") == "climate"), None)
        if climate:
            feats = {f.get("property"): f for f in _features(climate)}
            sp = next((p for p in SETPOINT_PROPS if p in feats), None)
            modes = (feats.get("system_mode") or {}).get("values") or []
            out.append(Found(friendly, room, pretty(slug), "climate", model,
                             {**meta_common, "setpoint_prop": sp, "modes": modes,
                              "min": (feats.get(sp) or {}).get("value_min", 16),
                              "max": (feats.get(sp) or {}).get("value_max", 30)}))
            continue
        if "ir_code_to_send" in props:
            out.append(Found(friendly, room, pretty(slug), "ir_ac", model, {**meta_common, "ir_codes": {}}))
            continue
        if "contact" in props:
            kind = "card" if slug.startswith("card") else "door"
            out.append(Found(friendly, room, pretty(slug), kind, model, meta_common))
            continue
        if "occupancy" in props or "presence" in props:
            out.append(Found(friendly, room, pretty(slug), "presence", model,
                             {**meta_common, "prop": "occupancy" if "occupancy" in props else "presence"}))
    return out


def base_topic(topic: str) -> str:
    """Device key -> Zigbee2MQTT friendly name (drops the #gang suffix)."""
    return topic.split("#", 1)[0]


class CommandError(ValueError):
    pass


def command(kind: str, meta: dict, action: str, value=None) -> tuple[dict, dict]:
    """Return (payload for <base>/<friendly>/set, state we now expect).

    Actions: light/switch on|off|toggle|brightness(0-100); curtain open|close|stop|position(0-100);
    climate/ir_ac off|on|setpoint(degrees).
    """
    if kind in ("light", "switch"):
        sp = meta.get("state_prop", "state")
        if action in ("on", "off", "toggle"):
            word = action.upper()
            return {sp: word}, ({"on": True} if action == "on" else {"on": False} if action == "off" else {})
        if action == "brightness" and meta.get("brightness_prop"):
            pct = max(0, min(100, int(value)))
            raw = round(pct * meta.get("brightness_max", 254) / 100)
            if pct == 0:
                return {sp: "OFF"}, {"on": False}
            return {sp: "ON", meta["brightness_prop"]: raw}, {"on": True, "brightness": pct}
    elif kind == "curtain":
        if action in ("open", "close", "stop"):
            return {"state": action.upper()}, ({"position": 100} if action == "open"
                                               else {"position": 0} if action == "close" else {})
        if action == "position" and meta.get("position"):
            pos = max(0, min(100, int(value)))
            return {"position": pos}, {"position": pos}
    elif kind == "climate":
        sp = meta.get("setpoint_prop")
        cool = "cool" if "cool" in meta.get("modes", ["cool"]) else (meta.get("modes") or ["auto"])[-1]
        if action == "off":
            return {"system_mode": "off"}, {"on": False}
        if action == "on":
            return {"system_mode": cool}, {"on": True}
        if action == "setpoint" and sp:
            t = max(meta.get("min", 16), min(meta.get("max", 30), int(value)))
            return {"system_mode": cool, sp: t}, {"on": True, "setpoint": t}
    elif kind == "ir_ac":
        codes = meta.get("ir_codes") or {}
        if action == "off":
            if "off" not in codes:
                raise CommandError("The AC's 'off' code has not been learned yet")
            return {"ir_code_to_send": codes["off"]}, {"on": False}
        if action in ("on", "setpoint"):
            temps = sorted(int(k[5:]) for k in codes if k.startswith("cool_") and k[5:].isdigit())
            if not temps:
                raise CommandError("The AC's cooling codes have not been learned yet")
            want = int(value) if action == "setpoint" else meta.get("last_setpoint", temps[len(temps) // 2])
            t = min(temps, key=lambda x: (abs(x - want), x))
            return {"ir_code_to_send": codes[f"cool_{t}"]}, {"on": True, "setpoint": t}
    raise CommandError(f"'{action}' is not possible on this {kind}")


def read_state(kind: str, meta: dict, payload: dict, old: dict) -> dict:
    """Zigbee2MQTT state message -> our state for one device (only what changed)."""
    s = dict(old)
    if kind in ("light", "switch"):
        sp = meta.get("state_prop", "state")
        if sp in payload:
            s["on"] = str(payload[sp]).upper() == "ON"
        bp = meta.get("brightness_prop")
        if bp and payload.get(bp) is not None:
            s["brightness"] = round(int(payload[bp]) * 100 / meta.get("brightness_max", 254))
    elif kind == "curtain":
        if payload.get("position") is not None:
            s["position"] = int(payload["position"])
        elif str(payload.get("state", "")).upper() in ("OPEN", "CLOSE"):
            s["position"] = 100 if str(payload["state"]).upper() == "OPEN" else 0
    elif kind == "climate":
        if "system_mode" in payload:
            s["on"] = payload["system_mode"] != "off"
        sp = meta.get("setpoint_prop")
        if sp and payload.get(sp) is not None:
            s["setpoint"] = payload[sp]
        if payload.get("local_temperature") is not None:
            s["temperature"] = payload["local_temperature"]
    elif kind in ("door", "card"):
        if "contact" in payload:
            s["closed"] = bool(payload["contact"])     # door: closed; card: card in the holder
    elif kind == "presence":
        prop = meta.get("prop", "occupancy")
        if prop in payload:
            s["occupied"] = bool(payload[prop])
    return s

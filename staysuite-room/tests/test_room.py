from staysuite_room.devices import CommandError, command, discover
from tests.conftest import H, dev, event, send


def test_devices_found_from_zigbee2mqtt_names(client):
    names = {(d["name"], d["kind"]) for d in client.svc.devices("101")}
    assert names == {("Ceiling light", "light"), ("Bedside 1", "switch"), ("Bedside 2", "switch"),
                     ("Curtain", "curtain"), ("Ac", "climate"), ("Balcony door", "door"), ("Card", "card"),
                     ("Presence", "presence")}
    assert len(client.svc.devices()) == 16


def test_discover_ignores_other_names_and_finds_ir_and_presence():
    listing = [
        {"friendly_name": "0x00124b0001", "definition": {"exposes": [{"type": "light", "features": []}]}},
        {"friendly_name": "Coordinator", "definition": None},
        {"friendly_name": "room/B1-101/ac-remote", "definition": {"vendor": "Tuya", "model": "ZS06", "exposes": [
            {"type": "text", "property": "ir_code_to_send"}, {"type": "text", "property": "learned_ir_code"}]}},
        {"friendly_name": "room/B1-101/radar", "definition": {"exposes": [{"type": "binary", "property": "presence"}]}},
    ]
    found = {(f.room, f.name, f.kind) for f in discover(listing)}
    assert found == {("B1-101", "Ac remote", "ir_ac"), ("B1-101", "Radar", "presence")}


def test_check_in_runs_welcome_and_guest_controls_room(client):
    assert send(client, event("e1", "reservation.checked_in")).json()["status"] == "active"
    assert send(client, event("e1", "reservation.checked_in")).json()["status"] == "duplicate"
    light = client.bus.devices["room/101/ceiling-light"]["state"]
    assert light["state"] == "ON" and light["brightness"] == round(80 * 254 / 100)
    assert client.bus.devices["room/101/curtain"]["state"]["position"] == 100
    ac = client.bus.devices["room/101/ac"]["state"]
    assert ac["system_mode"] == "cool" and ac["occupied_cooling_setpoint"] == 24
    assert client.bus.devices["room/102/ceiling-light"]["state"]["state"] == "OFF"     # other room untouched

    view = client.get("/api/guest/R1001", headers=H).json()
    assert view["room"] == "101" and {s["key"] for s in view["scenes"]} == {"wake", "sleep", "movie", "all_off"}
    kinds = {d["kind"] for d in view["devices"]}
    assert kinds == {"light", "switch", "curtain", "climate"}                          # no sensors for guests

    lid = dev(client, "101", "Ceiling light")["id"]
    r = client.post("/api/guest/R1001/command", headers=H, json={"device_id": lid, "action": "brightness", "value": 30})
    assert r.json()["state"]["brightness"] == 30
    assert client.bus.devices["room/101/ceiling-light"]["state"]["brightness"] == 76
    acid = dev(client, "101", "Ac")["id"]
    r = client.post("/api/guest/R1001/command", headers=H, json={"device_id": acid, "action": "setpoint", "value": 35})
    assert r.json()["state"]["setpoint"] == 28                                          # house maximum
    b2 = dev(client, "101", "Bedside 2")["id"]
    client.post("/api/guest/R1001/command", headers=H, json={"device_id": b2, "action": "on"})
    st = client.bus.devices["room/101/bedside"]["state"]
    assert st["state_l2"] == "ON" and st["state_l1"] == "ON"                             # l1 on from Welcome

    other = dev(client, "102", "Ceiling light")["id"]
    r = client.post("/api/guest/R1001/command", headers=H, json={"device_id": other, "action": "on"})
    assert r.status_code == 409 and "not in your room" in r.json()["detail"]
    assert client.post("/api/guest/R1001/command", json={"device_id": lid, "action": "on"}).status_code == 401
    r = client.post("/api/guest/R1001/scene", headers=H, json={"scene": "movie"})
    assert r.status_code == 200 and client.bus.devices["room/101/curtain"]["state"]["position"] == 0
    assert client.bus.devices["room/101/bedside"]["state"]["state_l1"] == "OFF"        # can't dim: off for Movie
    assert client.bus.devices["room/101/ceiling-light"]["state"]["brightness"] == round(15 * 254 / 100)
    assert client.post("/api/guest/R1001/scene", headers=H, json={"scene": "vacant"}).status_code == 409


def test_bad_signature_rejected(client):
    r = client.post("/webhooks/pms", content=b"{}", headers={"X-Signature": "sha256=00"})
    assert r.status_code == 401


def test_check_out_resets_room_and_stops_controls(client):
    send(client, event("e1", "reservation.checked_in"))
    assert send(client, event("e2", "reservation.checked_out")).json()["status"] == "ended"
    st = client.bus.devices
    assert st["room/101/ceiling-light"]["state"]["state"] == "OFF"
    assert st["room/101/curtain"]["state"]["position"] == 0
    assert st["room/101/ac"]["state"]["system_mode"] == "off"
    r = client.get("/api/guest/R1001", headers=H)
    assert r.status_code == 409 and "during your stay" in r.json()["detail"]


def test_room_move_and_extend(client):
    send(client, event("e1", "reservation.checked_in"))
    assert send(client, event("e2", "reservation.room_moved", room="102")).json()["status"] == "moved"
    assert client.bus.devices["room/101/ac"]["state"]["system_mode"] == "off"
    assert client.bus.devices["room/102/ac"]["state"]["system_mode"] == "cool"
    assert client.get("/api/guest/R1001", headers=H).json()["room"] == "102"
    assert send(client, event("e3", "reservation.extended", room="102", departure="2026-12-09")).json()["status"] == "extended"
    client.clock.advance(days=3)                       # past the old departure, before the new one
    assert client.post("/api/sweep", headers=H).json() == {"ended": 0}
    client.clock.advance(days=2)
    assert client.post("/api/sweep", headers=H).json() == {"ended": 1}
    assert client.bus.devices["room/102/ceiling-light"]["state"]["state"] == "OFF"


def test_card_out_goes_away_and_card_in_restores(client):
    send(client, event("e1", "reservation.checked_in"))
    acid = dev(client, "101", "Ac")["id"]
    client.post("/api/guest/R1001/command", headers=H, json={"device_id": acid, "action": "setpoint", "value": 21})
    client.post("/api/sim/101/card", headers=H, json={"contact": True})      # guest puts the card in
    client.post("/api/sim/101/card", headers=H, json={"contact": False})     # and leaves
    client.clock.advance(minutes=5)
    assert client.post("/api/tick", headers=H).json()["away"] == 0
    client.clock.advance(minutes=6)
    assert client.post("/api/tick", headers=H).json()["away"] == 1
    st = client.bus.devices
    assert st["room/101/ceiling-light"]["state"]["state"] == "OFF"
    assert st["room/101/ac"]["state"]["occupied_cooling_setpoint"] == 27                     # eco
    assert client.get("/api/rooms", headers=H).json()[0]["mode"] == "away"
    client.post("/api/sim/101/card", headers=H, json={"contact": True})      # back in the room
    assert st["room/101/ac"]["state"]["occupied_cooling_setpoint"] == 21                     # as the guest had it
    assert st["room/101/ceiling-light"]["state"]["state"] == "ON"
    assert client.get("/api/rooms", headers=H).json()[0]["mode"] == "occupied"


def test_rules_ignore_vacant_rooms(client):
    client.post("/api/sim/102/card", headers=H, json={"contact": True})
    client.post("/api/sim/102/card", headers=H, json={"contact": False})
    client.clock.advance(minutes=30)
    assert client.post("/api/tick", headers=H).json() == {"away": 0, "ac_paused": 0}


def test_balcony_door_pauses_ac(client):
    send(client, event("e1", "reservation.checked_in"))
    client.post("/api/sim/101/card", headers=H, json={"contact": True})
    client.post("/api/sim/101/balcony-door", headers=H, json={"contact": False})
    client.clock.advance(minutes=3)
    assert client.post("/api/tick", headers=H).json()["ac_paused"] == 1
    assert client.bus.devices["room/101/ac"]["state"]["system_mode"] == "off"
    view = client.get("/api/guest/R1001", headers=H).json()
    assert view["ac_paused"] and view["door_open"]
    acid = dev(client, "101", "Ac")["id"]
    r = client.post("/api/guest/R1001/command", headers=H, json={"device_id": acid, "action": "setpoint", "value": 22})
    assert r.status_code == 409 and "balcony door" in r.json()["detail"]
    client.post("/api/sim/101/balcony-door", headers=H, json={"contact": True})
    ac = client.bus.devices["room/101/ac"]["state"]
    assert ac["system_mode"] == "cool" and ac["occupied_cooling_setpoint"] == 24


def test_presence_only_room(client):
    client.bus.devices.pop("room/101/card")
    client.post("/api/refresh", headers=H)
    send(client, event("e1", "reservation.checked_in"))
    client.clock.advance(minutes=11)
    assert client.post("/api/tick", headers=H).json()["away"] == 1
    client.post("/api/sim/101/presence", headers=H, json={"occupancy": True})
    assert client.get("/api/rooms", headers=H).json()[0]["mode"] == "occupied"


def test_offline_device_and_health(client):
    send(client, event("e1", "reservation.checked_in"))
    client.post("/api/sim/101/curtain", headers=H, json={"online": False})
    client.bus.trigger("room/101/balcony-door", {"battery": 9})
    room = client.get("/api/rooms", headers=H).json()[0]
    assert room["offline"] == ["Curtain"] and room["battery_low"] == ["Balcony door 9%"]
    assert room["guest"] == "Amina Bello" and room["ac"] == 24
    cid = dev(client, "101", "Curtain")["id"]
    r = client.post("/api/guest/R1001/command", headers=H, json={"device_id": cid, "action": "open"})
    assert r.status_code == 409 and "not responding" in r.json()["detail"]


def test_staff_scene_rename_and_refresh_keeps_name(client):
    assert client.post("/api/rooms/102/scene", headers=H, json={"scene": "ready"}).json()["devices"] == 5
    assert client.bus.devices["room/102/ceiling-light"]["state"]["brightness"] == 254
    assert client.post("/api/rooms/102/scene", headers=H, json={"scene": "sleep"}).status_code == 409
    assert client.post("/api/rooms/999/scene", headers=H, json={"scene": "ready"}).status_code == 409
    lid = dev(client, "102", "Ceiling light")["id"]
    client.put(f"/api/devices/{lid}/name", headers=H, json={"name": "Main light"})
    client.post("/api/refresh", headers=H)
    assert client.svc.device(lid)["name"] == "Main light"
    assert client.get("/health").json()["devices"] == 16


def test_ir_ac_codes(client):
    client.bus.devices["room/101/ac-remote"] = {
        "definition": {"vendor": "Tuya", "model": "ZS06", "exposes": [{"type": "text", "property": "ir_code_to_send"}]},
        "state": {}}
    client.post("/api/refresh", headers=H)
    ir = dev(client, "101", "Ac remote")
    send(client, event("e1", "reservation.checked_in"))
    assert all(d["kind"] != "ir_ac" for d in client.get("/api/guest/R1001", headers=H).json()["devices"])
    assert client.put(f"/api/devices/{ir['id']}/ir-codes", headers=H, json={"heat": "x"}).status_code == 409
    r = client.put(f"/api/devices/{ir['id']}/ir-codes", headers=H,
                   json={"off": "C0FF", "cool_22": "C22", "cool_24": "C24", "cool_26": "C26"})
    assert r.json()["codes"] == ["cool_22", "cool_24", "cool_26", "off"]
    client.post("/api/guest/R1001/command", headers=H, json={"device_id": ir["id"], "action": "setpoint", "value": 25})
    assert client.bus.devices["room/101/ac-remote"]["state"]["last_ir_code"] == "C24"     # nearest, lower on a tie
    client.post("/api/guest/R1001/command", headers=H, json={"device_id": ir["id"], "action": "off"})
    assert client.bus.devices["room/101/ac-remote"]["state"]["last_ir_code"] == "C0FF"


def test_command_errors():
    try:
        command("curtain", {"position": False}, "brightness", 5)
    except CommandError as e:
        assert "not possible" in str(e)
    else:
        raise AssertionError("expected CommandError")
    assert command("light", {"state_prop": "state", "brightness_prop": "brightness", "brightness_max": 254},
                   "brightness", 0) == ({"state": "OFF"}, {"on": False})

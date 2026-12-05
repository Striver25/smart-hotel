"""StaySuite Room HTTP API. Only the PMS calls it (staff key); guests reach it through the PMS guest app.

  POST /webhooks/pms                              PMS events (HMAC-signed): check-in, move, extend, check-out
  GET  /api/guest/{reservation_id}                the guest's room controls (only during the stay)
  POST /api/guest/{reservation_id}/command        {"device_id", "action", "value"}
  POST /api/guest/{reservation_id}/scene          {"scene"}
  GET  /api/rooms                                 staff: every room with devices, mode, alerts
  GET  /api/rooms/{room}                          staff: one room's devices
  POST /api/rooms/{room}/scene                    staff: ready | welcome | vacant | all_off
  GET  /api/devices                               staff: all devices (health)
  PUT  /api/devices/{id}/ir-codes                 staff: learned IR codes for a split AC
  PUT  /api/devices/{id}/name                     staff: rename a device
  POST /api/refresh                               staff: re-read Zigbee2MQTT's device list
  POST /api/sim/{room}/{device}                   simulator only: card in/out, door, presence
  POST /api/sweep  /api/tick                      run the safety net and the energy rules now
  GET  /health
"""
from __future__ import annotations

import json
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from .bus import Bus, MqttBus, OffBus, SimBus
from .config import Settings
from .db import Database
from .pms_adapter import parse_generic, verify_signature
from .service import RoomError, RoomService

log = logging.getLogger("staysuite.room.api")


class Command(BaseModel):
    device_id: int
    action: str = Field(pattern="^(on|off|toggle|brightness|open|close|stop|position|setpoint)$")
    value: int | None = None


class Scene(BaseModel):
    scene: str


class Name(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class SimEvent(BaseModel):
    contact: bool | None = None
    occupancy: bool | None = None
    online: bool | None = None


def make_bus(s: Settings) -> Bus:
    if s.bus == "mqtt":
        return MqttBus(s.base_topic, s.mqtt_host, s.mqtt_port, s.mqtt_user, s.mqtt_password)
    if s.bus == "sim":
        return SimBus(s.base_topic, [r.strip() for r in s.sim_rooms.split(",") if r.strip()])
    return OffBus(s.base_topic)


def create_app(settings: Settings | None = None, bus: Bus | None = None, clock=None,
               background: bool = True) -> FastAPI:
    s = settings or Settings()
    db = Database(s.db_path)
    bus = bus or make_bus(s)
    svc = RoomService(s, db, bus, **({"clock": clock} if clock else {}))
    stop = threading.Event()

    def loop():
        while not stop.wait(30):
            try:
                svc.tick()
                svc.sweep()
            except Exception:
                log.exception("rules loop failed")

    @asynccontextmanager
    async def lifespan(app):
        bus.start(svc.on_message)
        t = threading.Thread(target=loop, daemon=True, name="room-rules")
        if background:
            t.start()
        yield
        stop.set()
        bus.stop()

    app = FastAPI(title="StaySuite Room", version="0.1.0", lifespan=lifespan)
    app.state.svc, app.state.db, app.state.bus = svc, db, bus

    def staff(x_api_key: str = Header(default="")) -> str:
        if not s.staff_api_key or x_api_key != s.staff_api_key:
            raise HTTPException(401, "invalid staff API key")
        return "staff"

    def guarded(fn, *args):
        try:
            return fn(*args)
        except RoomError as e:
            raise HTTPException(409, str(e)) from e

    @app.get("/health")
    def health():
        return {"status": "ok", "bus": s.bus, "connected": bus.connected, "devices": len(svc.devices())}

    @app.post("/webhooks/pms")
    async def pms_webhook(request: Request, x_signature: str | None = Header(default=None)):
        body = await request.body()
        if not verify_signature(s.webhook_secret, body, x_signature):
            raise HTTPException(401, "bad signature")
        ev = parse_generic(json.loads(body))
        if not db.mark_event(ev.event_id):
            return {"status": "duplicate"}
        if ev.type == "reservation.checked_in" and ev.room and ev.departure:
            svc.check_in(ev.reservation_id, ev.room, ev.guest.name, ev.departure)
            return {"status": "active", "devices": len(svc.devices(ev.room))}
        if ev.type == "reservation.room_moved" and ev.room:
            return {"status": "moved" if svc.move(ev.reservation_id, ev.room) else "no-stay"}
        if ev.type == "reservation.extended" and ev.departure:
            return {"status": "extended" if svc.extend(ev.reservation_id, ev.departure) else "no-stay"}
        if ev.type in ("reservation.checked_out", "reservation.cancelled"):
            return {"status": "ended" if svc.check_out(ev.reservation_id) else "no-stay"}
        return {"status": "ignored"}

    # --- guest (through the PMS) ---
    @app.get("/api/guest/{reservation_id}")
    def guest_view(reservation_id: str, who: str = Depends(staff)):
        return guarded(svc.guest_view, reservation_id)

    @app.post("/api/guest/{reservation_id}/command")
    def guest_command(reservation_id: str, c: Command, who: str = Depends(staff)):
        return guarded(svc.guest_command, reservation_id, c.device_id, c.action, c.value)

    @app.post("/api/guest/{reservation_id}/scene")
    def guest_scene(reservation_id: str, sc: Scene, who: str = Depends(staff)):
        return {"devices": guarded(svc.guest_scene, reservation_id, sc.scene)}

    # --- staff ---
    @app.get("/api/rooms")
    def rooms(who: str = Depends(staff)):
        return svc.overview()

    @app.get("/api/rooms/{room}")
    def room(room: str, who: str = Depends(staff)):
        return svc.devices(room)

    @app.post("/api/rooms/{room}/scene")
    def room_scene(room: str, sc: Scene, who: str = Depends(staff)):
        return {"devices": guarded(svc.staff_scene, room, sc.scene)}

    @app.get("/api/devices")
    def devices(who: str = Depends(staff)):
        return svc.devices()

    @app.put("/api/devices/{device_id}/ir-codes")
    def ir_codes(device_id: int, codes: dict[str, str], who: str = Depends(staff)):
        return guarded(svc.set_ir_codes, device_id, codes)

    @app.put("/api/devices/{device_id}/name")
    def rename(device_id: int, n: Name, who: str = Depends(staff)):
        guarded(svc.rename, device_id, n.name)
        return {"status": "renamed"}

    @app.post("/api/refresh")
    def refresh(who: str = Depends(staff)):
        bus.refresh()
        return {"devices": len(svc.devices())}

    @app.post("/api/sim/{room}/{device}")
    def sim(room: str, device: str, e: SimEvent, who: str = Depends(staff)):
        if not isinstance(bus, SimBus):
            raise HTTPException(404, "only in simulator mode")
        friendly = f"room/{room}/{device}"
        if friendly not in bus.devices:
            raise HTTPException(404, "no such simulated device")
        if e.online is not None:
            bus.handler(f"{bus.base}/{friendly}/availability", {"state": "online" if e.online else "offline"})
        payload = {k: v for k, v in (("contact", e.contact), ("occupancy", e.occupancy)) if v is not None}
        if payload:
            bus.trigger(friendly, payload)
        return {"status": "ok"}

    @app.post("/api/sweep")
    def sweep(who: str = Depends(staff)):
        return svc.sweep()

    @app.post("/api/tick")
    def tick(who: str = Depends(staff)):
        return svc.tick()

    return app

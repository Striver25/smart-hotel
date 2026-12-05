"""Runtime settings, read from environment variables (never hard-code secrets)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


@dataclass(frozen=True)
class Settings:
    # Where the room devices are: "sim" = built-in simulator (testing without hardware),
    # "mqtt" = Zigbee2MQTT through an MQTT broker, "off" = no devices.
    bus: str = field(default_factory=lambda: os.getenv("RM_BUS", "off"))
    mqtt_host: str = field(default_factory=lambda: os.getenv("RM_MQTT_HOST", "127.0.0.1"))
    mqtt_port: int = field(default_factory=lambda: _int("RM_MQTT_PORT", 1883))
    mqtt_user: str = field(default_factory=lambda: os.getenv("RM_MQTT_USER", ""))
    mqtt_password: str = field(default_factory=lambda: os.getenv("RM_MQTT_PASSWORD", ""))
    base_topic: str = field(default_factory=lambda: os.getenv("RM_BASE_TOPIC", "zigbee2mqtt"))
    # Simulator: which rooms get a set of simulated devices, e.g. "101,102,B1-101".
    sim_rooms: str = field(default_factory=lambda: os.getenv("RM_SIM_ROOMS", "101,102"))
    # Shared with the PMS.
    webhook_secret: str = field(default_factory=lambda: os.getenv("RM_WEBHOOK_SECRET", ""))
    staff_api_key: str = field(default_factory=lambda: os.getenv("RM_STAFF_API_KEY", ""))
    db_path: str = field(default_factory=lambda: os.getenv("RM_DB_PATH", "staysuite_room.db"))
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo(os.getenv("RM_TZ", "Africa/Lagos")))
    checkout_hour: int = field(default_factory=lambda: _int("RM_CHECKOUT_HOUR", 12))
    grace_hours: int = field(default_factory=lambda: _int("RM_GRACE_HOURS", 2))
    # Comfort and energy.
    welcome_setpoint: int = field(default_factory=lambda: _int("RM_WELCOME_SETPOINT", 24))
    eco_setpoint: int = field(default_factory=lambda: _int("RM_ECO_SETPOINT", 27))
    min_setpoint: int = field(default_factory=lambda: _int("RM_MIN_SETPOINT", 18))
    max_setpoint: int = field(default_factory=lambda: _int("RM_MAX_SETPOINT", 28))
    away_minutes: int = field(default_factory=lambda: _int("RM_AWAY_MINUTES", 10))       # card out / nobody seen
    door_open_minutes: int = field(default_factory=lambda: _int("RM_DOOR_OPEN_MINUTES", 2))  # balcony door open
    battery_low: int = field(default_factory=lambda: _int("RM_BATTERY_LOW", 20))          # percent

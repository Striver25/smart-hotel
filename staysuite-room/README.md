# StaySuite Room

Guest control of lights, curtains and AC from the StaySuite guest app, plus energy rules (key card out,
balcony door open). Talks to Zigbee devices through Zigbee2MQTT over MQTT, or runs a built-in simulator.

- Set-up, hardware, naming rule and settings: [docs/SMART-ROOM.md](../docs/SMART-ROOM.md)
- Settings template: [deploy/staysuite-room.env.example](deploy/staysuite-room.env.example)
- Run locally with simulated rooms:
  `RM_BUS=sim RM_SIM_ROOMS=B1-101,B1-102 RM_STAFF_API_KEY=dev RM_WEBHOOK_SECRET=dev uvicorn staysuite_room.main:create_app --factory --port 8090`
- Tests: `python -m pytest -q` (the MQTT round-trip test runs when Mosquitto is installed)

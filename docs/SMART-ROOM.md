# StaySuite Room: smart rooms from the guest app

Guests control their room's lights, curtains and air conditioning from **My room** in the guest app. It works from
check-in until check-out, and only for their own room. The room also saves energy by itself while the guest is out.

| Part | What it does |
|---|---|
| **StaySuite Room** (`staysuite-room/`, port 8090) | Knows the devices in each room. Turns PMS check-in, room move and check-out into room scenes, relays guest and staff commands, and runs the energy rules. |
| **Zigbee2MQTT** + **Mosquitto** (on the StaySuite server) | Talk to the Zigbee devices. No cloud, no internet needed. |
| **Zigbee coordinators** (one PoE unit per block, on VLAN 40) | The Zigbee radio. Mains-powered switches and curtain motors relay the signal inside each room. |
| **PMS** | Sends signed stay events. Shows **My room** in the guest app and **Smart rooms** to staff. |

The guest's phone never talks to the devices. The guest app asks the PMS, the PMS checks the guest's link, and only
then asks StaySuite Room to act on **that reservation's room**. Guest Wi-Fi (VLAN 20) cannot reach VLAN 40.

## What happens during a stay

| When | Room does |
|---|---|
| Check-in | **Welcome**: lights 80%, curtains open, AC 24°. The guest app shows **My room**. |
| Guest in the app | Moods (**Wake up**, **Sleep**, **Movie**, **All lights off**), each light, curtains, AC 18–28°. |
| Key card out of the holder 10 minutes (or nobody seen, in rooms without a card holder) | **Away**: lights off, AC to 27° (eco). |
| Card back in / someone seen | Lights on, AC back to what the guest had. |
| Balcony door open 2 minutes | AC off until the door is closed, then back as it was. The guest app says why. |
| Room move | Old room to Vacant, new room to Welcome; the guest's controls follow. |
| Check-out (or 2 hours after the check-out time if the PMS never sent it) | **Vacant**: everything off, curtains closed. The guest's controls stop at once. |

Staff (**Smart rooms** in the PMS menu: admin, manager, front desk, housekeeping, maintenance) see every room's
mode, AC, lights and device problems (offline, battery low), and can set **Room ready** (before an arrival or an
inspection), **Vacant** or **Lights off**. Switching the module off: **Settings › Modules › Smart rooms**.

## Try it now, without hardware

```bash
sudo SMART_ROOM=sim bash install.sh
```

The first three rooms of the room list get simulated devices: a dimmable ceiling light, two bedside lamps, a
curtain, AC, balcony door, key-card holder and presence sensor. The summary shows `Smart rooms SIMULATOR`.

1. Check a test guest into one of those rooms (the summary names them) and open their guest app: **My room**.
2. In the PMS, **Smart rooms** shows the room *In room* with the AC at 24°. Use the **Simulate** buttons:
   **Take card out**, wait 10 minutes: the room goes *Away (eco)*. **Put card in**: back as it was.
   **Open balcony door**, wait 2 minutes: AC off, and the guest app explains why.
3. Check out: the room goes *Vacant* and My room says it works only during the stay.

Switch it off again: `sudo SMART_ROOM=off bash install.sh`.

## With real devices

### 1. Hardware (per room; see the pilot list in the proposal)

Buy **Zigbee 3.0** devices that are listed as supported on **zigbee2mqtt.io** (many Tuya Zigbee models are). Do
not buy Tuya **Wi-Fi** devices: they depend on the internet and Tuya's cloud. Order one of each and test it first.

- Wall switches or dimmers **with neutral** (they also relay the Zigbee signal): `light` or `switch`.
- Curtain motor (mains): `curtain`.
- Split AC: a Zigbee **IR blaster** (`ir_ac`, codes learned once per AC model). Fan-coil systems: a Zigbee
  thermostat (`climate`).
- Balcony door contact (`door`), key-card holder wired to a Zigbee input (`card`), mmWave presence sensor (`presence`).
- Per block: a **PoE Ethernet Zigbee coordinator** on VLAN 40, on UPS. Keep to roughly 100–150 devices per coordinator.
- Pick devices with a "power-on behaviour" setting and set it to *previous* or *off*, so the generator
  change-over doesn't switch every room on.

### 2. Mosquitto and Zigbee2MQTT on the StaySuite server

```bash
sudo apt-get install -y mosquitto mosquitto-clients
```
```bash
sudo mosquitto_passwd -c /etc/mosquitto/passwd staysuite
```
`/etc/mosquitto/conf.d/staysuite.conf` (only programs on the server itself can connect):
```
listener 1883 127.0.0.1
allow_anonymous false
password_file /etc/mosquitto/passwd
```
```bash
sudo systemctl restart mosquitto
```

Install Zigbee2MQTT following its own guide (zigbee2mqtt.io → Installation, Linux or Docker). In its
`configuration.yaml`: `mqtt: server: mqtt://127.0.0.1, user: staysuite, password: ...`, `base_topic: zigbee2mqtt`,
and `serial: port: tcp://<coordinator IP>:6638` with the `adapter` type its guide gives for your coordinator.
Turn on its web front-end for pairing, reachable from the management network only.

### 3. Name every device `room/<room>/<device>`

Pair each device in the Zigbee2MQTT front-end and rename it, for example:
`room/B1-101/ceiling-light`, `room/B1-101/bedside`, `room/B1-101/curtain`, `room/B1-101/ac`,
`room/B1-101/balcony-door`, `room/B1-101/card`, `room/B1-101/presence`.
The room is exactly the PMS room number. A name starting `card` is the key-card holder; other contacts are doors.
StaySuite Room picks devices up by itself. Guests see the device name tidied up ("Ceiling light"). Multi-gang
switches show as "Bedside 1", "Bedside 2". Staff can rename any device (below).

### 4. Switch StaySuite Room to the real devices

In `/etc/staysuite-room.env` set `RM_MQTT_USER=staysuite` and `RM_MQTT_PASSWORD=...` (the Mosquitto password), then:
```bash
sudo SMART_ROOM=mqtt bash install.sh
```
The summary shows `Smart rooms ON`. **Smart rooms** in the PMS lists every room with devices.

### 5. Split AC with an IR blaster: learn the codes once per AC model

In the Zigbee2MQTT front-end, open the IR blaster, set **learn_ir_code** to ON and press the AC remote's button.
Copy **learned_ir_code**. Learn **off** and **cool** at the temperatures you want to offer (e.g. 18–28). Then save
them for each IR blaster with that AC model (`ID` from the device list):
```bash
KEY=$(sudo grep RM_STAFF_API_KEY /etc/staysuite-room.env | cut -d= -f2)
```
```bash
curl -s -H "X-API-Key: $KEY" http://127.0.0.1:8090/api/devices
```
```bash
curl -s -X PUT -H "X-API-Key: $KEY" -H "Content-Type: application/json" http://127.0.0.1:8090/api/devices/ID/ir-codes -d '{"off": "...", "cool_22": "...", "cool_24": "...", "cool_26": "..."}'
```
Until its codes are saved, that AC doesn't show in the guest app. A guest choosing 25° gets the nearest learned code.

Rename a device: `curl -X PUT -H "X-API-Key: $KEY" -H "Content-Type: application/json" http://127.0.0.1:8090/api/devices/ID/name -d '{"name": "Desk lamp"}'`.

## Settings (`/etc/staysuite-room.env`)

| Setting | Default | Meaning |
|---|---|---|
| `RM_BUS` | `off` | `off`, `sim` (simulated devices) or `mqtt` (Zigbee2MQTT). Set with `SMART_ROOM=` on the installer. |
| `RM_SIM_ROOMS` | first 3 rooms | Rooms with simulated devices. |
| `RM_MQTT_HOST`, `RM_MQTT_PORT`, `RM_MQTT_USER`, `RM_MQTT_PASSWORD`, `RM_BASE_TOPIC` | `127.0.0.1`, `1883`, –, –, `zigbee2mqtt` | The MQTT broker Zigbee2MQTT uses. |
| `RM_WELCOME_SETPOINT`, `RM_ECO_SETPOINT` | 24, 27 | AC at check-in / Room ready, and while the guest is away. |
| `RM_MIN_SETPOINT`, `RM_MAX_SETPOINT` | 18, 28 | What guests may choose. |
| `RM_AWAY_MINUTES`, `RM_DOOR_OPEN_MINUTES` | 10, 2 | Energy rule delays. |
| `RM_BATTERY_LOW` | 20 | Battery % shown as a maintenance alert. |
| `RM_CHECKOUT_HOUR`, `RM_GRACE_HOURS` | 12, 2 | When controls stop if the PMS check-out never arrives. |

After changing a setting: `sudo systemctl restart staysuite-room`. Logs: `journalctl -u staysuite-room`.
Its SQLite file is in the nightly backup.

## If something doesn't work

| What you see | What to do |
|---|---|
| No **My room** tile | Guest not checked in yet; `PMS_ROOM_URL` empty (run the installer with `SMART_ROOM=sim` or `mqtt`); or the module is off in Settings. |
| "Room controls are not responding" | `systemctl status staysuite-room`; `curl http://127.0.0.1:8090/health` shows `"connected": true`. |
| Room missing from Smart rooms | Device names must be `room/<exact PMS room number>/<name>`. After renaming in Zigbee2MQTT it appears within seconds. |
| Device "not responding" / offline | Power, distance to the nearest mains-powered Zigbee device, or the coordinator. Zigbee2MQTT's map shows the mesh. |
| AC not in the guest app | IR blaster without learned codes (step 5). |
| Room goes Away while the guest is in | No key-card holder and the presence sensor can't see the bed: move it, or raise `RM_AWAY_MINUTES`. |

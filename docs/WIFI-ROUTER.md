# Guest Wi-Fi on the MikroTik CCR2116-12G-4S+

> Site with VLANs 600 (ROYAL_GUEST), 400 (ROYAL_STAFF), 200, 300 and 100 and the server at 10.1.3.89: use
> `docs/WIFI-ROUTER-ROYAL.md` and `router-setup-royal.rsc` instead of the plan below.

This is how StaySuite Connect and the new MikroTik CCR2116-12G-4S+ work together. When a guest checks in, StaySuite
creates a Wi-Fi code on the router. A room move or an extension updates the code, and check-out removes it.

There are three stages:

1. **Lab:** set up the router on a desk with one access point, and get a phone online with a code from a demo check-in.
2. **Cut-over:** replace the live router in a maintenance window.
3. **After go-live:** tighten the settings and keep a backup.

The router configuration is `staysuite-connect/deploy/router-setup.rsc`. Read it before importing: the lines marked
**EDIT** are the ones that change from site to site.

## The design

```
Internet ── ether1 [CCR2116] sfp-sfpplus1 ══ trunk ══ UniFi core switch ── switches ── U6+ access points
                      │ether3-6 access ports: guest, staff, devices, management (one network each)
                      │ether13 (rescue/lab: 192.168.88.1, Winbox always works)
```

### Router ports

| Port | Use | Network |
|---|---|---|
| ether1 | Internet | WAN |
| ether2 | Copper trunk (instead of sfp-sfpplus1) | All, VLANs tagged |
| ether3 | Access port | Guest (VLAN 20) |
| ether4 | Access port | Staff (VLAN 30) |
| ether5 | Access port | Devices (VLAN 40) |
| ether6 | Access port | Management |
| ether7-12 | Free | |
| ether13 | Rescue and lab | 192.168.88.1, not in the bridge |
| sfp-sfpplus1 | Trunk to the UniFi core switch (10G) | All, VLANs tagged |

An access port puts whatever is plugged into it on one network, without any VLAN settings on the device. It refuses
tagged frames, so a device on it cannot jump to another network. Use them to test each network with a laptop, or for
a printer or card terminal in the server room. To change which network a port is on, change its `pvid` (and the
`untagged=` port in the matching `/interface bridge vlan` line).

| Network | VLAN | Addresses | Who is on it | Can reach |
|---|---|---|---|---|
| Management | untagged | 10.10.0.0/24 | Router .1, UniFi controller .4, StaySuite server .5, guest proxy .6, switches, APs | Everything |
| Guest | 20 | 10.20.0.0/21 (2,046) | ROYAL-GUEST phones and laptops | The internet after Wi-Fi login, and the guest app at 10.10.0.6 |
| Staff | 30 | 10.30.0.0/23 | Staff PCs, phones, staff Wi-Fi | The internet, and StaySuite at 10.10.0.5 |
| Devices | 40 | 10.40.0.0/24 | Printers, card terminals, kitchen screens, TVs | The internet, and StaySuite at 10.10.0.5 |

- **Router access:** only the management network and ether13 can manage the router (Winbox, SSH, HTTPS). Telnet, FTP,
  plain HTTP and the old API are off.
- **Guest isolation:** guests cannot reach staff, devices or management. They cannot reach each other either: that is
  client isolation on the UniFi Wi-Fi network.
- **Speed limits:** Fasttrack is off. The hotspot's per-room speed limits only work with it off. The CCR2116 has
  plenty of headroom for this.
- **StaySuite's router account:** StaySuite Connect signs in as `staysuite-connect`. The account can only manage
  Wi-Fi codes, and only from 10.10.0.5 (plus the lab network until go-live).

### Speed profiles

| Profile | Room types | Devices per stay | Speed |
|---|---|---|---|
| ss-standard | Classic | 3 | 10 Mbps |
| ss-deluxe | Deluxe view, Deluxe balcony | 4 | 15 Mbps |
| ss-suite | Suites, penthouses, chalets | 5 | 25 Mbps |
| ss-daypass | Day visitors | 1 | 5 Mbps |
| ss-conference | Conference delegates | 1 | 10 Mbps |

To change a speed, change it on the router: `/ip hotspot user profile set ss-deluxe rate-limit=20M/20M`. To change
which room type uses which profile, edit `DEFAULT_PROFILES` in `staysuite_connect/config.py`.

## Part 1: lab test

**You need:**

- the CCR2116;
- one UniFi U6+;
- a PoE switch or PoE injector;
- a laptop with the StaySuite code;
- a phone;
- an internet cable, or a spare port on the current network to act as the internet;
- about two hours.

### 1. Update and reset the router

1. **Connect:** plug the laptop into **ether13** and open Winbox. Under **Neighbors**, connect by MAC address. The
   password is on the router's sticker, or blank on older units.
2. **Update RouterOS:** go to **System > Packages > Check for updates**, choose channel *stable*, then **Download &
   Install**. The router restarts.
3. **Update the firmware:** go to **System > RouterBOARD > Upgrade**, then **System > Reboot**.
4. **Reset:** open **New Terminal** and run:
   ```
   /system reset-configuration no-defaults=yes skip-backup=yes
   ```
5. **Reconnect:** after the restart, connect again by MAC address. The user is `admin` and the password is blank,
   or the one on the sticker.

### 2. Import the configuration

1. **Check the EDIT lines.** The lab needs no changes unless the access point will be on **ether2** instead of
   sfp-sfpplus1. Both ports are already in the trunk.
2. **Upload:** drag `router-setup.rsc` into Winbox **Files**.
3. **Import:** in **New Terminal**, run:
   ```
   /import file-name=router-setup.rsc verbose=yes
   ```
   It should finish without `failure:` lines. If one appears, note the line, fix it, reset, and import again.
4. **Set the passwords.** Use long passwords and keep them in the hotel's password safe:
   ```
   /user set admin password="..."
   /user set staysuite-connect password="..." disabled=no
   ```
5. **Upload the login page:** first open `staysuite-connect/deploy/hotspot/login.html` in Notepad and replace
   `HOTEL NAME` with the hotel's name. Then put it **inside the hotspot folder** in Files, replacing MikroTik's own
   page (Winbox 4: open the folder, then Upload; Winbox 3: drop it on the folder's line). Check with
   `/file print where name~"login"`: you want `hotspot/login.html` of about 3.2 KiB. If it landed at the top level:
   ```
   /file remove [find name="hotspot/login.html"]
   /file set [find name="login.html"] name="hotspot/login.html"
   ```
6. **Download the certificate:** download **router-ca.crt** from Files to the laptop. It lets StaySuite trust the
   router's HTTPS certificate.
7. **Connect the internet:** plug the internet into **ether1**. In **IP > DHCP Client**, ether1 should show *bound*.

### 3. Test each network with a laptop (access ports)

Before any access point, check the VLANs and the firewall with one laptop, moving its cable from port to port.
Turn the laptop's Wi-Fi off so it only uses the cable. After each move, wait a few seconds for a new address
(`ipconfig` on Windows). With a second laptop or a phone on another port you can check that the networks cannot
reach each other (ping its address, with ping allowed in its firewall; the router itself answers pings on every network, so ping the device, not the
router).

| # | Cable in | Laptop gets | Should work | Should be refused |
|---|---|---|---|---|
| P1 | ether3 (guest) | 10.20.x.x, gateway 10.20.0.1 | A web page opens the hotel's Wi-Fi login page; after entering a code (test 1 in step 6), the internet | Internet before login; Winbox or https://10.20.0.1; a second laptop on ether4 or ether5 |
| P2 | ether4 (staff) | 10.30.x.x | The internet; https://10.10.0.5 once the StaySuite server is there | Winbox to the router; a second laptop on ether3 or ether5 |
| P3 | ether5 (devices) | 10.40.x.x | The internet | Winbox to the router; a second laptop on ether3 or ether4 |
| P4 | ether6 (management) | 10.10.0.1xx | Winbox and https://10.10.0.1; the internet; anything on the other networks | Nothing |
| P5 | ether13 (rescue) | 192.168.88.x | Winbox, always | Nothing |

On ether3 the laptop goes through exactly what a guest phone goes through on ROYAL-GUEST, so the whole check-in to
check-out test (step 6) can be done with the laptop alone if the access point is not ready yet.

### 4. Set up the access point (UniFi)

1. **Connect the AP:** plug the U6+ into the PoE switch or injector, and connect that to **ether2** (or to
   sfp-sfpplus1 through a switch). The AP gets a 10.10.0.x address from the router.
2. **Adopt it:** run the UniFi Network application on the laptop or on the controller.
   - Give the laptop a second address, 10.10.0.4, or adopt the AP with `set-inform http://<controller>:8080/inform`
     over SSH.
   - If the controller is not at 10.10.0.4, change the `unifi` DNS entry on the router.
3. **Create the guest network:** in **Settings > Networks**, create **Guest-VLAN20**. Choose the *Third-party
   Gateway* (or "VLAN only") type with VLAN ID **20**. The MikroTik does the DHCP; UniFi does not.
4. **Create the Wi-Fi network:** in **Settings > WiFi**, create **ROYAL-GUEST** (open, no password) on network
   **Guest-VLAN20**. Turn **Client Device Isolation** on. Leave the UniFi **Hotspot / guest portal** off: the
   MikroTik shows the login page.

### 5. Point StaySuite at the router

Copy `router-ca.crt` into the `staysuite-connect` folder. Then, on the laptop (Windows PowerShell):

```
cd smart-hotel\staysuite-connect
$env:ZC_ROUTER_URL="https://192.168.88.1"
$env:ZC_ROUTER_PASSWORD="the API password"
$env:ZC_ROUTER_CA_FILE="router-ca.crt"
python -m staysuite_connect.check
```

On Linux or macOS, use `export ZC_ROUTER_URL=...` and so on.

Every line should be `[OK  ]`. The last check creates a test code on the router and removes it again. Run it with
`--read-only` to skip that test.

| If you see | Fix |
|---|---|
| `certificate not trusted` | Check that `ZC_ROUTER_CA_FILE` is the downloaded router-ca.crt, and that the URL uses an address listed in the certificate (192.168.88.1, 10.10.0.1 or router.hotel.internal). |
| `401` | Wrong API password, the account is still disabled, or the laptop's address is not 10.10.0.5 or 192.168.88.x. |
| `Connection refused` or a timeout | www-ssl is off, or the laptop is not on ether13 or management. |
| Missing `ss-…` profiles | The import stopped early. Look for `failure:` lines. |
| `Code-only login` fails | `/ip hotspot profile set hsprof-guest login-by=http-chap,http-pap` |
| MikroTik's own login page shows | Our `login.html` is not in the hotspot folder: see step 2.5. Then forget ROYAL-GUEST on the phone and join again. |
| Every code is refused in the lab | The router has no codes until StaySuite issues them. Test with `/ip hotspot user add name=TEST1234 password="" profile=ss-standard server=hs-guest`, remove it afterwards. |
| Phones must log in again after every disconnect | Remembered phones are off (router set up before 5 December 2026): `/ip hotspot profile set hsprof-guest login-by=http-chap,http-pap,mac-cookie http-cookie-lifetime=7d` |
| iPhones show no login page | The hotspot profile has a `.local` name (scripts before 5 December 2026): `/ip hotspot profile set hsprof-guest dns-name=""`. StaySuite then uses http://10.20.0.1 (`ZC_HOTSPOT_DNS`). |

### 6. Check-in to Wi-Fi with the demo

In the same PowerShell window:

```
cd ..\pms
python scripts\demo.py --router
```

The demo now sends Wi-Fi codes to the real router instead of its built-in simulator. The demo data already has
guests in house, so the router receives their codes at start-up. You can see them under **IP > Hotspot > Users**.

Then run the test:

| # | Do this | Expect |
|---|---|---|
| 1 | Check in a guest in the demo (Front desk > Arrivals > Check in) | The guest's Wi-Fi code and QR appear. On the router, **IP > Hotspot > Users** has the code, with a profile ss-… and a comment starting `zc:` and the booking. |
| 2 | On the phone, join **ROYAL-GUEST** | The login page opens on its own, with the hotel name and one "Wi-Fi code" box. |
| 3 | Type the code | Connected, and the phone is on the internet. **IP > Hotspot > Active** shows the phone. |
| 4 | With a second phone still on mobile data, scan QR 1 on the guest card with the camera, join, then scan QR 2 | QR 1 offers to join ROYAL-GUEST. QR 2 logs the phone in with no typing; it is online. In the lab the guest app may not open after login, because the demo laptop is not on the guest network's allowed list. |
| 4b | Turn that phone's Wi-Fi off and on again | It reconnects and is online without the login page (remembered phone). |
| 5 | Run a speed test on the phone | It stops near the profile speed, for example 10 Mbps for Classic. |
| 6 | Sign in on more devices than the profile allows | The extra device is refused. |
| 7 | Try to open 10.10.0.5, 10.30.0.1 or another guest's address from the phone | Nothing opens. |
| 8 | Move the guest to a suite in the demo | The code stays the same and its profile changes to ss-suite. |
| 9 | Check the guest out | The code and its remembered phones disappear from the router (IP > Hotspot > Users and Cookies), and the phone loses the internet within a minute. |
| 10 | Unplug the internet from ether1 for a minute, then plug it back | Phones come back without signing in again. |
| 11 | Restart the router | The configuration, codes and certificate survive, and StaySuite's check passes again. |
| 12 | From a guest phone, try Winbox or https://10.20.0.1 | Refused. Only the login page answers. |

Write down the results. When every row passes, the router is ready for the cut-over.

## Part 2: cut-over (replace the live router)

**Before the day:**

1. **Record the current set-up.** Note the live router's WAN settings (DHCP or the static address, gateway and DNS)
   and its VLAN IDs for guest, staff and devices. Note the management subnet the switches and APs use, and every
   port forward or VPN.
2. **Match the networks.** If the hotel's VLAN IDs or management subnet differ from the plan above, **change the
   script to match** (search and replace the VLAN IDs and the 10.10.0. addresses). Matching is safer than moving
   every switch and AP.
   - If the management subnet changes anyway, every UniFi device must be re-adopted with `set-inform`. Plan time for
     that.
3. **Add what's missing.** Add any port forwards or VPN the hotel still needs. They are not in the script.
4. **Rehearse.** Run the whole script on the lab router with the final values, and repeat lab tests 1 to 9.
5. **Book the window.** Choose a low-occupancy night, for example 01:00 to 04:00. Tell the front desk that Wi-Fi
   and card terminals will drop for up to 30 minutes.

**On the night:**

1. **Back up the old router:** `/system backup save` and `/export file=old-router`. Keep it on, labelled, next to the
   rack.
2. **Swap the cables:** internet to **ether1**, core switch trunk to **sfp-sfpplus1**.
3. **Check the router:** WAN is bound, `ping 1.1.1.1` works, and the switches and APs show as online in UniFi.
4. **Point StaySuite at it:** on the StaySuite server, set `ZC_ROUTER_URL=https://10.10.0.1`,
   `ZC_ROUTER_PASSWORD` and `ZC_ROUTER_CA_FILE=/etc/staysuite-connect/router-ca.pem`. Then run
   `python -m staysuite_connect.check`.
5. **Re-create the guests' codes:** run the Wi-Fi sweep (`systemctl start staysuite-connect-sweep`). It puts every
   in-house guest's code back on the new router, with the same code, so nobody needs a new card. The sweep also
   runs on its own every 15 minutes.
6. **Test each network:**
   - a guest phone gets online with a real code;
   - a staff PC opens https://pms.hotel.internal;
   - a card terminal takes a test payment;
   - a printer prints.

**Going back:** if anything is not working after 45 minutes, put the cables back on the old router, then look for
the cause the next day with the new router on the desk.

## Part 3: after go-live

1. **Close the lab access:** remove the lab network from the API account:
   ```
   /user set staysuite-connect address=10.10.0.5/32
   ```
2. **Keep the rescue port:** leave ether13 as it is, but keep the rack locked. Anyone plugged into it can manage the
   router.
3. **Back up regularly:** take `/export file=staysuite-gw` and `/system backup save` after every change. Keep both
   with the StaySuite backups.
4. **Update RouterOS:** update every few months on the *stable* channel, in a quiet hour. Run
   `python -m staysuite_connect.check` afterwards.

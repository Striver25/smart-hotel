# New CCR2116 router: five VLANs, guest and staff hotspots

This is the site plan for the new MikroTik CCR2116-12G-4S+. The script is
`staysuite-connect/deploy/router-setup-royal.rsc`; the general background (speed profiles, how StaySuite issues
Wi-Fi codes) is in `docs/WIFI-ROUTER.md`.

| VLAN | Name | Network | Gateway | What it is for |
|---|---|---|---|---|
| 600 | ROYAL_GUEST | 10.6.0.0/16 | 10.6.1.1 | Guest Wi-Fi. Hotspot: guests type the Wi-Fi code StaySuite gives them at check-in. |
| 400 | ROYAL_STAFF | 10.4.0.0/16 | 10.4.1.1 | Staff Wi-Fi. Hotspot: each staff member signs in with their own username (no password). |
| 200 | ADMIN | 10.2.1.0/24 | 10.2.1.1 | IT, switches and access points. The only network that can manage the router. |
| 300 | SURVEILLANCE | 10.1.3.0/24 | 10.1.3.1 | Cameras, and the **StaySuite server at 10.1.3.89** (unchanged). |
| 100 | SURVEILLANCE | 10.1.1.0/24 | 10.1.1.1 | Cameras / NVR. |

**What each network may reach:**

| From | Internet | StaySuite server 10.1.3.89 | Other VLANs |
|---|---|---|---|
| ROYAL_GUEST | after Wi-Fi login | guest app only (port 443), also before login | no |
| ROYAL_STAFF | after Wi-Fi login | PMS, staff and accounts apps, installer page (443, 8443, 8444, 8081), also before login | no |
| ADMIN | yes | yes | yes, all of them |
| VLAN 300 and 100 | yes | (300 is the server's own network) | no |

Staff phones therefore keep working with StaySuite even if they have not signed in to the staff Wi-Fi; the
login only opens the internet.

**Ports:** ether1 internet; sfp-sfpplus1 (or ether2) trunk to the core switch with VLANs 100, 300, 400 and 600
tagged and ADMIN untagged; ether3 to ether7 one VLAN each for testing (600, 400, 200, 300, 100); ether13 rescue
port (192.168.88.1), which always works.

## 1. Build it on the desk, not on the live network

The new router takes **10.1.3.1**, the address the old router has today. Keep it off the live network until the
cut-over (step 6): only a laptop and, for the internet, a spare cable.

1. Plug the laptop into **ether13** and open Winbox by MAC address (Neighbors).
2. Update RouterOS (System › Packages › Check for updates › *stable* › Download & Install), then the firmware
   (System › RouterBOARD › Upgrade, then reboot).
3. Reset: `/system reset-configuration no-defaults=yes skip-backup=yes`, and connect again by MAC address.

## 2. Load the configuration

1. Check the **EDIT** lines at the top of `router-setup-royal.rsc` (ports, static WAN).
2. Drag the file into Winbox **Files**, then in **New Terminal**:
   ```
   /import file-name=router-setup-royal.rsc verbose=yes
   ```
   It should finish without `failure:` lines.
3. Set the passwords (type them; keep them in the hotel's password safe):
   ```
   /user set admin password="..."
   /user set staysuite-connect password="..." disabled=no
   ```
4. Login page: open `staysuite-connect/deploy/hotspot/login.html` in Notepad, replace `HOTEL NAME`, and upload it
   into the **hotspot** folder, replacing MikroTik's page. `/file print where name~"login"` should show
   `hotspot/login.html` of about 3.2 KiB. The same page shows a code box on ROYAL_GUEST and a username box
   on ROYAL_STAFF. Neither asks for a password.
5. Download **router-ca.crt** from Files to the laptop: the server needs it in step 5.

## 3. Staff Wi-Fi accounts

One account per person, so a leaver can be switched off alone. There is no password, so the username is the
key: make it hard to guess (initials and four random digits, for example `JD4821`), not a plain name, and give it
to the person privately. Create usernames in **CAPITALS**: the login page sends what staff type in capitals, and the
router matches letter for letter.
```
/ip hotspot user add server=hs-staff profile=staff name=JD4821 password="" comment="John Doe, front desk"
```
Each account works on two devices at once; a phone stays signed in for 30 days. To remove a leaver:
`/ip hotspot user remove [find name=JD4821]` and `/ip hotspot cookie remove [find user=JD4821]`.

Devices that should never see the login page (POS tablets, kitchen screens, the staff clock tablet):
```
/ip hotspot ip-binding add server=hs-staff mac-address=AA:BB:CC:DD:EE:FF type=bypassed comment="POS bar"
```

## 4. Access points

On the AP controller, create two Wi-Fi networks:

| SSID | VLAN | Security | Settings |
|---|---|---|---|
| ROYAL_GUEST | 600 | open (no password) | Client isolation **on**. The controller's own guest portal **off**: the router shows the login page. |
| ROYAL_STAFF | 400 | WPA2/WPA3 with a password | Client isolation on. Portal off. |

The APs and switches take their management address from ADMIN (untagged on the trunk, 10.2.1.x).

## 5. Point the StaySuite server at the router

On the server (10.1.3.89), once, in this order. The router's address for the server is **https://10.1.3.1**.

1. Save the router certificate: copy `router-ca.crt` to the server (for example with WinSCP to your home folder),
   then:
   ```bash
   sudo install -d -m 755 /etc/staysuite-connect && sudo install -m 644 ~/router-ca.crt /etc/staysuite-connect/router-ca.pem
   ```
2. Set the router address, the guest login address and the guest SSID:
   ```bash
   sudo sed -i 's#^ZC_ROUTER_URL=.*#ZC_ROUTER_URL=https://10.1.3.1#; s#^ZC_HOTSPOT_DNS=.*#ZC_HOTSPOT_DNS=10.6.1.1#; s#^ZC_SSID=.*#ZC_SSID=ROYAL_GUEST#' /etc/staysuite-connect.env
   ```
   ```bash
   sudo sed -i 's#^PMS_WIFI_SSID=.*#PMS_WIFI_SSID=ROYAL_GUEST#' /opt/staysuite/smart-hotel/pms/.env
   ```
3. Put in the API password (typed at a hidden prompt, never shown):
   ```bash
   read -rsp "Router API password: " PW && echo && sudo sed -i '/^ZC_ROUTER_PASSWORD=/d' /etc/staysuite-connect.env && printf 'ZC_ROUTER_PASSWORD=%s\n' "$PW" | sudo tee -a /etc/staysuite-connect.env >/dev/null; unset PW
   ```
4. Rerun the installer. It sees the password, turns guest Wi-Fi on and runs the router check:
   ```bash
   sudo GUEST_HOST=10.1.3.89 bash /opt/staysuite/smart-hotel/deploy/ubuntu/install.sh
   ```
   The summary should say `Guest Wi-Fi ON` and the router check lines should all be `[OK  ]`. This only works
   once the server can reach the new router, that is after the cut-over, or before it with the server plugged
   into the router's **ether6** for a test.

## 6. Cut-over

1. Back up the old router (`/system backup save` and `/export file=old-router`) and keep it labelled in the rack.
2. Move the internet cable to **ether1** and the core switch to **sfp-sfpplus1**. The switch ports must carry the
   same VLAN IDs (100, 300, 400, 600 tagged; 200 untagged towards the router).
3. Check: `ping 1.1.1.1` from the router; the server pings 10.1.3.1; an AP is online.
4. Do step 5.4 on the server. Then `sudo systemctl start staysuite-connect-sweep` puts every in-house guest's code
   on the new router, with the same code, so no guest needs a new card.
5. Test:

| # | Do this | Expect |
|---|---|---|
| 1 | Phone joins ROYAL_GUEST | The login page opens on its own with one code box |
| 2 | Type a guest's code from the PMS | Online; IP › Hotspot › Active shows the phone |
| 3 | Phone joins ROYAL_STAFF | Login page with one username box |
| 4 | Staff phone, before signing in: open the staff app | It works (StaySuite is allowed before login) |
| 5 | Type a staff username | Online |
| 6 | From a guest phone, open https://10.1.3.89:8443 or 10.2.1.1 | Nothing opens |
| 7 | From a staff phone, open 10.2.1.1 or a camera address | Nothing opens |
| 8 | Check a guest out in the PMS | Their code disappears from IP › Hotspot › Users within a minute |
| 9 | A PC on ADMIN opens Winbox to 10.2.1.1 | Works; from ROYAL_STAFF it is refused |

**Going back:** if it is not working after 45 minutes, put the cables back on the old router.

## After go-live

- Remove the rescue network from the API account: `/user set staysuite-connect address=10.1.3.89/32`.
- Keep the rack locked: anyone on ether13 can manage the router.
- Back up after every change: `/export file=staysuite-gw` and `/system backup save`.
- Later, for extra safety: give the guest app its own address on the server (for example 10.1.3.90) and allow
  guests only that address. Today guests can reach 10.1.3.89 port 443, where staff pages still need a staff
  sign-in.

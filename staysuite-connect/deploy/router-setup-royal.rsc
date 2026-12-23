# =====================================================================================================
# iVision StaySuite - MikroTik CCR2116-12G-4S+ (RouterOS 7.12 or later), five-VLAN site plan
# Router, firewall, VLANs and two hotspots: ROYAL_GUEST (Wi-Fi codes from StaySuite) and ROYAL_STAFF
# (staff username only, no password). The StaySuite server keeps its address, 10.1.3.89, on VLAN 300.
#
# HOW TO USE (docs/WIFI-ROUTER-ROYAL.md):
#   1. Build it OFF the live network: this router takes 10.1.3.1, which the old router has today.
#   2. Reset with no default config:  /system reset-configuration no-defaults=yes skip-backup=yes
#   3. Connect a laptop to ether13 and open Winbox by MAC address (Neighbors tab).
#   4. Read the "EDIT" lines, upload this file (Files) and run:
#        /import file-name=router-setup-royal.rsc verbose=yes
#   5. Set the passwords (end of this file). Upload hotspot/login.html into the "hotspot" folder.
#
# NETWORKS
#   VLAN 600  ROYAL_GUEST   10.6.0.0/16   gateway 10.6.1.1   guest Wi-Fi, hotspot with StaySuite Wi-Fi codes
#   VLAN 400  ROYAL_STAFF   10.4.0.0/16   gateway 10.4.1.1   staff Wi-Fi, hotspot with a staff username
#   VLAN 200  ADMIN         10.2.1.0/24   gateway 10.2.1.1   IT, switches, access points; manages the router
#   VLAN 300  SURVEILLANCE  10.1.3.0/24   gateway 10.1.3.1   cameras and the StaySuite server (10.1.3.89, static)
#   VLAN 100  SURVEILLANCE  10.1.1.0/24   gateway 10.1.1.1   cameras / NVR
#
# PORTS (EDIT if your cabling differs)
#   ether1         WAN: internet (DHCP client; a static option is below)
#   sfp-sfpplus1   Trunk to the core switch: VLANs 100, 300, 400, 600 tagged; ADMIN (200) untagged, so switches
#                  and access points get a 10.2.1.x management address without VLAN settings.
#   ether2         Copper alternative to the same trunk
#   ether3         Access: ROYAL_GUEST (600)   - a laptop here sees exactly what a guest phone sees
#   ether4         Access: ROYAL_STAFF (400)
#   ether5         Access: ADMIN (200)
#   ether6         Access: VLAN 300            - the StaySuite server can be plugged straight in here
#   ether7         Access: VLAN 100
#   ether8-12      Free
#   ether13        Rescue: 192.168.88.1/24, never in the bridge, Winbox always works here.
#
# No passwords are set by this file. Fasttrack is left OFF on purpose: hotspot speed limits need it off.
# =====================================================================================================

# --- 1. Name, time ------------------------------------------------------------------------------------
/system identity set name=staysuite-gw
/system clock set time-zone-name=Africa/Lagos
/system ntp client set enabled=yes servers=time.cloudflare.com,pool.ntp.org

# --- 2. Rescue port ether13 (always reachable) ---------------------------------------------------------
/ip address add address=192.168.88.1/24 interface=ether13 comment="rescue port"
/ip pool add name=pool-rescue ranges=192.168.88.10-192.168.88.50
/ip dhcp-server add name=dhcp-rescue interface=ether13 address-pool=pool-rescue lease-time=1h disabled=no
/ip dhcp-server network add address=192.168.88.0/24 gateway=192.168.88.1 dns-server=192.168.88.1

# --- 3. Interface lists ---------------------------------------------------------------------------------
/interface list
add name=WAN comment="internet"
add name=LAN comment="every inside network"
add name=MGMT comment="may manage the router"

# --- 4. Bridge and VLANs (vlan-filtering is switched on at the end) -------------------------------------
/interface bridge add name=bridge1 vlan-filtering=no protocol-mode=rstp comment="all VLANs"
/interface bridge port
add bridge=bridge1 interface=sfp-sfpplus1 pvid=200 comment="trunk to core switch (EDIT)"
add bridge=bridge1 interface=ether2 pvid=200 comment="copper trunk alternative (EDIT)"
# Access ports: one network each, untagged. Tagged frames are refused, so a device cannot jump VLANs.
add bridge=bridge1 interface=ether3 pvid=600 frame-types=admit-only-untagged-and-priority-tagged ingress-filtering=yes comment="access: ROYAL_GUEST"
add bridge=bridge1 interface=ether4 pvid=400 frame-types=admit-only-untagged-and-priority-tagged ingress-filtering=yes comment="access: ROYAL_STAFF"
add bridge=bridge1 interface=ether5 pvid=200 frame-types=admit-only-untagged-and-priority-tagged ingress-filtering=yes comment="access: ADMIN"
add bridge=bridge1 interface=ether6 pvid=300 frame-types=admit-only-untagged-and-priority-tagged ingress-filtering=yes comment="access: VLAN 300 (server)"
add bridge=bridge1 interface=ether7 pvid=100 frame-types=admit-only-untagged-and-priority-tagged ingress-filtering=yes comment="access: VLAN 100"
/interface bridge vlan
add bridge=bridge1 vlan-ids=600 tagged=bridge1,sfp-sfpplus1,ether2 untagged=ether3 comment=ROYAL_GUEST
add bridge=bridge1 vlan-ids=400 tagged=bridge1,sfp-sfpplus1,ether2 untagged=ether4 comment=ROYAL_STAFF
add bridge=bridge1 vlan-ids=200 tagged=bridge1 untagged=sfp-sfpplus1,ether2,ether5 comment=ADMIN
add bridge=bridge1 vlan-ids=300 tagged=bridge1,sfp-sfpplus1,ether2 untagged=ether6 comment="SURVEILLANCE 300"
add bridge=bridge1 vlan-ids=100 tagged=bridge1,sfp-sfpplus1,ether2 untagged=ether7 comment="SURVEILLANCE 100"
/interface vlan
add interface=bridge1 name=vlan600-guest vlan-id=600
add interface=bridge1 name=vlan400-staff vlan-id=400
add interface=bridge1 name=vlan200-admin vlan-id=200
add interface=bridge1 name=vlan300-surv vlan-id=300
add interface=bridge1 name=vlan100-surv vlan-id=100

/interface list member
add list=WAN interface=ether1
add list=LAN interface=vlan600-guest
add list=LAN interface=vlan400-staff
add list=LAN interface=vlan200-admin
add list=LAN interface=vlan300-surv
add list=LAN interface=vlan100-surv
add list=LAN interface=ether13
add list=MGMT interface=vlan200-admin
add list=MGMT interface=ether13

# --- 5. Internet on ether1 -------------------------------------------------------------------------------
/ip dhcp-client add interface=ether1 add-default-route=yes use-peer-dns=yes use-peer-ntp=no disabled=no comment=WAN
# Static WAN instead (EDIT and remove the '#'; then disable the dhcp-client line above):
# /ip address add address=203.0.113.10/29 interface=ether1 comment=WAN
# /ip route add dst-address=0.0.0.0/0 gateway=203.0.113.9 comment=WAN
# /ip dns set servers=1.1.1.1,8.8.8.8

# --- 6. Addresses, DHCP, DNS -----------------------------------------------------------------------------
/ip address
add address=10.6.1.1/16 interface=vlan600-guest comment=ROYAL_GUEST
add address=10.4.1.1/16 interface=vlan400-staff comment=ROYAL_STAFF
add address=10.2.1.1/24 interface=vlan200-admin comment=ADMIN
add address=10.1.3.1/24 interface=vlan300-surv comment="SURVEILLANCE 300 + StaySuite server"
add address=10.1.1.1/24 interface=vlan100-surv comment="SURVEILLANCE 100"

# Pools leave room for fixed addresses: the StaySuite server is 10.1.3.89 (set on the server, outside the pool).
/ip pool
add name=pool-guest ranges=10.6.1.10-10.6.255.250
add name=pool-staff ranges=10.4.1.10-10.4.255.250
add name=pool-admin ranges=10.2.1.100-10.2.1.220
add name=pool-surv300 ranges=10.1.3.100-10.1.3.220
add name=pool-surv100 ranges=10.1.1.100-10.1.1.220

/ip dhcp-server
add name=dhcp-guest interface=vlan600-guest address-pool=pool-guest lease-time=1h disabled=no
add name=dhcp-staff interface=vlan400-staff address-pool=pool-staff lease-time=8h disabled=no
add name=dhcp-admin interface=vlan200-admin address-pool=pool-admin lease-time=1d disabled=no
add name=dhcp-surv300 interface=vlan300-surv address-pool=pool-surv300 lease-time=1d disabled=no
add name=dhcp-surv100 interface=vlan100-surv address-pool=pool-surv100 lease-time=1d disabled=no
/ip dhcp-server network
add address=10.6.0.0/16 gateway=10.6.1.1 dns-server=10.6.1.1 comment=ROYAL_GUEST
add address=10.4.0.0/16 gateway=10.4.1.1 dns-server=10.4.1.1 comment=ROYAL_STAFF
add address=10.2.1.0/24 gateway=10.2.1.1 dns-server=10.2.1.1 comment=ADMIN
add address=10.1.3.0/24 gateway=10.1.3.1 dns-server=10.1.3.1 comment="SURVEILLANCE 300"
add address=10.1.1.0/24 gateway=10.1.1.1 dns-server=10.1.1.1 comment="SURVEILLANCE 100"

/ip dns set allow-remote-requests=yes
/ip dns static
add name=router.hotel.internal address=10.1.3.1
add name=pms.hotel.internal address=10.1.3.89
add name=accounts.hotel.internal address=10.1.3.89
add name=guest.hotel.internal address=10.1.3.89

# --- 7. Firewall: traffic to the router ------------------------------------------------------------------
/ip firewall filter
add chain=input action=accept connection-state=established,related,untracked comment="in: established"
add chain=input action=drop connection-state=invalid comment="in: invalid"
add chain=input action=accept protocol=icmp comment="in: ping"
add chain=input action=accept in-interface-list=MGMT comment="in: ADMIN and rescue may manage the router"
add chain=input action=accept in-interface=vlan300-surv src-address=10.1.3.89 protocol=tcp dst-port=443 comment="in: StaySuite server -> router API"
add chain=input action=accept in-interface-list=LAN protocol=udp dst-port=53,67 comment="in: DNS and DHCP"
add chain=input action=accept in-interface-list=LAN protocol=tcp dst-port=53 comment="in: DNS over TCP"
add chain=input action=drop comment="in: drop everything else (the hotspots add their own rules above this)"

# --- 8. Firewall: traffic through the router -------------------------------------------------------------
add chain=forward action=accept connection-state=established,related,untracked comment="fwd: established"
add chain=forward action=drop connection-state=invalid comment="fwd: invalid"
# guests: internet and the guest app only
add chain=forward action=accept in-interface=vlan600-guest out-interface-list=WAN comment="guest: internet"
add chain=forward action=accept in-interface=vlan600-guest dst-address=10.1.3.89 protocol=tcp dst-port=443 comment="guest: guest app"
add chain=forward action=drop in-interface=vlan600-guest comment="guest: nothing else"
# staff: internet, the PMS, the staff and accounts apps and their installer page
add chain=forward action=accept in-interface=vlan400-staff out-interface-list=WAN comment="staff: internet"
add chain=forward action=accept in-interface=vlan400-staff dst-address=10.1.3.89 protocol=tcp dst-port=443,8443,8444,8081 comment="staff: StaySuite"
add chain=forward action=drop in-interface=vlan400-staff comment="staff: nothing else"
# surveillance: internet (server updates, Channex, NVR apps) and nothing else; ADMIN can reach them
add chain=forward action=accept in-interface=vlan300-surv out-interface-list=WAN comment="300: internet"
add chain=forward action=drop in-interface=vlan300-surv comment="300: nothing else"
add chain=forward action=accept in-interface=vlan100-surv out-interface-list=WAN comment="100: internet (EDIT: remove if cameras must stay offline)"
add chain=forward action=drop in-interface=vlan100-surv comment="100: nothing else"
# admin and rescue port: anywhere
add chain=forward action=accept in-interface=vlan200-admin comment="ADMIN: anywhere"
add chain=forward action=accept in-interface=ether13 comment="rescue port: anywhere"
add chain=forward action=drop comment="fwd: drop everything else (internet cannot come in)"

/ip firewall nat
add chain=srcnat action=masquerade out-interface-list=WAN comment="internet sharing"

# --- 9. Hotspots -----------------------------------------------------------------------------------------
# One login page (hotspot/login.html) serves both: guests see one "Wi-Fi code" box, staff one
# username box. Both log in with an empty password (http-pap). No dns-name: a name ending in .local cannot be opened by iPhones and Macs.
# mac-cookie remembers each phone after its first login (guests 7 days, StaySuite removes them at check-out;
# staff 30 days).
/ip hotspot profile
add name=hsprof-guest hotspot-address=10.6.1.1 login-by=http-chap,http-pap,mac-cookie http-cookie-lifetime=7d \
    html-directory=hotspot use-radius=no
add name=hsprof-staff hotspot-address=10.4.1.1 login-by=http-chap,http-pap,mac-cookie http-cookie-lifetime=30d \
    html-directory=hotspot use-radius=no
/ip hotspot
add name=hs-guest interface=vlan600-guest address-pool=pool-guest profile=hsprof-guest addresses-per-mac=2 disabled=no
add name=hs-staff interface=vlan400-staff address-pool=pool-staff profile=hsprof-staff addresses-per-mac=2 disabled=no
# StaySuite answers before Wi-Fi login: the guest app for guests, the staff and accounts apps for staff.
/ip hotspot walled-garden ip
add server=hs-guest dst-address=10.1.3.89 protocol=tcp dst-port=443 action=accept comment="guest app before Wi-Fi login"
add server=hs-staff dst-address=10.1.3.89 action=accept comment="StaySuite before staff Wi-Fi login"

# Guest speed profiles used by StaySuite Connect (room type -> devices per stay, speed)
/ip hotspot user profile
add name=ss-standard   shared-users=3 rate-limit=10M/10M idle-timeout=30m keepalive-timeout=5m
add name=ss-deluxe     shared-users=4 rate-limit=15M/15M idle-timeout=30m keepalive-timeout=5m
add name=ss-suite      shared-users=5 rate-limit=25M/25M idle-timeout=30m keepalive-timeout=5m
add name=ss-daypass    shared-users=1 rate-limit=5M/5M   idle-timeout=15m keepalive-timeout=5m
add name=ss-conference shared-users=1 rate-limit=10M/10M idle-timeout=15m keepalive-timeout=5m
# Staff: two devices each (phone and tablet or laptop). EDIT the speed if needed.
add name=staff shared-users=2 rate-limit=20M/20M idle-timeout=none keepalive-timeout=10m

# --- 10. StaySuite Connect API account (created DISABLED: set a password, then enable) ----------------
/user group add name=staysuite-api policy=read,write,api,rest-api comment="StaySuite Connect: Wi-Fi codes only"
/user add name=staysuite-connect group=staysuite-api address=10.1.3.89/32,192.168.88.0/24 disabled=yes \
    comment="StaySuite Connect from the StaySuite server; 192.168.88.0/24 is the rescue port"

# --- 11. HTTPS certificate for the REST API --------------------------------------------------------------
/certificate add name=ss-ca common-name=staysuite-router-ca key-usage=key-cert-sign,crl-sign days-valid=3650
/certificate sign ss-ca
/certificate add name=ss-https common-name=router.hotel.internal days-valid=3650 \
    subject-alt-name=DNS:router.hotel.internal,IP:10.1.3.1,IP:10.2.1.1,IP:192.168.88.1
/certificate sign ss-https ca=ss-ca
/certificate export-certificate ss-ca file-name=router-ca

# --- 12. Router services: only what is needed, only from ADMIN, rescue, and the server's API ------------
/ip service
set telnet disabled=yes
set ftp disabled=yes
set www disabled=yes
set api disabled=yes
set api-ssl disabled=yes
set ssh address=10.2.1.0/24,192.168.88.0/24
set winbox address=10.2.1.0/24,192.168.88.0/24
set www-ssl disabled=no certificate=ss-https address=10.2.1.0/24,10.1.3.89/32,192.168.88.0/24
/ip neighbor discovery-settings set discover-interface-list=MGMT
/tool mac-server set allowed-interface-list=MGMT
/tool mac-server mac-winbox set allowed-interface-list=MGMT
/tool bandwidth-server set enabled=no
/ip upnp set enabled=no
/ip socks set enabled=no
/ip proxy set enabled=no

# --- 13. Switch on VLAN filtering last (ether13 keeps working whatever happens on the bridge) ----------
/interface bridge set bridge1 vlan-filtering=yes

# =====================================================================================================
# AFTER IMPORT (type these yourself; passwords never go in this file):
#   /user set admin password="<a long admin password>"
#   /user set staysuite-connect password="<a long API password>" disabled=no
#   Staff Wi-Fi accounts, one per person, username only (CAPITALS, hard to guess, e.g. initials + 4 digits):
#     /ip hotspot user add server=hs-staff profile=staff name=JD4821 password="" comment="John Doe, front desk"
#   Fixed staff devices that should never see the login page (POS tablet, kitchen screen):
#     /ip hotspot ip-binding add server=hs-staff mac-address=AA:BB:CC:DD:EE:FF type=bypassed comment="POS bar"
#   Files > router-ca.crt: download it; on the StaySuite server save it as /etc/staysuite-connect/router-ca.pem
# =====================================================================================================

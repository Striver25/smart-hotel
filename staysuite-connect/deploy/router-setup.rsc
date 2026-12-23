# =====================================================================================================
# iVision StaySuite - full configuration for a MikroTik CCR2116-12G-4S+ (RouterOS 7.12 or later)
# Router, firewall, VLANs and the guest Wi-Fi hotspot that StaySuite Connect drives.
#
# HOW TO USE (step by step in docs/WIFI-ROUTER.md):
#   1. Reset with no default config:  /system reset-configuration no-defaults=yes skip-backup=yes
#   2. Connect a laptop to ether13 and open Winbox by MAC address (Neighbors tab).
#   3. Read the "EDIT" lines below, change them if your site differs, upload this file (Files) and run:
#        /import file-name=router-setup.rsc verbose=yes
#   4. Set the passwords (end of this file) and run:  python -m staysuite_connect.check
#
# PORTS
#   ether1         WAN: internet (DHCP client; a static option is below)
#   sfp-sfpplus1   Trunk to the UniFi core switch (10G). ether2 is a copper alternative to the same trunk.
#   ether3         Access port: Guest (VLAN 20)      - plug a laptop in to test the guest login page
#   ether4         Access port: Staff (VLAN 30)
#   ether5         Access port: Devices (VLAN 40)    - e.g. a receipt printer or card terminal
#   ether6         Access port: Management (untagged)
#   ether7-12      Free
#   ether13        Rescue/lab port: 192.168.88.1/24, never in the bridge, Winbox always works here.
#
# NETWORKS (VLAN on the trunk)
#   Management  untagged  10.10.0.0/24  router .1, controller .4, PMS server .5, guest proxy .6, switches, APs
#   Guest       20        10.20.0.0/21  ROYAL-GUEST Wi-Fi, hotspot login (2,046 addresses)
#   Staff       30        10.30.0.0/23  staff PCs, phones, staff Wi-Fi
#   Devices     40        10.40.0.0/24  printers, card terminals, kitchen screens, TVs, cameras
#
# EDIT: if your switch trunk is not sfp-sfpplus1/ether2, or the WAN is not ether1, replace those names below.
# EDIT: 10.10.0.4 is the UniFi controller and 10.10.0.5 the StaySuite server; replace if different.
# No passwords are set by this file. Fasttrack is left OFF on purpose: hotspot speed limits need it off.
# =====================================================================================================

# --- 1. Name, time ------------------------------------------------------------------------------------
/system identity set name=staysuite-gw
/system clock set time-zone-name=Africa/Lagos
/system ntp client set enabled=yes servers=time.cloudflare.com,pool.ntp.org

# --- 2. Rescue / lab port ether13 (always reachable) --------------------------------------------------
/ip address add address=192.168.88.1/24 interface=ether13 comment="rescue/lab port"
/ip pool add name=pool-rescue ranges=192.168.88.10-192.168.88.50
/ip dhcp-server add name=dhcp-rescue interface=ether13 address-pool=pool-rescue lease-time=1h disabled=no
/ip dhcp-server network add address=192.168.88.0/24 gateway=192.168.88.1 dns-server=192.168.88.1

# --- 3. Interface lists ---------------------------------------------------------------------------------
/interface list
add name=WAN comment="internet"
add name=LAN comment="every inside network"
add name=MGMT comment="may manage the router"

# --- 4. Bridge and VLANs (vlan-filtering is switched on at the end) -------------------------------------
/interface bridge add name=bridge1 vlan-filtering=no protocol-mode=rstp comment="trunk to UniFi switches"
/interface bridge port
add bridge=bridge1 interface=sfp-sfpplus1 pvid=1 comment="trunk to core switch (EDIT)"
add bridge=bridge1 interface=ether2 pvid=1 comment="copper trunk alternative (EDIT)"
# Access ports: one network each, untagged, for testing or a device plugged straight into the router.
# Tagged frames are refused on them, so a device cannot jump to another VLAN.
add bridge=bridge1 interface=ether3 pvid=20 frame-types=admit-only-untagged-and-priority-tagged ingress-filtering=yes comment="access: guest"
add bridge=bridge1 interface=ether4 pvid=30 frame-types=admit-only-untagged-and-priority-tagged ingress-filtering=yes comment="access: staff"
add bridge=bridge1 interface=ether5 pvid=40 frame-types=admit-only-untagged-and-priority-tagged ingress-filtering=yes comment="access: devices"
add bridge=bridge1 interface=ether6 pvid=1 frame-types=admit-only-untagged-and-priority-tagged ingress-filtering=yes comment="access: management"
/interface bridge vlan
add bridge=bridge1 vlan-ids=20 tagged=bridge1,sfp-sfpplus1,ether2 untagged=ether3 comment=guest
add bridge=bridge1 vlan-ids=30 tagged=bridge1,sfp-sfpplus1,ether2 untagged=ether4 comment=staff
add bridge=bridge1 vlan-ids=40 tagged=bridge1,sfp-sfpplus1,ether2 untagged=ether5 comment=devices
/interface vlan
add interface=bridge1 name=vlan20-guest vlan-id=20
add interface=bridge1 name=vlan30-staff vlan-id=30
add interface=bridge1 name=vlan40-devices vlan-id=40

/interface list member
add list=WAN interface=ether1
add list=LAN interface=bridge1
add list=LAN interface=vlan20-guest
add list=LAN interface=vlan30-staff
add list=LAN interface=vlan40-devices
add list=LAN interface=ether13
add list=MGMT interface=bridge1
add list=MGMT interface=ether13

# --- 5. Internet on ether1 -------------------------------------------------------------------------------
/ip dhcp-client add interface=ether1 add-default-route=yes use-peer-dns=yes use-peer-ntp=no disabled=no comment=WAN
# Static WAN instead (EDIT and remove the '#'; then disable the dhcp-client line above):
# /ip address add address=203.0.113.10/29 interface=ether1 comment=WAN
# /ip route add dst-address=0.0.0.0/0 gateway=203.0.113.9 comment=WAN
# /ip dns set servers=1.1.1.1,8.8.8.8

# --- 6. Addresses, DHCP, DNS -----------------------------------------------------------------------------
/ip address
add address=10.10.0.1/24 interface=bridge1 comment=management
add address=10.20.0.1/21 interface=vlan20-guest comment=guest
add address=10.30.0.1/23 interface=vlan30-staff comment=staff
add address=10.40.0.1/24 interface=vlan40-devices comment=devices

/ip pool
add name=pool-mgmt ranges=10.10.0.100-10.10.0.199
add name=pool-guest ranges=10.20.0.10-10.20.7.250
add name=pool-staff ranges=10.30.0.20-10.30.1.250
add name=pool-devices ranges=10.40.0.100-10.40.0.250

/ip dhcp-server
add name=dhcp-mgmt interface=bridge1 address-pool=pool-mgmt lease-time=1d disabled=no
add name=dhcp-guest interface=vlan20-guest address-pool=pool-guest lease-time=1h disabled=no
add name=dhcp-staff interface=vlan30-staff address-pool=pool-staff lease-time=8h disabled=no
add name=dhcp-devices interface=vlan40-devices address-pool=pool-devices lease-time=1d disabled=no
/ip dhcp-server network
add address=10.10.0.0/24 gateway=10.10.0.1 dns-server=10.10.0.1 comment=management
add address=10.20.0.0/21 gateway=10.20.0.1 dns-server=10.20.0.1 comment=guest
add address=10.30.0.0/23 gateway=10.30.0.1 dns-server=10.30.0.1 comment=staff
add address=10.40.0.0/24 gateway=10.40.0.1 dns-server=10.40.0.1 comment=devices

/ip dns set allow-remote-requests=yes
/ip dns static
add name=router.hotel.internal address=10.10.0.1
add name=unifi address=10.10.0.4 comment="UniFi APs find the controller by this name (EDIT)"
add name=pms.hotel.internal address=10.10.0.5
add name=accounts.hotel.internal address=10.10.0.5
add name=guest.hotel.internal address=10.10.0.6

# --- 7. Firewall: traffic to the router ------------------------------------------------------------------
/ip firewall filter
add chain=input action=accept connection-state=established,related,untracked comment="in: established"
add chain=input action=drop connection-state=invalid comment="in: invalid"
add chain=input action=accept protocol=icmp comment="in: ping"
add chain=input action=accept in-interface-list=MGMT comment="in: management may manage the router"
add chain=input action=accept in-interface-list=LAN protocol=udp dst-port=53,67 comment="in: DNS and DHCP"
add chain=input action=accept in-interface-list=LAN protocol=tcp dst-port=53 comment="in: DNS over TCP"
add chain=input action=drop comment="in: drop everything else (hotspot adds its own rules above this)"

# --- 8. Firewall: traffic through the router -------------------------------------------------------------
add chain=forward action=accept connection-state=established,related,untracked comment="fwd: established"
add chain=forward action=drop connection-state=invalid comment="fwd: invalid"
# guests: internet and the guest app only
add chain=forward action=accept in-interface=vlan20-guest out-interface-list=WAN comment="guest: internet"
add chain=forward action=accept in-interface=vlan20-guest dst-address=10.10.0.6 protocol=tcp dst-port=443 comment="guest: guest app"
add chain=forward action=drop in-interface=vlan20-guest comment="guest: nothing else"
# staff: internet and StaySuite
add chain=forward action=accept in-interface=vlan30-staff out-interface-list=WAN comment="staff: internet"
add chain=forward action=accept in-interface=vlan30-staff dst-address=10.10.0.5 protocol=tcp dst-port=443 comment="staff: StaySuite"
add chain=forward action=drop in-interface=vlan30-staff comment="staff: nothing else"
# devices: internet (card terminals) and StaySuite (kitchen screens); the server reaches printers from management
add chain=forward action=accept in-interface=vlan40-devices out-interface-list=WAN comment="devices: internet"
add chain=forward action=accept in-interface=vlan40-devices dst-address=10.10.0.5 protocol=tcp dst-port=443 comment="devices: StaySuite"
add chain=forward action=drop in-interface=vlan40-devices comment="devices: nothing else"
# management and rescue port: anywhere
add chain=forward action=accept in-interface=bridge1 comment="management: anywhere"
add chain=forward action=accept in-interface=ether13 comment="rescue port: anywhere"
add chain=forward action=drop comment="fwd: drop everything else (internet cannot come in)"

/ip firewall nat
add chain=srcnat action=masquerade out-interface-list=WAN comment="internet sharing"

# --- 9. Guest Wi-Fi hotspot ------------------------------------------------------------------------------
# http-pap gives the one-scan QR login and code-only logins. Upload deploy/hotspot/login.html to the router's
# "hotspot" folder (Files) afterwards so guests see one "Wi-Fi code" box.
# No dns-name: the login page is at http://10.20.0.1. A name ending in .local cannot be opened by iPhones and Macs.
# mac-cookie remembers each phone after its first login, so it reconnects by itself for up to 7 days;
# StaySuite deletes the cookies at check-out.
/ip hotspot profile add name=hsprof-guest hotspot-address=10.20.0.1 \
    login-by=http-chap,http-pap,mac-cookie http-cookie-lifetime=7d html-directory=hotspot use-radius=no
/ip hotspot add name=hs-guest interface=vlan20-guest address-pool=pool-guest profile=hsprof-guest \
    addresses-per-mac=2 disabled=no
/ip hotspot walled-garden ip add dst-address=10.10.0.6 action=accept comment="guest app before Wi-Fi login"

# Speed profiles used by StaySuite Connect (room type -> devices per stay, speed)
/ip hotspot user profile
add name=ss-standard   shared-users=3 rate-limit=10M/10M idle-timeout=30m keepalive-timeout=5m
add name=ss-deluxe     shared-users=4 rate-limit=15M/15M idle-timeout=30m keepalive-timeout=5m
add name=ss-suite      shared-users=5 rate-limit=25M/25M idle-timeout=30m keepalive-timeout=5m
add name=ss-daypass    shared-users=1 rate-limit=5M/5M   idle-timeout=15m keepalive-timeout=5m
add name=ss-conference shared-users=1 rate-limit=10M/10M idle-timeout=15m keepalive-timeout=5m

# --- 10. StaySuite Connect API account (created DISABLED: set a password, then enable) ----------------
/user group add name=staysuite-api policy=read,write,api,rest-api comment="StaySuite Connect: Wi-Fi codes only"
/user add name=staysuite-connect group=staysuite-api address=10.10.0.5/32,192.168.88.0/24 disabled=yes \
    comment="StaySuite Connect; 192.168.88.0/24 is for the lab, remove it at go-live"

# --- 11. HTTPS certificate for the REST API --------------------------------------------------------------
/certificate add name=ss-ca common-name=staysuite-router-ca key-usage=key-cert-sign,crl-sign days-valid=3650
/certificate sign ss-ca
/certificate add name=ss-https common-name=router.hotel.internal days-valid=3650 \
    subject-alt-name=DNS:router.hotel.internal,IP:10.10.0.1,IP:192.168.88.1
/certificate sign ss-https ca=ss-ca
/certificate export-certificate ss-ca file-name=router-ca

# --- 12. Router services: only what is needed, only from management -------------------------------------
/ip service
set telnet disabled=yes
set ftp disabled=yes
set www disabled=yes
set api disabled=yes
set api-ssl disabled=yes
set ssh address=10.10.0.0/24,192.168.88.0/24
set winbox address=10.10.0.0/24,192.168.88.0/24
set www-ssl disabled=no certificate=ss-https address=10.10.0.0/24,192.168.88.0/24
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
#   Files > router-ca.crt: download it; on the StaySuite server save it as /etc/staysuite-connect/router-ca.pem
#   and put the API password in ZC_ROUTER_PASSWORD. Then: python -m staysuite_connect.check
# =====================================================================================================

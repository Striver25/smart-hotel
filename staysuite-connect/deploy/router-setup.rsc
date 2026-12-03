# StaySuite Connect - guest hotspot on MikroTik CCR2116-12G-4S+ (RouterOS 7.16.1)
# TEMPLATE: review interface names, addresses and certificates before importing.
# Assumes UniFi U6+ APs broadcast SSID ROYAL-GUEST on VLAN 20 (guest), trunked to the router via bridge "bridge1".

# 1. Guest VLAN and addressing (/21 = 2,046 hosts: 154 rooms today, ~350 after expansion)
/interface vlan add interface=bridge1 name=vlan20-guest vlan-id=20
/ip address add address=10.20.0.1/21 interface=vlan20-guest
/ip pool add name=pool-guest ranges=10.20.0.10-10.20.7.250
/ip dhcp-server add name=dhcp-guest interface=vlan20-guest address-pool=pool-guest lease-time=1h
/ip dhcp-server network add address=10.20.0.0/21 gateway=10.20.0.1 dns-server=10.20.0.1

# 2. Hotspot server; http-pap allows the one-scan QR login link and code-only logins (no password).
#    Upload deploy/hotspot/login.html into the router's "hotspot" folder (Files) to show a single "Wi-Fi code" box.
/ip hotspot profile add name=hsprof-guest hotspot-address=10.20.0.1 dns-name=wifi.hotel.local \
    login-by=http-pap,http-chap html-directory=hotspot
/ip hotspot add name=hs-guest interface=vlan20-guest address-pool=pool-guest profile=hsprof-guest

# 3. User profiles referenced by StaySuite Connect (devices per stay, speed, idle timeout)
/ip hotspot user profile
add name=zr-standard   shared-users=3 rate-limit=10M/10M idle-timeout=30m
add name=zr-deluxe     shared-users=4 rate-limit=15M/15M idle-timeout=30m
add name=zr-suite      shared-users=5 rate-limit=25M/25M idle-timeout=30m
add name=zr-daypass    shared-users=1 rate-limit=5M/5M   idle-timeout=15m
add name=zr-conference shared-users=1 rate-limit=10M/10M idle-timeout=15m

# 4. Least-privilege API account, reachable only from the StaySuite Connect server (10.10.0.5)
/user group add name=staysuite-api policy=read,write,api,rest-api
/user add name=staysuite-connect group=staysuite-api address=10.10.0.5/32 password=CHANGE-ME

# 5. HTTPS for the REST API, plain HTTP admin off
/certificate add name=zc-ca common-name=staysuite-router-ca key-usage=key-cert-sign,crl-sign
/certificate sign zc-ca
/certificate add name=zc-https common-name=router.hotel.local
/certificate sign zc-https ca=zc-ca
/ip service set www-ssl disabled=no certificate=zc-https address=10.10.0.5/32,10.10.0.0/24
/ip service set www disabled=yes

vrf-o-matic.py
==============

Add a L3VPN (VPNv4, VPNv6 or both) to the routers of a Containerlab lab, or remove it.

Overview
--------
- Reads BGP, loopbacks and existing VPNs from the devices.
- If there are VPNs, asks whether to add another one or to remove some.
- Add: asks for the address families, the VPN ID, the name and the routers. Creates the
  VRF / VPN instance and a loopback in it on every selected router, and redistributes the
  connected networks of the VPN into BGP.
- Remove: asks for the VPNs and the routers, and removes all of this again.
- Shows the plan and asks for confirmation before anything is changed.
- Commits and/or saves the configuration.

Supported kinds
---------------
cisco_xrd, cisco_c8000v, huawei_vrp

The script asks which nodes to include. If a selected node is of any other kind, it asks
whether to ignore it or to stop. See clab_common.md, "Node selection".

Only the included nodes are read and offered in the questions below.

Adding a VPN
------------
1. Address families: IPv4 (VPNv4), IPv6 (VPNv6) or both
2. VPN ID, 1-255. The default is the lowest one that is free on all included routers. Everything
   else is derived from it, see below.
3. VPN name, `VPN<ID>` by default
4. Routers, by number or name and separated by commas. All by default.

Numbering
---------
| Item                | Value                                    | VPN 1 on 1.1.1.3 |
|---------------------|------------------------------------------|------------------|
| Loopback            | `Loopback<100 + ID>`                     | `Loopback101`    |
| IPv4 address        | `172.16.<ID>.<last octet of Loopback0>`  | `172.16.1.3/32`  |
| IPv6 address        | `fd00:<ID>::<last octet of Loopback0>`   | `fd00:1::3/128`  |
| Route distinguisher | `<Loopback0>:<ID>`                       | `1.1.1.3:1`      |
| Route target        | `<AS>:<ID>`, import and export           | `65000:1`        |

What is configured
------------------
- Cisco IOS-XR: `vrf`, the loopback in it, and in `router bgp` the VRF with
  `redistribute connected`
- Cisco IOS-XE: `vrf definition`, the loopback in it, and in `router bgp` the address
  families of the VRF with `redistribute connected`
- Huawei VRP: `ip vpn-instance`, the loopback in it, and in `bgp` the VPN instance with
  `import-route direct`

Running it again with the same answers is fine, also to add the second address family or
more routers to a VPN. The script stops before anything is changed if the loopback is
already used for something else, or if the VPN exists with another route distinguisher.
A router without BGP is reported and not available for a new VPN.

Removing VPNs
-------------
Offered are all VPNs with a loopback from `Loopback101` to `Loopback355` in them, no
matter how they were created. For each selected VPN and router the script removes

- the VPN in BGP, with everything in it, e.g. neighbors to customer routers
- the loopback
- the VRF / VPN instance

This also works after bgp-wiper.py, which only removes the first of these. The script
stops before anything is changed if a selected VPN has other interfaces, as they would
lose their addresses. Remove the VPN from these interfaces first.

A node that fails is reported and does not stop the others. The exit code is 1 if any
node failed.

Usage
-----
1. Ensure the lab has addresses, loopbacks, OSPF, LDP and BGP:
   noshutter.py, xnetter.py, loop-the-loop.py, ospf-wizard.py, lllegacy-labler.py,
   bgp-wizard.py
2. Run the script inside the Containerlab lab directory:

    ./vrf-o-matic.py

The VPN traffic needs a labeled transport between the routers. The script warns if a
router has no LDP.

Check the VPN with a ping from one loopback to another:

- Cisco IOS-XR: `ping vrf VPN1 172.16.1.1 source Loopback101`,
  `ping vrf VPN1 fd00:1::1 source Loopback101`
- Cisco IOS-XE: `ping vrf VPN1 172.16.1.1 source Loopback101`,
  `ping vrf VPN1 ipv6 fd00:1::1 source Loopback101`
- Huawei VRP: `ping -vpn-instance VPN1 -a 172.16.1.1 172.16.1.3`,
  `ping ipv6 vpn-instance VPN1 -a fd00:1::1 fd00:1::3`

Requirements
------------
- Python 3.8+
- Scrapli (`pip install scrapli scrapli-community`)
- PyYAML (`pip install pyyaml`)
- Containerlab installed and working
- `clab_common.py` in the same directory

Author
------
Stephan

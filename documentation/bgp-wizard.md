bgp-wizard.py
=============

Configure hierarchical iBGP on the routers of a Containerlab lab.

Overview
--------
- Reads the nodes from Containerlab and their loopback IPv4 addresses from the devices.
  The loopback is the BGP router-id and the source of all sessions.
- Plans iBGP sessions with route reflectors by the role of the routers, or a flat network
  with one route reflector that you select.
- Shows the plan and offers to export the configurations as files.
- Asks for confirmation before anything is changed on the devices.
- Commits and/or saves the configuration.

Supported kinds
---------------
cisco_xrd, cisco_c8000v, huawei_vrp

The script asks which nodes to include. If a selected node is of any other kind, it asks
whether to ignore it or to stop. See clab_common.md, "Node selection".

All sessions are between included nodes. For a lab with several AS run the script once per
AS, each time with the nodes and the number of this AS.

Router roles
------------
The role depends on the beginning of the node name in the *.clab.yml, upper or lower
case. `clab-srv6-lab-crr1` is the node `crr1`.

| Name       | Role                                        | Route reflector for      |
|------------|---------------------------------------------|--------------------------|
| `crr*`     | Core route reflector                        | `ccr*`, `chr*`, `sar*`   |
| `ccr*`     | Core router                                 |                          |
| `chr*`     | Core router with links to the distribution  | `dhr*`, `dsr*`, `ahr*`   |
| `sar*`     | Service router                              |                          |
| `dhr*`     | Distribution router                         |                          |
| `dsr*`     | Distribution router                         |                          |
| `ahr*`     | Access router, aggregates the `asr*`        | `asr*`                   |
| `asr*`     | Access router                               |                          |
| `ce*`      | Customer router                             |                          |
| all others | other                                       |                          |

These roles are more detailed than the categories of loop-the-loop.py and
ospf-wizard.py. Names like `c1` or `d1` have no role here.

Modes
-----
a) Route reflector hierarchy: every router peers with all route reflectors of its role,
   see the table above. The `crr*` have a full mesh. Which routers are directly
   connected does not matter. Routers without a peer, e.g. `ce*`, are skipped. If no
   router has a peer, the flat network is offered.
b) Flat network: one route reflector, all other included routers are its clients, whatever their
   names are. The script shows the routers with their links and asks which one shall be
   the route reflector. There are no sessions between the clients. If there are `ce*`
   routers, the script asks whether to include them.

What is configured
------------------
- `bgp <AS>` with router-id, timers 30/90 and graceful restart, on Cisco IOS-XR also NSR
- Address families of all sessions: IPv4 labeled-unicast (BGP-LU), VPNv4, VPNv6
- The own loopback is announced in BGP-LU
- A group per kind of session, e.g. `CHR-to-CRR`, with password, update source
  and next-hop-self. The latter is not used between the `crr*`, and not by the route
  reflector of the flat network, so that traffic does not take the way through it.
- A description per neighbor: `To <node> with Loopback0 <address>`
- Cisco IOS-XR: the route-policy `RP_BGPLU_Lo0` allocates labels for all loopbacks in
  LOOPBACK0_NET
- Cisco IOS-XE: `send-label` in the address family IPv4 unicast is BGP-LU there. It
  allocates labels for all routes in BGP, not only for LOOPBACK0_NET. `next-hop-self all`
  is used, as `next-hop-self` alone does not change routes that are reflected.
- Huawei VRP: `mpls lsr-id` and `mpls`, which are required for BGP-LU, and
  `undo policy vpn-target` on route reflectors to keep the VPN routes of the clients

The sessions need IP reachability between the loopbacks, see ospf-wizard.py. BGP-LU
also needs a labeled transport between the loopbacks, e.g. LDP, see lllegacy-labler.py.
Without it Huawei VRP receives the BGP-LU routes, but does not use or reflect them.

Defaults
--------
Change these constants in the script if needed:

- DEFAULT_AS = 65000, can also be entered at the start
- BGP_PASSWORD = "hurz123"
- LOOPBACK0_NET = "1.1.1.0/24", as used by loop-the-loop.py

Existing BGP configuration
--------------------------
At the start the script checks whether any included router already has BGP. If so, it lists them
and asks whether to proceed or stop.

The script only adds configuration. Running it again without changes is fine. If the
roles, the mode or the route reflector have changed, stop and remove the old BGP
configuration first with bgp-wiper.py. Otherwise leftovers stay active. A router that has
BGP with another AS than the one entered is reported and not configured.

A node that fails is reported and does not stop the others. A node that cannot be
read is not configured and not used as a peer. The exit code is 1 if any node failed.

Usage
-----
1. Ensure the lab has addresses, loopbacks and OSPF:
   noshutter.py, xnetter.py, loop-the-loop.py, ospf-wizard.py
2. Run the script inside the Containerlab lab directory:

    ./bgp-wizard.py

The exported configurations are in `./bgp-wizard_configs/<node>.cfg`. They contain the
BGP password in clear text.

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

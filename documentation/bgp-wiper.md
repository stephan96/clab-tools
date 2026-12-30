bgp-wiper.py
============

Remove all BGP configuration from the routers of a Containerlab lab, e.g. before
running bgp-wizard.py with another route reflector, other node names or in another mode.

Supported kinds
---------------
cisco_xrd, cisco_c8000v, huawei_vrp

The script asks which nodes to include. If a selected node is of any other kind, it asks
whether to ignore it or to stop. See clab_common.md, "Node selection".

What it does
------------
1. Runs `containerlab inspect -f json` in the current directory and discovers lab nodes.
2. Asks which nodes to include.
3. Reads the credentials from `clab-<lab>/ansible-inventory.yml`.
4. Reads the configuration of these nodes and looks for BGP.
5. Presents a per-router summary of the discovered BGP processes.
6. Asks once whether to remove BGP from these routers. With any answer but `y` the
   script stops and changes nothing.
7. Removes BGP on these routers in parallel, commits and/or saves the configuration.

What is removed
---------------
**All** BGP processes with everything in them, not only what bgp-wizard.py has
configured. This includes other neighbors, VRFs and address families:

| Platform          | Removed                                                            |
|-------------------|--------------------------------------------------------------------|
| Cisco IOS-XR      | `router bgp <AS>`, also with `instance <name>`                     |
| Cisco IOS-XE      | `router bgp <AS>`                                                  |
| Huawei VRP        | `bgp <AS>`, also with `instance <name>`                            |

In addition the route-policy `RP_BGPLU_Lo0` that bgp-wizard.py creates on Cisco IOS-XR.

What is kept
------------
- Addresses, loopbacks, OSPF and LDP
- VRFs / VPN instances and their interfaces. Only their part within BGP is removed.
- Any other route-policy
- `mpls lsr-id` and `mpls` on Huawei VRP, as LDP uses them as well

The save (Cisco IOS-XE, Huawei VRP) covers the whole running configuration, so unsaved
changes made by hand are saved as well. Cisco XRd persists the configuration with the commit.

A node that fails is reported and does not stop the others. The exit code is 1 if
any node failed.

Usage
-----
Run this from inside the Containerlab lab directory that contains the .clab.yml file:

    ./bgp-wiper.py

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

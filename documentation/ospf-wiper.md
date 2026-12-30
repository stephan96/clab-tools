ospf-wiper.py
=============

Remove all OSPF configuration from the routers of a Containerlab lab, e.g. before
running ospf-wizard.py with other node names or in another mode.

Supported kinds
---------------
cisco_xrd, cisco_c8000v, cisco_csr1000v, cisco_vios, huawei_vrp,
juniper_vjunosrouter, nokia_srlinux

The script asks which nodes to include. If a selected node is of any other kind, it asks
whether to ignore it or to stop. See clab_common.md, "Node selection".

What it does
------------
1. Runs `containerlab inspect -f json` in the current directory and discovers lab nodes.
2. Asks which nodes to include.
3. Reads the credentials from `clab-<lab>/ansible-inventory.yml`.
4. Reads the configuration of these nodes and looks for OSPF.
5. Presents a per-router summary of the discovered OSPF processes.
6. Asks once whether to remove OSPF from these routers. With any answer but `y` the
   script stops and changes nothing.
7. Removes OSPF on these routers in parallel, commits and/or saves the configuration.

What is removed
---------------
**All** OSPFv2 processes, not only those of ospf-wizard.py:

| Platform          | Removed                                                            |
|-------------------|--------------------------------------------------------------------|
| Cisco IOS-XR      | `router ospf <id>`                                                 |
| Cisco IOS/IOS-XE  | `router ospf <id>`, all `ip ospf ...` lines of the interfaces      |
| Huawei VRP        | `ospf <id>`, all `ospf ...` lines of the interfaces                |
| Juniper           | `protocols ospf`, also in routing instances                        |
| Nokia SR Linux    | `protocols ospf` in all network-instances                          |

In addition the helpers that ospf-wizard.py creates for the loopback: the route
policy `OSPF-LOOPBACK0` and on Juniper the routing instances and rib-groups `OSPF-<id>`
and the rib-group `OSPF-LOOPBACK0`.

What is kept
------------
- Addresses, loopbacks and descriptions
- OSPFv3 (IPv6)
- `routing-options router-id` on Juniper, as other protocols use it as well

The save (Cisco IOS/IOS-XE, Huawei VRP, Nokia SR Linux) covers the whole running
configuration, so unsaved changes made by hand are saved as well. Cisco XRd and
Junos persist the configuration with the commit.

A node that fails is reported and does not stop the others. The exit code is 1 if
any node failed.

Usage
-----
Run this from inside the Containerlab lab directory that contains the .clab.yml file:

    ./ospf-wiper.py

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

xnetter.py
========================

Assign point-to-point IPv4 /31 and IPv6 /127 addresses to all links of the
current Containerlab lab and configure them on the devices.

Supported kinds
---------------
| Containerlab kind    | Interface name on the device (`ethN` = container)  |
|----------------------|----------------------------------------------------|
| cisco_xrd            | Gi0-0-0-1 -> GigabitEthernet0/0/0/1                |
| cisco_c8000v         | eth1 -> GigabitEthernet2                           |
| cisco_csr1000v       | eth1 -> GigabitEthernet2                           |
| cisco_vios           | eth1 -> GigabitEthernet0/1, eth4 -> ...1/0         |
| huawei_vrp           | eth1 -> Ethernet3/0/1                              |
| juniper_vjunosrouter | eth1 -> ge-0/0/0                                   |
| nokia_srlinux        | e1-1 -> ethernet-1/1                               |

The script asks which nodes to include. If a selected node is of any other kind, it asks
whether to ignore it or to stop. See clab_common.md, "Node selection".

All links of the included nodes are configured, also those to nodes that are not included,
e.g. between two AS. Of such a link only the end on the included node is configured. The
addresses are always allocated for the whole lab, so they do not depend on the selection
and the script can be run separately for each part of the lab.

Steps
-----
1. Run `containerlab inspect -f json`
2. Read the links from `clab-<lab>/topology-data.json`. Containerlab has already
   translated interface aliases of the *.clab.yml there (e.g. `Gi3` -> `eth2`)
3. Ask which nodes to include
4. Read the credentials from `clab-<lab>/ansible-inventory.yml`
5. For each link of the lab allocate the next /31 from 10.10.10.0/24 and map it to an
   IPv6 /127 by embedding the IPv4 address into the low 32 bits of fc00::
6. Show the allocations of the included nodes and ask for confirmation
7. Configure each included node (in parallel): description `To neighbor <peer> <iface>`,
   IPv4 and IPv6 address, no shutdown
8. Commit and/or save the configuration

Addresses that are already configured on these interfaces are replaced.

Platform specifics
------------------
- Cisco vIOS L2: the ports are turned into routed ports (`no switchport`)
- Nokia SR Linux: subinterface 0 is used and added to network-instance `default`
- Juniper: unit 0 is used

The save (Cisco IOS/IOS-XE, Huawei VRP, Nokia SR Linux) covers the whole running
configuration, so unsaved changes made by hand are saved as well. Cisco XRd and
Junos persist the configuration with the commit.

A node that fails is reported and does not stop the others. The exit code is 1
if any node failed.

Requirements
------------
- Python 3.8+
- Scrapli (`pip install scrapli scrapli-community`)
- PyYAML (`pip install pyyaml`)
- Containerlab installed and working
- `clab_common.py` in the same directory

Usage
-----
From inside your Containerlab lab directory:

    xnetter.py

isis-wiper.py
=============

Remove all IS-IS configuration from the routers of a Containerlab lab, e.g. before
running isis-wizard.py with other node names or in another mode.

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
4. Reads the configuration of these nodes and looks for IS-IS.
5. Presents a per-router summary of the discovered IS-IS processes.
6. Asks once whether to remove IS-IS from these routers. With any answer but `y` the
   script stops and changes nothing.
7. Removes IS-IS on these routers in parallel, commits and/or saves the configuration.

What is removed
---------------
**All** IS-IS processes, not only those of isis-wizard.py, also with other levels and IPv6:

| Platform          | Removed                                                              |
|-------------------|----------------------------------------------------------------------|
| Cisco IOS-XR      | `router isis <name>`                                                 |
| Cisco IOS/IOS-XE  | `router isis <name>`, all IS-IS lines of the interfaces              |
| Huawei VRP        | `isis <id>`, all `isis ...` lines of the interfaces                  |
| Juniper           | `protocols isis` and `isis-instance`, also in routing instances,     |
|                   | `family iso` of the interfaces                                       |
| Nokia SR Linux    | `protocols isis` in all network-instances                            |

In addition the route policy `ISIS-LOOPBACK0` that isis-wizard.py creates.

What is kept
------------
- Addresses, loopbacks and descriptions
- OSPF and LDP. Only the synchronization of IS-IS and LDP is removed.

The save (Cisco IOS/IOS-XE, Huawei VRP, Nokia SR Linux) covers the whole running
configuration, so unsaved changes made by hand are saved as well. Cisco XRd and
Junos persist the configuration with the commit.

A node that fails is reported and does not stop the others. The exit code is 1 if
any node failed.

Usage
-----
Run this from inside the Containerlab lab directory that contains the .clab.yml file:

    ./isis-wiper.py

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

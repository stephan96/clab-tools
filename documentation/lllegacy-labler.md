lllegacy-labler.py
==================

Configure MPLS with LDP on the routers of a Containerlab lab.

Overview
--------
- Enables LDP on all links that run OSPF or IS-IS on both ends, see ospf-wizard.py and
  isis-wizard.py.
- Uses the loopback address as LDP router-id and transport address.
- Enables the synchronization of the IGP and LDP on these links. While the LDP session
  of a link is down, OSPF and IS-IS announce the maximum metric for it, so that no
  labeled traffic is lost there.
- Shows the plan and asks for confirmation before anything is changed.
- Commits and/or saves the configuration.

Supported kinds
---------------
| Containerlab kind    | LDP | IGP-LDP synchronization  |
|----------------------|-----|--------------------------|
| cisco_xrd            | yes | yes                      |
| cisco_c8000v         | yes | yes                      |
| cisco_csr1000v       | yes | yes                      |
| cisco_vios           | yes | no, not available        |
| huawei_vrp           | yes | yes                      |
| juniper_vjunosrouter | yes | yes                      |
| nokia_srlinux        | no  |                          |

Nokia SR Linux is not supported, because the simulated data center switches
(7220 IXR-D/H) have no MPLS. LDP is not enabled on the links to such nodes, they keep on
forwarding plain IP.

The script asks which nodes to include. If a selected node is of any other kind, it asks
whether to ignore it or to stop. See clab_common.md, "Node selection".

Which links get LDP
-------------------
The OSPF and IS-IS interfaces are read from the devices. A link gets LDP if

1. both ends are included nodes, and
2. both ends run OSPF on it or both ends run IS-IS on it, in whatever process.

If a link runs both, the synchronization is enabled for both.

Links to nodes that are not included, e.g. in another AS, get no LDP, even if they run
OSPF or IS-IS. Neither do links without an IGP, e.g. to customer routers (ce*). On Cisco
IOS/IOS-XE and Huawei VRP OSPF is only recognized if it is enabled in the interface
configuration, as ospf-wizard.py does it, and not by `network` statements.

What is configured
------------------
- Cisco IOS-XR: `mpls ldp` with router-id and interfaces, `mpls ldp sync` on the
  OSPF and IS-IS interfaces
- Cisco IOS/IOS-XE: `mpls ldp router-id Loopback0 force`, `mpls ip` on the interfaces,
  `mpls ldp sync` in the OSPF and IS-IS processes
- Huawei VRP: `mpls lsr-id`, `mpls` and `mpls ldp` globally and on the interfaces,
  `ospf ldp-sync` and `isis ldp-sync` on the interfaces
- Juniper: `family mpls` and `protocols ldp` for the interfaces, `protocols mpls
  interface all`, `ldp-synchronization` on the OSPF and IS-IS interfaces

The script only adds configuration, running it again is fine. ospf-wiper.py and
isis-wiper.py remove the synchronization together with the IGP, but LDP itself stays.

A node that fails is reported and does not stop the others. A node that cannot be
read is not configured, and neither are its links on the other end. The exit code is
1 if any node failed.

Usage
-----
1. Ensure the lab has addresses, loopbacks and OSPF or IS-IS:
   noshutter.py, xnetter.py, loop-the-loop.py, ospf-wizard.py or isis-wizard.py
2. Run the script inside the Containerlab lab directory:

    ./lllegacy-labler.py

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

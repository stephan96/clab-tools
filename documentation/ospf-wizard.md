ospf-wizard.py
==============

Automates OSPF (OSPFv2, IPv4) configuration for the routers of a Containerlab lab.

OVERVIEW
--------
- Reads the loopback IPv4 address from each device (used as router-id).
- Reads the links from the Containerlab topology, LLDP is not needed.
- Configures OSPF processes per link, depending on the router categories.
- Announces the loopback in all OSPF processes of a router.
- Configures the links as point-to-point.
- Shows the plan and asks for confirmation before anything is changed.
- Commits and/or saves the configuration.

SUPPORTED KINDS
---------------
cisco_xrd, cisco_c8000v, cisco_csr1000v, cisco_vios, huawei_vrp,
juniper_vjunosrouter, nokia_srlinux

The script asks which nodes to include. If a selected node is of any other kind, it asks
whether to ignore it or to stop. See clab_common.md, "Node selection".

OSPF is only enabled on links between two included nodes. Links to other nodes get no
OSPF, e.g. those between two AS or OSPF domains. The script lists these links.

ROUTER CATEGORIES
-----------------
The same names as in loop-the-loop.py. The category depends on the beginning of the
node name in the *.clab.yml (upper/lower case matters). `clab-srv6-lab-crr1` is the
node `crr1`.

| Name       | Category              |
|------------|-----------------------|
| `crr*`     | Core route reflectors |
| `c*`       | Core routers          |
| `s*`       | Service routers       |
| `d*`       | Distribution routers  |
| `a*`       | Access routers        |
| `ce*`      | Customer routers      |
| all others | other                 |

LINK-TO-OSPF RULES
------------------
| Link between                              | OSPF process | Area                   |
|-------------------------------------------|--------------|------------------------|
| `crr*`, `c*`, `s*` and `crr*`, `c*`, `s*` | 1            | OSPF_AREA_CORE         |
| `crr*`, `c*` and `d*`                     | 10           | OSPF_AREA_DISTRIBUTION |
| `d*` and `d*`                             | 10           | OSPF_AREA_DISTRIBUTION |
| `d*` and `a*`                             | 10           | OSPF_AREA_DISTRIBUTION |
| `a*` and `a*`                             | 100          | OSPF_AREA_ACCESS       |
| anything else, e.g. `ce*`                 | no OSPF      |                        |

A router runs the processes of its links. Examples:

| Router | Links to   | OSPF processes                        |
|--------|------------|---------------------------------------|
| `c1`   | `c2`       | 1                                     |
| `c2`   | `c1`, `d1` | 1 (link to `c1`), 10 (link to `d1`)   |
| `d1`   | `c2`, `a1` | 10                                    |
| `a1`   | `d1`, `a2` | 10 (link to `d1`), 100 (link to `a2`) |
| `ce1`  | `a1`       | none                                  |

There is no redistribution between the processes, except for the own loopback.

FULL FALLBACK
-------------
Process 1 / area OSPF_AREA_CORE on all included routers and the links between them,
whatever their names are.
Either selected at the start (mode b), or offered in mode a if no router matches a
category.

LOOPBACK
--------
The loopback has to be configured before, see loop-the-loop.py. A router without a
loopback IPv4 address is reported and not configured.

Cisco IOS-XR has the loopback as passive interface in every process. On the other
platforms an interface can only be in one process. There the
loopback is a passive interface in the lowest process and is redistributed into the
others (external route) with the route policy OSPF-LOOPBACK0.

PLATFORM SPECIFICS
------------------
- Juniper: the lowest process is `protocols ospf`, any other is a routing instance
  `OSPF-<process>` of the type no-forwarding. Rib-groups copy its routes to the default
  routing table, and the loopback to the instance
- Nokia SR Linux: OSPF instance `<process>` in network-instance `default`. Only one
  process is possible there. A node that needs more, e.g. `a1` in the table above, is
  reported and not configured

EXISTING OSPF CONFIGURATION
---------------------------
The script only adds configuration. Running it again without changes is fine. If the
categories, the links or the mode have changed, remove the old OSPF configuration
first with ospf-wiper.py. Otherwise leftovers stay active.

USAGE
-----
1. Ensure the containerlab lab is deployed and has addresses:
   noshutter.py, xnetter.py, loop-the-loop.py
2. Run the script inside the Containerlab lab directory:
    $ ./ospf-wizard.py
3. Choose the mode, check the plan and confirm.

A node that fails is reported and does not stop the others. The exit code is 1 if
any node failed.

REQUIREMENTS
------------
- Python 3.8+
- Scrapli (`pip install scrapli scrapli-community`)
- PyYAML (`pip install pyyaml`)
- Containerlab installed and working
- `clab_common.py` and `igp_common.py` in the same directory

AUTHOR
------
Stephan

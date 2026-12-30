#!/usr/bin/env python3
"""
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
"""

from igp_common import run_wizard

# Define Areas to be used per network region
OSPF_AREA_CORE = "0.0.0.0"
OSPF_AREA_DISTRIBUTION = "0.0.0.0"
OSPF_AREA_ACCESS = "0.0.0.0"

# OSPF process -> area
AREAS = {1: OSPF_AREA_CORE, 10: OSPF_AREA_DISTRIBUTION, 100: OSPF_AREA_ACCESS}

# Configuration commands per platform.
# `process`       for each OSPF process, with {pid}, {area}, {rid}
# `loopback`      for the lowest process: loopback as passive interface
# `more_loopback` for all other processes: redistribute the loopback
# `link`          for each link, with {pid}, {area}, {iface}
# `more_link`     for each link that is not in the lowest process, before `link`
# {ospf} is the configuration path of the process on Juniper. Platforms without
# `loopback` have it in every process as part of `process`.
# `single_process` marks platforms that can only run one process.
CISCO_IOS = {
    "process": ["router ospf {pid}", "router-id {rid}"],
    "loopback": [
        "passive-interface Loopback0",
        "interface Loopback0",
        "ip ospf {pid} area {area}",
    ],
    "more_loopback": [
        "redistribute connected subnets route-map OSPF-LOOPBACK0",
        "route-map OSPF-LOOPBACK0 permit 10",
        "match interface Loopback0",
    ],
    "link": [
        "interface {iface}",
        "ip ospf network point-to-point",
        "ip ospf {pid} area {area}",
    ],
}

KINDS = {
    "cisco_xrd": {
        "process": [
            "router ospf {pid}",
            "router-id {rid}",
            "area {area}",
            "network point-to-point",
            "interface Loopback0",
            "passive enable",
            "root",
        ],
        "link": ["router ospf {pid}", "area {area}", "interface {iface}", "root"],
    },
    "cisco_c8000v": CISCO_IOS,
    "cisco_csr1000v": CISCO_IOS,
    "cisco_vios": CISCO_IOS,
    "huawei_vrp": {
        "process": ["ospf {pid} router-id {rid}", "area {area}", "quit", "quit"],
        "loopback": [
            "ospf {pid}",
            "silent-interface LoopBack0",
            "quit",
            "interface LoopBack0",
            "ospf enable {pid} area {area}",
            "quit",
        ],
        "more_loopback": [
            "route-policy OSPF-LOOPBACK0 permit node 10",
            "if-match interface LoopBack0",
            "quit",
            "ospf {pid}",
            "import-route direct route-policy OSPF-LOOPBACK0",
            "quit",
        ],
        "link": [
            "interface {iface}",
            "ospf enable {pid} area {area}",
            "ospf network-type p2p",
            "quit",
        ],
    },
    "juniper_vjunosrouter": {
        "process": [],
        "loopback": [
            "set routing-options router-id {rid}",
            "set {ospf} area {area} interface lo0.0 passive",
        ],
        "more_loopback": [
            "set policy-options policy-statement OSPF-LOOPBACK0 term 1 from protocol direct",
            "set policy-options policy-statement OSPF-LOOPBACK0 term 1 from interface lo0.0",
            "set policy-options policy-statement OSPF-LOOPBACK0 term 1 then accept",
            "set policy-options policy-statement OSPF-LOOPBACK0 term 2 then reject",
            "set routing-instances OSPF-{pid} instance-type no-forwarding",
            "set routing-instances OSPF-{pid} routing-options router-id {rid}",
            "set {ospf} export OSPF-LOOPBACK0",
            # An instance has its own routing table: copy its routes to the default
            # table, and the loopback from there to the instance to announce it
            "set routing-options rib-groups OSPF-{pid} import-rib OSPF-{pid}.inet.0",
            "set routing-options rib-groups OSPF-{pid} import-rib inet.0",
            "set routing-instances OSPF-{pid} routing-options interface-routes"
            " rib-group inet OSPF-{pid}",
            "set {ospf} rib-group OSPF-{pid}",
            "set routing-options rib-groups OSPF-LOOPBACK0 import-rib inet.0",
            "set routing-options rib-groups OSPF-LOOPBACK0 import-rib OSPF-{pid}.inet.0",
            "set routing-options rib-groups OSPF-LOOPBACK0 import-policy OSPF-LOOPBACK0",
            "set routing-options interface-routes rib-group inet OSPF-LOOPBACK0",
        ],
        "link": ["set {ospf} area {area} interface {iface}.0 interface-type p2p"],
        # An instance needs to own its interfaces
        "more_link": ["set routing-instances OSPF-{pid} interface {iface}.0"],
    },
    "nokia_srlinux": {
        "single_process": True,
        "process": [
            "set / network-instance default protocols ospf instance {pid}"
            " version ospf-v2 router-id {rid} admin-state enable",
            "set / network-instance default protocols ospf instance {pid}"
            " area {area} interface system0.0 passive true",
        ],
        "link": [
            "set / network-instance default protocols ospf instance {pid}"
            " area {area} interface {iface}.0 interface-type point-to-point",
        ],
    },
}


def welcome_screen():
    wizard_ascii = r"""


 ██████  ███████ ██████  ███████     ██     ██ ██ ███████  █████  ██████  ██████
██    ██ ██      ██   ██ ██          ██     ██ ██    ███  ██   ██ ██   ██ ██   ██
██    ██ ███████ ██████  █████       ██  █  ██ ██   ███   ███████ ██████  ██   ██
██    ██      ██ ██      ██          ██ ███ ██ ██  ███    ██   ██ ██   ██ ██   ██
 ██████  ███████ ██      ██           ███ ███  ██ ███████ ██   ██ ██   ██ ██████

    """
    print(wizard_ascii)
    print("✨ Welcome to the OSPF Wizard! ✨")
    print("This tool helps you configure OSPF on your Containerlab routers.\n")


def template_values(router: dict, pid: int) -> dict:
    """Return the area and, for Juniper, the configuration path of an OSPF process."""
    lowest = pid == router["processes"][0]
    return {
        "area": AREAS[pid],
        "ospf": "protocols ospf" if lowest else f"routing-instances OSPF-{pid} protocols ospf",
    }


def main():
    welcome_screen()
    run_wizard("OSPF", KINDS, template_values, lambda pid: f"OSPF {pid} area {AREAS[pid]}", "Area 0")


if __name__ == "__main__":
    main()

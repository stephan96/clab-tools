#!/usr/bin/env python3
"""
isis-wizard.py
==============

Automates IS-IS configuration (IPv4 only, single topology, Level 2 only) for the routers
of a Containerlab lab.

OVERVIEW
--------
- Reads the loopback IPv4 address from each device (used for the system ID).
- Reads the links from the Containerlab topology, LLDP is not needed.
- Configures IS-IS processes per link, depending on the router categories.
- Announces the loopback in all IS-IS processes of a router.
- Configures the links as point-to-point, with wide metrics.
- Shows the plan and asks for confirmation before anything is changed.
- Commits and/or saves the configuration.

SUPPORTED KINDS
---------------
cisco_xrd, cisco_c8000v, cisco_csr1000v, cisco_vios, huawei_vrp,
juniper_vjunosrouter, nokia_srlinux

The script asks which nodes to include. If a selected node is of any other kind, it asks
whether to ignore it or to stop. See clab_common.md, "Node selection".

IS-IS is only enabled on links between two included nodes. Links to other nodes get no
IS-IS, e.g. those between two AS or IS-IS domains. The script lists these links.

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

LINK-TO-IS-IS RULES
-------------------
| Link between                              | IS-IS process | Area                   |
|-------------------------------------------|--------------|------------------------|
| `crr*`, `c*`, `s*` and `crr*`, `c*`, `s*` | 1            | ISIS_AREA_CORE         |
| `crr*`, `c*` and `d*`                     | 10           | ISIS_AREA_DISTRIBUTION |
| `d*` and `d*`                             | 10           | ISIS_AREA_DISTRIBUTION |
| `d*` and `a*`                             | 10           | ISIS_AREA_DISTRIBUTION |
| `a*` and `a*`                             | 100          | ISIS_AREA_ACCESS       |
| anything else, e.g. `ce*`                 | no IS-IS     |                        |

A router runs the processes of its links. Examples:

| Router | Links to   | IS-IS processes                       |
|--------|------------|---------------------------------------|
| `c1`   | `c2`       | 1                                     |
| `c2`   | `c1`, `d1` | 1 (link to `c1`), 10 (link to `d1`)   |
| `d1`   | `c2`, `a1` | 10                                    |
| `a1`   | `d1`, `a2` | 10 (link to `d1`), 100 (link to `a2`) |
| `ce1`  | `a1`       | none                                  |

There is no redistribution between the processes, except for the own loopback.

FULL FALLBACK
-------------
Process 1 / area ISIS_AREA_CORE on all included routers and the links between them,
whatever their names are.
Either selected at the start (mode b), or offered in mode a if no router matches a
category.

NET
---
The NET is `<area>.<system ID>.00`. The system ID is the loopback IPv4 address with three
digits per octet. Cisco IOS needs another system ID in each process, so the first digit
is increased by 3 in process 10 and by 6 in process 100:

| Loopback   | Process | NET                         |
|------------|---------|-----------------------------|
| `1.1.1.60` | 1       | `49.0001.0010.0100.1060.00` |
| `1.1.1.60` | 10      | `49.0001.3010.0100.1060.00` |
| `1.1.1.60` | 100     | `49.0001.6010.0100.1060.00` |

On Juniper all processes use the NET of the lowest one, as it belongs to the loopback.

LOOPBACK
--------
The loopback has to be configured before, see loop-the-loop.py. A router without a
loopback IPv4 address is reported and not configured.

Cisco IOS-XR and Juniper have the loopback as passive interface in every process. On
Cisco IOS/IOS-XE and Huawei VRP an interface can only be in one process. There the
loopback is in the lowest process and is redistributed into the others with the route
policy ISIS-LOOPBACK0.

PLATFORM SPECIFICS
------------------
- Juniper: the lowest process is `protocols isis`, any other is
  `protocols isis-instance ISIS-<process>`. The interfaces get `family iso`
- Nokia SR Linux: IS-IS instance `<process>` in network-instance `default`. Only one
  process is possible, as a second one is not compatible with the other platforms. A node
  that needs more, e.g. `a1` in the table above, is reported and not configured

OSPF AND LDP
------------
IS-IS can run in parallel to OSPF. The routers then prefer the OSPF routes. To migrate,
remove OSPF afterwards with ospf-wiper.py. lllegacy-labler.py enables LDP on the IS-IS
links. Run it again after isis-wizard.py if LDP was configured for OSPF before, so that
the synchronization with LDP is enabled for IS-IS as well.

CHECKING THE RESULT
-------------------
Juniper needs up to a minute until its adjacencies are up. Until then they are shown as
`New` there, and as `Init` on the other end.

EXISTING IS-IS CONFIGURATION
----------------------------
The script only adds configuration. Running it again without changes is fine. If the
categories, the links, the loopbacks or the mode have changed, remove the old IS-IS
configuration first with isis-wiper.py. Otherwise leftovers stay active.

USAGE
-----
1. Ensure the containerlab lab is deployed and has addresses:
   noshutter.py, xnetter.py, loop-the-loop.py
2. Run the script inside the Containerlab lab directory:
    $ ./isis-wizard.py
3. Choose the nodes and the mode, check the plan and confirm.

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

# Define areas to be used per network region. All adjacencies are Level 2, so routers
# with different areas also become neighbors.
ISIS_AREA_CORE = "49.0001"
ISIS_AREA_DISTRIBUTION = "49.0001"
ISIS_AREA_ACCESS = "49.0001"

# IS-IS process -> area
AREAS = {1: ISIS_AREA_CORE, 10: ISIS_AREA_DISTRIBUTION, 100: ISIS_AREA_ACCESS}

# IS-IS process -> added to the first digit of the system ID, which is 0-2 in an address
SYSTEM_ID_OFFSET = {1: 0, 10: 3, 100: 6}

# Configuration commands per platform, see igp_common.py for the keys.
# {net} is the NET and {isis} the configuration path of the process on Juniper.
CISCO_IOS = {
    "process": [
        "router isis {pid}",
        "net {net}",
        "is-type level-2-only",
        "metric-style wide",
    ],
    # A passive interface is announced without `ip router isis`
    "loopback": ["router isis {pid}", "passive-interface Loopback0"],
    "more_loopback": [
        "route-map ISIS-LOOPBACK0 permit 10",
        "match interface Loopback0",
        "router isis {pid}",
        # Redistributes into Level 2 by default, newer IOS-XE refuses `level-2` at the end
        "redistribute connected route-map ISIS-LOOPBACK0",
    ],
    "link": [
        "interface {iface}",
        "ip router isis {pid}",
        "isis network point-to-point",
    ],
}

KINDS = {
    "cisco_xrd": {
        "process": [
            "router isis {pid}",
            "is-type level-2-only",
            "net {net}",
            "address-family ipv4 unicast",
            "metric-style wide",
            "exit",
            "interface Loopback0",
            "passive",
            "address-family ipv4 unicast",
            "root",
        ],
        "link": [
            "router isis {pid}",
            "interface {iface}",
            "point-to-point",
            "address-family ipv4 unicast",
            "root",
        ],
    },
    "cisco_c8000v": CISCO_IOS,
    "cisco_csr1000v": CISCO_IOS,
    "cisco_vios": CISCO_IOS,
    "huawei_vrp": {
        "process": [
            "isis {pid}",
            "is-level level-2",
            "cost-style wide",
            "network-entity {net}",
            "quit",
        ],
        "loopback": ["interface LoopBack0", "isis enable {pid}", "quit"],
        "more_loopback": [
            "route-policy ISIS-LOOPBACK0 permit node 10",
            "if-match interface LoopBack0",
            "quit",
            "isis {pid}",
            "import-route direct level-2 route-policy ISIS-LOOPBACK0",
            "quit",
        ],
        "link": [
            "interface {iface}",
            "isis enable {pid}",
            "isis circuit-type p2p",
            "quit",
        ],
    },
    "juniper_vjunosrouter": {
        "process": [
            "set {isis} level 1 disable",
            "set {isis} level 2 wide-metrics-only",
            "set {isis} no-ipv6-routing",
            "set {isis} interface lo0.0 passive",
        ],
        "loopback": ["set interfaces lo0 unit 0 family iso address {net}"],
        "link": [
            "set interfaces {iface} unit 0 family iso",
            "set {isis} interface {iface}.0 point-to-point",
        ],
    },
    "nokia_srlinux": {
        "single_process": True,
        "process": [
            "set / network-instance default protocols isis instance {pid}"
            " admin-state enable level-capability L2 net [ {net} ]",
            "set / network-instance default protocols isis instance {pid}"
            " ipv4-unicast admin-state enable",
            "set / network-instance default protocols isis instance {pid}"
            " ipv6-unicast admin-state disable",
            "set / network-instance default protocols isis instance {pid}"
            " level 2 metric-style wide",
            "set / network-instance default protocols isis instance {pid}"
            " interface system0.0 passive true",
        ],
        "link": [
            "set / network-instance default protocols isis instance {pid}"
            " interface {iface}.0 circuit-type point-to-point",
        ],
    },
}


def net(rid: str, pid: int) -> str:
    """Return the NET of a process, see NET at the top of this file."""
    digits = "".join(f"{int(octet):03}" for octet in rid.split("."))
    digits = f"{int(digits[0]) + SYSTEM_ID_OFFSET[pid]}{digits[1:]}"
    return f"{AREAS[pid]}.{digits[:4]}.{digits[4:8]}.{digits[8:]}.00"


def template_values(router: dict, pid: int) -> dict:
    """Return the NET and, for Juniper, the configuration path of an IS-IS process."""
    lowest = pid == router["processes"][0]
    return {
        "net": net(router["rid"], pid),
        "isis": "protocols isis" if lowest else f"protocols isis-instance ISIS-{pid}",
    }


def main():
    print("✨ Welcome to the IS-IS Wizard! ✨")
    print("This tool configures IS-IS (IPv4, Level 2) on your Containerlab routers.\n")
    run_wizard("IS-IS", KINDS, template_values,
               lambda pid: f"IS-IS {pid} area {AREAS[pid]}", f"area {ISIS_AREA_CORE}")


if __name__ == "__main__":
    main()

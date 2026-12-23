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

Nodes of any other kind are skipped, and so are the links to them.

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
Process 1 / area OSPF_AREA_CORE on all routers and links, whatever their names are.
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
- `clab_common.py` in the same directory

AUTHOR
------
Stephan
"""

import ipaddress
import sys

from clab_common import (
    PLATFORMS,
    categorize_router,
    configure_nodes,
    device_interface,
    lab_directory,
    load_credentials,
    load_topology,
    loopback_addresses,
    read_nodes,
    run_containerlab_inspect,
)

# Define Areas to be used per network region
OSPF_AREA_CORE = "0.0.0.0"
OSPF_AREA_DISTRIBUTION = "0.0.0.0"
OSPF_AREA_ACCESS = "0.0.0.0"

# OSPF process -> area
AREAS = {1: OSPF_AREA_CORE, 10: OSPF_AREA_DISTRIBUTION, 100: OSPF_AREA_ACCESS}

# Categories at both ends of a link -> OSPF process, in any order
LINK_PROCESS = {
    ("crr", "crr"): 1,
    ("crr", "c"): 1,
    ("crr", "s"): 1,
    ("c", "c"): 1,
    ("c", "s"): 1,
    ("s", "s"): 1,
    ("crr", "d"): 10,
    ("c", "d"): 10,
    ("d", "d"): 10,
    ("d", "a"): 10,
    ("a", "a"): 100,
}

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


def link_process(category_a: str, category_b: str):
    """Return the OSPF process of a link between two categories, None for no OSPF."""
    return LINK_PROCESS.get((category_a, category_b)) or LINK_PROCESS.get((category_b, category_a))


def plan_ospf(topology: dict, links: list, fallback: bool) -> dict:
    """
    Decide which OSPF processes and interfaces each router gets.

    Returns {short name: router}, a router being the node with these additional keys:
    category: router category
    processes: sorted list of OSPF processes
    links: [{"iface", "peer", "peer_iface", "pid" (None for no OSPF)}, ...]
    """
    routers = {}
    for name, node in topology.items():
        routers[name] = {
            **node, "category": categorize_router(name), "processes": set(), "links": []
        }

    for ends in links:
        if any(node not in routers for node, _ in ends):
            continue
        names = [node for node, _ in ends]
        ifaces = [device_interface(routers[node]["kind"], interface) for node, interface in ends]
        pid = 1 if fallback else link_process(*(routers[name]["category"] for name in names))
        for local, remote in ((0, 1), (1, 0)):
            router = routers[names[local]]
            router["links"].append({
                "iface": ifaces[local], "peer": names[remote], "peer_iface": ifaces[remote],
                "pid": pid,
            })
            if pid:
                router["processes"].add(pid)

    for router in routers.values():
        router["processes"] = sorted(router["processes"])
    return routers


def read_router_id(conn, router: dict) -> str:
    """Return the loopback IPv4 address of one router."""
    for address in loopback_addresses(conn, router["kind"]):
        if "." in address:
            return str(ipaddress.IPv4Address(address))
    raise RuntimeError("no loopback IPv4 address, run loop-the-loop.py first")


def print_plan(routers: dict):
    """Show the planned OSPF processes and interfaces of all routers."""
    print("\n🔎 Planned OSPF allocations:")
    for name, router in routers.items():
        processes = ", ".join(map(str, router["processes"]))
        print(f"- {name} ({router['kind']}) category={router['category']} "
              f"RID={router['rid']} → processes {processes}")
        print(f"   {PLATFORMS[router['kind']]['loopback']} → passive, announced in all processes")
        for link in router["links"]:
            pid = link["pid"]
            ospf = f"OSPF {pid} area {AREAS[pid]}" if pid else "no OSPF"
            print(f"   {link['iface']} → {ospf} → {link['peer']} {link['peer_iface']}")


def build_commands(conn, router: dict) -> tuple:
    """Return the commands that configure OSPF on one router, and a summary."""
    spec = KINDS[router["kind"]]
    lowest = router["processes"][0]
    commands = []

    def add(key: str, pid: int, **values):
        ospf = "protocols ospf" if pid == lowest else f"routing-instances OSPF-{pid} protocols ospf"
        for line in spec.get(key, []):
            commands.append(
                line.format(pid=pid, area=AREAS[pid], rid=router["rid"], ospf=ospf, **values)
            )

    for pid in router["processes"]:
        add("process", pid)
        add("loopback" if pid == lowest else "more_loopback", pid)
    links = [link for link in router["links"] if link["pid"]]
    for link in links:
        if link["pid"] != lowest:
            add("more_link", link["pid"], iface=link["iface"])
        add("link", link["pid"], iface=link["iface"])

    processes = ", ".join(map(str, router["processes"]))
    return commands, f"OSPF {processes} on {len(links)} links configured (RID={router['rid']})"


def main():
    welcome_screen()

    # --- Read the lab ---
    inspected = run_containerlab_inspect()
    lab_dir = lab_directory(inspected[0])
    running = {node["name"] for node in inspected if node["state"] == "running"}
    topology, links = load_topology(lab_dir, running)
    for name in [name for name, node in topology.items() if node["kind"] not in KINDS]:
        print(f"⏭️ Skipping {name} ({topology[name]['kind']}): kind not supported")
        del topology[name]
    if not topology:
        print("⚠️ No supported nodes found")
        return

    # --- Ask upfront which mode to run ---
    print("Select OSPF configuration mode:")
    print("  a) Rule-based allocation (with automatic fallback if no known categories are found)")
    print("  b) Full fallback (all routers OSPF 1, Area 0)")
    fallback = input("Choose mode (a/b): ").strip().lower() == "b"

    if not fallback and all(categorize_router(name) == "other" for name in topology):
        answer = input("⚠️ No known router categories found. Configure OSPF process 1/area "
                       f"{OSPF_AREA_CORE} on all routers and links? (y/N): ")
        if answer.strip().lower() != "y":
            print("Aborted by user, nothing was changed.")
            return
        fallback = True

    # --- Plan ---
    routers = plan_ospf(topology, links, fallback)
    for name in [name for name, router in routers.items() if not router["processes"]]:
        print(f"🚫 Skipping {name} (category {routers[name]['category']}, no OSPF links)")
        del routers[name]
    failed = []
    for name, router in routers.items():
        if len(router["processes"]) > 1 and KINDS[router["kind"]].get("single_process"):
            print(f"❌ {name} ({router['kind']}) needs the OSPF processes "
                  f"{', '.join(map(str, router['processes']))}, but supports only one")
            failed.append(name)
    for name in failed:
        del routers[name]
    if not routers:
        print("⚠️ No routers to configure")
        sys.exit(1 if failed else 0)

    print(f"\n🔍 Reading the loopbacks of {len(routers)} routers...")
    credentials = load_credentials(lab_dir)
    router_ids = read_nodes(routers, credentials, read_router_id)
    for name, rid in router_ids.items():
        if rid:
            routers[name]["rid"] = rid
        else:
            failed.append(name)
            del routers[name]
    if not routers:
        sys.exit(1)
    if len({router["rid"] for router in routers.values()}) != len(routers):
        print_plan(routers)
        sys.exit("❌ Duplicate router IDs, nothing was changed. Run loop-the-loop.py first.")
    print_plan(routers)
    for name in failed:
        print(f"⏭️ {name} will not be configured, see above")

    confirm = input("\nProceed to push these configs to devices? (y/N): ")
    if confirm.strip().lower() != "y":
        print("Aborted by user, nothing was changed.")
        return

    # --- Apply configs ---
    configure_nodes(list(routers.values()), credentials, build_commands)
    if failed:
        sys.exit(1)
    print("\n✅ Done.")


if __name__ == "__main__":
    main()

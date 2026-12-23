#!/usr/bin/env python3
"""
lllegacy-labler.py
==================

Configure MPLS with LDP on the routers of a Containerlab lab.

Overview
--------
- Enables LDP on all links that run OSPF on both ends, see ospf-wizard.py.
- Uses the loopback address as LDP router-id and transport address.
- Enables the synchronization of OSPF and LDP on these links. While the LDP session
  of a link is down, OSPF announces the maximum metric for it, so that no labeled
  traffic is lost there.
- Shows the plan and asks for confirmation before anything is changed.
- Commits and/or saves the configuration.

Supported kinds
---------------
| Containerlab kind    | LDP | OSPF-LDP synchronization |
|----------------------|-----|--------------------------|
| cisco_xrd            | yes | yes                      |
| cisco_c8000v         | yes | yes                      |
| cisco_csr1000v       | yes | yes                      |
| cisco_vios           | yes | no, not available        |
| huawei_vrp           | yes | yes                      |
| juniper_vjunosrouter | yes | yes                      |
| nokia_srlinux        | no  |                          |

Nokia SR Linux is not supported, because the simulated data center switches
(7220 IXR-D/H) have no MPLS. Nodes of any other kind are skipped as well. LDP is not
enabled on the links to these nodes, they keep on forwarding plain IP.

Which links get LDP
-------------------
The OSPF interfaces are read from the devices. A link gets LDP if

1. both ends are supported nodes, and
2. both ends run OSPF on it, in whatever process.

Links without OSPF, e.g. to customer routers (ce*), get no LDP. On Cisco IOS/IOS-XE
and Huawei VRP OSPF is only recognized if it is enabled in the interface
configuration, as ospf-wizard.py does it, and not by `network` statements.

What is configured
------------------
- Cisco IOS-XR: `mpls ldp` with router-id and interfaces, `mpls ldp sync` on the OSPF
  interfaces
- Cisco IOS/IOS-XE: `mpls ldp router-id Loopback0 force`, `mpls ip` on the interfaces,
  `mpls ldp sync` in the OSPF processes
- Huawei VRP: `mpls lsr-id`, `mpls` and `mpls ldp` globally and on the interfaces,
  `ospf ldp-sync` on the interfaces
- Juniper: `family mpls` and `protocols ldp` for the interfaces, `protocols mpls
  interface all`, `ldp-synchronization` on the OSPF interfaces

The script only adds configuration, running it again is fine. ospf-wiper.py removes
the synchronization together with OSPF, but LDP itself stays.

A node that fails is reported and does not stop the others. A node that cannot be
read is not configured, and neither are its links on the other end. The exit code is
1 if any node failed.

Usage
-----
1. Ensure the lab has addresses, loopbacks and OSPF:
   noshutter.py, xnetter.py, loop-the-loop.py, ospf-wizard.py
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
"""

import re
import sys

from clab_common import (
    configure_nodes,
    device_interface,
    interface_lines,
    lab_directory,
    load_credentials,
    load_topology,
    loopback_addresses,
    read_nodes,
    run_containerlab_inspect,
    show,
)


# Each function gets the configuration of a node and returns the interfaces that run
# OSPF: {interface: values for the commands of the platform}

def ospf_iosxr(config: str) -> dict:
    found = {}
    pid = area = None
    for line in config.splitlines():
        if match := re.match(r"router ospf (\S+)", line):
            pid = match.group(1)
        elif match := re.match(r" area (\S+)", line):
            area = match.group(1)
        elif match := re.match(r"  interface (\S+)", line):
            found[match.group(1)] = {"pid": pid, "area": area}
    return found


def ospf_ios(config: str) -> dict:
    return {
        interface.split()[1]: {"pid": line.split()[2]}
        for interface, line in interface_lines(config, r" ip ospf \d+ area ")
    }


def ospf_vrp(config: str) -> dict:
    return {
        interface.split()[1]: {} for interface, _ in interface_lines(config, r" ospf enable ")
    }


def ospf_junos(config: str) -> dict:
    # Also in the routing instances OSPF-<process> of ospf-wizard.py
    return {
        interface: {"ospf": path} for path, interface in re.findall(
            r"^set ((?:routing-instances \S+ )?protocols ospf area \S+ interface (\S+)\.0)(?: |$)",
            config, re.MULTILINE,
        )
    }


# How to configure each platform.
# `show`, `ospf`  command and function to find the OSPF interfaces
# `global`        sent once, with {rid}
# `link`          sent per link, with {iface} and the values of the `ospf` function
# `sync`          the same for the synchronization of OSPF and LDP
CISCO_VIOS = {
    "show": "show running-config",
    "ospf": ospf_ios,
    "global": ["mpls label protocol ldp", "mpls ldp router-id Loopback0 force"],
    "link": ["interface {iface}", "mpls ip"],
    "sync": [],
}

CISCO_IOSXE = {**CISCO_VIOS, "sync": ["router ospf {pid}", "mpls ldp sync"]}

KINDS = {
    "cisco_xrd": {
        "show": "show running-config router ospf",
        "ospf": ospf_iosxr,
        "global": ["mpls ldp", "router-id {rid}", "root"],
        "link": ["mpls ldp", "interface {iface}", "root"],
        "sync": [
            "router ospf {pid}", "area {area}", "interface {iface}", "mpls ldp sync", "root"
        ],
    },
    "cisco_c8000v": CISCO_IOSXE,
    "cisco_csr1000v": CISCO_IOSXE,
    "cisco_vios": CISCO_VIOS,
    "huawei_vrp": {
        "show": "display current-configuration interface",
        "ospf": ospf_vrp,
        "global": ["mpls lsr-id {rid}", "mpls", "quit", "mpls ldp", "quit"],
        "link": ["interface {iface}", "mpls", "mpls ldp", "quit"],
        "sync": ["interface {iface}", "ospf ldp-sync", "quit"],
    },
    "juniper_vjunosrouter": {
        "show": "show configuration | display set",
        "ospf": ospf_junos,
        "global": [
            "set protocols ldp transport-address router-id",
            "set protocols ldp interface lo0.0",
            # A single interface is refused if it belongs to an instance OSPF-<process>
            "set protocols mpls interface all",
        ],
        "link": [
            "set interfaces {iface} unit 0 family mpls",
            "set protocols ldp interface {iface}.0",
        ],
        "sync": ["set {ospf} ldp-synchronization"],
    },
}


def read_router(conn, node: dict) -> dict:
    """Read the loopback IPv4 address and the OSPF interfaces of one router."""
    addresses = [a for a in loopback_addresses(conn, node["kind"]) if "." in a]
    if not addresses:
        raise RuntimeError("no loopback IPv4 address, run loop-the-loop.py first")
    spec = KINDS[node["kind"]]
    return {"rid": addresses[0], "ospf": spec["ospf"](show(conn, spec["show"]))}


def plan_links(topology: dict, routers: dict, links: list) -> int:
    """
    Add the links that get LDP to `links` of the routers and return their number.

    topology: all running nodes, routers: the ones that can be configured
    """
    count = 0
    for ends in links:
        (a, a_iface), (b, b_iface) = [
            (node, device_interface(topology[node]["kind"], iface)) for node, iface in ends
        ]
        name = f"{a} {a_iface} ↔ {b} {b_iface}"
        without = [node for node in (a, b) if node not in routers]
        if without:
            print(f"   {name}: no LDP, not possible on {', '.join(without)}")
            continue
        without = [
            node for node, iface in ((a, a_iface), (b, b_iface))
            if iface not in routers[node]["ospf"]
        ]
        if without:
            print(f"   {name}: no LDP, no OSPF on {', '.join(without)}")
            continue
        print(f"   {name}: LDP")
        routers[a]["links"].append(a_iface)
        routers[b]["links"].append(b_iface)
        count += 1
    return count


def build_commands(conn, router: dict) -> tuple:
    """Return the commands that configure LDP on one router, and a summary."""
    spec = KINDS[router["kind"]]
    commands = [line.format(rid=router["rid"]) for line in spec["global"]]
    for key in ("link", "sync"):
        for iface in router["links"]:
            values = {"iface": iface, **router["ospf"][iface]}
            commands += [line.format(**values) for line in spec[key]]
    sync = "" if spec["sync"] else " without OSPF synchronization"
    return commands, f"LDP on {len(router['links'])} links{sync} configured (RID={router['rid']})"


def main():
    # 1) Read the lab
    inspected = run_containerlab_inspect()
    lab_dir = lab_directory(inspected[0])
    running = {node["name"] for node in inspected if node["state"] == "running"}
    topology, links = load_topology(lab_dir, running)
    supported = {}
    for name, node in topology.items():
        if node["kind"] in KINDS:
            supported[name] = node
        else:
            print(f"⏭️ Skipping {name} ({node['kind']}): LDP not supported")
    if not supported:
        print("⚠️ No supported nodes found")
        return

    # 2) Read loopbacks and OSPF interfaces
    print(f"🔍 Reading loopbacks and OSPF interfaces of {len(supported)} routers...")
    credentials = load_credentials(lab_dir)
    results = read_nodes(supported, credentials, read_router)
    routers = {
        name: {**supported[name], **result, "links": []}
        for name, result in results.items() if result
    }
    failed = len(routers) < len(supported)

    # 3) Plan
    print("\n🔎 Planned LDP links:")
    count = plan_links(topology, routers, links)
    targets = [router for router in routers.values() if router["links"]]
    if not targets:
        print("\n⚠️ No links for LDP found. Is OSPF configured? See ospf-wizard.py")
        sys.exit(1 if failed else 0)

    answer = input(f"\nConfigure LDP on {count} links of {len(targets)} routers? (y/N): ")
    if answer.strip().lower() != "y":
        print("Aborted by user, nothing was changed.")
        return

    # 4) Apply configs
    configure_nodes(targets, credentials, build_commands)
    if failed:
        sys.exit(1)
    print("\n✅ Done.")


if __name__ == "__main__":
    main()

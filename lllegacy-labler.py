#!/usr/bin/env python3
"""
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
"""

import re
import sys

from clab_common import (
    configure_nodes,
    device_interface,
    interface_lines,
    link_name,
    loopback_addresses,
    read_nodes,
    select_lab,
    show,
)


# Each function gets the configuration of a node and returns the interfaces that run an
# IGP: {"ospf": {interface: values for the commands of the platform}, "isis": {...}}

def igp_iosxr(config: str) -> dict:
    found = {"ospf": {}, "isis": {}}
    igp = pid = area = None
    for line in config.splitlines():
        if match := re.match(r"router (ospf|isis) (\S+)\s*$", line):
            igp, pid = match.groups()
        elif re.match(r"[^\s!]", line):  # the next section
            igp = None
        elif igp == "ospf" and (match := re.match(r" area (\S+)", line)):
            area = match.group(1)
        elif igp == "ospf" and (match := re.match(r"  interface (\S+)", line)):
            found["ospf"][match.group(1)] = {"pid": pid, "area": area}
        elif igp == "isis" and (match := re.match(r" interface (\S+)", line)):
            found["isis"][match.group(1)] = {"pid": pid}
    return found


def igp_ios(config: str) -> dict:
    return {
        "ospf": {
            interface.split()[1]: {"router": f"router ospf {line.split()[2]}"}
            for interface, line in interface_lines(config, r" ip ospf \d+ area ")
        },
        # The name of the process is optional
        "isis": {
            interface.split()[1]: {"router": line.replace("ip ", "", 1)}
            for interface, line in interface_lines(config, r" ip router isis\b")
        },
    }


def igp_vrp(config: str) -> dict:
    return {
        igp: {
            interface.split()[1]: {}
            for interface, _ in interface_lines(config, rf" {igp} enable ")
        }
        for igp in ("ospf", "isis")
    }


def igp_junos(config: str) -> dict:
    # Also the additional processes of ospf-wizard.py (routing instances OSPF-<process>)
    # and isis-wizard.py (isis-instance ISIS-<process>)
    paths = {"ospf": r"ospf area \S+", "isis": r"(?:isis|isis-instance \S+)"}
    return {
        igp: {
            interface: {"path": found} for found, interface in re.findall(
                rf"^set ((?:routing-instances \S+ )?protocols {path} interface (\S+)\.0)(?: |$)",
                config, re.MULTILINE,
            )
        }
        for igp, path in paths.items()
    }


# How to configure each platform.
# `show`, `igp`   command and function to find the OSPF and IS-IS interfaces
# `global`        sent once, with {rid}
# `link`          sent per link, with {iface}
# `sync`          per IGP, sent per link that runs it, with {iface} and the values of the
#                 `igp` function, to synchronize the IGP and LDP
CISCO_VIOS = {
    "show": "show running-config",
    "igp": igp_ios,
    "global": ["mpls label protocol ldp", "mpls ldp router-id Loopback0 force"],
    "link": ["interface {iface}", "mpls ip"],
    "sync": {},
}

IOSXE_SYNC = ["{router}", "mpls ldp sync"]
CISCO_IOSXE = {**CISCO_VIOS, "sync": {"ospf": IOSXE_SYNC, "isis": IOSXE_SYNC}}

KINDS = {
    "cisco_xrd": {
        "show": "show running-config",
        "igp": igp_iosxr,
        "global": ["mpls ldp", "router-id {rid}", "root"],
        "link": ["mpls ldp", "interface {iface}", "root"],
        "sync": {
            "ospf": [
                "router ospf {pid}", "area {area}", "interface {iface}", "mpls ldp sync", "root"
            ],
            "isis": [
                "router isis {pid}", "interface {iface}", "address-family ipv4 unicast",
                "mpls ldp sync", "root",
            ],
        },
    },
    "cisco_c8000v": CISCO_IOSXE,
    "cisco_csr1000v": CISCO_IOSXE,
    "cisco_vios": CISCO_VIOS,
    "huawei_vrp": {
        "show": "display current-configuration interface",
        "igp": igp_vrp,
        "global": ["mpls lsr-id {rid}", "mpls", "quit", "mpls ldp", "quit"],
        "link": ["interface {iface}", "mpls", "mpls ldp", "quit"],
        "sync": {
            "ospf": ["interface {iface}", "ospf ldp-sync", "quit"],
            "isis": ["interface {iface}", "isis ldp-sync", "quit"],
        },
    },
    "juniper_vjunosrouter": {
        "show": "show configuration | display set",
        "igp": igp_junos,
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
        "sync": {
            "ospf": ["set {path} ldp-synchronization"],
            "isis": ["set {path} ldp-synchronization"],
        },
    },
}

IGP_NAMES = {"ospf": "OSPF", "isis": "IS-IS"}


def read_router(conn, node: dict) -> dict:
    """Read the loopback IPv4 address and the IGP interfaces of one router."""
    addresses = [a for a in loopback_addresses(conn, node["kind"]) if "." in a]
    if not addresses:
        raise RuntimeError("no loopback IPv4 address, run loop-the-loop.py first")
    spec = KINDS[node["kind"]]
    return {"rid": addresses[0], "igp": spec["igp"](show(conn, spec["show"]))}


def plan_links(topology: dict, routers: dict, links: list) -> int:
    """
    Add the links that get LDP to `links` of the routers and return their number.

    `links` of a router is {interface: [IGPs that run on both ends of the link]}.

    topology: all running nodes, routers: the ones that can be configured
    links: all links of the included nodes
    """
    count = 0
    for ends in links:
        (a, a_iface), (b, b_iface) = [
            (node, device_interface(topology[node]["kind"], iface)) for node, iface in ends
        ]
        name = link_name(topology, ends)
        without = [node for node in (a, b) if node not in routers]
        if without:
            print(f"   {name}: no LDP, not included or not readable: {', '.join(without)}")
            continue
        igps = {
            node: {igp for igp, interfaces in routers[node]["igp"].items() if iface in interfaces}
            for node, iface in ((a, a_iface), (b, b_iface))
        }
        common = [igp for igp in IGP_NAMES if igp in igps[a] & igps[b]]
        if not common:
            without = [node for node, found in igps.items() if not found]
            reason = f"no OSPF or IS-IS on {', '.join(without)}" if without else (
                "not the same IGP on both ends")
            print(f"   {name}: no LDP, {reason}")
            continue
        print(f"   {name}: LDP ({', '.join(IGP_NAMES[igp] for igp in common)})")
        routers[a]["links"][a_iface] = common
        routers[b]["links"][b_iface] = common
        count += 1
    return count


def build_commands(conn, router: dict) -> tuple:
    """Return the commands that configure LDP on one router, and a summary."""
    spec = KINDS[router["kind"]]
    commands = [line.format(rid=router["rid"]) for line in spec["global"]]
    for iface in router["links"]:
        commands += [line.format(iface=iface) for line in spec["link"]]
    for iface, igps in router["links"].items():
        for igp in igps:
            values = {"iface": iface, **router["igp"][igp][iface]}
            commands += [line.format(**values) for line in spec["sync"].get(igp, [])]
    sync = "" if spec["sync"] else " without IGP synchronization"
    return commands, f"LDP on {len(router['links'])} links{sync} configured (RID={router['rid']})"


def main():
    # 1) Read the lab
    lab = select_lab(KINDS)
    supported, credentials = lab.nodes, lab.credentials

    # 2) Read loopbacks and IGP interfaces
    print(f"🔍 Reading loopbacks, OSPF and IS-IS interfaces of {len(supported)} routers...")
    results = read_nodes(supported, credentials, read_router)
    routers = {
        name: {**supported[name], **result, "links": {}}
        for name, result in results.items() if result
    }
    failed = len(routers) < len(supported)

    # 3) Plan
    print("\n🔎 Planned LDP links:")
    count = plan_links(lab.all_nodes, routers, lab.links + lab.border_links)
    targets = [router for router in routers.values() if router["links"]]
    if not targets:
        print("\n⚠️ No links for LDP found. Is an IGP configured? See ospf-wizard.py"
              " and isis-wizard.py")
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

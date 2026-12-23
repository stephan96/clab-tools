#!/usr/bin/env python3
"""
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

Nodes of any other kind are not configured, but their links still get addresses
and the supported end of such a link is configured.

Steps
-----
1. Run `containerlab inspect -f json`
2. Read the links from `clab-<lab>/topology-data.json`. Containerlab has already
   translated interface aliases of the *.clab.yml there (e.g. `Gi3` -> `eth2`)
3. Read the credentials from `clab-<lab>/ansible-inventory.yml`
4. For each link allocate the next /31 from 10.10.10.0/24 and map it to an
   IPv6 /127 by embedding the IPv4 address into the low 32 bits of fc00::
5. Show the allocations and ask for confirmation
6. Configure each node (in parallel): description `To neighbor <peer> <iface>`,
   IPv4 and IPv6 address, no shutdown
7. Commit and/or save the configuration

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
"""

import ipaddress
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from clab_common import configure_nodes, lab_directory, load_credentials, run_containerlab_inspect

# ---------- CONFIG ----------
IPV4_POOL = ipaddress.ip_network("10.10.10.0/24")
IPV4_PREFIXLEN = 31
IPV6_BASE = ipaddress.IPv6Address("fc00::")
IPV6_PREFIXLEN = 127
# ----------------------------

# How to configure each platform.
# `port`      maps the regex groups of a container interface name to the device name
# `interface` is sent per link, with {iface}, {peer}, {peer_iface}, {ipv4}, {ipv6}
CISCO_IOS = {
    "port_re": r"eth(\d+)",
    "port": lambda n: f"GigabitEthernet{int(n) + 1}",
    "interface": [
        "interface {iface}",
        "description To neighbor {peer} {peer_iface}",
        "ip address {ipv4} 255.255.255.254",
        "no ipv6 address",
        "ipv6 address {ipv6}/127",
        "no shutdown",
    ],
}

KINDS = {
    "cisco_xrd": {
        "port_re": r"Gi(\d+)-(\d+)-(\d+)-(\d+)",
        "port": lambda *n: "GigabitEthernet" + "/".join(n),
        "interface": [
            "interface {iface}",
            "description To neighbor {peer} {peer_iface}",
            "ipv4 address {ipv4} 255.255.255.254",
            "no ipv6 address",
            "ipv6 address {ipv6}/127",
            "no shutdown",
        ],
    },
    "cisco_c8000v": CISCO_IOS,
    "cisco_csr1000v": CISCO_IOS,
    "cisco_vios": {
        **CISCO_IOS,
        # Four ports per slot, GigabitEthernet0/0 is the management port
        "port": lambda n: f"GigabitEthernet{int(n) // 4}/{int(n) % 4}",
    },
    "huawei_vrp": {
        "port_re": r"eth(\d+)",
        "port": lambda n: f"Ethernet3/0/{n}",
        "interface": [
            "interface {iface}",
            "description To neighbor {peer} {peer_iface}",
            "ip address {ipv4} 31",
            "ipv6 enable",
            "undo ipv6 address",
            "ipv6 address {ipv6}/127",
            "undo shutdown",
            "quit",
        ],
    },
    "juniper_vjunosrouter": {
        "port_re": r"eth(\d+)",
        "port": lambda n: f"ge-0/0/{int(n) - 1}",
        "interface": [
            'set interfaces {iface} description "To neighbor {peer} {peer_iface}"',
            "set interfaces {iface} unit 0 family inet address {ipv4}/31",
            "set interfaces {iface} unit 0 family inet6 address {ipv6}/127",
            "delete interfaces {iface} disable",
        ],
    },
    "nokia_srlinux": {
        "port_re": r"e(\d+)-(\d+)(?:-(\d+))?",
        "port": lambda *n: "ethernet-" + "/".join(x for x in n if x),
        "interface": [
            'set / interface {iface} admin-state enable description "To neighbor {peer} {peer_iface}"',
            "delete / interface {iface} subinterface 0 ipv4 address *",
            "delete / interface {iface} subinterface 0 ipv6 address *",
            "set / interface {iface} subinterface 0 admin-state enable",
            "set / interface {iface} subinterface 0 ipv4 admin-state enable address {ipv4}/31",
            "set / interface {iface} subinterface 0 ipv6 admin-state enable address {ipv6}/127",
            "set / network-instance default type default admin-state enable interface {iface}.0",
        ],
    },
}


def load_topology(lab_dir: Path, running: set) -> tuple:
    """
    Read topology-data.json and return (nodes, links).

    nodes: {short name: {"name": container name, "kind": kind}}, running nodes only
    links: [((node, container interface), (node, container interface)), ...]
    """
    data = json.loads((lab_dir / "topology-data.json").read_text())
    nodes = {
        short: {"name": node["longname"], "kind": node["kind"]}
        for short, node in data["nodes"].items()
        if node["longname"] in running
    }
    links = []
    for link in data["links"]:
        ends = [(ep.get("node"), ep.get("interface")) for ep in link["endpoints"].values()]
        missing = [node for node, _ in ends if node not in nodes]
        if len(ends) != 2 or missing:
            print(f"⚠️ Skipping link {ends}: not between two running nodes")
            continue
        links.append(tuple(ends))
    return nodes, links


def device_interface(kind: str, interface: str) -> str:
    """Translate a container interface name (eth1, e1-1, ...) to the name on the device."""
    if kind not in KINDS:
        return interface
    match = re.fullmatch(KINDS[kind]["port_re"], interface)
    if not match:
        sys.exit(f"❌ Unexpected interface name '{interface}' on a {kind} node")
    return KINDS[kind]["port"](*match.groups())


def allocate(nodes: dict, links: list) -> list:
    """Assign a /31 and a /127 to each link, return [(IPv4 network, end A, end B), ...]."""
    subnets = list(IPV4_POOL.subnets(new_prefix=IPV4_PREFIXLEN))
    if len(links) > len(subnets):
        sys.exit(f"❌ {len(links)} links, but {IPV4_POOL} only has room for {len(subnets)}")

    allocations = []
    for net, link in zip(subnets, links):
        ends = []
        for (node, interface), ipv4 in zip(link, net):
            ends.append({
                "node": node,
                "iface": device_interface(nodes[node]["kind"], interface),
                "ipv4": ipv4,
                "ipv6": ipaddress.IPv6Address(int(IPV6_BASE) | int(ipv4)),
            })
        a, b = ends
        a.update(peer=b["node"], peer_iface=b["iface"])
        b.update(peer=a["node"], peer_iface=a["iface"])
        allocations.append((net, a, b))
    return allocations


def switchports(conn) -> set:
    """Return the ports of a Cisco IOS switch that are switchports (none on a router)."""
    output = conn.send_command("show interfaces switchport").result
    names = re.findall(r"^Name: Gi(\S+)", output, re.MULTILINE)
    return {f"GigabitEthernet{name}" for name in names}


def junos_delete_addresses(conn, ifaces: list) -> list:
    """Return the commands that delete the existing unit 0 addresses of the interfaces."""
    output = conn.send_command("show configuration interfaces | display set").result
    found = re.findall(
        r"^set (interfaces (\S+) unit 0 family inet6? address \S+)", output, re.MULTILINE
    )
    # An address with options is listed once per option
    return [f"delete {path}" for path, iface in dict.fromkeys(found) if iface in ifaces]


def build_commands(conn, node: dict) -> tuple:
    """Return the commands that configure all links of one node, and a summary."""
    kind, ends = node["kind"], node["ends"]
    commands = []
    if kind == "juniper_vjunosrouter":
        commands += junos_delete_addresses(conn, [end["iface"] for end in ends])
    layer2 = switchports(conn) if kind == "cisco_vios" else set()
    for end in ends:
        lines = [line.format(**end) for line in KINDS[kind]["interface"]]
        if end["iface"] in layer2:
            lines.insert(1, "no switchport")
        commands += lines
    return commands, f"{len(ends)} links configured"


def main():
    # 1) nodes, links and credentials
    inspected = run_containerlab_inspect()
    lab_dir = lab_directory(inspected[0])
    running = {node["name"] for node in inspected if node["state"] == "running"}
    nodes, links = load_topology(lab_dir, running)
    if not links:
        print("ℹ️ No links between running nodes found; exiting.")
        return
    credentials = load_credentials(lab_dir)

    # 2) allocate addresses and show them
    allocations = allocate(nodes, links)
    ends_by_node = defaultdict(list)
    print("\n🔢 Allocations:")
    for net, a, b in allocations:
        print(f" - link {net}:")
        for end in (a, b):
            print(f"    {end['node']} {end['iface']} -> "
                  f"{end['ipv4']}/{IPV4_PREFIXLEN} {end['ipv6']}/{IPV6_PREFIXLEN}")
            ends_by_node[end["node"]].append(end)

    targets = []
    for node in ends_by_node:
        if nodes[node]["kind"] in KINDS:
            targets.append({**nodes[node], "ends": ends_by_node[node]})
        else:
            print(f"⏭️ Skipping {node} ({nodes[node]['kind']}): kind not supported")

    # 3) push configs to devices
    confirm = input("\nProceed to push these configs to devices? (y/N): ").strip().lower()
    if confirm != "y":
        print("Aborted by user.")
        return

    configure_nodes(targets, credentials, build_commands)
    print("\n✅ Done.")


if __name__ == "__main__":
    main()

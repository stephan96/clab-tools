#!/usr/bin/env python3
"""
loop-the-loop.py
================

Configure the loopback interface automatically on Containerlab routers.

Overview
--------
This script inspects a running Containerlab lab, connects to all supported nodes,
and configures a loopback interface with unique IPv4 (/32) and IPv6 (/128)
addresses.

Supported kinds
---------------
| Containerlab kind    | Loopback interface                                   |
|----------------------|------------------------------------------------------|
| cisco_xrd            | Loopback0                                            |
| cisco_c8000v         | Loopback0                                            |
| cisco_csr1000v       | Loopback0                                            |
| cisco_vios           | Loopback0                                            |
| huawei_vrp           | LoopBack0                                            |
| juniper_vjunosrouter | lo0, unit 0                                          |
| nokia_srlinux        | system0, subinterface 0, network-instance `default`  |

Nodes of any other kind are skipped and get no address.

Addressing Scheme
-----------------
The category depends on the node name in the *.clab.yml (upper/lower case matters):

- **Core route reflectors (crr\\*)** → start at `1.1.1.1`
- **Core routers (c\\*, except crr and ce)** → start at `1.1.1.10`
- **Distribution routers (d\\*)** → start at `1.1.1.30`
- **Access routers (a\\*)** → start at `1.1.1.60`
- **Service routers (s\\*)** → start at `1.1.1.90`
- **Customer routers (ce\\*)** → start at `1.1.1.120`
- **Other routers (no match)** → start at `1.1.1.150`
- **Fallback mode**: If no categories match at all, addresses are assigned sequentially
  from `1.1.1.1` upward, ignoring categories.

If a category has so many routers that it runs into the range of the next one and
an address would be used twice, the script stops without configuring anything.

Examples
--------
The container name is `clab-<lab>-<node>`. Only the `<node>` part counts, so
`clab-srv6-lab-crr1` is the node `crr1` and matches `crr*`.

A lab `srv6-lab` with matching node names:

| Container name       | Node   | Category      | IPv4        | IPv6        |
|----------------------|--------|---------------|-------------|-------------|
| `clab-srv6-lab-crr1` | `crr1` | `crr*`        | `1.1.1.1`   | `fd00::1`   |
| `clab-srv6-lab-crr2` | `crr2` | `crr*`        | `1.1.1.2`   | `fd00::2`   |
| `clab-srv6-lab-c1`   | `c1`   | `c*`          | `1.1.1.10`  | `fd00::10`  |
| `clab-srv6-lab-c2`   | `c2`   | `c*`          | `1.1.1.11`  | `fd00::11`  |
| `clab-srv6-lab-d1`   | `d1`   | `d*`          | `1.1.1.30`  | `fd00::30`  |
| `clab-srv6-lab-a1`   | `a1`   | `a*`          | `1.1.1.60`  | `fd00::60`  |
| `clab-srv6-lab-s1`   | `s1`   | `s*`          | `1.1.1.90`  | `fd00::90`  |
| `clab-srv6-lab-ce1`  | `ce1`  | `ce*`         | `1.1.1.120` | `fd00::120` |
| `clab-srv6-lab-XRd1` | `XRd1` | other         | `1.1.1.150` | `fd00::150` |

The same lab without any matching node name (fallback mode):

| Container name       | Node   | IPv4      | IPv6      |
|----------------------|--------|-----------|-----------|
| `clab-srv6-lab-VRP1` | `VRP1` | `1.1.1.1` | `fd00::1` |
| `clab-srv6-lab-VRP2` | `VRP2` | `1.1.1.2` | `fd00::2` |
| `clab-srv6-lab-XRd1` | `XRd1` | `1.1.1.3` | `fd00::3` |
| `clab-srv6-lab-XRd2` | `XRd2` | `1.1.1.4` | `fd00::4` |

Only the beginning of the name is compared, so watch out for names like these:

| Node     | Category | Why                                          |
|----------|----------|----------------------------------------------|
| `core1`  | `c*`     | starts with `c`                              |
| `spine1` | `s*`     | starts with `s`, although not a service router |
| `CE1`    | other    | upper case, only `ce` is a customer router   |
| `CRR1`   | other    | upper case, only `crr` is a route reflector  |
| `SRL1`   | other    | upper case, only `s` is a service router     |

IPv6 Addressing
---------------
Each router additionally receives an IPv6 loopback address from the `fd00::/8` space.
The last IPv4 octet is encoded into the IPv6 address, e.g.:

- IPv4: `1.1.1.5` → IPv6: `fd00::5`
- IPv4: `1.1.1.120` → IPv6: `fd00::120`

Usage
-----
From inside your Containerlab lab directory:

    ./loop-the-loop.py

The script will:
1. Run `containerlab inspect -f json`
2. Read the node names and the credentials from the `clab-<lab>` directory
3. Assign the loopback addresses and show them
4. Check all nodes for addresses that are already configured on the loopback
   interface. If there are any, show them and ask before replacing them. With any
   answer but `y` the script stops and changes nothing, on no node
5. Configure all nodes in parallel
6. Commit and/or save the configuration

The save (Cisco IOS/IOS-XE, Huawei VRP, Nokia SR Linux) covers the whole running
configuration, so unsaved changes made by hand are saved as well. Cisco XRd and
Junos persist the configuration with the commit.

A node that fails is reported and does not stop the others. A node that cannot be
checked in step 4 is not configured. The exit code is 1 if any node failed.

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

import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from clab_common import (
    categorize_router,
    configure_nodes,
    connect,
    junos_delete_addresses,
    lab_directory,
    load_credentials,
    load_short_names,
    loopback_addresses,
    run_containerlab_inspect,
)

# First host octet per router type
POOLS = {
    "crr": 1,      # Core Route Reflectors
    "c": 10,       # Core routers
    "d": 30,       # Distribution
    "a": 60,       # Access
    "s": 90,       # Service
    "ce": 120,     # Customer
    "other": 150,  # Others
}

# Configuration commands per platform, with {ipv4} and {ipv6}
CISCO_IOS = [
    "interface Loopback0",
    "ip address {ipv4} 255.255.255.255",
    "no ipv6 address",
    "ipv6 address {ipv6}/128",
]

KINDS = {
    "cisco_xrd": [
        "interface Loopback0",
        "ipv4 address {ipv4} 255.255.255.255",
        "no ipv6 address",
        "ipv6 address {ipv6}/128",
    ],
    "cisco_c8000v": CISCO_IOS,
    "cisco_csr1000v": CISCO_IOS,
    "cisco_vios": CISCO_IOS,
    "huawei_vrp": [
        "interface LoopBack0",
        "ip address {ipv4} 32",
        "ipv6 enable",
        "undo ipv6 address",
        "ipv6 address {ipv6}/128",
        "quit",
    ],
    "juniper_vjunosrouter": [
        "set interfaces lo0 unit 0 family inet address {ipv4}/32",
        "set interfaces lo0 unit 0 family inet6 address {ipv6}/128",
    ],
    "nokia_srlinux": [
        "delete / interface system0 subinterface 0 ipv4 address *",
        "delete / interface system0 subinterface 0 ipv6 address *",
        "set / interface system0 admin-state enable",
        "set / interface system0 subinterface 0 admin-state enable",
        "set / interface system0 subinterface 0 ipv4 admin-state enable address {ipv4}/32",
        "set / interface system0 subinterface 0 ipv6 admin-state enable address {ipv6}/128",
        "set / network-instance default type default admin-state enable interface system0.0",
    ],
}


def assign_octets(names: list) -> dict:
    """Return {short router name: last octet of its loopback addresses}."""
    categories = {name: categorize_router(name) for name in names}
    if all(category == "other" for category in categories.values()):
        # Fallback: sequential from 1.1.1.1 for all
        octets = {name: number for number, name in enumerate(names, start=1)}
    else:
        used = Counter()
        octets = {}
        for name, category in categories.items():
            octets[name] = POOLS[category] + used[category]
            used[category] += 1

    if max(octets.values()) > 254:
        sys.exit("❌ Too many routers: the last octet would exceed 254")
    for octet, count in Counter(octets.values()).items():
        if count > 1:
            twice = ", ".join(name for name in names if octets[name] == octet)
            sys.exit(f"❌ 1.1.1.{octet} would be used by {twice}: too many routers in one category")
    return octets


def check_nodes(nodes: dict, credentials: dict) -> tuple:
    """
    Look for existing loopback addresses on all nodes in parallel.

    Returns ({short name: [addresses]} for nodes that have some, [unreadable nodes]).
    """
    def check(name: str):
        try:
            with connect(nodes[name]["name"], nodes[name]["kind"], credentials) as conn:
                return loopback_addresses(conn, nodes[name]["kind"])
        except Exception as e:  # one broken node must not stop the others
            print(f"❌ {nodes[name]['name']} ({nodes[name]['kind']}): {e}")
            return None

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = dict(zip(nodes, pool.map(check, nodes)))
    existing = {name: addresses for name, addresses in results.items() if addresses}
    return existing, [name for name, addresses in results.items() if addresses is None]


def confirm_override(nodes: dict, existing: dict) -> bool:
    """Show the existing loopback addresses and ask whether to override them."""
    print(f"\n⚠️ {len(existing)} nodes already have a loopback configured:")
    for name, addresses in existing.items():
        new = [nodes[name]["ipv4"], nodes[name]["ipv6"]]
        change = "stays the same" if set(addresses) == set(new) else f"replaced by {', '.join(new)}"
        print(f"    {name}: {', '.join(addresses)} -> {change}")
    answer = input("\nDo you really want to override them? (y/N): ")
    return answer.strip().lower() == "y"


def build_commands(conn, node: dict) -> tuple:
    """Return the commands that configure the loopback of one node, and a summary."""
    commands = []
    if node["kind"] == "juniper_vjunosrouter":
        commands += junos_delete_addresses(conn, ["lo0"])
    commands += [line.format(**node) for line in KINDS[node["kind"]]]
    return commands, f"loopback {node['ipv4']}, {node['ipv6']} configured"


def main():
    inspected = run_containerlab_inspect()
    lab_dir = lab_directory(inspected[0])
    short_names = load_short_names(lab_dir)

    nodes = {}
    for node in inspected:
        if node["kind"] in KINDS:
            nodes[short_names[node["name"]]] = {"name": node["name"], "kind": node["kind"]}
        else:
            print(f"⏭️ Skipping {node['name']} ({node['kind']}): kind not supported")
    if not nodes:
        print("⚠️ No supported nodes found")
        return

    print("🔢 Loopbacks:")
    for name, octet in assign_octets(list(nodes)).items():
        nodes[name].update(ipv4=f"1.1.1.{octet}", ipv6=f"fd00::{octet}")
        print(f"    {name} -> {nodes[name]['ipv4']}/32 {nodes[name]['ipv6']}/128")

    credentials = load_credentials(lab_dir)
    print(f"\n🔍 Checking {len(nodes)} nodes for existing loopbacks...")
    existing, unreadable = check_nodes(nodes, credentials)
    for name in unreadable:
        print(f"⏭️ {name} is not configured, as it could not be checked")
        del nodes[name]
    if existing and not confirm_override(nodes, existing):
        print("Aborted by user, nothing was changed.")
        return

    if nodes:
        configure_nodes(list(nodes.values()), credentials, build_commands)
    if unreadable:
        sys.exit(1)
    print("\n✅ Done.")


if __name__ == "__main__":
    main()

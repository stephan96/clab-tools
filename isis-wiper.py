#!/usr/bin/env python3
"""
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
"""

import re
import sys

from clab_common import (
    configure_nodes,
    interface_lines,
    read_nodes,
    select_lab,
    show,
)


def unique(items: list) -> list:
    """Return the items without duplicates, in the same order."""
    return list(dict.fromkeys(items))


# Each function gets the configuration of a node and returns
# (IS-IS processes for the summary, commands that remove IS-IS)

def wipe_iosxr(config: str) -> tuple:
    processes = re.findall(r"^router isis (\S+)", config, re.MULTILINE)
    return processes, [f"no router isis {process}" for process in processes]


def wipe_ios(config: str) -> tuple:
    # The name of the process is optional
    lines = re.findall(r"^router isis\b.*?(?=\s*$)", config, re.MULTILINE)
    commands = []
    for interface, line in interface_lines(config, r" (?:isis|(?:ip|ipv6|clns) router isis)\b"):
        commands += [interface, f"no {line}"]
    commands += [f"no {line}" for line in lines]
    if re.search(r"^route-map ISIS-LOOPBACK0 ", config, re.MULTILINE):
        commands.append("no route-map ISIS-LOOPBACK0")
    return [line.replace("router isis", "").strip() or "without name" for line in lines], commands


def wipe_vrp(config: str) -> tuple:
    processes = re.findall(r"^isis (\d+)", config, re.MULTILINE)
    commands = []
    # `undo isis enable` also removes the other IS-IS settings of the interface
    for interface, line in interface_lines(config, r" isis (?:ipv6 )?enable "):
        commands += [interface, f"undo {line}", "quit"]
    # VRP asks: Warning: The IS-IS process will be deleted. Continue? [Y/N]
    commands += [(f"undo isis {process}", "[Y/N]", "y") for process in processes]
    if re.search(r"^route-policy ISIS-LOOPBACK0 ", config, re.MULTILINE):
        commands.append("undo route-policy ISIS-LOOPBACK0")
    return processes, commands


def wipe_junos(config: str) -> tuple:
    # In the main or a routing instance: `protocols isis` or `protocols isis-instance <name>`
    paths = unique(re.findall(
        r"^set ((?:routing-instances \S+ )?protocols (?:isis-instance \S+|isis(?= )))",
        config, re.MULTILINE,
    ))
    iso = unique(re.findall(r"^set (interfaces \S+ unit \d+ family iso)\b", config, re.MULTILINE))
    return paths, [f"delete {path}" for path in paths + iso]


def wipe_srlinux(config: str) -> tuple:
    found = unique(re.findall(
        r"^set / network-instance (\S+) protocols isis(?: instance (\S+))?", config, re.MULTILINE
    ))
    processes = [f"{instance} (network-instance {ni})" for ni, instance in found if instance]
    network_instances = unique([ni for ni, _ in found])
    return processes, [f"delete / network-instance {ni} protocols isis" for ni in network_instances]


# kind -> (command that shows the configuration, function that evaluates it)
CISCO_IOS = ("show running-config", wipe_ios)

KINDS = {
    "cisco_xrd": ("show running-config router isis", wipe_iosxr),
    "cisco_c8000v": CISCO_IOS,
    "cisco_csr1000v": CISCO_IOS,
    "cisco_vios": CISCO_IOS,
    "huawei_vrp": ("display current-configuration", wipe_vrp),
    "juniper_vjunosrouter": ("show configuration | display set", wipe_junos),
    "nokia_srlinux": ("info flat network-instance * protocols isis", wipe_srlinux),
}


def find_isis(conn, node: dict) -> tuple:
    """Return (IS-IS processes, commands that remove IS-IS) of one node."""
    command, evaluate = KINDS[node["kind"]]
    return evaluate(show(conn, command))


def build_commands(conn, node: dict) -> tuple:
    """Return the commands that remove IS-IS from one node, and a summary."""
    processes, commands = find_isis(conn, node)
    return commands, f"IS-IS removed: {', '.join(processes) or 'leftovers'}"


def main():
    lab = select_lab(KINDS)
    nodes, credentials = lab.nodes, lab.credentials

    # Look for IS-IS on each router
    print(f"🔎 Looking for IS-IS on {len(nodes)} routers...")
    results = read_nodes(nodes, credentials, find_isis)
    failed = [name for name, result in results.items() if result is None]

    # Present summary to user
    print("\nDetected IS-IS processes:")
    targets = []
    for name, result in results.items():
        if result is None:
            print(f"- {name}: could not be read, will not be changed")
            continue
        processes, commands = result
        if commands:
            targets.append(nodes[name])
        leftovers = "none, but leftovers in the configuration" if commands else "none"
        print(f"- {name}: {', '.join(processes) or leftovers}")

    if not targets:
        print("\nNothing to remove.")
        sys.exit(1 if failed else 0)

    # Ask once whether to remove all detected IS-IS processes
    answer = input(f"\nRemove IS-IS from these {len(targets)} routers? (y/N): ")
    if answer.strip().lower() != "y":
        print("Aborted by user, nothing was changed.")
        return

    configure_nodes(targets, credentials, build_commands)
    if failed:
        sys.exit(1)
    print("\n✅ Done.")


if __name__ == "__main__":
    main()

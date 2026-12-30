#!/usr/bin/env python3
"""
bgp-wiper.py
============

Remove all BGP configuration from the routers of a Containerlab lab, e.g. before
running bgp-wizard.py with another route reflector, other node names or in another mode.

Supported kinds
---------------
cisco_xrd, cisco_c8000v, huawei_vrp

The script asks which nodes to include. If a selected node is of any other kind, it asks
whether to ignore it or to stop. See clab_common.md, "Node selection".

What it does
------------
1. Runs `containerlab inspect -f json` in the current directory and discovers lab nodes.
2. Asks which nodes to include.
3. Reads the credentials from `clab-<lab>/ansible-inventory.yml`.
4. Reads the configuration of these nodes and looks for BGP.
5. Presents a per-router summary of the discovered BGP processes.
6. Asks once whether to remove BGP from these routers. With any answer but `y` the
   script stops and changes nothing.
7. Removes BGP on these routers in parallel, commits and/or saves the configuration.

What is removed
---------------
**All** BGP processes with everything in them, not only what bgp-wizard.py has
configured. This includes other neighbors, VRFs and address families:

| Platform          | Removed                                                            |
|-------------------|--------------------------------------------------------------------|
| Cisco IOS-XR      | `router bgp <AS>`, also with `instance <name>`                     |
| Cisco IOS-XE      | `router bgp <AS>`                                                  |
| Huawei VRP        | `bgp <AS>`, also with `instance <name>`                            |

In addition the route-policy `RP_BGPLU_Lo0` that bgp-wizard.py creates on Cisco IOS-XR.

What is kept
------------
- Addresses, loopbacks, OSPF and LDP
- VRFs / VPN instances and their interfaces. Only their part within BGP is removed.
- Any other route-policy
- `mpls lsr-id` and `mpls` on Huawei VRP, as LDP uses them as well

The save (Cisco IOS-XE, Huawei VRP) covers the whole running configuration, so unsaved
changes made by hand are saved as well. Cisco XRd persists the configuration with the commit.

A node that fails is reported and does not stop the others. The exit code is 1 if
any node failed.

Usage
-----
Run this from inside the Containerlab lab directory that contains the .clab.yml file:

    ./bgp-wiper.py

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
    read_nodes,
    select_lab,
    show,
)


def find_processes(config: str, command: str, neighbor: str) -> dict:
    """
    Return {BGP process: number of neighbors}, the additional instances first.

    A process is the AS number, followed by `instance <name>` for an additional instance.
    command, neighbor: regular expressions for the BGP command and a neighbor in it
    """
    found = {}
    process = None
    for line in config.splitlines():
        if match := re.match(rf"{command} (\d\S*(?: instance \S+)?)\s*$", line):
            process = match.group(1)
            found[process] = 0
        elif re.match(r"[^\s!#]", line):  # the next section
            process = None
        elif process and re.match(neighbor, line):
            found[process] += 1
    return dict(sorted(found.items(), key=lambda item: "instance" not in item[0]))


# Each function gets the configuration of a node and returns
# (BGP processes, commands that remove BGP)

def wipe_iosxr(config: str) -> tuple:
    processes = find_processes(config, "router bgp", r" +neighbor \S+\s*$")
    commands = [f"no router bgp {process}" for process in processes]
    if re.search(r"^route-policy RP_BGPLU_Lo0\s*$", config, re.MULTILINE):
        commands.append("no route-policy RP_BGPLU_Lo0")
    return processes, commands


def wipe_iosxe(config: str) -> tuple:
    section = re.search(r"^router bgp (\S+)\s*\n((?: .*\n?)*)", config, re.MULTILINE)
    if not section:
        return {}, []
    # A neighbor has several lines and can be in several address families, and the same
    # address can be in several VRFs. So count the distinct pairs of VRF and address.
    neighbors = set()
    vrf = None
    for line in section.group(2).splitlines():
        if match := re.match(r" address-family \S+(?: .*?\bvrf (\S+))?", line):
            vrf = match.group(1)
        elif match := re.match(r" +neighbor ([0-9.]+|[0-9A-Fa-f:.]*:[0-9A-Fa-f:.]*) ", line):
            neighbors.add((vrf, match.group(1)))
    process = section.group(1)
    return {process: len(neighbors)}, [f"no router bgp {process}"]


def wipe_vrp(config: str) -> tuple:
    processes = find_processes(config, "bgp", r" +peer [0-9A-Fa-f.:]+ as-number ")
    commands = [f"undo bgp {process}" for process in processes]
    if commands:
        # VRP asks for confirmation, except in the machine-to-machine mode
        commands = ["run mmi-mode enable", *commands, "run undo mmi-mode enable"]
    return processes, commands


# kind -> (command that shows the configuration, function that evaluates it)
KINDS = {
    "cisco_xrd": ("show running-config", wipe_iosxr),
    "cisco_c8000v": ("show running-config", wipe_iosxe),
    "huawei_vrp": ("display current-configuration", wipe_vrp),
}


def find_bgp(conn, node: dict) -> tuple:
    """Return (BGP processes, commands that remove BGP) of one node."""
    command, evaluate = KINDS[node["kind"]]
    return evaluate(show(conn, command))


def build_commands(conn, node: dict) -> tuple:
    """Return the commands that remove BGP from one node, and a summary."""
    processes, commands = find_bgp(conn, node)
    return commands, f"BGP removed: {', '.join(processes) or 'leftovers'}"


def main():
    lab = select_lab(KINDS)
    nodes, credentials = lab.nodes, lab.credentials

    # Look for BGP on each router
    print(f"🔎 Looking for BGP on {len(nodes)} routers...")
    results = read_nodes(nodes, credentials, find_bgp)
    failed = [name for name, result in results.items() if result is None]

    # Present summary to user
    print("\nDetected BGP processes:")
    targets = []
    for name, result in results.items():
        if result is None:
            print(f"- {name}: could not be read, will not be changed")
            continue
        processes, commands = result
        if commands:
            targets.append(nodes[name])
        summary = [f"AS {process} ({count} neighbors)" for process, count in processes.items()]
        leftovers = "none, but leftovers in the configuration" if commands else "none"
        print(f"- {name}: {', '.join(summary) or leftovers}")

    if not targets:
        print("\nNothing to remove.")
        sys.exit(1 if failed else 0)

    # Ask once whether to remove all detected BGP processes
    answer = input(f"\nRemove BGP from these {len(targets)} routers? (y/N): ")
    if answer.strip().lower() != "y":
        print("Aborted by user, nothing was changed.")
        return

    configure_nodes(targets, credentials, build_commands)
    if failed:
        sys.exit(1)
    print("\n✅ Done.")


if __name__ == "__main__":
    main()

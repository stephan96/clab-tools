#!/usr/bin/env python3
"""
ospf-wiper.py
=============

Remove all OSPF configuration from the routers of a Containerlab lab, e.g. before
running ospf-wizard.py with other node names or in another mode.

Supported kinds
---------------
cisco_xrd, cisco_c8000v, cisco_csr1000v, cisco_vios, huawei_vrp,
juniper_vjunosrouter, nokia_srlinux

Nodes of any other kind are skipped.

What it does
------------
1. Runs `containerlab inspect -f json` in the current directory and discovers lab nodes.
2. Reads the credentials from `clab-<lab>/ansible-inventory.yml`.
3. Reads the configuration of all supported nodes and looks for OSPF.
4. Presents a per-router summary of the discovered OSPF processes.
5. Asks once whether to remove OSPF from all routers. With any answer but `y` the
   script stops and changes nothing.
6. Removes OSPF on all routers in parallel, commits and/or saves the configuration.

What is removed
---------------
**All** OSPFv2 processes, not only those of ospf-wizard.py:

| Platform          | Removed                                                            |
|-------------------|--------------------------------------------------------------------|
| Cisco IOS-XR      | `router ospf <id>`                                                 |
| Cisco IOS/IOS-XE  | `router ospf <id>`, all `ip ospf ...` lines of the interfaces      |
| Huawei VRP        | `ospf <id>`, all `ospf ...` lines of the interfaces                |
| Juniper           | `protocols ospf`, also in routing instances                        |
| Nokia SR Linux    | `protocols ospf` in all network-instances                          |

In addition the helpers that ospf-wizard.py creates for the loopback: the route
policy `OSPF-LOOPBACK0` and on Juniper the routing instances `OSPF-<id>`.

What is kept
------------
- Addresses, loopbacks and descriptions
- OSPFv3 (IPv6)
- `routing-options router-id` on Juniper, as other protocols use it as well

The save (Cisco IOS/IOS-XE, Huawei VRP, Nokia SR Linux) covers the whole running
configuration, so unsaved changes made by hand are saved as well. Cisco XRd and
Junos persist the configuration with the commit.

A node that fails is reported and does not stop the others. The exit code is 1 if
any node failed.

Usage
-----
Run this from inside the Containerlab lab directory that contains the .clab.yml file:

    ./ospf-wiper.py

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
    lab_directory,
    load_credentials,
    read_nodes,
    run_containerlab_inspect,
    show,
)


def unique(items: list) -> list:
    """Return the items without duplicates, in the same order."""
    return list(dict.fromkeys(items))


def interface_lines(config: str, pattern: str) -> list:
    """Return [(interface line, matching line without indentation), ...] of a CLI config."""
    found = []
    interface = None
    for line in config.splitlines():
        if not line.startswith(" "):
            interface = line.strip() if line.startswith("interface ") else None
        elif interface and re.match(pattern, line):
            found.append((interface, line.strip()))
    return found


# Each function gets the configuration of a node and returns
# (OSPF processes for the summary, commands that remove OSPF)

def wipe_iosxr(config: str) -> tuple:
    processes = re.findall(r"^router ospf (\S+)", config, re.MULTILINE)
    return processes, [f"no router ospf {process}" for process in processes]


def wipe_ios(config: str) -> tuple:
    # The process may be followed by its VRF
    processes = re.findall(r"^router ospf (\S.*?)\s*$", config, re.MULTILINE)
    commands = []
    for interface, line in interface_lines(config, r" ip ospf "):
        commands += [interface, f"no {line}"]
    commands += [f"no router ospf {process}" for process in processes]
    if re.search(r"^route-map OSPF-LOOPBACK0 ", config, re.MULTILINE):
        commands.append("no route-map OSPF-LOOPBACK0")
    return processes, commands


def wipe_vrp(config: str) -> tuple:
    processes = re.findall(r"^ospf (\d+)", config, re.MULTILINE)
    commands = []
    for interface, line in interface_lines(config, r" ospf "):
        # `undo` takes the values of `ospf enable`, but not those of the other settings
        words = line.split()
        if words[1] != "enable":
            words = words[:3] if words[1] == "timer" else words[:2]
        commands += [interface, f"undo {' '.join(words)}", "quit"]
    # VRP asks: Warning: The OSPF process will be deleted. Continue? [Y/N]
    commands += [(f"undo ospf {process}", "[Y/N]", "y") for process in processes]
    if re.search(r"^route-policy OSPF-LOOPBACK0 ", config, re.MULTILINE):
        commands.append("undo route-policy OSPF-LOOPBACK0")
    return processes, commands


def wipe_junos(config: str) -> tuple:
    processes = []
    commands = []
    if re.search(r"^set protocols ospf ", config, re.MULTILINE):
        processes.append("protocols ospf")
        commands.append("delete protocols ospf")
    instances = re.findall(r"^set routing-instances (\S+) protocols ospf ", config, re.MULTILINE)
    for instance in unique(instances):
        processes.append(f"routing instance {instance}")
        if re.fullmatch(r"OSPF-\d+", instance):
            commands.append(f"delete routing-instances {instance}")
        else:
            commands.append(f"delete routing-instances {instance} protocols ospf")
    if "set policy-options policy-statement OSPF-LOOPBACK0 " in config:
        commands.append("delete policy-options policy-statement OSPF-LOOPBACK0")
    return processes, commands


def wipe_srlinux(config: str) -> tuple:
    found = unique(re.findall(
        r"^set / network-instance (\S+) protocols ospf(?: instance (\S+))?", config, re.MULTILINE
    ))
    processes = [f"{instance} (network-instance {ni})" for ni, instance in found if instance]
    network_instances = unique([ni for ni, _ in found])
    return processes, [f"delete / network-instance {ni} protocols ospf" for ni in network_instances]


# kind -> (command that shows the configuration, function that evaluates it)
CISCO_IOS = ("show running-config", wipe_ios)

KINDS = {
    "cisco_xrd": ("show running-config router ospf", wipe_iosxr),
    "cisco_c8000v": CISCO_IOS,
    "cisco_csr1000v": CISCO_IOS,
    "cisco_vios": CISCO_IOS,
    "huawei_vrp": ("display current-configuration", wipe_vrp),
    "juniper_vjunosrouter": ("show configuration | display set", wipe_junos),
    "nokia_srlinux": ("info flat network-instance * protocols ospf", wipe_srlinux),
}


def find_ospf(conn, node: dict) -> tuple:
    """Return (OSPF processes, commands that remove OSPF) of one node."""
    command, evaluate = KINDS[node["kind"]]
    return evaluate(show(conn, command))


def build_commands(conn, node: dict) -> tuple:
    """Return the commands that remove OSPF from one node, and a summary."""
    processes, commands = find_ospf(conn, node)
    return commands, f"OSPF removed: {', '.join(processes) or 'leftovers'}"


def main():
    inspected = run_containerlab_inspect()
    nodes = {}
    for node in inspected:
        if node["kind"] in KINDS:
            nodes[node["name"]] = node
        else:
            print(f"⏭️ Skipping {node['name']} ({node['kind']}): kind not supported")
    if not nodes:
        print("⚠️ No supported nodes found")
        return

    # Look for OSPF on each router
    print(f"🔎 Looking for OSPF on {len(nodes)} routers...")
    credentials = load_credentials(lab_directory(inspected[0]))
    results = read_nodes(nodes, credentials, find_ospf)
    failed = [name for name, result in results.items() if result is None]

    # Present summary to user
    print("\nDetected OSPF processes:")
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

    # Ask once whether to remove all detected OSPF processes
    answer = input(f"\nRemove OSPF from these {len(targets)} routers? (y/N): ")
    if answer.strip().lower() != "y":
        print("Aborted by user, nothing was changed.")
        return

    configure_nodes(targets, credentials, build_commands)
    if failed:
        sys.exit(1)
    print("\n✅ Done.")


if __name__ == "__main__":
    main()

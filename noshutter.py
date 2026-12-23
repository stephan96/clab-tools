#!/usr/bin/env python3
"""
noshutter.py
========================

Enable all data interfaces and LLDP on the routers and switches of a
Containerlab lab. LLDP is kept off the management port on every platform.

Supported kinds
---------------
| Containerlab kind    | Data interfaces                 | Management port       |
|----------------------|---------------------------------|-----------------------|
| cisco_xrd            | GigabitEthernet*                | MgmtEth0/RP0/CPU0/0   |
| cisco_c8000v         | GigabitEthernet*                | GigabitEthernet1      |
| cisco_csr1000v       | GigabitEthernet*                | GigabitEthernet1      |
| cisco_vios           | GigabitEthernet*                | GigabitEthernet0/0    |
| huawei_vrp           | Ethernet*, GigabitEthernet*     | GigabitEthernet0/0/0  |
| juniper_vjunosrouter | ge-*, xe-*, et-*                | fxp0                  |
| nokia_srlinux        | ethernet-*                      | mgmt0                 |

Nodes of any other kind are skipped.

Steps
-----
1. Run `containerlab inspect -f json`
2. Parse node names and kinds
3. Read the credentials from `clab-<lab>/ansible-inventory.yml`
4. For each supported node (in parallel):
   - Log in via SSH (scrapli)
   - List the interfaces and pick the data interfaces
   - Enable each one and set its description to `<interface> - tbc`
   - Disable LLDP on the management port
     (Huawei VRP and Nokia SR Linux have it enabled there by default)
   - Enable LLDP globally
   - Commit (platforms with a candidate configuration)
   - Save the configuration (Cisco IOS/IOS-XE, Huawei VRP, Nokia SR Linux)

The management port is never shut, enabled or re-described.

The save covers the whole running configuration, so unsaved changes made by hand
are saved as well. Cisco XRd and Junos persist the configuration with the commit.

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

    noshutter.py
"""

import re

from clab_common import configure_nodes, lab_directory, load_credentials, run_containerlab_inspect

# How to configure each platform. `{iface}` is the data interface and `{mgmt}`
# the management port. `lldp` turns LLDP off on the management port before
# turning it on globally, so that nothing is sent there in between.
CISCO_IOS = {
    "show": "show ip interface brief",
    "iface_re": r"^(GigabitEthernet\S+)",
    "enable": ["interface {iface}", "no shutdown", "description {iface} - tbc"],
    "lldp": ["interface {mgmt}", "no lldp transmit", "no lldp receive", "exit", "lldp run"],
}

KINDS = {
    "cisco_xrd": {
        "mgmt": "MgmtEth0/RP0/CPU0/0",
        "show": "show ip int brief",
        "iface_re": r"^(GigabitEthernet\S+)",
        "enable": ["interface {iface}", "no shutdown", "description {iface} - tbc"],
        "lldp": ["interface {mgmt}", "lldp transmit disable", "lldp receive disable", "root", "lldp"],
    },
    "cisco_c8000v": {**CISCO_IOS, "mgmt": "GigabitEthernet1"},
    "cisco_csr1000v": {**CISCO_IOS, "mgmt": "GigabitEthernet1"},
    "cisco_vios": {**CISCO_IOS, "mgmt": "GigabitEthernet0/0"},
    "huawei_vrp": {
        "mgmt": "GigabitEthernet0/0/0",
        "show": "display interface brief",
        "iface_re": r"^((?:Gigabit)?Ethernet[\d/.]+)",
        "enable": ["interface {iface}", "undo shutdown", "description {iface} - tbc", "quit"],
        # VRP rejects both interface commands if LLDP is not enabled globally, and
        # `lldp disable` if it is already set, hence the `undo` first. All go into the
        # same commit, so LLDP does not come up on the management port in between.
        "lldp": ["lldp enable", "interface {mgmt}", "undo lldp disable", "lldp disable", "quit"],
    },
    "juniper_vjunosrouter": {
        "mgmt": "fxp0",
        "show": "show interfaces terse",
        # Physical interfaces only, no units such as ge-0/0/0.16386
        "iface_re": r"^((?:ge|xe|et)-[\d/:]+)\s",
        "enable": [
            "delete interfaces {iface} disable",
            'set interfaces {iface} description "{iface} - tbc"',
        ],
        "lldp": ["set protocols lldp interface {mgmt} disable", "set protocols lldp interface all"],
    },
    "nokia_srlinux": {
        "mgmt": "mgmt0",
        "show": "show interface brief",
        "iface_re": r"^\|\s*(ethernet-\S+)",
        "enable": ['set / interface {iface} admin-state enable description "{iface} - tbc"'],
        "lldp": [
            "set / system lldp interface {mgmt} admin-state disable",
            "set / system lldp admin-state enable",
        ],
    },
}


def build_commands(conn, node: dict) -> tuple:
    """Return the commands that enable all data interfaces and LLDP, and a summary."""
    spec = KINDS[node["kind"]]
    mgmt = spec["mgmt"]
    output = conn.send_command(spec["show"]).result
    ifaces = [i for i in re.findall(spec["iface_re"], output, re.MULTILINE) if i != mgmt]
    if not ifaces:
        print(f"⚠️ No data interfaces found on {node['name']}")

    commands = [cmd.format(iface=iface) for iface in ifaces for cmd in spec["enable"]]
    commands += [cmd.format(mgmt=mgmt) for cmd in spec["lldp"]]
    return commands, f"{len(ifaces)} interfaces enabled, LLDP enabled (disabled on {mgmt})"


def main():
    nodes = run_containerlab_inspect()
    supported = []
    for node in nodes:
        if node["kind"] in KINDS:
            supported.append(node)
        else:
            print(f"⏭️ Skipping {node['name']} ({node['kind']}): kind not supported")
    if not supported:
        print("⚠️ No supported nodes found")
        return

    credentials = load_credentials(lab_directory(supported[0]))
    configure_nodes(supported, credentials, build_commands)


if __name__ == "__main__":
    main()

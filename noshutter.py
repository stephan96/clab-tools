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

Usage
-----
From inside your Containerlab lab directory:

    noshutter.py
"""

import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from scrapli import Scrapli

# How to configure each platform. `{iface}` is the data interface and `{mgmt}`
# the management port. `lldp` turns LLDP off on the management port before
# turning it on globally, so that nothing is sent there in between.
# `save` lists (input, expected prompt) pairs, an empty prompt being the normal
# CLI prompt, and `saved` is the text that confirms the save.
CISCO_IOS = {
    "platform": "cisco_iosxe",
    "show": "show ip interface brief",
    "iface_re": r"^(GigabitEthernet\S+)",
    "enable": ["interface {iface}", "no shutdown", "description {iface} - tbc"],
    "lldp": ["interface {mgmt}", "no lldp transmit", "no lldp receive", "exit", "lldp run"],
    "commit": [],
    "save": [("write memory", "")],
    "saved": "[OK]",
}

KINDS = {
    "cisco_xrd": {
        "platform": "cisco_iosxr",
        "mgmt": "MgmtEth0/RP0/CPU0/0",
        "show": "show ip int brief",
        "iface_re": r"^(GigabitEthernet\S+)",
        "enable": ["interface {iface}", "no shutdown", "description {iface} - tbc"],
        "lldp": ["interface {mgmt}", "lldp transmit disable", "lldp receive disable", "root", "lldp"],
        "commit": ["commit"],
    },
    "cisco_c8000v": {**CISCO_IOS, "mgmt": "GigabitEthernet1"},
    "cisco_csr1000v": {**CISCO_IOS, "mgmt": "GigabitEthernet1"},
    "cisco_vios": {
        **CISCO_IOS,
        "mgmt": "GigabitEthernet0/0",
        # IOS 15.2 only offers SHA-1 algorithms, which OpenSSH disables by default
        "ssh_options": [
            "-o", "KexAlgorithms=+diffie-hellman-group14-sha1",
            "-o", "HostKeyAlgorithms=+ssh-rsa",
        ],
    },
    "huawei_vrp": {
        "platform": "huawei_vrp",
        "mgmt": "GigabitEthernet0/0/0",
        "show": "display interface brief",
        "iface_re": r"^((?:Gigabit)?Ethernet[\d/.]+)",
        "enable": ["interface {iface}", "undo shutdown", "description {iface} - tbc", "quit"],
        # VRP rejects `lldp disable` if it is already set, hence the `undo` first.
        # Both go into the same commit, so LLDP does not come up in between.
        "lldp": ["interface {mgmt}", "undo lldp disable", "lldp disable", "quit", "lldp enable"],
        "commit": ["commit"],
        # Leaving the system view with uncommitted changes would ask for confirmation
        "abort": "clear configuration candidate",
        "save": [("save", "[Y/N]"), ("y", "")],
        "saved": "successfully",
    },
    "juniper_vjunosrouter": {
        "platform": "juniper_junos",
        "mgmt": "fxp0",
        "show": "show interfaces terse",
        # Physical interfaces only, no units such as ge-0/0/0.16386
        "iface_re": r"^((?:ge|xe|et)-[\d/:]+)\s",
        "enable": [
            "delete interfaces {iface} disable",
            'set interfaces {iface} description "{iface} - tbc"',
        ],
        "lldp": ["set protocols lldp interface {mgmt} disable", "set protocols lldp interface all"],
        "commit": ["commit"],
    },
    "nokia_srlinux": {
        "platform": "nokia_srlinux",
        "mgmt": "mgmt0",
        "show": "show interface brief",
        "iface_re": r"^\|\s*(ethernet-\S+)",
        "enable": ['set / interface {iface} admin-state enable description "{iface} - tbc"'],
        "lldp": [
            "set / system lldp interface {mgmt} admin-state disable",
            "set / system lldp admin-state enable",
        ],
        "commit": ["commit stay"],
        "save": [("save startup", "")],
        "saved": "Saved current running configuration",
    },
}

# Errors that scrapli does not flag as failed on its own: "Parsing error:" and
# "Error:" on SR Linux, "error:" on Junos and "% Failed to commit" on IOS-XR
EXTRA_ERRORS = ["error:", "Error:", "Failed to commit"]


def run_containerlab_inspect() -> list:
    """Run `containerlab inspect` and return list of nodes."""
    result = subprocess.run(
        ["containerlab", "inspect", "-f", "json"],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(result.stdout)
    # Take first value (lab name key)
    return list(data.values())[0]


def load_credentials(node: dict) -> dict:
    """Read {kind: (username, password)} from the lab's generated Ansible inventory."""
    lab_dir = Path(node["absLabPath"]).parent / f"clab-{node['lab_name']}"
    inventory = yaml.safe_load((lab_dir / "ansible-inventory.yml").read_text())
    credentials = {}
    for kind, group in inventory["all"]["children"].items():
        group_vars = group.get("vars") or {}
        if "ansible_user" in group_vars and "ansible_password" in group_vars:
            credentials[kind] = (group_vars["ansible_user"], str(group_vars["ansible_password"]))
    return credentials


def send_configs(conn, spec: dict, commands: list):
    """Send config commands, stop at the first rejected one and raise RuntimeError."""
    responses = conn.send_configs(
        commands,
        stop_on_failed=True,
        failed_when_contains=conn.failed_when_contains + EXTRA_ERRORS,
    )
    for response in responses:
        if response.failed:
            if "abort" in spec:
                conn.send_config(spec["abort"])
            raise RuntimeError(f"'{response.channel_input}' failed: {response.result.strip()}")


def save_config(conn, spec: dict):
    """Save the running configuration and raise RuntimeError if it is not confirmed."""
    result = conn.send_interactive(spec["save"]).result
    if spec["saved"] not in result:
        raise RuntimeError(f"configured, but saving failed: {result.strip()}")


def configure_node(host: str, kind: str, username: str, password: str) -> int:
    """Enable all data interfaces and LLDP on one node, return the number of interfaces."""
    spec = KINDS[kind]
    mgmt = spec["mgmt"]
    options = {}
    if "ssh_options" in spec:
        options["transport_options"] = {"open_cmd": spec["ssh_options"]}

    with Scrapli(
        host=host,
        auth_username=username,
        auth_password=password,
        platform=spec["platform"],
        auth_strict_key=False,
        timeout_ops=60,  # commits can take a while
        **options,
    ) as conn:
        output = conn.send_command(spec["show"]).result
        ifaces = [i for i in re.findall(spec["iface_re"], output, re.MULTILINE) if i != mgmt]

        commands = [cmd.format(iface=iface) for iface in ifaces for cmd in spec["enable"]]
        commands += [cmd.format(mgmt=mgmt) for cmd in spec["lldp"]]
        send_configs(conn, spec, commands + spec["commit"])
        if "save" in spec:
            save_config(conn, spec)
    return len(ifaces)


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

    credentials = load_credentials(supported[0])

    def run(node: dict) -> bool:
        name, kind = node["name"], node["kind"]
        try:
            if kind not in credentials:
                raise RuntimeError("no credentials in ansible-inventory.yml")
            count = configure_node(name, kind, *credentials[kind])
        except Exception as e:  # one broken node must not stop the others
            print(f"❌ {name} ({kind}): {e}")
            return False
        if not count:
            print(f"⚠️ No data interfaces found on {name}")
        print(f"✅ {name} ({kind}): {count} interfaces enabled, "
              f"LLDP enabled (disabled on {KINDS[kind]['mgmt']})"
              f"{', config saved' if 'save' in KINDS[kind] else ''}")
        return True

    print(f"📡 Configuring {len(supported)} nodes...")
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(run, supported))
    if not all(results):
        sys.exit(1)


if __name__ == "__main__":
    main()

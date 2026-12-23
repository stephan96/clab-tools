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

Usage
-----
From inside your Containerlab lab directory:

    xnetter.py
"""

import ipaddress
import json
import re
import subprocess
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from scrapli import Scrapli

# ---------- CONFIG ----------
IPV4_POOL = ipaddress.ip_network("10.10.10.0/24")
IPV4_PREFIXLEN = 31
IPV6_BASE = ipaddress.IPv6Address("fc00::")
IPV6_PREFIXLEN = 127
# ----------------------------

# How to configure each platform.
# `port`      maps the regex groups of a container interface name to the device name
# `interface` is sent per link, with {iface}, {peer}, {peer_iface}, {ipv4}, {ipv6}
# `save`      lists (input, expected prompt) pairs, an empty prompt being the
#             normal CLI prompt, and `saved` is the text that confirms the save
CISCO_IOS = {
    "platform": "cisco_iosxe",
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
    "commit": [],
    "save": [("write memory", "")],
    "saved": "[OK]",
}

KINDS = {
    "cisco_xrd": {
        "platform": "cisco_iosxr",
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
        "commit": ["commit"],
    },
    "cisco_c8000v": CISCO_IOS,
    "cisco_csr1000v": CISCO_IOS,
    "cisco_vios": {
        **CISCO_IOS,
        # Four ports per slot, GigabitEthernet0/0 is the management port
        "port": lambda n: f"GigabitEthernet{int(n) // 4}/{int(n) % 4}",
        # IOS 15.2 only offers SHA-1 algorithms, which OpenSSH disables by default
        "ssh_options": [
            "-o", "KexAlgorithms=+diffie-hellman-group14-sha1",
            "-o", "HostKeyAlgorithms=+ssh-rsa",
        ],
    },
    "huawei_vrp": {
        "platform": "huawei_vrp",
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
        "commit": ["commit"],
        # Leaving the system view with uncommitted changes would ask for confirmation
        "abort": "clear configuration candidate",
        "save": [("save", "[Y/N]"), ("y", "")],
        "saved": "successfully",
    },
    "juniper_vjunosrouter": {
        "platform": "juniper_junos",
        "port_re": r"eth(\d+)",
        "port": lambda n: f"ge-0/0/{int(n) - 1}",
        "interface": [
            'set interfaces {iface} description "To neighbor {peer} {peer_iface}"',
            "set interfaces {iface} unit 0 family inet address {ipv4}/31",
            "set interfaces {iface} unit 0 family inet6 address {ipv6}/127",
            "delete interfaces {iface} disable",
        ],
        "commit": ["commit"],
    },
    "nokia_srlinux": {
        "platform": "nokia_srlinux",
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
    )
    if result.returncode != 0:
        sys.exit(f"❌ containerlab inspect failed: {result.stderr}")
    # Take first value (lab name key)
    return list(json.loads(result.stdout).values())[0]


def load_credentials(lab_dir: Path) -> dict:
    """Read {kind: (username, password)} from the lab's generated Ansible inventory."""
    inventory = yaml.safe_load((lab_dir / "ansible-inventory.yml").read_text())
    credentials = {}
    for kind, group in inventory["all"]["children"].items():
        group_vars = group.get("vars") or {}
        if "ansible_user" in group_vars and "ansible_password" in group_vars:
            credentials[kind] = (group_vars["ansible_user"], str(group_vars["ansible_password"]))
    return credentials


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


def build_commands(conn, kind: str, ends: list) -> list:
    """Build the configuration commands for all links of one node."""
    commands = []
    if kind == "juniper_vjunosrouter":
        commands += junos_delete_addresses(conn, [end["iface"] for end in ends])
    layer2 = switchports(conn) if kind == "cisco_vios" else set()
    for end in ends:
        lines = [line.format(**end) for line in KINDS[kind]["interface"]]
        if end["iface"] in layer2:
            lines.insert(1, "no switchport")
        commands += lines
    return commands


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


def configure_node(host: str, kind: str, username: str, password: str, ends: list):
    """Configure all link interfaces of one node, commit and save."""
    spec = KINDS[kind]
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
        send_configs(conn, spec, build_commands(conn, kind, ends) + spec["commit"])
        if "save" in spec:
            save_config(conn, spec)


def main():
    # 1) nodes, links and credentials
    inspected = run_containerlab_inspect()
    lab_dir = Path(inspected[0]["absLabPath"]).parent / f"clab-{inspected[0]['lab_name']}"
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
            targets.append(node)
        else:
            print(f"⏭️ Skipping {node} ({nodes[node]['kind']}): kind not supported")

    # 3) push configs to devices
    confirm = input("\nProceed to push these configs to devices? (y/N): ").strip().lower()
    if confirm != "y":
        print("Aborted by user.")
        return

    def run(node: str) -> bool:
        name, kind = nodes[node]["name"], nodes[node]["kind"]
        try:
            if kind not in credentials:
                raise RuntimeError("no credentials in ansible-inventory.yml")
            configure_node(name, kind, *credentials[kind], ends_by_node[node])
        except Exception as e:  # one broken node must not stop the others
            print(f"❌ {node} ({kind}): {e}")
            return False
        print(f"✅ {node} ({kind}): {len(ends_by_node[node])} links configured"
              f"{', config saved' if 'save' in KINDS[kind] else ''}")
        return True

    print(f"📡 Configuring {len(targets)} nodes...")
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(run, targets))
    if not all(results):
        sys.exit(1)
    print("\n✅ Done.")


if __name__ == "__main__":
    main()

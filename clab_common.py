"""
clab_common.py
========================

Shared code of the clab-tools scripts. This is a module, not a script; it has to
be in the same directory as the scripts that import it.

What it provides
----------------
- `PLATFORMS`: per Containerlab kind the scrapli platform, SSH options, interface
  names and how to commit, abort and save
- `select_lab()`: the start of every script. Reads the lab in the current directory, asks
  which nodes to include and what to do with unsupported ones, see "Node selection"
- `run_containerlab_inspect()`, `lab_directory()`, `load_credentials()`,
  `load_topology()`: the parts of the lab, used by `select_lab()`
- `ask_selection()`: ask for some items of a list, by number, range or name
- `device_interface()`: translate `eth1` to the interface name on the device
- `categorize_router()`: router category (crr, ce, c, d, a, s, other) by name
- `connect()`: SSH connection to a node
- `apply_config()`: send commands, commit and save, with error checks
- `loopback_addresses()`: read the addresses of the loopback interface
- `junos_delete_addresses()`: commands that remove existing addresses on Junos
- `show()`: output of a show command, with error checks
- `interface_lines()`: find lines in the interface sections of a CLI configuration
- `read_nodes()`: run a script's read function on all nodes in parallel
- `configure_nodes()`: run a script's command builder on all nodes in parallel

Node selection
--------------
Every script shows the running nodes and asks which ones to include. This allows for
example a lab with several AS: run the scripts once per AS, each time with its nodes.

| Answer        | Included nodes                                        |
|---------------|-------------------------------------------------------|
| (Enter)       | all                                                   |
| `1-4` `1,3,7` | these, by number                                      |
| `XRd1,VRP1`   | these, by name                                        |
| `!5-7`        | all except these. The `!` applies to the whole answer |

If a selected node is not supported by the script, it asks whether to ignore these nodes
or to stop. Nodes that are not included or ignored are never contacted.

Adding a kind
-------------
Add it to `PLATFORMS` here and to the `KINDS` table of each script that shall
support it.

Requirements
------------
- Python 3.8+
- Scrapli (`pip install scrapli scrapli-community`)
- PyYAML (`pip install pyyaml`)
- Containerlab installed and working
"""

import itertools
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import yaml
from scrapli import Scrapli

# `commit` is sent after the configuration commands.
# `abort`  is sent after a rejected command, where leaving the configuration mode
#          with uncommitted changes would ask for confirmation.
# `save`   lists (input, expected prompt) pairs, an empty prompt being the normal
#          CLI prompt, and `saved` is the text that confirms the save. Platforms
#          without `save` persist the configuration with the commit.
# `port`   maps the groups of `port_re`, matched against a container interface
#          name, to the interface name on the device.
# `loopback` is the loopback interface. `show` reads its configuration, and
#          `address_re` finds the addresses in it, on Cisco and Huawei within the
#          section of the interface (`section_re`).
SECTION_RE = r"^interface Loop[Bb]ack0\s*\n((?: .*\n?)*)"

CISCO_IOS = {
    "platform": "cisco_iosxe",
    "port_re": r"eth(\d+)",
    "port": lambda n: f"GigabitEthernet{int(n) + 1}",
    "loopback": "Loopback0",
    "show": "show running-config | section ^interface Loopback0$",
    "section_re": SECTION_RE,
    "address_re": r"^ ip(?:v6)? address (\S+)",
    "commit": [],
    "save": [("write memory", "")],
    "saved": "[OK]",
}

PLATFORMS = {
    "cisco_xrd": {
        "platform": "cisco_iosxr",
        "port_re": r"Gi(\d+)-(\d+)-(\d+)-(\d+)",
        "port": lambda *n: "GigabitEthernet" + "/".join(n),
        "loopback": "Loopback0",
        "show": "show running-config interface Loopback0",
        "section_re": SECTION_RE,
        "address_re": r"^ ipv[46] address (\S+)",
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
        "loopback": "LoopBack0",
        # All interfaces, as VRP reports an error if LoopBack0 does not exist
        "show": "display current-configuration interface",
        "section_re": SECTION_RE,
        "address_re": r"^ ip(?:v6)? address (\S+)",
        "commit": ["commit"],
        "abort": "clear configuration candidate",
        "save": [("save", "[Y/N]"), ("y", "")],
        "saved": "successfully",
    },
    "juniper_vjunosrouter": {
        "platform": "juniper_junos",
        "port_re": r"eth(\d+)",
        "port": lambda n: f"ge-0/0/{int(n) - 1}",
        "loopback": "lo0",
        "show": "show configuration interfaces | display set",
        "address_re": r"^set interfaces lo0 unit 0 family inet6? address (\S+)",
        "commit": ["commit"],
    },
    "nokia_srlinux": {
        "platform": "nokia_srlinux",
        "port_re": r"e(\d+)-(\d+)(?:-(\d+))?",
        "port": lambda *n: "ethernet-" + "/".join(x for x in n if x),
        "loopback": "system0",
        "show": "info flat interface system0",
        "address_re": r"^set / interface system0 subinterface 0 ipv[46] address (\S+)",
        "commit": ["commit stay"],
        "save": [("save startup", "")],
        "saved": "Saved current running configuration",
    },
}

# Errors that scrapli does not flag as failed on its own: "Parsing error:" and
# "Error:" on SR Linux, "error:" on Junos and "% Failed to commit" on IOS-XR
# as well as a second IS-IS process with the same system ID on Cisco IOS
EXTRA_ERRORS = ["error:", "Error:", "Failed to commit", "Duplicate system ID"]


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


def lab_directory(node: dict) -> Path:
    """Return the `clab-<lab>` directory of an inspected node."""
    return Path(node["absLabPath"]).parent / f"clab-{node['lab_name']}"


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


@dataclass
class Lab:
    """
    The lab in the current directory with the selection of the user.

    nodes: {short name: {"name": container name, "kind": kind}}, the nodes to work on
    links: links between two of these nodes, see load_topology()
    border_links: links from one of these nodes to a node that is not included
    all_nodes, all_links: the same for the whole lab, whatever was selected. Use these to
        number something, so that the numbers do not depend on the selection.
    """
    directory: Path
    credentials: dict
    nodes: dict
    links: list
    border_links: list
    all_nodes: dict
    all_links: list


def parse_selection(answer: str, names: list) -> tuple:
    """
    Evaluate an answer like `1-3,XRd1` or `!4` and return (selected names, wrong items).

    A leading `!` selects everything except the listed items.
    """
    exclude = answer.startswith("!")
    listed = set()
    wrong = []
    for item in filter(None, re.split(r"[,\s]+", answer)):
        if exclude:
            item = item.lstrip("!")
        numbers = re.fullmatch(r"([0-9]+)(?:-([0-9]+))?", item)
        # Names first, as they may look like a number or a range
        if item in names:
            listed.add(item)
        elif numbers:
            first, last = int(numbers[1]), int(numbers[2] or numbers[1])
            if 1 <= first <= last <= len(names):
                listed.update(names[first - 1:last])
            else:
                wrong.append(item)
        elif item:
            wrong.append(item)
    if exclude and not listed:
        return [], wrong
    return [name for name in names if (name in listed) != exclude], wrong


def ask_selection(question: str, names: list, default: list = None) -> list:
    """Ask for some of the names. Without a default an answer is needed."""
    while True:
        answer = input(f"{question} (e.g. 1-3,5 or names, !4 for all except 4)"
                       f"{' [default all]' if default else ''}: ").strip()
        if not answer and default:
            return default
        selected, wrong = parse_selection(answer, names)
        if selected and not wrong:
            return selected
        print(f"⚠️ Not in the list: {', '.join(wrong)}" if wrong else "⚠️ Please select something")


def select_nodes(nodes: dict, kinds) -> dict:
    """
    Ask which nodes to include and return the supported ones of them.

    Exits if the user does not want to ignore unsupported nodes, or if no node is left.
    """
    print("🖥️ Nodes in this lab:")
    for number, (name, node) in enumerate(nodes.items(), 1):
        note = "" if node["kind"] in kinds else ", not supported by this script"
        print(f"  {number}) {name} ({node['kind']}{note})")
    names = ask_selection("Which nodes shall be included?", list(nodes), list(nodes))

    supported = {name: nodes[name] for name in names if nodes[name]["kind"] in kinds}
    unsupported = [name for name in names if name not in supported]
    if not supported:
        sys.exit("❌ None of these nodes is supported by this script, nothing was changed.")
    if unsupported:
        print(f"\n⚠️ Not supported by this script: {', '.join(unsupported)}")
        answer = input("Ignore these nodes and continue with the others? (y/N): ")
        if answer.strip().lower() != "y":
            sys.exit("Stopped by user, nothing was changed.")
    print(f"➡️ Working on {len(supported)} of {len(nodes)} nodes: {', '.join(supported)}\n")
    return supported


def select_lab(kinds) -> Lab:
    """
    Read the lab in the current directory and ask which nodes to include.

    kinds: the Containerlab kinds that the script supports
    """
    inspected = run_containerlab_inspect()
    directory = lab_directory(inspected[0])
    running = {node["name"] for node in inspected if node["state"] == "running"}
    all_nodes, all_links = load_topology(directory, running)
    if not all_nodes:
        sys.exit("❌ No running nodes found")
    nodes = select_nodes(all_nodes, kinds)

    # Number of ends on the selected nodes -> links
    by_ends = {0: [], 1: [], 2: []}
    for link in all_links:
        by_ends[sum(node in nodes for node, _ in link)].append(link)
    return Lab(
        directory=directory,
        credentials=load_credentials(directory),
        nodes=nodes,
        links=by_ends[2],
        border_links=by_ends[1],
        all_nodes=all_nodes,
        all_links=all_links,
    )


def link_name(nodes: dict, link: tuple) -> str:
    """Return `<node> <interface> ↔ <node> <interface>` with the interface names of the devices."""
    return " ↔ ".join(
        f"{node} {device_interface(nodes[node]['kind'], iface)}" for node, iface in link
    )


def device_interface(kind: str, interface: str) -> str:
    """Translate a container interface name (eth1, e1-1, ...) to the name on the device."""
    if kind not in PLATFORMS:
        return interface
    match = re.fullmatch(PLATFORMS[kind]["port_re"], interface)
    if not match:
        sys.exit(f"❌ Unexpected interface name '{interface}' on a {kind} node")
    return PLATFORMS[kind]["port"](*match.groups())


def categorize_router(name: str) -> str:
    """Return pool key for the short router name."""
    # crr and ce before c, which matches them as well
    for prefix in ("crr", "ce", "c", "d", "a", "s"):
        if name.startswith(prefix):
            return prefix
    return "other"


def connect(host: str, kind: str, credentials: dict) -> Scrapli:
    """Return a scrapli connection to a node, to be used in a `with` statement."""
    if kind not in credentials:
        raise RuntimeError("no credentials in ansible-inventory.yml")
    username, password = credentials[kind]
    spec = PLATFORMS[kind]
    options = {}
    if "ssh_options" in spec:
        options["transport_options"] = {"open_cmd": spec["ssh_options"]}
    return Scrapli(
        host=host,
        auth_username=username,
        auth_password=password,
        platform=spec["platform"],
        auth_strict_key=False,
        timeout_ops=60,  # commits can take a while
        **options,
    )


def show(conn, command: str) -> str:
    """Return the output of a show command, raise RuntimeError if it is rejected."""
    response = conn.send_command(
        command, failed_when_contains=conn.failed_when_contains + EXTRA_ERRORS
    )
    if response.failed:
        raise RuntimeError(f"'{command}' failed: {response.result.strip()}")
    return response.result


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


def send_config(conn, commands: list) -> list:
    """
    Send config commands, stop at the first rejected one and return the responses.

    A command that asks for confirmation is a tuple (command, expected prompt, answer).
    """
    failed_when = conn.failed_when_contains + EXTRA_ERRORS
    responses = []
    for interactive, group in itertools.groupby(commands, lambda cmd: isinstance(cmd, tuple)):
        if interactive:
            for command, prompt, answer in group:
                responses.append(conn.send_interactive(
                    [(command, prompt), (answer, "")],
                    privilege_level="configuration",
                    failed_when_contains=failed_when,
                ))
                if responses[-1].failed:
                    return responses
        else:
            responses += conn.send_configs(
                list(group), stop_on_failed=True, failed_when_contains=failed_when
            )
            if responses[-1].failed:
                return responses
    return responses


def apply_config(conn, kind: str, commands: list):
    """
    Send config commands, commit and save. See send_config() for the commands.

    Stops at the first rejected command, before the commit, and raises RuntimeError.
    """
    spec = PLATFORMS[kind]
    for response in send_config(conn, commands + spec["commit"]):
        if response.failed:
            if "abort" in spec:
                conn.send_config(spec["abort"])
            raise RuntimeError(f"'{response.channel_input}' failed: {response.result.strip()}")

    if "save" in spec:
        result = conn.send_interactive(spec["save"]).result
        if spec["saved"] not in result:
            raise RuntimeError(f"configured, but saving failed: {result.strip()}")


def loopback_addresses(conn, kind: str) -> list:
    """Return the addresses that are configured on the loopback, without prefix length."""
    spec = PLATFORMS[kind]
    config = show(conn, spec["show"])
    if "section_re" in spec:
        section = re.search(spec["section_re"], config, re.MULTILINE)
        config = section.group(1) if section else ""
    found = re.findall(spec["address_re"], config, re.MULTILINE)
    return list(dict.fromkeys(address.split("/")[0].lower() for address in found))


def junos_delete_addresses(conn, ifaces: list) -> list:
    """Return the commands that delete the existing unit 0 addresses of the interfaces."""
    output = conn.send_command("show configuration interfaces | display set").result
    found = re.findall(
        r"^set (interfaces (\S+) unit 0 family inet6? address \S+)", output, re.MULTILINE
    )
    # An address with options is listed once per option
    return [f"delete {path}" for path, iface in dict.fromkeys(found) if iface in ifaces]


def read_nodes(nodes: dict, credentials: dict, read) -> dict:
    """
    Read something from all nodes in parallel.

    nodes: {key: {"name": container name, "kind": kind, ...}, ...}
    read: function (conn, node) that returns the result

    Returns {key: result}. A node that fails is reported and has the result None.
    """
    def run(node: dict):
        try:
            with connect(node["name"], node["kind"], credentials) as conn:
                return read(conn, node)
        except Exception as e:  # one broken node must not stop the others
            print(f"❌ {node['name']} ({node['kind']}): {e}")
            return None

    with ThreadPoolExecutor(max_workers=10) as pool:
        return dict(zip(nodes, pool.map(run, nodes.values())))


def configure_nodes(nodes: list, credentials: dict, build):
    """
    Configure nodes in parallel and print one result line per node.

    nodes: [{"name": container name, "kind": kind, ...}, ...]
    build: function (conn, node) that returns (config commands, summary for the output).
           Without commands the node is left unchanged.

    A node that fails does not stop the others, but the script then exits with code 1.
    """
    def run(node: dict) -> bool:
        name, kind = node["name"], node["kind"]
        try:
            with connect(name, kind, credentials) as conn:
                commands, summary = build(conn, node)
                if commands:
                    apply_config(conn, kind, commands)
        except Exception as e:  # one broken node must not stop the others
            print(f"❌ {name} ({kind}): {e}")
            return False
        saved = ", config saved" if commands and "save" in PLATFORMS[kind] else ""
        print(f"✅ {name} ({kind}): {summary}{saved}")
        return True

    print(f"📡 Configuring {len(nodes)} nodes...")
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(run, nodes))
    if not all(results):
        sys.exit(1)

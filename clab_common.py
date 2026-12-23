"""
clab_common.py
========================

Shared code of the clab-tools scripts. This is a module, not a script; it has to
be in the same directory as the scripts that import it.

What it provides
----------------
- `PLATFORMS`: per Containerlab kind the scrapli platform, SSH options and how
  to commit, abort and save
- `run_containerlab_inspect()`, `lab_directory()`, `load_credentials()`,
  `load_short_names()`: read the lab in the current directory
- `connect()`: SSH connection to a node
- `apply_config()`: send commands, commit and save, with error checks
- `junos_delete_addresses()`: commands that remove existing addresses on Junos
- `configure_nodes()`: run a script's command builder on all nodes in parallel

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

import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from scrapli import Scrapli

# `commit` is sent after the configuration commands.
# `abort`  is sent after a rejected command, where leaving the configuration mode
#          with uncommitted changes would ask for confirmation.
# `save`   lists (input, expected prompt) pairs, an empty prompt being the normal
#          CLI prompt, and `saved` is the text that confirms the save. Platforms
#          without `save` persist the configuration with the commit.
CISCO_IOS = {
    "platform": "cisco_iosxe",
    "commit": [],
    "save": [("write memory", "")],
    "saved": "[OK]",
}

PLATFORMS = {
    "cisco_xrd": {"platform": "cisco_iosxr", "commit": ["commit"]},
    "cisco_c8000v": CISCO_IOS,
    "cisco_csr1000v": CISCO_IOS,
    "cisco_vios": {
        **CISCO_IOS,
        # IOS 15.2 only offers SHA-1 algorithms, which OpenSSH disables by default
        "ssh_options": [
            "-o", "KexAlgorithms=+diffie-hellman-group14-sha1",
            "-o", "HostKeyAlgorithms=+ssh-rsa",
        ],
    },
    "huawei_vrp": {
        "platform": "huawei_vrp",
        "commit": ["commit"],
        "abort": "clear configuration candidate",
        "save": [("save", "[Y/N]"), ("y", "")],
        "saved": "successfully",
    },
    "juniper_vjunosrouter": {"platform": "juniper_junos", "commit": ["commit"]},
    "nokia_srlinux": {
        "platform": "nokia_srlinux",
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


def load_short_names(lab_dir: Path) -> dict:
    """Read {container name: node name in the *.clab.yml} from topology-data.json."""
    data = json.loads((lab_dir / "topology-data.json").read_text())
    return {node["longname"]: short for short, node in data["nodes"].items()}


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


def apply_config(conn, kind: str, commands: list):
    """
    Send config commands, commit and save.

    Stops at the first rejected command, before the commit, and raises RuntimeError.
    """
    spec = PLATFORMS[kind]
    responses = conn.send_configs(
        commands + spec["commit"],
        stop_on_failed=True,
        failed_when_contains=conn.failed_when_contains + EXTRA_ERRORS,
    )
    for response in responses:
        if response.failed:
            if "abort" in spec:
                conn.send_config(spec["abort"])
            raise RuntimeError(f"'{response.channel_input}' failed: {response.result.strip()}")

    if "save" in spec:
        result = conn.send_interactive(spec["save"]).result
        if spec["saved"] not in result:
            raise RuntimeError(f"configured, but saving failed: {result.strip()}")


def junos_delete_addresses(conn, ifaces: list) -> list:
    """Return the commands that delete the existing unit 0 addresses of the interfaces."""
    output = conn.send_command("show configuration interfaces | display set").result
    found = re.findall(
        r"^set (interfaces (\S+) unit 0 family inet6? address \S+)", output, re.MULTILINE
    )
    # An address with options is listed once per option
    return [f"delete {path}" for path, iface in dict.fromkeys(found) if iface in ifaces]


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

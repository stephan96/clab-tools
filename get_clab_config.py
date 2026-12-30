#!/usr/bin/env python3
"""
get_clab_config.py
===================

Retrieve and save running configurations from Containerlab network devices
(Huawei VRP and Cisco XRd), and update the lab topology file with startup-config
entries.

Overview
--------
This script automates configuration backup for network labs created with
[Containerlab](https://containerlab.dev/). It performs the following steps:

1. Runs `containerlab inspect` in the current lab directory.
2. Asks which nodes to include. If a selected node is not supported, it asks whether to
   ignore it or to stop. See clab_common.md, "Node selection".
3. Connects via SSH to each device using [Scrapli](https://carlmontanari.github.io/scrapli/),
   executes the appropriate command to retrieve the running configuration, and saves
   it in the correct `config/` directory for each node.
4. Creates a backup of the lab's `.clab.yml` topology file.
5. Inserts a `startup-config` entry for each saved device, pointing to the saved
   configuration file. An existing entry is kept.

Nodes that are not included, ignored or cannot be read keep their old backup and topology
entry, if any. The exit code is 1 if any node failed or if you stop the script, so that
clab_destroy.py asks before it destroys the lab.

Supported Device Types
----------------------
The credentials are read from `clab-<lab>/ansible-inventory.yml`.

- **Huawei VRP**
  - Command: `display current-configuration`
- **Cisco XRd**
  - Command: `show running-config`

Requirements
------------
- Python 3.8+
- [Scrapli](https://pypi.org/project/scrapli/)
- [PyYAML](https://pypi.org/project/PyYAML/)
- Containerlab installed and working
- `clab_common.py` in the same directory
- SSH connectivity to all lab devices (container host must be able to resolve container names)

Usage
-----
From inside your Containerlab lab directory:

    python3 get_clab_config.py

Example:

    cd /home/user/containerlabs/hui-xrd-test-1
    python3 get_clab_config.py

After running, configurations will be saved to:

    clab-<labname>/<node>/config/<node>.cfg

And your `<labname>.clab.yml` will be updated with `startup-config` entries.
A backup of the original `.clab.yml` will be created with the `.bak` extension.

Author
------
Stephan Baenisch <stephan@baenisch.de>
"""

import shutil
import sys
from pathlib import Path

import yaml

from clab_common import read_nodes, select_lab, show

# kind -> command that shows the running configuration
KINDS = {
    "huawei_vrp": "display current-configuration",
    "cisco_xrd": "show running-config",
}


def read_config(conn, node: dict) -> str:
    """Return the running configuration of one node."""
    print(f"📡 Fetching config from {node['name']} ({node['kind']})...")
    return show(conn, KINDS[node["kind"]])


def save_config(lab_dir: Path, name: str, config: str):
    """Write the configuration to `clab-<lab>/<node>/config/<node>.cfg`."""
    cfg_file = lab_dir / name / "config" / f"{name}.cfg"
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_text(config)
    print(f"✅ Saved config to {cfg_file}")


def update_topology_file(lab_dir: Path, names: list):
    """Back up the *.clab.yml and add a `startup-config` for the nodes without one."""
    yml_file = next(lab_dir.parent.glob("*.clab.yml"))
    shutil.copy(yml_file, yml_file.with_name(f"{yml_file.name}.bak"))

    topology = yaml.safe_load(yml_file.read_text())
    for name in names:
        node = topology["topology"]["nodes"][name]
        node.setdefault("startup-config", f"./{lab_dir.name}/{name}/config/{name}.cfg")
    yml_file.write_text(yaml.dump(topology, sort_keys=False))


def main():
    lab = select_lab(KINDS)
    if len(lab.nodes) < len(lab.all_nodes):
        print("⚠️ The configurations of the other nodes are not backed up.")

    configs = read_nodes(lab.nodes, lab.credentials, read_config)
    saved = [name for name, config in configs.items() if config is not None]
    for name in saved:
        save_config(lab.directory, name, configs[name])

    if saved:
        print("📝 Updating topology file...")
        update_topology_file(lab.directory, saved)
        print("✅ Topology file updated and backup created.")
    if len(saved) < len(configs):
        sys.exit(1)


if __name__ == "__main__":
    main()

clab_common.py
========================

Shared code of the clab-tools scripts. This is a module, not a script; it has to
be in the same directory as the scripts that import it.

What it provides
----------------
- `PLATFORMS`: per Containerlab kind the scrapli platform, SSH options, interface
  names and how to commit, abort and save
- `run_containerlab_inspect()`, `lab_directory()`, `load_credentials()`,
  `load_short_names()`, `load_topology()`: read the lab in the current directory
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

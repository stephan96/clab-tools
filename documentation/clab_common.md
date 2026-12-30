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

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

The script asks which nodes to include. If a selected node is of any other kind, it asks
whether to ignore it or to stop. See clab_common.md, "Node selection".

Steps
-----
1. Run `containerlab inspect -f json`
2. Ask which nodes to include
3. Read the credentials from `clab-<lab>/ansible-inventory.yml`
4. For each included node (in parallel):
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

loop-the-loop.py
================

Configure the loopback interface automatically on Containerlab routers.

Overview
--------
This script inspects a running Containerlab lab, connects to all supported nodes,
and configures a loopback interface with unique IPv4 (/32) and IPv6 (/128)
addresses.

Supported kinds
---------------
| Containerlab kind    | Loopback interface                                   |
|----------------------|------------------------------------------------------|
| cisco_xrd            | Loopback0                                            |
| cisco_c8000v         | Loopback0                                            |
| cisco_csr1000v       | Loopback0                                            |
| cisco_vios           | Loopback0                                            |
| huawei_vrp           | LoopBack0                                            |
| juniper_vjunosrouter | lo0, unit 0                                          |
| nokia_srlinux        | system0, subinterface 0, network-instance `default`  |

The script asks which nodes to include. If a selected node is of any other kind, it asks
whether to ignore it or to stop. See clab_common.md, "Node selection".

The addresses are always assigned for all supported nodes of the lab, so they do not depend
on the selection and the script can be run separately for each part of the lab.

Addressing Scheme
-----------------
The category depends on the node name in the *.clab.yml (upper/lower case matters):

- **Core route reflectors (crr\*)** → start at `1.1.1.1`
- **Core routers (c\*, except crr and ce)** → start at `1.1.1.10`
- **Distribution routers (d\*)** → start at `1.1.1.30`
- **Access routers (a\*)** → start at `1.1.1.60`
- **Service routers (s\*)** → start at `1.1.1.90`
- **Customer routers (ce\*)** → start at `1.1.1.120`
- **Other routers (no match)** → start at `1.1.1.150`
- **Fallback mode**: If no categories match at all, addresses are assigned sequentially
  from `1.1.1.1` upward, ignoring categories.

If a category has so many routers that it runs into the range of the next one and
an address would be used twice, the script stops without configuring anything.

Examples
--------
The container name is `clab-<lab>-<node>`. Only the `<node>` part counts, so
`clab-srv6-lab-crr1` is the node `crr1` and matches `crr*`.

A lab `srv6-lab` with matching node names:

| Container name       | Node   | Category      | IPv4        | IPv6        |
|----------------------|--------|---------------|-------------|-------------|
| `clab-srv6-lab-crr1` | `crr1` | `crr*`        | `1.1.1.1`   | `fd00::1`   |
| `clab-srv6-lab-crr2` | `crr2` | `crr*`        | `1.1.1.2`   | `fd00::2`   |
| `clab-srv6-lab-c1`   | `c1`   | `c*`          | `1.1.1.10`  | `fd00::10`  |
| `clab-srv6-lab-c2`   | `c2`   | `c*`          | `1.1.1.11`  | `fd00::11`  |
| `clab-srv6-lab-d1`   | `d1`   | `d*`          | `1.1.1.30`  | `fd00::30`  |
| `clab-srv6-lab-a1`   | `a1`   | `a*`          | `1.1.1.60`  | `fd00::60`  |
| `clab-srv6-lab-s1`   | `s1`   | `s*`          | `1.1.1.90`  | `fd00::90`  |
| `clab-srv6-lab-ce1`  | `ce1`  | `ce*`         | `1.1.1.120` | `fd00::120` |
| `clab-srv6-lab-XRd1` | `XRd1` | other         | `1.1.1.150` | `fd00::150` |

The same lab without any matching node name (fallback mode):

| Container name       | Node   | IPv4      | IPv6      |
|----------------------|--------|-----------|-----------|
| `clab-srv6-lab-VRP1` | `VRP1` | `1.1.1.1` | `fd00::1` |
| `clab-srv6-lab-VRP2` | `VRP2` | `1.1.1.2` | `fd00::2` |
| `clab-srv6-lab-XRd1` | `XRd1` | `1.1.1.3` | `fd00::3` |
| `clab-srv6-lab-XRd2` | `XRd2` | `1.1.1.4` | `fd00::4` |

Only the beginning of the name is compared, so watch out for names like these:

| Node     | Category | Why                                          |
|----------|----------|----------------------------------------------|
| `core1`  | `c*`     | starts with `c`                              |
| `spine1` | `s*`     | starts with `s`, although not a service router |
| `CE1`    | other    | upper case, only `ce` is a customer router   |
| `CRR1`   | other    | upper case, only `crr` is a route reflector  |
| `SRL1`   | other    | upper case, only `s` is a service router     |

IPv6 Addressing
---------------
Each router additionally receives an IPv6 loopback address from the `fd00::/8` space.
The last IPv4 octet is encoded into the IPv6 address, e.g.:

- IPv4: `1.1.1.5` → IPv6: `fd00::5`
- IPv4: `1.1.1.120` → IPv6: `fd00::120`

Usage
-----
From inside your Containerlab lab directory:

    ./loop-the-loop.py

The script will:
1. Run `containerlab inspect -f json`
2. Read the node names and the credentials from the `clab-<lab>` directory
3. Ask which nodes to include
4. Assign the loopback addresses and show those of the included nodes
5. Check these nodes for addresses that are already configured on the loopback
   interface. If there are any, show them and ask before replacing them. With any
   answer but `y` the script stops and changes nothing, on no node
6. Configure these nodes in parallel
7. Commit and/or save the configuration

The save (Cisco IOS/IOS-XE, Huawei VRP, Nokia SR Linux) covers the whole running
configuration, so unsaved changes made by hand are saved as well. Cisco XRd and
Junos persist the configuration with the commit.

A node that fails is reported and does not stop the others. A node that cannot be
checked in step 5 is not configured. The exit code is 1 if any node failed.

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

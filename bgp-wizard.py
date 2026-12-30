#!/usr/bin/env python3
"""
bgp-wizard.py
=============

Configure hierarchical iBGP on the routers of a Containerlab lab.

Overview
--------
- Reads the nodes from Containerlab and their loopback IPv4 addresses from the devices.
  The loopback is the BGP router-id and the source of all sessions.
- Plans iBGP sessions with route reflectors by the role of the routers, or a flat network
  with one route reflector that you select.
- Shows the plan and offers to export the configurations as files.
- Asks for confirmation before anything is changed on the devices.
- Commits and/or saves the configuration.

Supported kinds
---------------
cisco_xrd, cisco_c8000v, huawei_vrp

The script asks which nodes to include. If a selected node is of any other kind, it asks
whether to ignore it or to stop. See clab_common.md, "Node selection".

All sessions are between included nodes. For a lab with several AS run the script once per
AS, each time with the nodes and the number of this AS.

Router roles
------------
The role depends on the beginning of the node name in the *.clab.yml, upper or lower
case. `clab-srv6-lab-crr1` is the node `crr1`.

| Name       | Role                                        | Route reflector for      |
|------------|---------------------------------------------|--------------------------|
| `crr*`     | Core route reflector                        | `ccr*`, `chr*`, `sar*`   |
| `ccr*`     | Core router                                 |                          |
| `chr*`     | Core router with links to the distribution  | `dhr*`, `dsr*`, `ahr*`   |
| `sar*`     | Service router                              |                          |
| `dhr*`     | Distribution router                         |                          |
| `dsr*`     | Distribution router                         |                          |
| `ahr*`     | Access router, aggregates the `asr*`        | `asr*`                   |
| `asr*`     | Access router                               |                          |
| `ce*`      | Customer router                             |                          |
| all others | other                                       |                          |

These roles are more detailed than the categories of loop-the-loop.py and
ospf-wizard.py. Names like `c1` or `d1` have no role here.

Modes
-----
a) Route reflector hierarchy: every router peers with all route reflectors of its role,
   see the table above. The `crr*` have a full mesh. Which routers are directly
   connected does not matter. Routers without a peer, e.g. `ce*`, are skipped. If no
   router has a peer, the flat network is offered.
b) Flat network: one route reflector, all other included routers are its clients, whatever their
   names are. The script shows the routers with their links and asks which one shall be
   the route reflector. There are no sessions between the clients. If there are `ce*`
   routers, the script asks whether to include them.

What is configured
------------------
- `bgp <AS>` with router-id, timers 30/90 and graceful restart, on Cisco IOS-XR also NSR
- Address families of all sessions: IPv4 labeled-unicast (BGP-LU), VPNv4, VPNv6
- The own loopback is announced in BGP-LU
- A group per kind of session, e.g. `CHR-to-CRR`, with password, update source
  and next-hop-self. The latter is not used between the `crr*`, and not by the route
  reflector of the flat network, so that traffic does not take the way through it.
- A description per neighbor: `To <node> with Loopback0 <address>`
- Cisco IOS-XR: the route-policy `RP_BGPLU_Lo0` allocates labels for all loopbacks in
  LOOPBACK0_NET
- Cisco IOS-XE: `send-label` in the address family IPv4 unicast is BGP-LU there. It
  allocates labels for all routes in BGP, not only for LOOPBACK0_NET. `next-hop-self all`
  is used, as `next-hop-self` alone does not change routes that are reflected.
- Huawei VRP: `mpls lsr-id` and `mpls`, which are required for BGP-LU, and
  `undo policy vpn-target` on route reflectors to keep the VPN routes of the clients

The sessions need IP reachability between the loopbacks, see ospf-wizard.py. BGP-LU
also needs a labeled transport between the loopbacks, e.g. LDP, see lllegacy-labler.py.
Without it Huawei VRP receives the BGP-LU routes, but does not use or reflect them.

Defaults
--------
Change these constants in the script if needed:

- DEFAULT_AS = 65000, can also be entered at the start
- BGP_PASSWORD = "hurz123"
- LOOPBACK0_NET = "1.1.1.0/24", as used by loop-the-loop.py

Existing BGP configuration
--------------------------
At the start the script checks whether any included router already has BGP. If so, it lists them
and asks whether to proceed or stop.

The script only adds configuration. Running it again without changes is fine. If the
roles, the mode or the route reflector have changed, stop and remove the old BGP
configuration first with bgp-wiper.py. Otherwise leftovers stay active. A router that has
BGP with another AS than the one entered is reported and not configured.

A node that fails is reported and does not stop the others. A node that cannot be
read is not configured and not used as a peer. The exit code is 1 if any node failed.

Usage
-----
1. Ensure the lab has addresses, loopbacks and OSPF:
   noshutter.py, xnetter.py, loop-the-loop.py, ospf-wizard.py
2. Run the script inside the Containerlab lab directory:

    ./bgp-wizard.py

The exported configurations are in `./bgp-wizard_configs/<node>.cfg`. They contain the
BGP password in clear text.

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
"""

import ipaddress
import re
import sys
from pathlib import Path

from clab_common import (
    configure_nodes,
    device_interface,
    loopback_addresses,
    read_nodes,
    select_lab,
    show,
)

DEFAULT_AS = 65000
BGP_PASSWORD = "hurz123"
LOOPBACK0_NET = "1.1.1.0/24"
EXPORT_DIR = "bgp-wizard_configs"

ROLES = ("crr", "ccr", "chr", "sar", "dhr", "dsr", "ahr", "asr", "ce")

# Route reflector -> clients
CLIENTS = {
    "crr": ("ccr", "chr", "sar"),
    "chr": ("dhr", "dsr", "ahr"),
    "ahr": ("asr",),
}

# (role, role of the peer) -> group
GROUP_OF = {
    ("crr", "crr"): "CRR-to-CRR",
    **{("crr", client): "CRR-to-C-Clients" for client in CLIENTS["crr"]},
    ("ccr", "crr"): "CCR_SAR-to-CRR",
    ("sar", "crr"): "CCR_SAR-to-CRR",
    ("chr", "crr"): "CHR-to-CRR",
    **{("chr", client): "CHR-to-D-Clients" for client in CLIENTS["chr"]},
    ("dhr", "chr"): "DHR_DSR-to-CHR",
    ("dsr", "chr"): "DHR_DSR-to-CHR",
    ("ahr", "chr"): "AHR-to-CHR",
    ("ahr", "asr"): "AHR-to-A-Clients",
    ("asr", "ahr"): "ASR-to-AHR",
}
# Groups of the flat network
FLAT_REFLECTOR = "RR-to-Clients"
FLAT_CLIENT = "Clients-to-RR"

# `clients`: the peers are route reflector clients, `nhself`: next-hop-self
GROUPS = {
    FLAT_REFLECTOR: {
        "description": "Group for downstream peering to all RR Clients",
        "clients": True, "nhself": False,
    },
    FLAT_CLIENT: {
        "description": "Group for upstream peering to the Route-Reflector",
        "clients": False, "nhself": True,
    },
    "CRR-to-CRR": {
        "description": "Group for full mesh peering between all CRR routers",
        "clients": False, "nhself": False,
    },
    "CRR-to-C-Clients": {
        "description": "Group for downstream peering to all RR Clients in Core",
        "clients": True, "nhself": True,
    },
    "CCR_SAR-to-CRR": {
        "description": "Group for upstream peering from CCR and SAR to all CRR Route-Reflectors",
        "clients": False, "nhself": True,
    },
    "CHR-to-D-Clients": {
        "description": "Group for downstream peering to all RR Clients in Distribution",
        "clients": True, "nhself": True,
    },
    "CHR-to-CRR": {
        "description": "Group for upstream peering from CHR to all CRR Route-Reflectors",
        "clients": False, "nhself": True,
    },
    "DHR_DSR-to-CHR": {
        "description": "Group for upstream peering from DHR and DSR to all CHR Route-Reflectors",
        "clients": False, "nhself": True,
    },
    "AHR-to-A-Clients": {
        "description": "Group for downstream peering to all RR Clients in Access",
        "clients": True, "nhself": True,
    },
    "AHR-to-CHR": {
        "description": "Group for upstream peering from AHR to all CHR Route-Reflectors",
        "clients": False, "nhself": True,
    },
    "ASR-to-AHR": {
        "description": "Group for upstream peering from ASR to all AHR Route-Reflectors",
        "clients": False, "nhself": True,
    },
}


# Each function returns the configuration of one router. The indentation is only for
# the export.

def config_iosxr(router: dict) -> list:
    asn, rid = router["asn"], router["rid"]
    lines = [
        "route-policy RP_BGPLU_Lo0",
        f"  if destination in ({LOOPBACK0_NET} ge 32 le 32) then",
        "    pass",
        "  else",
        "    drop",
        "  endif",
        "end-policy",
        f"router bgp {asn}",
        " nsr",
        " timers bgp 30 90",
        f" bgp router-id {rid}",
        " bgp graceful-restart restart-time 120",
        " bgp graceful-restart graceful-reset",
        " bgp graceful-restart stalepath-time 360",
        " bgp graceful-restart",
        " bgp log neighbor changes detail",
        " ibgp policy out enforce-modifications",
        " address-family ipv4 unicast",
        f"  network {rid}/32",
        "  allocate-label route-policy RP_BGPLU_Lo0",
        " address-family vpnv4 unicast",
        "  nexthop trigger-delay critical 0",
        " address-family vpnv6 unicast",
        "  nexthop trigger-delay critical 0",
    ]
    for name in router["groups"]:
        group = GROUPS[name]
        lines += [
            f" neighbor-group {name}",
            f"  remote-as {asn}",
            f"  password clear {BGP_PASSWORD}",
            "  update-source Loopback0",
            f"  description {group['description']}",
        ]
        for family in ("ipv4 labeled-unicast", "vpnv4 unicast", "vpnv6 unicast"):
            lines.append(f"  address-family {family}")
            if group["clients"]:
                if family != "ipv4 labeled-unicast":
                    lines.append("   multipath")
                lines.append("   route-reflector-client")
            if group["nhself"]:
                lines.append("   next-hop-self")
    for peer in router["peers"]:
        lines += [
            f" neighbor {peer['rid']}",
            f"  use neighbor-group {peer['group']}",
            f"  description To {peer['name']} with Loopback0 {peer['rid']}",
        ]
    return lines


def config_iosxe(router: dict) -> list:
    asn, rid = router["asn"], router["rid"]
    lines = [
        f"router bgp {asn}",
        f" bgp router-id {rid}",
        " bgp log-neighbor-changes",
        " bgp graceful-restart restart-time 120",
        " bgp graceful-restart stalepath-time 360",
        " bgp graceful-restart",
        " timers bgp 30 90",
        # Like on IOS-XR, a session only has the address families listed below
        " no bgp default ipv4-unicast",
    ]
    for name in router["groups"]:
        lines += [
            f" neighbor {name} peer-group",
            f" neighbor {name} remote-as {asn}",
            f" neighbor {name} description {GROUPS[name]['description']}",
            f" neighbor {name} password {BGP_PASSWORD}",
            f" neighbor {name} update-source Loopback0",
        ]
    for peer in router["peers"]:
        lines += [
            f" neighbor {peer['rid']} peer-group {peer['group']}",
            f" neighbor {peer['rid']} description To {peer['name']} with Loopback0 {peer['rid']}",
        ]
    for family in ("ipv4", "vpnv4", "vpnv6"):
        lines.append(f" address-family {family}")
        if family == "ipv4":
            lines.append(f"  network {rid} mask 255.255.255.255")
        else:
            lines.append("  bgp nexthop trigger delay 0")
        for name in router["groups"]:
            # IOS-XR sends communities to iBGP peers by default, IOS-XE does not
            lines.append(f"  neighbor {name} send-community both")
            if family == "ipv4":
                lines.append(f"  neighbor {name} send-label")
            if GROUPS[name]["clients"]:
                lines.append(f"  neighbor {name} route-reflector-client")
            if GROUPS[name]["nhself"]:
                # `all` includes reflected routes, like `ibgp policy out
                # enforce-modifications` on IOS-XR
                lines.append(f"  neighbor {name} next-hop-self all")
        # A peer group cannot be activated, only its members
        lines += [f"  neighbor {peer['rid']} activate" for peer in router["peers"]]
        lines.append(" exit-address-family")
    return lines


def config_vrp(router: dict) -> list:
    asn, rid = router["asn"], router["rid"]
    lines = [
        f"mpls lsr-id {rid}",
        "mpls",
        " quit",
        f"bgp {asn}",
        f" router-id {rid}",
        " timer keepalive 30 hold 90",
        " graceful-restart",
        " graceful-restart timer restart 120",
        # Like on Cisco, a session only has the address families listed below
        " undo default ipv4-unicast",
    ]
    for name in router["groups"]:
        lines += [
            f" group {name} internal",
            f" peer {name} description {GROUPS[name]['description']}",
            f" peer {name} connect-interface LoopBack0",
            f" peer {name} password cipher {BGP_PASSWORD}",
        ]
    for peer in router["peers"]:
        lines += [
            f" peer {peer['rid']} as-number {asn}",
            f" peer {peer['rid']} group {peer['group']}",
            f" peer {peer['rid']} description To {peer['name']} with Loopback0 {peer['rid']}",
        ]
    for family in ("ipv4-family labeled-unicast", "ipv4-family vpnv4", "ipv6-family vpnv6"):
        lines.append(f" {family}")
        if family == "ipv4-family labeled-unicast":
            lines.append(f"  network {rid} 255.255.255.255")
        elif any(GROUPS[name]["clients"] for name in router["groups"]):
            lines.append("  undo policy vpn-target")
        for name in router["groups"]:
            lines.append(f"  peer {name} enable")
            if GROUPS[name]["clients"]:
                lines.append(f"  peer {name} reflect-client")
            if GROUPS[name]["nhself"]:
                lines.append(f"  peer {name} next-hop-local")
        # Enables the peer in the family as well. Enabling the group is not enough.
        lines += [f"  peer {peer['rid']} group {peer['group']}" for peer in router["peers"]]
        lines.append("  quit")
    return lines + [" quit"]


# `show` reads the existing BGP configuration, `config` returns the new one.
# `before` and `after` are sent around it: VRP asks for confirmation when a peer is
# added to an address family, except in the machine-to-machine mode.
KINDS = {
    "cisco_xrd": {"show": "show running-config router bgp", "config": config_iosxr},
    "cisco_c8000v": {
        "show": "show running-config | section ^router bgp",
        "config": config_iosxe,
    },
    "huawei_vrp": {
        "show": "display current-configuration configuration bgp",
        "config": config_vrp,
        "before": ["run mmi-mode enable"],
        "after": ["run undo mmi-mode enable"],
    },
}


def router_role(name: str) -> str:
    """Return the role for the short router name."""
    for role in ROLES:
        if name.lower().startswith(role):
            return role
    return "other"


def ask_as() -> int:
    """Ask for the AS number."""
    answer = input(f"Enter BGP AS [default {DEFAULT_AS}]: ").strip() or str(DEFAULT_AS)
    if not re.fullmatch(r"[0-9]+", answer) or not 0 < int(answer) < 2**32 - 1:
        sys.exit(f"❌ '{answer}' is not a valid AS number")
    return int(answer)


def read_router(conn, router: dict) -> dict:
    """Read the loopback IPv4 address and the AS of an existing BGP configuration, if any."""
    addresses = [a for a in loopback_addresses(conn, router["kind"]) if "." in a]
    if not addresses:
        raise RuntimeError("no loopback IPv4 address, run loop-the-loop.py first")
    found = re.search(
        r"^(?:router )?bgp (\d+(?:\.\d+)?)\s*$", show(conn, KINDS[router["kind"]]["show"]),
        re.MULTILINE,
    )
    existing = found.group(1) if found else None
    if existing and "." in existing:  # asdot notation
        high, low = existing.split(".")
        existing = int(high) * 65536 + int(low)
    return {
        "rid": str(ipaddress.IPv4Address(addresses[0])),
        "existing": int(existing) if existing else None,
    }


def session_group(name: str, peer_name: str, routers: dict, reflector: str):
    """Return the group of a session, None for no session. See plan_bgp()."""
    if not reflector:
        return GROUP_OF.get((routers[name]["role"], routers[peer_name]["role"]))
    if name == reflector:
        return FLAT_REFLECTOR
    return FLAT_CLIENT if peer_name == reflector else None


def plan_bgp(routers: dict, reflector: str = None):
    """
    Add `peers` [{"name", "rid", "group"}, ...] and `groups` [name, ...] to the routers.

    reflector: the route reflector of a flat network, None for the hierarchy by role
    """
    for name, router in routers.items():
        router["peers"] = []
        for peer_name, peer in routers.items():
            if peer_name == name:
                continue
            group = session_group(name, peer_name, routers, reflector)
            if group:
                router["peers"].append({"name": peer_name, "rid": peer["rid"], "group": group})
        router["groups"] = list(dict.fromkeys(peer["group"] for peer in router["peers"]))


def print_topology(routers: dict, links: list):
    """Show the numbered routers with their links."""
    print("\n🗺️ Topology:")
    for number, (name, router) in enumerate(routers.items(), 1):
        print(f"{number}) {name} ({router['kind']}) Loopback0={router['rid']}")
        for ends in links:
            for (node, iface), (peer, peer_iface) in (ends, ends[::-1]):
                if node == name and peer in routers:
                    print(f"      {device_interface(router['kind'], iface)} ↔ {peer} "
                          f"{device_interface(routers[peer]['kind'], peer_iface)}")


def ask_reflector(routers: dict) -> str:
    """Ask for the route reflector of the flat network and return its name."""
    names = list(routers)
    while True:
        answer = input(f"\nWhich device shall be the route reflector? (1-{len(names)} or name): ")
        answer = answer.strip()
        if answer in names:
            return answer
        if re.fullmatch(r"[0-9]+", answer) and 1 <= int(answer) <= len(names):
            return names[int(answer) - 1]
        print(f"⚠️ '{answer}' is not in the list")


def check_hierarchy(routers: dict):
    """Warn about routers without a route reflector."""
    present = {router["role"] for router in routers.values()}
    for reflector, clients in CLIENTS.items():
        for name, router in routers.items():
            if router["role"] in clients and reflector not in present:
                print(f"⚠️ {name} has no route reflector, there is no {reflector}* router")


def print_plan(routers: dict):
    """Show the planned sessions of all routers."""
    print("\n🔎 Planned BGP sessions:")
    for name, router in routers.items():
        existing = ", BGP already configured" if router["existing"] else ""
        role = router["role"]
        if FLAT_REFLECTOR in router["groups"]:
            role = "route reflector"
        elif FLAT_CLIENT in router["groups"]:
            role = "client"
        print(f"- {name} ({router['kind']}) role={role} RID={router['rid']} "
              f"AS={router['asn']}{existing}")
        for peer in router["peers"]:
            print(f"   {peer['rid']} ({peer['name']}) → group {peer['group']}")


def export_configs(routers: dict):
    """Write the configurations to EXPORT_DIR."""
    directory = Path(EXPORT_DIR)
    directory.mkdir(exist_ok=True)
    for name, router in routers.items():
        lines = KINDS[router["kind"]]["config"](router)
        (directory / f"{name}.cfg").write_text("\n".join(lines) + "\n")
    print(f"💾 Exported to {directory.resolve()}")


def build_commands(conn, router: dict) -> tuple:
    """Return the commands that configure BGP on one router, and a summary."""
    spec = KINDS[router["kind"]]
    commands = [line.strip() for line in spec["config"](router)]
    commands = spec.get("before", []) + commands + spec.get("after", [])
    return commands, (f"BGP {router['asn']} with {len(router['peers'])} peers configured "
                      f"(RID={router['rid']})")


def confirmed(question: str) -> bool:
    return input(f"{question} (y/N): ").strip().lower() == "y"


def main():
    print("🧙 Welcome to the BGP Wizard")
    print("This tool configures hierarchical iBGP on your Containerlab routers.\n")

    # --- Read the lab ---
    lab = select_lab(KINDS)
    credentials = lab.credentials
    routers = {name: {**node, "role": router_role(name)} for name, node in lab.nodes.items()}

    # --- Read the routers ---
    print(f"🔍 Reading loopbacks and BGP of {len(routers)} routers...")
    results = read_nodes(routers, credentials, read_router)
    failed = [name for name, result in results.items() if not result]
    routers = {name: {**routers[name], **result} for name, result in results.items() if result}
    if not routers:
        sys.exit(1)

    existing = {name: router["existing"] for name, router in routers.items() if router["existing"]}
    if existing:
        print("\n⚠️ BGP is already configured on:")
        for name, asn in existing.items():
            print(f"   {name}: AS {asn}")
        print("The script only adds configuration. If the route reflector, the mode or the "
              "roles have\nchanged, stop and remove the old BGP configuration first with "
              "bgp-wiper.py.")
        if not confirmed("Proceed anyway?"):
            print("Stopped by user, nothing was changed.")
            return

    # --- Ask for mode and AS ---
    print("\nSelect BGP mode:")
    print("  a) Route reflector hierarchy by router names (the flat network is offered if "
          "no name matches)")
    print("  b) Flat network with one route reflector, which you select")
    flat = input("Choose mode (a/b): ").strip().lower() == "b"

    if not flat:
        roles = [router["role"] for router in routers.values()]
        if not any((a, b) in GROUP_OF for i, a in enumerate(roles) for b in roles[i + 1:]):
            if not confirmed("⚠️ No route reflector hierarchy found in the router names. "
                             "Configure a flat network with one route reflector?"):
                print("Aborted by user, nothing was changed.")
                return
            flat = True
    if flat and any(router["role"] == "ce" for router in routers.values()):
        if not confirmed("Include the customer routers (ce*)?"):
            routers = {name: r for name, r in routers.items() if r["role"] != "ce"}
    asn = ask_as()
    for name, router in list(routers.items()):
        router["asn"] = asn
        if router["existing"] not in (None, asn):
            print(f"❌ {name} ({router['kind']}): BGP is already configured with "
                  f"AS {router['existing']}, remove it first with bgp-wiper.py")
            failed.append(name)
            del routers[name]

    # --- Plan ---
    reflector = None
    if flat and len(routers) > 1:
        print_topology(routers, lab.links)
        reflector = ask_reflector(routers)
    plan_bgp(routers, reflector)
    if not flat:
        check_hierarchy(routers)
    for name in [name for name, router in routers.items() if not router["peers"]]:
        print(f"🚫 Skipping {name} (role {routers[name]['role']}, no BGP peers)")
        del routers[name]
    if not routers:
        print("⚠️ No routers to configure")
        sys.exit(1 if failed else 0)
    print_plan(routers)
    if len({router["rid"] for router in routers.values()}) != len(routers):
        sys.exit("❌ Duplicate router IDs, nothing was changed. Run loop-the-loop.py first.")
    for name, router in routers.items():
        if ipaddress.ip_address(router["rid"]) not in ipaddress.ip_network(LOOPBACK0_NET):
            print(f"⚠️ {name}: {router['rid']} is not in LOOPBACK0_NET {LOOPBACK0_NET}, "
                  "Cisco IOS-XR routers allocate no label for it")
    for name in failed:
        print(f"⏭️ {name} will not be configured, see above")

    # --- Export and apply ---
    if confirmed(f"\nExport the configurations to ./{EXPORT_DIR}?"):
        export_configs(routers)
    if not confirmed("\nProceed to push these configs to devices?"):
        print("Aborted by user, nothing was changed on the devices.")
        return
    configure_nodes(list(routers.values()), credentials, build_commands)
    if failed:
        sys.exit(1)
    print("\n✅ Done.")


if __name__ == "__main__":
    main()

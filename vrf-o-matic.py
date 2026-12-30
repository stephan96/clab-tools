#!/usr/bin/env python3
"""
vrf-o-matic.py
==============

Add a L3VPN (VPNv4, VPNv6 or both) to the routers of a Containerlab lab, or remove it.

Overview
--------
- Reads BGP, loopbacks and existing VPNs from the devices.
- If there are VPNs, asks whether to add another one or to remove some.
- Add: asks for the address families, the VPN ID, the name and the routers. Creates the
  VRF / VPN instance and a loopback in it on every selected router, and redistributes the
  connected networks of the VPN into BGP.
- Remove: asks for the VPNs and the routers, and removes all of this again.
- Shows the plan and asks for confirmation before anything is changed.
- Commits and/or saves the configuration.

Supported kinds
---------------
cisco_xrd, cisco_c8000v, huawei_vrp

The script asks which nodes to include. If a selected node is of any other kind, it asks
whether to ignore it or to stop. See clab_common.md, "Node selection".

Only the included nodes are read and offered in the questions below.

Adding a VPN
------------
1. Address families: IPv4 (VPNv4), IPv6 (VPNv6) or both
2. VPN ID, 1-255. The default is the lowest one that is free on all included routers. Everything
   else is derived from it, see below.
3. VPN name, `VPN<ID>` by default
4. Routers, by number or name and separated by commas. All by default.

Numbering
---------
| Item                | Value                                    | VPN 1 on 1.1.1.3 |
|---------------------|------------------------------------------|------------------|
| Loopback            | `Loopback<100 + ID>`                     | `Loopback101`    |
| IPv4 address        | `172.16.<ID>.<last octet of Loopback0>`  | `172.16.1.3/32`  |
| IPv6 address        | `fd00:<ID>::<last octet of Loopback0>`   | `fd00:1::3/128`  |
| Route distinguisher | `<Loopback0>:<ID>`                       | `1.1.1.3:1`      |
| Route target        | `<AS>:<ID>`, import and export           | `65000:1`        |

What is configured
------------------
- Cisco IOS-XR: `vrf`, the loopback in it, and in `router bgp` the VRF with
  `redistribute connected`
- Cisco IOS-XE: `vrf definition`, the loopback in it, and in `router bgp` the address
  families of the VRF with `redistribute connected`
- Huawei VRP: `ip vpn-instance`, the loopback in it, and in `bgp` the VPN instance with
  `import-route direct`

Running it again with the same answers is fine, also to add the second address family or
more routers to a VPN. The script stops before anything is changed if the loopback is
already used for something else, or if the VPN exists with another route distinguisher.
A router without BGP is reported and not available for a new VPN.

Removing VPNs
-------------
Offered are all VPNs with a loopback from `Loopback101` to `Loopback355` in them, no
matter how they were created. For each selected VPN and router the script removes

- the VPN in BGP, with everything in it, e.g. neighbors to customer routers
- the loopback
- the VRF / VPN instance

This also works after bgp-wiper.py, which only removes the first of these. The script
stops before anything is changed if a selected VPN has other interfaces, as they would
lose their addresses. Remove the VPN from these interfaces first.

A node that fails is reported and does not stop the others. The exit code is 1 if any
node failed.

Usage
-----
1. Ensure the lab has addresses, loopbacks, OSPF, LDP and BGP:
   noshutter.py, xnetter.py, loop-the-loop.py, ospf-wizard.py, lllegacy-labler.py,
   bgp-wizard.py
2. Run the script inside the Containerlab lab directory:

    ./vrf-o-matic.py

The VPN traffic needs a labeled transport between the routers. The script warns if a
router has no LDP.

Check the VPN with a ping from one loopback to another:

- Cisco IOS-XR: `ping vrf VPN1 172.16.1.1 source Loopback101`,
  `ping vrf VPN1 fd00:1::1 source Loopback101`
- Cisco IOS-XE: `ping vrf VPN1 172.16.1.1 source Loopback101`,
  `ping vrf VPN1 ipv6 fd00:1::1 source Loopback101`
- Huawei VRP: `ping -vpn-instance VPN1 -a 172.16.1.1 172.16.1.3`,
  `ping ipv6 vpn-instance VPN1 -a fd00:1::1 fd00:1::3`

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

from clab_common import (
    ask_selection,
    configure_nodes,
    loopback_addresses,
    read_nodes,
    select_lab,
    show,
)

LOOPBACK_BASE = 100
IPV4 = "172.16.{id}.{host}"
IPV6 = "fd00:{id}::{host}"

FAMILIES = {"1": ("ipv4",), "2": ("ipv6",), "3": ("ipv4", "ipv6")}
FAMILY_NAMES = {"ipv4": "VPNv4", "ipv6": "VPNv6"}


# How to read and configure each platform. The regular expressions are matched per line.
# `bgp`      the BGP process, with the AS
# `vrf`      a VRF, `rd_section` the part of the configuration with its RD
# `binding`  the VRF of an interface
# `bgp_vrf`  a VRF in BGP. `undo` with the matched line removes it.
# `ldp`      LDP is in use
# `global`, `vrf_family`, ...  commands in the order of COMMAND_ORDER, those with
#            `family` in the name are sent per address family
COMMAND_ORDER = (
    "before", "vrf", "vrf_family", "vrf_end", "loopback", "loopback_family", "loopback_end",
    "bgp", "bgp_family", "bgp_end", "after",
)

KINDS = {
    "cisco_xrd": {
        "show": "show running-config",
        "re": {
            "bgp": r"router bgp (\d+(?:\.\d+)?)$",
            "vrf": r"vrf (\S+)$",
            "rd_section": r" vrf (\S+)$",
            "rd": r"  rd (\S+)$",
            "loopback": r"interface Loopback(\d+)$",
            "binding": r" vrf (\S+)$",
            "bgp_vrf": r" vrf (\S+)$",
            "ldp": r"mpls ldp$",
        },
        "commands": {
            "vrf": ["vrf {name}"],
            "vrf_family": [
                "address-family {family} unicast",
                "import route-target {rt}",
                "export route-target {rt}",
            ],
            "vrf_end": ["root"],
            "loopback": ["interface Loopback{loopback}", "description {name}", "vrf {name}"],
            "loopback_family": ["{family} address {address}/{length}"],
            "loopback_end": ["root"],
            "bgp": ["router bgp {asn}", "vrf {name}", "rd {rd}"],
            "bgp_family": ["address-family {family} unicast", "redistribute connected", "exit"],
            "bgp_end": ["root"],
        },
        "undo": "no",
    },
    "cisco_c8000v": {
        "show": "show running-config",
        "re": {
            "bgp": r"router bgp (\d+(?:\.\d+)?)$",
            "vrf": r"vrf definition (\S+)$",
            "rd_section": r"vrf definition (\S+)$",
            "rd": r" rd (\S+)$",
            "loopback": r"interface Loopback(\d+)$",
            "binding": r" vrf forwarding (\S+)$",
            "bgp_vrf": r" address-family ipv[46] (?:unicast )?vrf (\S+)$",
            # There is no section for LDP, it is enabled per interface
            "ldp": r" mpls ip$",
        },
        "commands": {
            "vrf": ["vrf definition {name}", "rd {rd}"],
            "vrf_family": [
                "address-family {family}",
                "route-target export {rt}",
                "route-target import {rt}",
                "exit-address-family",
            ],
            "vrf_end": ["exit"],
            "loopback": [
                "interface Loopback{loopback}",
                "description {name}",
                "vrf forwarding {name}",
            ],
            "loopback_family": {
                "ipv4": ["ip address {address} 255.255.255.255"],
                "ipv6": ["ipv6 address {address}/{length}"],
            },
            "loopback_end": ["exit"],
            "bgp": ["router bgp {asn}"],
            "bgp_family": [
                "address-family {family} vrf {name}",
                "redistribute connected",
                "exit-address-family",
            ],
            "bgp_end": ["exit"],
        },
        "undo": "no",
    },
    "huawei_vrp": {
        "show": "display current-configuration",
        "re": {
            "bgp": r"bgp (\d+(?:\.\d+)?)$",
            "vrf": r"ip vpn-instance (\S+)$",
            "rd_section": r"ip vpn-instance (\S+)$",
            "rd": r"  route-distinguisher (\S+)$",
            "loopback": r"interface LoopBack(\d+)$",
            "binding": r" ip binding vpn-instance (\S+)$",
            "bgp_vrf": r" ipv[46]-family vpn-instance (\S+)$",
            "ldp": r"mpls ldp$",
        },
        "commands": {
            # No questions, e.g. when an interface is bound to a VPN instance
            "before": ["run mmi-mode enable"],
            "vrf": ["ip vpn-instance {name}"],
            "vrf_family": [
                "{family}-family",
                "route-distinguisher {rd}",
                "vpn-target {rt} export-extcommunity",
                "vpn-target {rt} import-extcommunity",
                "quit",
            ],
            "vrf_end": ["quit"],
            "loopback": [
                "interface LoopBack{loopback}",
                "description {name}",
                "ip binding vpn-instance {name}",
            ],
            "loopback_family": {
                "ipv4": ["ip address {address} {length}"],
                "ipv6": ["ipv6 enable", "ipv6 address {address}/{length}"],
            },
            "loopback_end": ["quit"],
            "bgp": ["bgp {asn}"],
            "bgp_family": ["{family}-family vpn-instance {name}", "import-route direct", "quit"],
            "bgp_end": ["quit"],
            "after": ["run undo mmi-mode enable"],
        },
        "undo": "undo",
    },
}


def parse_config(config: str, patterns: dict) -> dict:
    """
    Return what the configuration of a router contains:

    asn: AS of BGP or None
    vrfs: {name: set of route distinguishers}
    bgp_vrfs: {name: [lines that configure the VRF in BGP]}
    loopbacks: {number: VRF or None}
    interfaces: {name of an interface in a VRF: VRF}
    ldp: whether LDP is configured
    """
    found = {
        "asn": None, "vrfs": {}, "bgp_vrfs": {}, "loopbacks": {}, "interfaces": {}, "ldp": False
    }
    section = ""
    vrf = None
    for line in config.splitlines():
        line = line.rstrip()
        if re.match(patterns["ldp"], line):
            found["ldp"] = True
        if line and not line.startswith((" ", "#", "!")):  # a new section
            section = line
            vrf = None
            if match := re.match(patterns["bgp"], line):
                found["asn"] = match.group(1)
            elif match := re.match(patterns["vrf"], line):
                found["vrfs"].setdefault(match.group(1), set())
            elif match := re.match(patterns["loopback"], line):
                found["loopbacks"][int(match.group(1))] = None
        if section.startswith("interface "):
            if match := re.match(patterns["binding"], line):
                found["interfaces"][section.split()[1]] = match.group(1)
                if loopback := re.match(patterns["loopback"], section):
                    found["loopbacks"][int(loopback.group(1))] = match.group(1)
            continue
        if re.match(patterns["bgp"], section) and (match := re.match(patterns["bgp_vrf"], line)):
            found["bgp_vrfs"].setdefault(match.group(1), []).append(line.strip())
        if match := re.match(patterns["rd_section"], line):
            vrf = match.group(1)
        elif vrf and (match := re.match(patterns["rd"], line)):
            found["vrfs"].setdefault(vrf, set()).add(match.group(1))
    return found


def read_router(conn, router: dict) -> dict:
    """Read the loopback IPv4 address (None without one), BGP and the VPNs of one router."""
    spec = KINDS[router["kind"]]
    found = parse_config(show(conn, spec["show"]), spec["re"])
    addresses = [a for a in loopback_addresses(conn, router["kind"]) if "." in a]
    return {**found, "rid": str(ipaddress.IPv4Address(addresses[0])) if addresses else None}


def find_vpns(routers: dict) -> dict:
    """Return {VPN: {router: loopback number}} of the VPNs with a loopback of this script."""
    vpns = {}
    for name, router in routers.items():
        for number, vrf in router["loopbacks"].items():
            if vrf and LOOPBACK_BASE < number <= LOOPBACK_BASE + 255:
                vpns.setdefault(vrf, {})[name] = number
    return vpns


def print_vpns(vpns: dict):
    """Show the numbered existing VPNs."""
    print("\nExisting VPNs:")
    for number, (vpn, loopbacks) in enumerate(vpns.items(), 1):
        numbers = ", ".join(f"Loopback{n}" for n in dict.fromkeys(loopbacks.values()))
        print(f"  {number}) {vpn}: {numbers} on {', '.join(loopbacks)}")


def confirmed(question: str) -> bool:
    """Ask before anything is changed."""
    if input(f"\n{question} (y/N): ").strip().lower() == "y":
        return True
    print("Aborted by user, nothing was changed.")
    return False


def ask_routers(routers: dict, question: str) -> dict:
    """Ask for some of the routers."""
    print("\nRouters:")
    for number, (name, router) in enumerate(routers.items(), 1):
        print(f"  {number}) {name} ({router['kind']}) Loopback0={router['rid']}")
    selected = ask_selection(question, list(routers), list(routers))
    return {name: routers[name] for name in selected}


def ask_families() -> tuple:
    """Ask for the address families of the VPN."""
    print("\nSelect the address families of the VPN:")
    print("  1) IPv4 (VPNv4)")
    print("  2) IPv6 (VPNv6)")
    print("  3) both")
    while True:
        answer = input("Choose (1/2/3) [default 3]: ").strip() or "3"
        if answer in FAMILIES:
            return FAMILIES[answer]
        print(f"⚠️ '{answer}' is not in the list")


def ask_vpn_id(routers: dict) -> int:
    """Ask for the VPN ID, by default the lowest one without a loopback on any router."""
    used = {number for router in routers.values() for number in router["loopbacks"]}
    free = next((i for i in range(1, 256) if LOOPBACK_BASE + i not in used), 1)
    while True:
        answer = input(f"VPN ID (1-255) [default {free}]: ").strip() or str(free)
        if re.fullmatch(r"[0-9]{1,3}", answer) and 1 <= int(answer) <= 255:
            return int(answer)
        print(f"⚠️ '{answer}' is not a number from 1 to 255")


def ask_name(vpn_id: int) -> str:
    """Ask for the name of the VPN."""
    while True:
        answer = input(f"VPN name [default VPN{vpn_id}]: ").strip() or f"VPN{vpn_id}"
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,30}", answer):
            return answer
        print("⚠️ Please use up to 31 letters, digits, '-' or '_', the first one being a "
              "letter or digit")


def plan_vpn(routers: dict, vpn_id: int, name: str, families: tuple):
    """Add `vpn`, the values for the commands, to the routers."""
    for router in routers.values():
        host = router["rid"].split(".")[-1]
        router["vpn"] = {
            "name": name,
            "asn": router["asn"],
            "rd": f"{router['rid']}:{vpn_id}",
            "rt": f"{router['asn']}:{vpn_id}",
            "loopback": LOOPBACK_BASE + vpn_id,
            "addresses": {
                family: (IPV4 if family == "ipv4" else IPV6).format(id=vpn_id, host=host)
                for family in families
            },
        }


def find_conflicts(routers: dict) -> list:
    """Return what prevents the VPN from being configured."""
    conflicts = []
    if len({router["asn"] for router in routers.values()}) > 1:
        ases = ", ".join(f"{name}: {router['asn']}" for name, router in routers.items())
        conflicts.append(f"The routers have different AS numbers ({ases})")
    owners = {}
    for name, router in routers.items():
        vpn = router["vpn"]
        for address in vpn["addresses"].values():
            if address in owners:
                conflicts.append(f"{owners[address]} and {name} would both get {address}, as "
                                 "their Loopback0 addresses have the same last octet")
            owners[address] = name
        number = vpn["loopback"]
        if number in router["loopbacks"] and router["loopbacks"][number] != vpn["name"]:
            owner = router["loopbacks"][number]
            conflicts.append(f"{name}: Loopback{number} is already used "
                             + (f"in the VPN {owner}" if owner else "outside of a VPN"))
        other = router["vrfs"].get(vpn["name"], set()) - {vpn["rd"]}
        if other:
            conflicts.append(f"{name}: {vpn['name']} already exists with the route "
                             f"distinguisher {', '.join(sorted(other))}")
    return conflicts


def print_plan(routers: dict):
    """Show the planned VPN of all routers."""
    vpn = next(iter(routers.values()))["vpn"]
    families = " and ".join(FAMILY_NAMES[family] for family in vpn["addresses"])
    print(f"\n🔎 Planned VPN {vpn['name']} ({families}), route target {vpn['rt']}:")
    for name, router in routers.items():
        vpn = router["vpn"]
        lengths = {"ipv4": 32, "ipv6": 128}
        addresses = " ".join(f"{a}/{lengths[family]}" for family, a in vpn["addresses"].items())
        existing = ", VPN already exists" if vpn["name"] in router["vrfs"] else ""
        print(f"- {name} ({router['kind']}) RD={vpn['rd']} "
              f"Loopback{vpn['loopback']} → {addresses}{existing}")


def build_commands(conn, router: dict) -> tuple:
    """Return the commands that configure the VPN on one router, and a summary."""
    spec = KINDS[router["kind"]]["commands"]
    vpn = router["vpn"]
    commands = []
    for key in COMMAND_ORDER:
        if not key.endswith("_family"):
            commands += [line.format(**vpn) for line in spec.get(key, [])]
            continue
        for family, address in vpn["addresses"].items():
            lines = spec[key][family] if isinstance(spec[key], dict) else spec[key]
            values = {
                **vpn, "family": family, "address": address,
                "length": 32 if family == "ipv4" else 128,
            }
            commands += [line.format(**values) for line in lines]
    addresses = ", ".join(vpn["addresses"].values())
    return commands, f"VPN {vpn['name']} with Loopback{vpn['loopback']} {addresses} configured"


def build_removal(conn, router: dict) -> tuple:
    """Return the commands that remove the VPNs in `remove` {VPN: loopback}, and a summary."""
    spec = KINDS[router["kind"]]
    commands = spec["commands"]
    undo = spec["undo"]
    lines = list(commands.get("before", []))
    for vpn, number in router["remove"].items():
        # Take the commands that create these, without the settings in them
        create = {
            key: commands[key][0].format(name=vpn, loopback=number, asn=router["asn"])
            for key in ("bgp", "loopback", "vrf")
        }
        if vpn in router["bgp_vrfs"]:
            lines += [create["bgp"], *(f"{undo} {line}" for line in router["bgp_vrfs"][vpn]),
                      *commands["bgp_end"]]
        lines += [f"{undo} {create['loopback']}", f"{undo} {create['vrf']}"]
    lines += commands.get("after", [])
    return lines, f"VPN {', '.join(router['remove'])} removed"


def remove_vpns(routers: dict, vpns: dict, credentials: dict) -> bool:
    """Ask for VPNs and routers and remove them. Return False if nothing was done."""
    selected = ask_selection("\nWhich VPNs shall be removed?", list(vpns))
    routers = ask_routers(
        {name: router for name, router in routers.items()
         if any(name in vpns[vpn] for vpn in selected)},
        "Remove from which routers?",
    )
    conflicts = []
    for name, router in routers.items():
        router["remove"] = {vpn: vpns[vpn][name] for vpn in selected if name in vpns[vpn]}
        for interface, vrf in router["interfaces"].items():
            own = f"loopback{router['remove'].get(vrf)}"
            if vrf in router["remove"] and interface.lower() != own:
                conflicts.append(f"{name}: {interface} is also in the VPN {vrf}")
    if conflicts:
        for conflict in conflicts:
            print(f"❌ {conflict}")
        sys.exit("Remove the VPN from these interfaces first. Nothing was changed.")

    print("\n🔎 To be removed:")
    for name, router in routers.items():
        items = ", ".join(f"{vpn} with Loopback{n}" for vpn, n in router["remove"].items())
        print(f"- {name} ({router['kind']}): {items}")
    if not confirmed(f"Remove the VPNs from these {len(routers)} routers?"):
        return False
    configure_nodes(list(routers.values()), credentials, build_removal)
    return True


def add_vpn(routers: dict, credentials: dict) -> bool:
    """Ask for a VPN and add it. Return False if nothing was done."""
    families = ask_families()
    vpn_id = ask_vpn_id(routers)
    name = ask_name(vpn_id)
    routers = ask_routers(routers, "Which routers shall get the VPN?")

    plan_vpn(routers, vpn_id, name, families)
    conflicts = find_conflicts(routers)
    if conflicts:
        for conflict in conflicts:
            print(f"❌ {conflict}")
        sys.exit("Nothing was changed.")
    print_plan(routers)
    without_ldp = [name for name, router in routers.items() if not router["ldp"]]
    if without_ldp:
        print(f"⚠️ No LDP on {', '.join(without_ldp)}. Without a labeled transport the VPN "
              "carries no traffic, see lllegacy-labler.py")
    if not confirmed("Proceed to push these configs to devices?"):
        return False
    configure_nodes(list(routers.values()), credentials, build_commands)
    return True


def main():
    print("🏭 Welcome to the VRF-O-Matic")
    print("This tool adds L3VPNs to your Containerlab routers, or removes them.\n")

    # --- Read the lab ---
    lab = select_lab(KINDS)
    routers, credentials = lab.nodes, lab.credentials

    print(f"🔍 Reading BGP, loopbacks and VPNs of {len(routers)} routers...")
    results = read_nodes(routers, credentials, read_router)
    routers = {name: {**routers[name], **result} for name, result in results.items() if result}
    failed = len(routers) < len(results)
    if not routers:
        sys.exit(1)

    vpns = find_vpns(routers)
    remove = False
    if vpns:
        print_vpns(vpns)
        print("\nWhat do you want to do?")
        print("  a) Add a VPN, or extend an existing one")
        print("  r) Remove VPNs")
        answer = ""
        while answer not in ("a", "r"):
            answer = input("Choose (a/r): ").strip().lower()
        remove = answer == "r"

    if remove:
        done = remove_vpns(routers, vpns, credentials)
    else:
        for name, router in list(routers.items()):
            missing = None
            if not router["asn"]:
                missing = "no BGP, run bgp-wizard.py first"
            elif not router["rid"]:
                missing = "no loopback IPv4 address, run loop-the-loop.py first"
            if missing:
                print(f"❌ {name} ({router['kind']}): {missing}")
                failed = True
                del routers[name]
        if not routers:
            sys.exit(1)
        done = add_vpn(routers, credentials)

    if done and failed:
        sys.exit(1)
    if done:
        print("\n✅ Done.")


if __name__ == "__main__":
    main()

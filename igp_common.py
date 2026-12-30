"""
igp_common.py
=============

Shared code of ospf-wizard.py and isis-wizard.py. This is a module, not a script; it has
to be in the same directory as the scripts that import it.

What it provides
----------------
- `LINK_PROCESS`: which IGP process a link gets, by the router categories at its ends
- `plan_igp()`: processes and interfaces of each router
- `print_plan()`: show the plan
- `build_commands()`: fill in the command templates of a platform for one router
- `run_wizard()`: the whole dialog, from the node selection to the configuration

Command templates
-----------------
`KINDS` of a wizard has these lists of commands per Containerlab kind, all are optional:

| Key              | Sent                                                            |
|------------------|-----------------------------------------------------------------|
| `process`        | for each process                                                |
| `loopback`       | for the lowest process: loopback as passive interface           |
| `more_loopback`  | for all other processes: announce the loopback there as well    |
| `more_link`      | for each link that is not in the lowest process, before `link`  |
| `link`           | for each link                                                   |

`single_process: True` marks platforms that can only run one process. The commands can
contain {pid}, {rid}, {iface} (links only) and the values that the wizard adds.

Requirements
------------
- `clab_common.py` in the same directory, see there
"""

import ipaddress
import sys

from clab_common import (
    PLATFORMS,
    categorize_router,
    configure_nodes,
    device_interface,
    link_name,
    loopback_addresses,
    read_nodes,
    select_lab,
)

# Categories at both ends of a link -> IGP process, in any order
LINK_PROCESS = {
    ("crr", "crr"): 1,
    ("crr", "c"): 1,
    ("crr", "s"): 1,
    ("c", "c"): 1,
    ("c", "s"): 1,
    ("s", "s"): 1,
    ("crr", "d"): 10,
    ("c", "d"): 10,
    ("d", "d"): 10,
    ("d", "a"): 10,
    ("a", "a"): 100,
}


def link_process(category_a: str, category_b: str):
    """Return the process of a link between two categories, None for no IGP."""
    return LINK_PROCESS.get((category_a, category_b)) or LINK_PROCESS.get((category_b, category_a))


def plan_igp(topology: dict, links: list, fallback: bool) -> dict:
    """
    Decide which processes and interfaces each router gets.

    Returns {short name: router}, a router being the node with these additional keys:
    category: router category
    processes: sorted list of processes
    links: [{"iface", "peer", "peer_iface", "pid" (None for no IGP)}, ...]
    """
    routers = {}
    for name, node in topology.items():
        routers[name] = {
            **node, "category": categorize_router(name), "processes": set(), "links": []
        }

    for ends in links:
        names = [node for node, _ in ends]
        ifaces = [device_interface(routers[node]["kind"], interface) for node, interface in ends]
        pid = 1 if fallback else link_process(*(routers[name]["category"] for name in names))
        for local, remote in ((0, 1), (1, 0)):
            router = routers[names[local]]
            router["links"].append({
                "iface": ifaces[local], "peer": names[remote], "peer_iface": ifaces[remote],
                "pid": pid,
            })
            if pid:
                router["processes"].add(pid)

    for router in routers.values():
        router["processes"] = sorted(router["processes"])
    return routers


def read_router_id(conn, router: dict) -> str:
    """Return the loopback IPv4 address of one router."""
    for address in loopback_addresses(conn, router["kind"]):
        if "." in address:
            return str(ipaddress.IPv4Address(address))
    raise RuntimeError("no loopback IPv4 address, run loop-the-loop.py first")


def print_plan(protocol: str, routers: dict, describe):
    """Show the planned processes and interfaces of all routers. See run_wizard()."""
    print(f"\n🔎 Planned {protocol} allocations:")
    for name, router in routers.items():
        processes = ", ".join(map(str, router["processes"]))
        print(f"- {name} ({router['kind']}) category={router['category']} "
              f"RID={router['rid']} → processes {processes}")
        print(f"   {PLATFORMS[router['kind']]['loopback']} → passive, announced in all processes")
        for link in router["links"]:
            pid = link["pid"]
            process = describe(pid) if pid else f"no {protocol}"
            print(f"   {link['iface']} → {process} → {link['peer']} {link['peer_iface']}")


def build_commands(protocol: str, spec: dict, router: dict, values) -> tuple:
    """
    Return the commands that configure the IGP on one router, and a summary.

    spec: command templates of the platform
    values: see run_wizard()
    """
    lowest = router["processes"][0]
    commands = []

    def add(key: str, pid: int, **more):
        fields = {"pid": pid, "rid": router["rid"], **values(router, pid), **more}
        commands.extend(line.format(**fields) for line in spec.get(key, []))

    for pid in router["processes"]:
        add("process", pid)
        add("loopback" if pid == lowest else "more_loopback", pid)
    links = [link for link in router["links"] if link["pid"]]
    for link in links:
        if link["pid"] != lowest:
            add("more_link", link["pid"], iface=link["iface"])
        add("link", link["pid"], iface=link["iface"])

    processes = ", ".join(map(str, router["processes"]))
    return commands, f"{protocol} {processes} on {len(links)} links configured (RID={router['rid']})"


def run_wizard(protocol: str, kinds: dict, values, describe, area: str):
    """
    Ask for nodes and mode, show the plan and configure the IGP after a confirmation.

    protocol: name for the output, e.g. "OSPF"
    kinds: {Containerlab kind: command templates}, see the top of this file
    values: function (router, process) that returns more values for the templates
    describe: function (process) that returns a text like "OSPF 1 area 0.0.0.0"
    area: text about the area for the description of mode b
    """
    # --- Read the lab ---
    lab = select_lab(kinds)
    topology, credentials = lab.nodes, lab.credentials

    # --- Ask upfront which mode to run ---
    print(f"Select {protocol} configuration mode:")
    print("  a) Rule-based allocation (with automatic fallback if no known categories are found)")
    print(f"  b) Full fallback (all included routers {protocol} 1, {area})")
    fallback = input("Choose mode (a/b): ").strip().lower() == "b"

    if not fallback and all(categorize_router(name) == "other" for name in topology):
        answer = input(f"⚠️ No known router categories found. Configure {describe(1)} "
                       "on all included routers and the links between them? (y/N): ")
        if answer.strip().lower() != "y":
            print("Aborted by user, nothing was changed.")
            return
        fallback = True

    # --- Plan ---
    routers = plan_igp(topology, lab.links, fallback)
    for name in [name for name, router in routers.items() if not router["processes"]]:
        print(f"🚫 Skipping {name} (category {routers[name]['category']}, no {protocol} links)")
        del routers[name]
    failed = []
    for name, router in routers.items():
        if len(router["processes"]) > 1 and kinds[router["kind"]].get("single_process"):
            print(f"❌ {name} ({router['kind']}) needs the {protocol} processes "
                  f"{', '.join(map(str, router['processes']))}, but supports only one")
            failed.append(name)
    for name in failed:
        del routers[name]
    if not routers:
        print("⚠️ No routers to configure")
        sys.exit(1 if failed else 0)

    print(f"\n🔍 Reading the loopbacks of {len(routers)} routers...")
    router_ids = read_nodes(routers, credentials, read_router_id)
    for name, rid in router_ids.items():
        if rid:
            routers[name]["rid"] = rid
        else:
            failed.append(name)
            del routers[name]
    if not routers:
        sys.exit(1)
    if len({router["rid"] for router in routers.values()}) != len(routers):
        print_plan(protocol, routers, describe)
        sys.exit("❌ Duplicate router IDs, nothing was changed. Run loop-the-loop.py first.")
    print_plan(protocol, routers, describe)
    if lab.border_links:
        print(f"\n🚧 No {protocol} on the links to nodes that are not included:")
        for link in lab.border_links:
            print(f"   {link_name(lab.all_nodes, link)}")
    for name in failed:
        print(f"⏭️ {name} will not be configured, see above")

    confirm = input("\nProceed to push these configs to devices? (y/N): ")
    if confirm.strip().lower() != "y":
        print("Aborted by user, nothing was changed.")
        return

    # --- Apply configs ---
    configure_nodes(
        list(routers.values()), credentials,
        lambda conn, router: build_commands(protocol, kinds[router["kind"]], router, values),
    )
    if failed:
        sys.exit(1)
    print("\n✅ Done.")

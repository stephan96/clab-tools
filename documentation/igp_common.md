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

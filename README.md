# Documentation Directory

| Documentation | Description | Supported platforms |
|---|---|---|
| [bgp-wiper.md](documentation/bgp-wiper.md) | Remove all BGP configuration | Cisco XRd, C8000v; Huawei VRP |
| [bgp-wizard.md](documentation/bgp-wizard.md) | Configure iBGP with route reflectors (BGP-LU, VPNv4, VPNv6), as a hierarchy or a flat network | Cisco XRd, C8000v; Huawei VRP |
| [clab_common.md](documentation/clab_common.md) | Shared Python module of the scripts, not a script itself | Cisco XRd, C8000v, CSR1000v, vIOS; Huawei VRP; Juniper vJunos-router; Nokia SR Linux |
| [clab_destroy.md](documentation/clab_destroy.md) | Back up the configurations with get_clab_config.py, then destroy the lab | Cisco XRd; Huawei VRP |
| [fortilic.md](documentation/fortilic.md) | Install and check FortiGate-VM licenses | Fortinet FortiGate |
| [get_clab_config.md](documentation/get_clab_config.md) | Save the running configurations and add them as startup-config to the topology file | Cisco XRd; Huawei VRP |
| [get_forti_config.md](documentation/get_forti_config.md) | Save the running configurations via SSH. Better use get_forti_config_tftp.py | Fortinet FortiGate |
| [get_forti_config_tftp.md](documentation/get_forti_config_tftp.md) | Save the running configurations via a local TFTP server | Fortinet FortiGate |
| [igp_common.md](documentation/igp_common.md) | Shared Python module of ospf-wizard.py and isis-wizard.py, not a script itself | Cisco XRd, C8000v, CSR1000v, vIOS; Huawei VRP; Juniper vJunos-router; Nokia SR Linux |
| [isis-wiper.md](documentation/isis-wiper.md) | Remove all IS-IS configuration | Cisco XRd, C8000v, CSR1000v, vIOS; Huawei VRP; Juniper vJunos-router; Nokia SR Linux |
| [isis-wizard.md](documentation/isis-wizard.md) | Configure IS-IS (IPv4, Level 2 only) by router names, or one process on all links | Cisco XRd, C8000v, CSR1000v, vIOS; Huawei VRP; Juniper vJunos-router; Nokia SR Linux |
| [lllegacy-labler.md](documentation/lllegacy-labler.md) | Configure MPLS with LDP on all links that run OSPF or IS-IS | Cisco XRd, C8000v, CSR1000v, vIOS; Huawei VRP; Juniper vJunos-router |
| [loop-the-loop.md](documentation/loop-the-loop.md) | Configure IPv4 and IPv6 loopback addresses | Cisco XRd, C8000v, CSR1000v, vIOS; Huawei VRP; Juniper vJunos-router; Nokia SR Linux |
| [noshutter.md](documentation/noshutter.md) | Enable all interfaces and LLDP, except LLDP on the management port | Cisco XRd, C8000v, CSR1000v, vIOS; Huawei VRP; Juniper vJunos-router; Nokia SR Linux |
| [ospf-wiper.md](documentation/ospf-wiper.md) | Remove all OSPF configuration | Cisco XRd, C8000v, CSR1000v, vIOS; Huawei VRP; Juniper vJunos-router; Nokia SR Linux |
| [ospf-wizard.md](documentation/ospf-wizard.md) | Configure OSPF by router names, or one process on all links | Cisco XRd, C8000v, CSR1000v, vIOS; Huawei VRP; Juniper vJunos-router; Nokia SR Linux |
| [vrf-o-matic.md](documentation/vrf-o-matic.md) | Add or remove a L3VPN (VPNv4, VPNv6 or both) with a loopback in it | Cisco XRd, C8000v; Huawei VRP |
| [xnetter.md](documentation/xnetter.md) | Configure IPv4 and IPv6 addresses and descriptions on all links | Cisco XRd, C8000v, CSR1000v, vIOS; Huawei VRP; Juniper vJunos-router; Nokia SR Linux |
| [xrd-host-sysctl.md](documentation/xrd-host-sysctl.md) | Kernel settings of the container host for labs with many XRd nodes | Linux host with Cisco XRd |

# Node selection

All scripts except those for Fortinet start with the list of nodes and ask which ones to include. This way a lab can have several AS: configure IGP, LDP and BGP on the nodes 1-4 first, then run the scripts again for the nodes 5-7. OSPF, IS-IS and LDP are only enabled on links between included nodes. See [clab_common.md](documentation/clab_common.md) for the possible answers.

# License

[MIT](LICENSE)

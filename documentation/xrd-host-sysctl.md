# sysctl/99-inotify-containerlab.conf

Host kernel settings for running many Cisco XRd containers in Containerlab.

## Overview

XRd checks a number of kernel parameters on the container host. With the Linux defaults a
single XRd node may still start, but larger labs run out of inotify instances and watches,
and the default socket buffers are below what XRd expects. This drop-in file raises the
limits once for the whole host, so the labs in this repository start without tuning each
host by hand.

It sets three groups of parameters:

| Group | Parameters | Value |
|---|---|---|
| inotify | `fs.inotify.max_user_instances` | 131072 |
| | `fs.inotify.max_user_watches` | 8388608 |
| | `fs.inotify.max_queued_events` | 65536 |
| Sockets | `net.core.netdev_max_backlog` | 300000 |
| | `net.core.optmem_max`, `net.core.rmem_default`, `net.core.rmem_max`, `net.core.wmem_default`, `net.core.wmem_max` | 67108864 |
| File descriptors | `fs.file-max`, `fs.nr_open` | 4194304 |

The inotify values are sized for 24 and more XRd instances (about 4000 instances and
watches per XRd node).

## Requirements

- Linux container host with root access
- Containerlab with Cisco XRd nodes (`kind: cisco_xrd`)

## Usage

Install the file and load it:

    sudo cp sysctl/99-inotify-containerlab.conf /etc/sysctl.d/
    sudo sysctl --system

Check the result:

    sysctl fs.inotify.max_user_instances fs.inotify.max_user_watches net.core.rmem_max

The settings are applied again on every boot. To remove them, delete the file from
`/etc/sysctl.d/` and reboot.

## Optional: host tuning (`sysctl/90-clab-host-tuning.conf`)

A second, independent file with general memory and I/O settings. XRd does not require
them. They help when the lab host is a VM, for example on Proxmox, or shares its storage
with other workloads. Install it the same way if you want it:

    sudo cp sysctl/90-clab-host-tuning.conf /etc/sysctl.d/
    sudo sysctl --system

| Parameter | Value | Effect |
|---|---|---|
| `vm.dirty_ratio` | 15 | upper limit of dirty page cache before writers are throttled |
| `vm.dirty_background_ratio` | 5 | background write-back starts earlier |
| `vm.swappiness` | 10 | lab processes stay in RAM instead of being swapped out |
| `vm.vfs_cache_pressure` | 50 | directory and inode caches are kept longer |
| `net.core.netdev_budget` | 600 | more packets handled per NAPI poll cycle |

On a Proxmox VM these are set **inside the VM** that runs Containerlab. The values are a
starting point from one lab host, not measured optima.

## Notes

- The file only raises limits; it does not change routing or forwarding behaviour.
- If the host runs inside a VM or an LXC container, the values must be set on the level
  that owns the kernel (the hypervisor host for LXC).

## Author
Marcel Reuter

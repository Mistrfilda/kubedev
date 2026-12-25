# Local cluster settings

Copy this template to `docs/cluster.local.md` and replace the placeholders in the
copy only. Keep passwords, tokens, private keys, push URLs and kubeconfigs elsewhere.
The [cluster overview](cluster.md) describes the shared architecture.

| Setting | Value |
|---|---|
| Node hostname | `<hostname>` |
| Network | `<network manager, connection type, interface and address assignment>` |
| Node address and prefix | `<address>/<prefix length>` |
| `PI_IP` | `<node IPv4 address without prefix>` |
| `PI_USER` | `<SSH username>` |
| SSH command | `ssh <user>@<host>` |
| Checkout on the Pi | `<absolute path on the Pi>` |
| Checkout on the build machine | `<absolute path on the build machine>` |
| `REGISTRY` | `<registry host>:<port>` |
| `TRACKER_HOST` | `<Tracker ingress hostname>` |
| VPS backup downloader | `<absolute path on the Pi>` |

This file is a reference for people and agents. Set the named shell variables in the
session running the example. Use a host and port without a URL scheme for `REGISTRY`.
Replace placeholders in JSON and TOML manually. The scripts and manifests have their
own configuration and do not load this Markdown file.

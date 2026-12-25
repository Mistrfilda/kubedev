# Update MicroK8s

## Update system packages

```shell
sudo apt-get update
sudo apt-get upgrade
```

## Refresh snaps and select a MicroK8s channel

Check the [MicroK8s release notes](https://microk8s.io/docs/release-notes) for the latest version.
Refresh installed snaps with `sudo snap refresh`.

To update MicroK8s, replace `<CURRENT_VERSION>` with the target release series.

```shell
sudo snap refresh microk8s --channel=<CURRENT_VERSION>/stable
```

The following example uses the 1.32 stable channel.

```shell
sudo snap refresh microk8s --channel=1.32/stable
```

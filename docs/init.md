# Original MicroK8s setup on a Raspberry Pi 5

These notes describe the original installation. Check the [cluster overview](cluster.md)
for the current snap channel and enabled add-ons before reusing these examples.
Set the shell variables `PI_USER` and `REGISTRY` manually from your
[local settings](cluster.local.example.md) in each session that uses them.
The Markdown file is for reference only.

## Enable memory cgroups

Open the kernel command line file.

```shell
sudo nano /boot/firmware/cmdline.txt
```

Append these parameters to the existing line.

```text
cgroup_enable=memory cgroup_memory=1
```

## Install MicroK8s

The original installation used the 1.30 channel. Run these commands while signed
in as the account named by `PI_USER` so that `~/.kube` refers to its home directory.

```shell
sudo snap install microk8s --classic --channel=1.30
sudo usermod -a -G microk8s "${PI_USER:?Set PI_USER}"
sudo chown -R "${PI_USER:?Set PI_USER}" ~/.kube
sudo reboot
```

After the Pi restarts, reconnect and enable the add-ons.

```shell
microk8s enable dns dashboard storage
microk8s enable registry prometheus dashboard
microk8s enable traefik
```

## Configure the local registry

Use the registry's `host:port` value without a URL scheme for `REGISTRY`.
Replace every `<REGISTRY>` in the JSON and TOML examples manually.

### Docker on the build machine

Add the local registry to the Docker daemon configuration. In OrbStack, open
**Settings > Docker** and add the following entry.

```json
{
  "insecure-registries": [
    "<REGISTRY>"
  ]
}
```

### MicroK8s on the Raspberry Pi

Create the registry directory and open its configuration file.

```shell
sudo mkdir -p "/var/snap/microk8s/current/args/certs.d/${REGISTRY:?Set REGISTRY}"
sudo touch "/var/snap/microk8s/current/args/certs.d/${REGISTRY:?Set REGISTRY}/hosts.toml"
sudo nano "/var/snap/microk8s/current/args/certs.d/${REGISTRY:?Set REGISTRY}/hosts.toml"
```

Set the contents of `hosts.toml` as follows.

```toml
server = "http://<REGISTRY>"

[host."http://<REGISTRY>"]
capabilities = ["pull", "resolve"]
```

Restart MicroK8s to pick up the configuration.

```shell
microk8s stop
microk8s start
```

## Dashboard

Create a token for the default service account.

```shell
microk8s kubectl create token default
```

From the `services/` directory, apply the dashboard Service.

```shell
microk8s kubectl apply -f dashboard.yaml
```

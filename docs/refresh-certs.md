# Renew MicroK8s certificates

Run the command for the certificate you want to renew on the MicroK8s node.

```shell
sudo microk8s refresh-certs --cert front-proxy-client.crt
sudo microk8s refresh-certs --cert server.crt
```

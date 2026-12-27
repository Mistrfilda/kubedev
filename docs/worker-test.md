# Test a joined worker

Run [worker-test.yml](../ansible/worker-test.yml) from the repository root on the Mac.
Use the [private inventory](ansible.md#inventory-and-ownership) and replace both occurrences
of `pi_b` with the selected worker alias. Leave out `--limit`. The play needs both hosts
and the localhost checks in [worker-verify.yml](../ansible/worker-verify.yml).

```bash
inventory="$HOME/.config/kubedev/inventory.yml"
ansible-playbook -i "$inventory" ansible/worker-test.yml -e pi_worker=pi_b --check
ansible-playbook -i "$inventory" ansible/worker-test.yml -e pi_worker=pi_b -e pi_test_worker=pi_b
```

The preview checks membership, node selectors and image references without creating
resources. The PHP image must match a running, Ready Tracker pod and the current
`default/php-deployment` template under `pi_registry/my-portfolio-tracker-php`.
Wait for a stable Tracker rollout before running the test.

Each authorized run creates a fresh `kubedev-worker-test-*` namespace and three pods.

1. The worker pulls the PHP image with `imagePullPolicy: Always` and runs only a PHP CLI
   exit command. Cached layers can be reused.
2. The worker starts a separate [Gotenberg](../deployment/gotenberg-deployment.yaml)
   pod with temporary storage behind a ClusterIP Service. The test waits for readiness.
3. On the primary, a PHP CLI client checks the Service DNS answer against its ClusterIP,
   calls `/health` by name and converts a tiny local `index.html` to a PDF. It checks
   the PDF signature in memory. The test verifies all three pod placements.

No Tracker entrypoint, credentials, persistent storage, ingress or production Service
is needed by the test pods. Worker NFS access is a separate check.

A successful run reports one change and confirms namespace removal. Cleanup also runs
on test failure. It checks the namespace UID and ownership label and stops on unexpected
workloads. After an interruption or cleanup warning, inspect the reported namespace
on the verified primary and check its UID, labels and contents before any manual cleanup.
A rerun uses a fresh name and leaves earlier namespaces alone.

Run `python3 -B tools/test-worker-smoke.py` for offline simulations with Ansible.
The PHP client simulation runs when the PHP CLI is available.

---
name: tracker-rollout
description: Prepare, review or diagnose My Portfolio Tracker releases across kubedev and the application checkout, including PHP and Nginx tags, CronJobs, queue consumers, migrations and cache handling.
---

# My Portfolio Tracker rollout

Follow [AGENTS.md](../../../AGENTS.md) for scope and validation. Distinguish a routine
release from [first installation](../../../docs/my-portfolio-tracker.md) or
[recovery on a replacement Pi](../../../docs/raspberry-pi-recovery.md).

## Check release inputs

- For a specific release, compare the wrapper's registry, SSH target and remote
  checkout with the [local settings](../../../AGENTS.md#local-settings). Resolve any
  mismatch before publishing or deploying.
- In the optional application checkout, `deploy.sh` advances `deploy-versions.txt`
  before building and pushing the images. Line one is PHP and line two is Nginx.
  If a build fails, check which tags were advanced and published before retrying.
- Compare PHP tags in the [web and init containers](../../../deployment/my-portfolio-tracker-php-deployment.yaml),
  [scheduled jobs](../../../cronjobs/my-portfolio-tracker-cronjobs.yaml) and
  [consumers](../../../cronjobs/my-portfolio-tracker-queues-consumers.yaml).
  [Nginx](../../../deployment/my-portfolio-tracker-nginx-deployment.yaml) has its own tag.
  Without the application checkout, verify internal consistency and report that limit.
- The application's `deploy-update-k8s-versions.sh` walks the supplied directory except
  `.git` and `.idea`, including ignored files. Inspect the full diff. Avoid literal
  Tracker image lines in documentation. The `deploy-local.sh` wrapper also stages a
  fixed path list, commits, pushes and invokes the remote deployment over SSH.

## Review the rollout order

Read [the deploy script](../../../scripts/deploy-my-portfolio-tracker.sh) before use.
It assumes the application namespace is `default` and dependencies already exist.
Services, Ingress and all Tracker volumes except the OAuth PVC have separate setup steps.

1. Verify [all four NFS bindings](../../../docs/pvc-migration.md) and apply the
   OAuth PVC and scheduled CronJobs. Preserve the read-only OAuth mounts and
   non-root init check. Prepare ownership on the server. Keep retired workers
   stopped before migrations.
2. Keep `php-database-migrations` and `php-rabbitmq-queues` suspended as templates.
   The script creates one-off Jobs from them and waits for each in that order.
3. Apply Nginx and PHP, then wait for both rollouts before recreating consumer CronJobs.
4. Clear only application cache DB 0 in [Valkey](../../../docs/valkey.md). DB 1 holds
   sessions. Restarting Valkey would discard both.

## Changing jobs or consumers

Check the schedule, time zone, suspension, retries, overlap policy, user and mounts
for each affected job. Preserve `concurrencyPolicy: Forbid` for long-running consumers.
Keep the `php-` prefix on Tracker CronJobs. MariaDB maintenance uses it to find jobs
to suspend or drain. The one-off release Jobs use a different prefix, so keep releases
and database maintenance separate. Avoid names the deploy script explicitly retires.

Check the queue command against the application when available. The current workers run
`notificationConsumer` and `jobRequestConsumer`. Align additions and removals with
the deploy script's explicit cleanup list, `scripts/consumers-monitoring.sh` and the
corresponding Uptime Kuma monitors. Keep push URLs private.

After an authorized deployment, verify the exact Jobs created by this run, both web
rollouts, consumer schedules and cache step. On interruption, inspect the completed
steps and active Jobs before rerunning any migration or recreating a consumer.

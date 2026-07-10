# GitLab production-incident log candidates

32 of 3000 scanned incident issues contain log-like fenced blocks (same detector family as the wikitech/danluu miners). Sorted: root-cause-section first, then log volume. Verify each is GENUINE incident telemetry with a documented root cause (not config, runbook commands, or the causal diff itself), then create `incident_2XX` entries.

**Verified 2026-07-08 (automated pass by Claude, pending Yash confirm): 14 ACCEPT → incident_222..235, 18 REJECT.**

| # | Score | RC section? | Issue | Verdict |
|---|---|---|---|---|
| 1 | 60 | yes | [2022-01-06: borked systemd on pgbouncer-sidekiq node](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/6137) | **REJECT** — great kernel logs but systemd hang cause never determined |
| 2 | 47 | yes | [2020-07-27: Memory and CPU saturation on Gitaly node file-42](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/2457) | **ACCEPT** → `incident_231` (kern.log OOM-killer lines; git memory saturation) |
| 3 | 35 | yes | [2020-07-03: Triggered #22158: Firing 1 - customers.gitlab.com is not r](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/2366) | **ACCEPT** → `incident_230` (ruby/bootsnap boot traces; bad MR) |
| 4 | 32 | yes | [patroni failover](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/637) | **ACCEPT** → `incident_226` (patroni ERROR logs; unclean failover) |
| 5 | 21 | yes | [2021-08-03: Blackbox probes for https://packages.gitlab.com are failin](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5285) | **REJECT** — probe failures; corrective actions never filled in |
| 6 | 14 | yes | [2021-07-09: Data warehouse replica failed recovery](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5126) | **REJECT** — "we do not have a root cause" (explicit) |
| 7 | 10 | yes | [2021-08-09: Chef client failures have reached critical levels](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5321) | **REJECT** — chef failure; cause never documented |
| 8 | 8 | yes | [Alertmanager Notifications Failing has gone missing](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5315) | **REJECT** — no root cause documented |
| 9 | 8 | yes | [2021-11-05: Gitaly is down on file-51-stor-gprd.c.gitlab-production.in](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5881) | **ACCEPT** → `incident_235` (gitaly JSON logs; GCE host error) |
| 10 | 7 | yes | [2021-08-09: Chef failing to deploy on production for customers.gitlab.](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5322) | **REJECT** — chef failure; cause never documented |
| 11 | 5 | yes | [2021-03-30: Post-deployment migrations in production run into statemen](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/4116) | **ACCEPT** → `incident_234` (deployer fatal output; production migration timeout) |
| 12 | 4 | yes | [2020-08-03: Staging deployment blocked due to PG timeout for post-depl](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/2475) | **ACCEPT** → `incident_232` (deployer fatal output; migration statement timeout, staging) |
| 13 | 4 | yes | [2022-03-10: Prometheus GPRD GKE Missing](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/6559) | **REJECT** — root cause field literally "TBD" |
| 14 | 80 | no | [2019-02-12 Registry nodes drain timeout](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/684) | **ACCEPT** → `incident_227` (ansible drain-timeout output) |
| 15 | 53 | no | [NO DAMAGE TO PRODUCTION - Accidental promotion of Patroni cluster in p](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/594) | **ACCEPT** → `incident_225` (pg_ctl promote output; accidental promotion near-miss) |
| 16 | 36 | no | [Pingdom check check:https://gitlab.com/gitlab-org/gitlab-ce/issues dow](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/541) | **REJECT** — cause hedged ("it appears"); same class as accepted 518 |
| 17 | 34 | no | [2018-07-02 - Azure host update on storage nodes caused an increase of ](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/22) | **ACCEPT** → `incident_222` (hv_utils kernel logs; Azure host maintenance) |
| 18 | 32 | no | [2021-01-26 Puma failing after HUP during deployments](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/3434) | **ACCEPT** → `incident_233` (puma/runit HUP logs; restart-validation flaw) |
| 19 | 31 | no | [2018-08-12: Unable to search production rails with central logging](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/403) | **REJECT** — logging-tooling error, no documented cause |
| 20 | 29 | no | [2018-08-10: gprd: `postgres-02-db-gprd` replication crashed](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/399) | **REJECT** — replication crash; cause only in Slack thread |
| 21 | 13 | no | [Investigate why mongo-replica-02 stopped](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/363) | **REJECT** — investigation issue; conclusion only in Slack link |
| 22 | 11 | no | [2020-03-09 Alertmanager is failing sending notifications](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/1745) | **REJECT** — alertmanager errors shown but cause never documented |
| 23 | 10 | no | [2018-08-14 No automated wal-e database backups in gprd](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/414) | **ACCEPT** → `incident_223` (wal-e backup-list output; silent backup failure) |
| 24 | 9 | no | [Increased rate of 503 errors during takeoff deploy due to gitaly resta](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/555) | **REJECT** — description ends in open questions; cause unresolved |
| 25 | 9 | no | [Gitter incident 2019-3-26](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/747) | **REJECT** — cause documented in a private issue |
| 26 | 7 | no | [Chef client has reached "critical levels" (1) on two nodes.](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/996) | **REJECT** — "[NO ROOT ACCESS - CANNOT CONFIRM CAUSE]" |
| 27 | 7 | no | [2021-09-25: Outbound network connectivity issues on CI runners](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5589) | **REJECT** — connectivity examples only; cause undocumented |
| 28 | 6 | no | [Elasticsearch rivers out of date](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/365) | **REJECT** — no genuine log blocks |
| 29 | 6 | no | [2018-10-15 and 2018-10-17 ~ 5 minute outages for the gitlab pages serv](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/518) | **ACCEPT** (marginal, 6 lines) → `incident_224` (auth.log parallel fleet restart) |
| 30 | 6 | no | [consul: SSL certs expired on Aug 3](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/1037) | **ACCEPT** (marginal, 3 lines) → `incident_228` (consul tls bad-certificate errors) |
| 31 | 6 | no | [2019-09-20 Gitaly server file-09-stor-gprd rebooted due to GCP Host er](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/1174) | **ACCEPT** → `incident_229` (Stackdriver host-error event) |
| 32 | 5 | no | [High rate of 400 errors uploading CI artifacts](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/1944) | **REJECT** — "might be due to" speculation only |

## Captured samples

### 1. 2022-01-06: borked systemd on pgbouncer-sidekiq node (60 log-like lines, 2022-01-06)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/6137

```
Jan  6 12:11:53 pgbouncer-sidekiq-03-db-gprd kernel: [65353563.426543] INFO: task systemd:1 blocked for more than 120 seconds.
Jan  6 12:11:53 pgbouncer-sidekiq-03-db-gprd kernel: [65353563.433244]       Not tainted 4.13.0-1007-gcp #10-Ubuntu
Jan  6 12:11:53 pgbouncer-sidekiq-03-db-gprd kernel: [65353563.438954] "echo 0 > /proc/sys/kernel/hung_task_timeout_secs" disables this message.
Jan  6 12:11:53 pgbouncer-sidekiq-03-db-gprd kernel: [65353563.447186] systemd         D    0     1      0 0x00000000
Jan  6 12:11:53 pgbouncer-sidekiq-03-db-gprd kernel: [65353563.447189] Call Trace:
Jan  6 12:1
```

### 2. 2020-07-27: Memory and CPU saturation on Gitaly node file-42 (47 log-like lines, 2020-07-27)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/2457

```
msmiley@file-42-stor-gprd.c.gitlab-production.internal:~$ sudo cat /tmp/file-42-stor-gprd.20200727.kern.log.gz | grep 'Killed process' | wc -l
224

msmiley@file-42-stor-gprd.c.gitlab-production.internal:~$ sudo cat /var/log/kern.log | grep 'Killed process' | awk '{ print $1, $2, $3, $10 }' | uniq -c
      6 Jul 27 08:24:52 (ruby)
     10 Jul 27 08:24:53 (ruby)
      4 Jul 27 08:24:54 (ruby)
      5 Jul 27 08:24:54 (pre-receive)
      7 Jul 27 08:24:54 (bundle)
      2 Jul 27 08:24:54 (git)
      1 Jul 27 08:24:55 (git)
      1 Jul 27 08:24:55 (bundle)
      8 Jul 27 08:24:55 (git)
     10 Jul 
```

### 3. 2020-07-03: Triggered #22158: Firing 1 - customers.gitlab.com is not responding correctly  (35 log-like lines, 2020-07-03)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/2366

```
Jul 03 02:25:56 customers.gitlab.com ruby[70744]: /home/gitlab-customers/customers-gitlab-com/vendor/bundle/ruby/2.6.0/gems/bootsnap-1.4.5/lib/bootsnap/load_path_cache/core_ext/active_support.rb:60:in `block in load_missing_constant': uninitialized constant Salesforce::RecordNotFound (NameError)
Jul 03 02:25:56 customers.gitlab.com ruby[70744]:         from /home/gitlab-customers/customers-gitlab-com/vendor/bundle/ruby/2.6.0/gems/bootsnap-1.4.5/lib/bootsnap/load_path_cache/core_ext/active_support.rb:16:in `allow_bootsnap_retry'
Jul 03 02:25:56 customers.gitlab.com ruby[70744]:         from /ho
```

### 4. patroni failover (32 log-like lines, 2018-12-30)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/637

```
2018-12-30_13:07:08 patroni-01-db-gprd patroni[43008]:  2018-12-30 13:07:08,631 ERROR: touch_member
2018-12-30_13:07:08 patroni-01-db-gprd patroni[43008]:  Traceback (most recent call last):
2018-12-30_13:07:08 patroni-01-db-gprd patroni[43008]:    File "/opt/patroni/lib/python3.5/site-packages/patroni/dcs/consul.py", line 358, in touch_member
2018-12-30_13:07:08 patroni-01-db-gprd patroni[43008]:      self._client.kv.put(self.member_path, json.dumps(data, separators=(',', ':')), **args)
2018-12-30_13:07:08 patroni-01-db-gprd patroni[43008]:    File "/opt/patroni/lib/python3.5/site-packages/co
```

### 5. 2021-08-03: Blackbox probes for https://packages.gitlab.com are failing. (21 log-like lines, 2021-08-03)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5285

```
Aug  3 19:38:52 pgbouncer-sidekiq-02-db-gprd chef-client[9176]: Ign:17 https://packages.gitlab.com/gitlab/unstable/ubuntu xenial/main amd64 Packages
Aug  3 19:38:52 pgbouncer-sidekiq-02-db-gprd chef-client[9176]: Ign:14 https://packages.gitlab.com/gitlab/unstable/ubuntu xenial/main all Packages
Aug  3 19:38:52 pgbouncer-sidekiq-02-db-gprd chef-client[9176]: Ign:16 https://packages.gitlab.com/gitlab/unstable/ubuntu xenial/main Translation-en
Aug  3 19:38:52 pgbouncer-sidekiq-02-db-gprd chef-client[9176]: Err:17 https://packages.gitlab.com/gitlab/unstable/ubuntu xenial/main amd64 Packages
Aug  3
```

### 6. 2021-07-09: Data warehouse replica failed recovery (14 log-like lines, 2021-07-09)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5126

```
DEBUG:      data.zfs: zpool0/pg_datasets/data12
DEBUG:  snapshot.zfs: zpool0/pg_datasets/data12@datalytics.dailyx
DEBUG:     clone.zfs: zpool0/pg_datasets/data12:datalytics.dailyx
DEBUG:    clone.path: /var/opt/gitlab/postgresql/zlonk/data12:datalytics.dailyx
DEBUG: s.config.file: /var/opt/gitlab/postgresql/opt/zlonk/etc/postgresql/datalytics/postgresql.datalytics.dailyx.conf
DEBUG: t.config.file: /var/opt/gitlab/postgresql/zlonk/data12:datalytics.dailyx/postgresql.datalytics.dailyx.conf
DEBUG:    t.log.file: /var/log/gitlab/postgresql/zlonk/datalytics/dailyx/postgresql.csv
+ TAKEOFF START on 
```

### 7. 2021-08-09: Chef client failures have reached critical levels (10 log-like lines, 2021-08-09)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5321

```
Aug  9 19:46:20 web-pages-04-sv-gprd chef-client[2067]: Recipe: chef-client::systemd_service#033[0m
...
Aug  9 19:46:20 web-pages-04-sv-gprd chef-client[2067]:   * template[/etc/default/chef-client] action create
Aug  9 19:46:20 web-pages-04-sv-gprd chef-client[2067]:     #033[32m- update content in file /etc/default/chef-client from 27f1d4 to 583fc4#033[0m
Aug  9 19:46:20 web-pages-04-sv-gprd chef-client[2067]:     #033[37m--- /etc/default/chef-client#0112018-10-12 16:12:58.613396667 +0000#033[0m
Aug  9 19:46:20 web-pages-04-sv-gprd chef-client[2067]:     #033[37m+++ /etc/default/.chef-chef-c
```

### 8. Alertmanager Notifications Failing has gone missing (8 log-like lines, 2021-08-07)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5315

```

{
insertId: "dz9fkn52n72b4wmw"
jsonPayload: {
attempts: 1
caller: "notify.go:674"
component: "dispatcher"
err: "failed to post message to PagerDuty v1: Post "https://events.pagerduty.com/generic/2010-04-15/create_event.json": EOF"
integration: "pagerduty[0]"
level: "warn"
msg: "Notify attempt failed, will retry later"
receiver: "non_prod_pagerduty"
ts: "2021-08-07T18:40:39.889Z"
}
labels: {
compute.googleapis.com/resource_name: "gke-ops-gitlab-gke-default-20200401-0-b5230ac7-gpmb"
k8s-pod/alertmanager: "gitlab-monitoring-promethe-alertmanager"
k8s-pod/app: "alertmanager"
k8s-pod/controller-re
```

### 9. 2021-11-05: Gitaly is down on file-51-stor-gprd.c.gitlab-production.internal (8 log-like lines, 2021-11-05)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5881

```
{
  "protoPayload": {
    "@type": "type.googleapis.com/google.cloud.audit.AuditLog",
    "status": {
      "message": "Instance terminated by Compute Engine."
    },
    "authenticationInfo": {
      "principalEmail": "system@google.com"
    },
    "serviceName": "compute.googleapis.com",
    "methodName": "compute.instances.hostError",
    "resourceName": "projects/gitlab-production/zones/us-east1-b/instances/file-51-stor-gprd",
    "request": {
      "@type": "type.googleapis.com/compute.instances.hostError"
    }
  },
  "insertId": "-a9fbq1e1qfr8",
  "resource": {
    "type": "gce_instance
```

### 10. 2021-08-09: Chef failing to deploy on production for customers.gitlab.com (7 log-like lines, 2021-08-09)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5322

```
Running handlers:
[2021-08-09T22:10:26+00:00] ERROR: Running exception handlers
Running handlers complete
[2021-08-09T22:10:26+00:00] ERROR: Exception handlers complete
Chef Client failed. 0 resources updated in 07 seconds
[2021-08-09T22:10:26+00:00] FATAL: Stacktrace dumped to /var/chef/cache/chef-stacktrace.out
[2021-08-09T22:10:26+00:00] FATAL: Please provide the contents of the stacktrace.out file if you file a bug report
[2021-08-09T22:10:26+00:00] ERROR: Cookbook 'apt' version '7.4.0' depends on chef version [">= 13.3"], but the running chef version is 12.22.5
[2021-08-09T22:10:26+00:00]
```

### 11. 2021-03-30: Post-deployment migrations in production run into statement timeouts (5 log-like lines, 2021-03-30)
https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/4116

```
fatal: [deploy-cny-01-sv-gprd.c.gitlab-production.internal]: FAILED! => changed=true 
  cmd:
  - /usr/bin/gitlab-rake
  - db:migrate
  delta: '0:00:51.935783'
  end: '2021-03-30 12:16:54.983312'
  msg: non-zero return code
  rc: 1
  start: '2021-03-30 12:16:03.047529'
  stderr: |-
    rake aborted!
    StandardError: An error has occurred, all later migrations canceled:
  
    PG::QueryCanceled: ERROR:  canceling statement due to statement timeout
    /opt/gitlab/embedded/service/gitlab-rails/lib/gitlab/database/partitioning_migration_helpers/backfill_partitioned_table.rb:76:in `copy_between'

```

### 12. 2020-08-03: Staging deployment blocked due to PG timeout for post-deploy migration (4 log-like lines, 2020-08-03)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/2475

```
  cmd:
  - /usr/bin/gitlab-rake
  - db:migrate
  delta: '0:00:29.803537'
  end: '2020-08-03 08:00:15.215165'
  msg: non-zero return code
  rc: 1
  start: '2020-08-03 07:59:45.411628'
  stderr: |-
    rake aborted!
    StandardError: An error has occurred, all later migrations canceled:
  
    PG::QueryCanceled: ERROR:  canceling statement due to statement timeout
    /opt/gitlab/embedded/service/gitlab-rails/db/post_migrate/20200723040950_migrate_incident_issues_to_incident_type.rb:36:in `block in up'
    /opt/gitlab/embedded/service/gitlab-rails/app/models/concerns/each_batch.rb:90:in `block 
```

### 13. 2022-03-10: Prometheus GPRD GKE Missing (4 log-like lines, 2022-03-10)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/6559

```
{
  "insertId": "kvze3wtvezax7xu1",
  "jsonPayload": {
    "err": "iterate on on-disk chunks: out of sequence m-mapped chunk for series ref 697923467",
    "level": "error",
    "ts": "2022-03-10T16:42:12.510Z",
    "msg": "Loading on-disk chunks failed",
    "component": "tsdb",
    "caller": "head.go:491"
  },
  "resource": {
    "type": "k8s_container",
    "labels": {
      "pod_name": "prometheus-gitlab-monitoring-promethe-prometheus-1",
      "cluster_name": "gprd-gitlab-gke",
      "container_name": "prometheus",
      "project_id": "gitlab-production",
      "location": "us-east1",
   
```

### 14. 2019-02-12 Registry nodes drain timeout (80 log-like lines, 2019-02-12)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/684

```
ok: [registry-04-sv-gprd.c.gitlab-production.internal] => (item=haproxy_wait_drain.stderr_lines) => 
  haproxy_wait_drain.stderr_lines:
  - '[INFO] Tue Feb 12 14:59:08 UTC 2019: Running action: wait_until_drained for registry-04-sv-gprd'
  - '[INFO] Tue Feb 12 14:59:08 UTC 2019: Waiting for connection on registry-04-sv-gprd to be drained'
  - '[INFO] Tue Feb 12 14:59:08 UTC 2019: registry-04-sv-gprd not drained, checking 0 / 60'
  - '[INFO] Tue Feb 12 14:59:09 UTC 2019: registry-04-sv-gprd not drained, checking 1 / 60'
  - '[INFO] Tue Feb 12 14:59:09 UTC 2019: registry-04-sv-gprd not drained, 
```

### 15. NO DAMAGE TO PRODUCTION - Accidental promotion of Patroni cluster in production (53 log-like lines, 2018-12-03)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/594

```
In Patroni01 at 10:58 1st of pg_ctl promote: 
$ /usr/lib/postgresql/9.6/bin/pg_ctl -D /var/opt/gitlab/postgresql/data promote
server promoting

Dec  3 10:58:26 patroni-01-db-gprd postgres[43875]: [7-1] 2018-12-03 10:58:26 GMT [43875]: [6-1] LOG:  received promote request
………… 2 files were archived ….. 
Dec  3 10:58:29 patroni-01-db-gprd wal_e.worker.upload INFO     MSG: begin archiving a file#012        DETAIL: Uploading "pg_xlog/0000000600009CC200000082.partial" to "gs://gitlab-gprd-postgres-backup/pitr-wale-v1/wal_005/0000000600009CC200000082.partial.lzo".#012        STRUCTURED: time=2018-12
```

### 16. Pingdom check check:https://gitlab.com/gitlab-org/gitlab-ce/issues down during deploy (36 log-like lines, 2018-10-31)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/541

```
web-cny-02-sv-gprd.c.gitlab-production.internal Oct 31 07:24:10 web-cny-02-sv-gprd sudo:  takeoff : TTY=pts/0 ; PWD=/home/takeoff ; USER=root ; COMMAND=/usr/bin/gitlab-ctl hup unicorn
web-cny-02-sv-gprd.c.gitlab-production.internal Oct 31 07:25:27 web-cny-02-sv-gprd sudo:  takeoff : TTY=pts/0 ; PWD=/home/takeoff ; USER=root ; COMMAND=/usr/bin/gitlab-ctl hup unicorn
web-cny-02-sv-gprd.c.gitlab-production.internal Oct 31 10:39:02 web-cny-02-sv-gprd sudo:     root : TTY=pts/0 ; PWD=/home/takeoff ; USER=root ; COMMAND=/usr/bin/gitlab-ctl hup unicorn
web-01-sv-gprd.c.gitlab-production.internal     
```

### 17. 2018-07-02 - Azure host update on storage nodes caused an increase of errors and impacted  (34 log-like lines, 2018-07-02)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/22

```
[Mon Jul  2 02:15:06 2018] hv_utils: Heartbeat IC version 3.0
[Mon Jul  2 02:15:06 2018] hv_utils: Shutdown IC version 3.0
[Mon Jul  2 02:15:06 2018] hv_utils: VSS IC version 5.0
[Mon Jul  2 02:27:09 2018] hv_balloon: INFO_TYPE_MAX_PAGE_CNT = 14680064
[Mon Jul  2 02:44:01 2018] INFO: rcu_sched detected stalls on CPUs/tasks:
[Mon Jul  2 02:44:01 2018]      1-...: (14732 GPs behind) idle=f6c/0/0 softirq=1603277934/1603277935 fqs=0 
[Mon Jul  2 02:44:01 2018]      3-...: (0 ticks this GP) idle=17c/0/0 softirq=1585541660/1585541660 fqs=0 
[Mon Jul  2 02:44:01 2018]      4-...: (14732 GPs behind) i
```

### 18. 2021-01-26 Puma failing after HUP during deployments (32 log-like lines, 2021-01-26)
https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/3434

```
2021-01-26_16:54:38.72738 Received HUP from runit, sending INT signal to perform graceful restart
2021-01-26_16:54:38.72756 Sending INT signal to Puma 27852...
2021-01-26_16:54:38.72822 Waiting for Puma 27852 to exit (1)...
2021-01-26_16:54:38.74210 Received HUP from runit, sending INT signal to perform graceful restart
2021-01-26_16:54:38.74224 Sending INT signal to Puma 27852...
2021-01-26_16:54:38.74275 Waiting for Puma 27852 to exit (1)...
2021-01-26_16:54:39.72885 Waiting for Puma 27852 to exit (2)...
2021-01-26_16:54:39.74339 Waiting for Puma 27852 to exit (2)...
2021-01-26_16:54:40.7295
```

### 19. 2018-08-12: Unable to search production rails with central logging (31 log-like lines, 2018-08-12)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/403

```
{
    "responses": [
        {
            "_shards": {
                "failed": 5,
                "failures": [
                    {
                        "index": "pubsub-rails-inf-gprd-2018.08.12",
                        "node": "tj32T_7rQWSP2ZBFJ11NGg",
                        "reason": {
                            "caused_by": {
                                "reason": "No field found for [json.current_event_id] in mapping with types []",
                                "type": "illegal_argument_exception"
                            },
                            "lang": "painles
```

### 20. 2018-08-10: gprd: `postgres-02-db-gprd` replication crashed (29 log-like lines, 2018-08-10)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/399

```
2018-08-10_09:18:45.98748 2018-08-10 09:18:45 GMT [55233]: [4-1] LOG:  redo starts at 7C32/872D2B08
2018-08-10_09:18:46.33051 2018-08-10 09:18:46 GMT [55240]: [1-1] FATAL:  the database system is starting up
2018-08-10_09:18:50.52033 2018-08-10 09:18:50 GMT [55233]: [5-1] LOG:  consistent recovery state reached at 7C32/E9FFFFF8
2018-08-10_09:18:50.52044 2018-08-10 09:18:50 GMT [55233]: [6-1] FATAL:  invalid memory alloc request size 1769242624
2018-08-10_09:18:50.52090 2018-08-10 09:18:50 GMT [55231]: [1-1] LOG:  database system is ready to accept read only connections
2018-08-10_09:18:50.6299
```

### 21. Investigate why mongo-replica-02 stopped (13 log-like lines, 2018-07-13)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/363

```
$ mongo mongo-alias-001.prod.gitter:27017
> rs.status()
{
        "set" : "TroupeReplicaSet",
        "date" : ISODate("2018-07-13T17:53:17.975Z"),
        "myState" : 1,
        "term" : NumberLong(-1),
        "heartbeatIntervalMillis" : NumberLong(2000),
        "members" : [
                {
                        "_id" : 2,
                        "name" : "mongo-replica-arbiter:27017",
                        "health" : 1,
                        "state" : 7,
                        "stateStr" : "ARBITER",
                        "uptime" : 6184803,
                        "lastHeartbe
```

### 22. 2020-03-09 Alertmanager is failing sending notifications (11 log-like lines, 2020-03-09)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/1745

```
2020-03-09_23:39:56.56926 level=error ts=2020-03-09T23:39:56.566Z caller=notify.go:372 component=dispatcher msg="Error on notify" err="unexpected status code 500: https://us-central1-gitlab-infra-automation.cloudfunctions.net/alertManagerBridge" context_err="context deadline exceeded"
2020-03-09_23:39:56.57010 level=error ts=2020-03-09T23:39:56.566Z caller=dispatch.go:301 component=dispatcher msg="Notify for alerts failed" num_alerts=1 err="unexpected status code 500: https://us-central1-gitlab-infra-automation.cloudfunctions.net/alertManagerBridge"
2020-03-09_23:39:58.87870 level=error ts=202
```

### 23. 2018-08-14 No automated wal-e database backups in gprd (10 log-like lines, 2018-08-14)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/414

```
root@postgres-03-db-gprd.c.gitlab-production.internal:~# PGHOST=/var/opt/gitlab/postgresql/ PATH=/opt/gitlab/embedded/bin:/opt/gitlab/embedded/sbin:$PATH /usr/bin/envdir /etc/wal-e.d/env /opt/wal-e/bin/wal-e backup-list
wal_e.main   INFO     MSG: starting WAL-E
        DETAIL: The subcommand is "backup-list".
        STRUCTURED: time=2018-08-14T11:55:46.789305-00 pid=44157
name	last_modified	expanded_size_bytes	wal_segment_backup_start	wal_segment_offset_backup_start	wal_segment_backup_stop	wal_segment_offset_backup_stop
base_00000005000079D600000034_00141552	2018-08-03T05:31:11.000Z		00000005
```

### 24. Increased rate of 503 errors during takeoff deploy due to gitaly restarts (9 log-like lines, 2018-11-07)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/555

```
Nov  7 08:43:43 web-15-sv-gprd sudo:  takeoff : TTY=pts/0 ; PWD=/home/takeoff ; USER=root ; COMMAND=/usr/local/bin/ha-ctl -l fe-01-lb-gprd.c.gitlab-production.internal:fe-08-lb-gprd.c.gitlab-production.internal:fe-06-lb-gprd.c.gitlab-production.internal:fe-02-lb-gprd.c.gitlab-production.internal:fe-07-lb-gprd.c.gitlab-production.internal:fe-04-lb-gprd.c.gitlab-production.internal:fe-09-lb-gprd.c.gitlab-production.internal:fe-05-lb-gprd.c.gitlab-production.internal:fe-03-lb-gprd.c.gitlab-production.internal -c sudo gitlab-ctl reconfigure && sudo gitlab-ctl hup unicorn && sleep 3
Nov  7 08:44:22
```

### 25. Gitter incident 2019-3-26 (9 log-like lines, 2019-03-26)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/747

```
$ ssh mongo-replica-01.prod.gitter
$ ssh mongo-replica-02.prod.gitter
$ ssh mongo-replica-03.prod.gitter

$ less +G /var/log/mongodb/mongod.log


# Accces mongo
$ mongo mongo-replica-01.prod.gitter
> use gitter

```

### 26. Chef client has reached "critical levels" (1) on two nodes. (7 log-like lines, 2019-07-25)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/996

```
Running handlers:
[2019-07-25T18:03:02+00:00] ERROR: Running exception handlers
  - PrometheusHandler
Running handlers complete
[2019-07-25T18:03:02+00:00] ERROR: Exception handlers complete
Chef Client failed. 12 resources updated in 47 seconds
[2019-07-25T18:03:02+00:00] FATAL: Stacktrace dumped to /var/chef/cache/chef-stacktrace.out
[2019-07-25T18:03:02+00:00] FATAL: Please provide the contents of the stacktrace.out file if you file a bug report
[2019-07-25T18:03:02+00:00] ERROR: blackbox_module[http_2xx] (gitlab-exporters::blackbox_exporter line 45) had an error: NoMethodError: undefined m
```

### 27. 2021-09-25: Outbound network connectivity issues on CI runners (7 log-like lines, 2021-09-25)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5589

```
Step 2/5 : RUN pip3 install --no-cache-dir klein==20.6.0
 ---> Running in d559292e5e34
Collecting klein==20.6.0
  WARNING: Retrying (Retry(total=4, connect=None, read=None, redirect=None, status=None)) after connection broken by 'ReadTimeoutError("HTTPSConnectionPool(host='files.pythonhosted.org', port=443): Read timed out. (read timeout=15)")': /packages/4b/c6/b8bb2eec20538cfb9221351c3d6d769bf0da5baebf0323334774fe3077a1/klein-20.6.0-py2.py3-none-any.whl
  WARNING: Retrying (Retry(total=3, connect=None, read=None, redirect=None, status=None)) after connection broken by 'ReadTimeoutError("HTTPS
```

### 28. Elasticsearch rivers out of date (6 log-like lines, 2018-04-28)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/365

```
$ ssh deployer@es-01
$ sudo su
$ mkdir -p /home/deployer/delete-me-logs/ && cp /var/log/upstart/elasticsearch.log.1 /home/deployer/delete-me-logs/elasticsearch1-prod.log  && chown deployer /home/deployer/delete-me-logs/elasticsearch1-prod.log
# Locally
$ mkdir -p ~/Downloads/gitter-logs && scp deployer@es-01:/home/deployer/delete-me-logs/elasticsearch1-prod.log ~/Downloads/gitter-logs

```

### 29. 2018-10-15 and 2018-10-17 ~ 5 minute outages for the gitlab pages service (6 log-like lines, 2018-10-17)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/518

```

web-pages-05-sv-gprd.c.gitlab-production.internal Oct 17 10:56:07 web-pages-05-sv-gprd sudo:    honza : TTY=pts/0 ; PWD=/home/honza ; USER=root ; COMMAND=/usr/bin/gitlab-ctl restart
web-pages-03-sv-gprd.c.gitlab-production.internal Oct 17 10:56:07 web-pages-03-sv-gprd sudo:    honza : TTY=pts/0 ; PWD=/home/honza ; USER=root ; COMMAND=/usr/bin/gitlab-ctl restart
web-pages-06-sv-gprd.c.gitlab-production.internal Oct 17 10:56:07 web-pages-06-sv-gprd sudo:    honza : TTY=pts/0 ; PWD=/home/honza ; USER=root ; COMMAND=/usr/bin/gitlab-ctl restart
web-pages-01-sv-gprd.c.gitlab-production.internal Oct
```

### 30. consul: SSL certs expired on Aug 3 (6 log-like lines, 2019-08-07)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/1037

```
# Example for web roles:
knife ssh 'roles:gprd-base-fe-web' "sudo cat /etc/consul/ssl/certs/consul.crt |  openssl x509 -noout -dates"
...
notBefore=Aug  3 06:06:25 2017 GMT
notAfter=Aug  3 06:06:25 2019 GMT
...

```

### 31. 2019-09-20 Gitaly server file-09-stor-gprd rebooted due to GCP Host error (6 log-like lines, 2019-09-20)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/1174

```
 {
   "insertId": "8vq8cpeujtk9",
   "jsonPayload": {
     "info": [
       {
         "code": "STATUS_MESSAGE",
         "detail_message": "Instance terminated by Compute Engine."
       }
     ],
     "version": "1.2",
     "event_timestamp_us": "1568952827795422",
     "actor": {
       "user": "system"
     },
     "resource": {
       "name": "file-09-stor-gprd",
       "type": "instance",
       "zone": "us-east1-c",
       "id": "4098533485691593190"
     },
     "trace_id": "systemevent-1568952827415-592f44bf28b66-df579cb4-1cd3b186",
     "event_type": "GCE_OPERATION_DONE",
     "opera
```

### 32. High rate of 400 errors uploading CI artifacts (5 log-like lines, 2020-04-15)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/1944

```
WARNING: Uploading artifacts to coordinator... failed  id=512037445 responseStatus=400 Bad Request status=400 Bad Request token=BpRp2m-q
WARNING: Retrying...                                context=artifacts-uploader error=invalid argument
WARNING: Uploading artifacts to coordinator... failed  id=512037445 responseStatus=400 Bad Request status=400 Bad Request token=BpRp2m-q
WARNING: Retrying...                                context=artifacts-uploader error=invalid argument
WARNING: Uploading artifacts to coordinator... failed  id=512037445 responseStatus=400 Bad Request status=400 Bad Request 
```


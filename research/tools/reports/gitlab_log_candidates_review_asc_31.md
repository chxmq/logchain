# GitLab production-incident log candidates

6 of 2500 scanned incident issues contain log-like fenced blocks (same detector family as the wikitech/danluu miners). Sorted: root-cause-section first, then log volume. Verify each is GENUINE incident telemetry with a documented root cause (not config, runbook commands, or the causal diff itself), then create `incident_2XX` entries.

| # | Score | RC section? | Issue | Verdict |
|---|---|---|---|---|
| 1 | 12 | yes | [2022-06-24: patroni-ci1-09 node initializing.](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/7322) | **REJECT** — alert-silence noise, not an incident with a cause |
| 2 | 4 | yes | [2022-08-30: Kube Persistent Volume Space Utilization - Prometheus](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/7667) | **REJECT** — root cause field "TBD" |
| 3 | 30 | no | [2023-09-21: gitlab-cny-webservice-api doesn't start](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/16412) | **REJECT** — staging-canary; deeper cause undocumented |
| 4 | 10 | no | [2023-03-07: Patroni Main WALG push not working or delayed](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/8506) | **REJECT** — template boilerplate only |
| 5 | 10 | no | [2023-05-17: Unable to create repo in pre.gitlab.com](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/14397) | **REJECT** — template boilerplate only |
| 6 | 8 | no | [2023-02-14: Unable to connect to rails-ro console via Teleport](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/8395) | **ACCEPT** → `incident_240` (tsh debug logs; Teleport Device-Trust incompatibility) |

## Captured samples

### 1. 2022-06-24: patroni-ci1-09 node initializing. (12 log-like lines, 2022-06-24)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/7322

```
root@patroni-ci1-09-db-gprd.c.gitlab-production.internal:/var/log/gitlab/patroni# systemctl status patroni
● patroni.service - Runners to orchestrate a high-availability PostgreSQL
   Loaded: loaded (/etc/systemd/system/patroni.service; enabled; vendor preset: enabled)
  Drop-In: /etc/systemd/system/patroni.service.d
           └─override.conf
   Active: active (running) since Thu 2022-06-23 06:37:48 UTC; 1 day 14h ago
 Main PID: 49329 (patroni)
    Tasks: 7
   Memory: 476.8G
      CPU: 17h 18.878s
   CGroup: /system.slice/patroni.service
           ├─ 4455 /usr/lib/postgresql/12/bin/pg_baseba
```

### 2. 2022-08-30: Kube Persistent Volume Space Utilization - Prometheus (4 log-like lines, 2022-08-30)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/7667

```
➜  ~ kubectl -n monitoring exec -it prometheus-gitlab-monitoring-promethe-prometheus-1 -c thanos-sidecar sh
I0830 14:19:10.459169   94516 versioner.go:58] no Auth Provider found for name "gcp"
kubectl exec [POD] [COMMAND] is DEPRECATED and will be removed in a future version. Use kubectl exec [POD] -- [COMMAND] instead.
W0830 14:19:10.518023   94516 gcp.go:120] WARNING: the gcp auth plugin is deprecated in v1.22+, unavailable in v1.25+; use gcloud instead.
To learn more, consult https://cloud.google.com/blog/products/containers-kubernetes/kubectl-auth-changes-in-gke
/ $ df -h |grep prometheus

```

### 3. 2023-09-21: gitlab-cny-webservice-api doesn't start (30 log-like lines, 2023-09-21)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/16412

```
webservice {"component": "gitlab","subcomponent":"production","time":"2023-09-21T11:13:56Z","message":"Sending event ff4a39d668bd49289b66609b9073f02e to Sentry"}
webservice {"component": "gitlab","subcomponent":"production","time":"2023-09-21T11:13:57Z","message":"  "}
webservice {"component": "gitlab","subcomponent":"production","time":"2023-09-21T11:13:57Z","message":"NoMethodError (undefined method `endpoint_id_for_action' for HealthController:Class):"}
webservice {"component": "gitlab","subcomponent":"production","time":"2023-09-21T11:13:57Z","message":"  "}
webservice {"component": "gitla
```

### 4. 2023-03-07: Patroni Main WALG push not working or delayed (10 log-like lines, 2023-03-07)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/8506

```
mchacon@patroni-main-2004-04-db-gprd.c.gitlab-production.internal:~$ sudo tail /var/log/wal-g/wal-g.log
INFO: 2023/03/07 17:25:17.241278 FILE PATH: 0000000B000AD6BD0000005E.br
INFO: 2023/03/07 17:25:17.252773 FILE PATH: 0000000B000AD6BD00000064.br
INFO: 2023/03/07 17:25:17.276335 FILE PATH: 0000000B000AD6BD00000060.br
INFO: 2023/03/07 17:25:17.300653 FILE PATH: 0000000B000AD6BD00000065.br
INFO: 2023/03/07 17:25:17.344755 FILE PATH: 0000000B000AD6BD00000066.br
INFO: 2023/03/07 17:25:17.478877 FILE PATH: 0000000B000AD6BD00000067.br
INFO: 2023/03/07 17:25:17.795801 FILE PATH: 0000000B000AD6BD0000
```

### 5. 2023-05-17: Unable to create repo in pre.gitlab.com (10 log-like lines, 2023-05-17)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/14397

```
May 17 02:48:02 gitaly-01-sv-pre google_metadata_script_runner[2458]: startup-script: + gcloud --project=gitlab-pre kms decrypt --keyring=gitlab-pre-bootstrap --location=global --key=gitlab-pre-bootstrap-validation --plaintext-file=/etc/chef/validation.pem --ciphertext-file=/tmp/validation.enc
May 17 02:48:02 gitaly-01-sv-pre systemd[1]: Started snap.google-cloud-sdk.gcloud.76a1cd80-65c3-4b11-94ce-37c0eb0bade2.scope.
May 17 02:48:04 gitaly-01-sv-pre google_metadata_script_runner[2458]: startup-script: ERROR: (gcloud.kms.decrypt) PERMISSION_DENIED: Request had insufficient authentication scopes
```

### 6. 2023-02-14: Unable to connect to rails-ro console via Teleport (8 log-like lines, 2023-02-14)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/8395

```
DEBU [CLIENT]    Device Trust: device authentication failed error:[
ERROR REPORT:
Original Error: *native.statusError device key not found, was the device enrolled?
Stack Trace:
        github.com/gravitational/teleport/lib/devicetrust/native/device_darwin.go:134 github.com/gravitational/teleport/lib/devicetrust/native.getDeviceCredential
        github.com/gravitational/teleport/lib/devicetrust/native/api.go:40 github.com/gravitational/teleport/lib/devicetrust/native.GetDeviceCredential
        github.com/gravitational/teleport/lib/devicetrust/authn/authn.go:54 github.com/gravitational/telepo
```


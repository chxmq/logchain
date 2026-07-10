# Real-log candidate verification sheet

19 candidates from 298 public postmortems (danluu + k8s.af lists). **Verified 2026-07-04 (automated first pass by Claude; quoted evidence checked against fetched pages — pending Yash confirm): 5 ACCEPT → incident_201..205, 14 REJECT.** For each:

- **VERIFY**: open the URL; confirm the page contains GENUINE log/terminal output from the incident (not just a human-written timeline with timestamps — status-page timelines are the main false-positive).
- **ACCEPT**: copy the logs faithfully into a new `incident_2XX/logs.txt`, write `ground_truth.json` (root cause from the prose, `logs_available: true`, source URL) and `postmortem.md`.
- **REJECT**: strike it out below with one word why.

| # | Score | Candidate | Verdict |
|---|---|---|---|
| 1 | 54 | [Google](https://status.cloud.google.com/incidents/fmEL9i2fArADKawkZAa2) | **REJECT** — status-page timeline only (chiller failure incident; no logs) |
| 2 | 53 | [Stack Exchange](https://meta.stackoverflow.com/q/340960/2422776) | **REJECT** — prose timeline, zero code blocks (Developer Story leak postmortem) |
| 3 | 45 | [Intermittent delays in Kubernetes - MindTickle - blog post 2](https://medium.com/techmindtickle/intermittent-delays-in-kubernetes-e9de8239e2fa) | **ACCEPT** → `incident_201` (verbatim tcpdump of DNS A/AAAA conntrack drop) |
| 4 | 25 | [Elastic](https://www.elastic.co/blog/elastic-cloud-incident-report-feburary-4-2019) | **REJECT** — human timeline only (ZooKeeper/runc; no logs) |
| 5 | 18 | [Google](https://status.cloud.google.com/incident/storage/19002) | **REJECT** — status-page timeline only |
| 6 | 17 | [Google](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW) | **REJECT** — status-page timeline only (Service Control null-pointer, June 2025) |
| 7 | 15 | [[ref](https://space.stackexchange.com/a/20241) | **REJECT** — off-domain (Mars Climate Orbiter Q&A, 1999; no logs) |
| 8 | 14 | [Google](https://status.cloud.google.com/incident/cloud-networking/19009) | **REJECT** — status-page timeline only |
| 9 | 14 | [The shipwreck of GKE Cluster Upgrade - loveholidays - blog p](https://deploy.live/blog/the-shipwreck-of-gke-cluster-upgrade/) | **REJECT** — illustrative commands only; author states no root cause found |
| 10 | 12 | [Cloudflare](https://blog.cloudflare.com/cloudflare-incident-on-january-24th-2023/) | **REJECT** — prose timeline + illustrative JSON (service-token overwrite) |
| 11 | 12 | [Google](https://status.cloud.google.com/incidents/1xkAB1KmLrh5g3v9ZEZ7) | **REJECT** — status-page timeline only |
| 12 | 12 | [When GKE ran out of IP addresses - loveholidays - blog post ](https://deploy.live/blog/when-gke-ran-out-of-ip-addresses/) | **ACCEPT** → `incident_202` (FailedScheduling + autoscaler 'IP space exhausted' events) |
| 13 | 12 | [NRE Labs Outage Post-Mortem - NRE Labs - blog post 2018](https://keepingitclassless.net/2018/12/december-4-nre-labs-outage-post-mortem/) | **ACCEPT** → `incident_203` (etcd logs, kubelet journal, kubectl/docker output) |
| 14 | 10 | [Tarsnap](https://mail.tarsnap.com/tarsnap-announce/msg00035.html) | **REJECT** — prose only (filesystem-full narrative, no log excerpts) |
| 15 | 9 | [ESLint](https://eslint.org/blog/2018/07/postmortem-for-malicious-package-publishes) | **REJECT** — prose timeline only (npm token compromise) |
| 16 | 8 | [Kubernetes Networking Problems Due to the Conntrack - loveho](https://deploy.live/blog/kubernetes-networking-problems-due-to-the-conntrack/) | **REJECT** — YAML/config + one generic exception line; no captured incident logs |
| 17 | 4 | [incident.io](https://incident.io/blog/database-performance) | **REJECT** — illustrative Go instrumentation diff, no incident output |
| 18 | 4 | [Kubernetes made my latency 10x higher - Adevinta - blog post](https://srvaroa.github.io/kubernetes/migration/latency/dns/java/aws/microservices/2019/10/22/kubernetes-added-a-0-to-my-latency.html) | **ACCEPT** (marginal, sparse) → `incident_204` (dig latency loops, metadata curls) |
| 19 | 4 | [Maximize learnings from a Kubernetes cluster failure - NU.nl](https://www.tibobeijen.nl/2019/02/01/learning-from-kubernetes-cluster-failure/) | **ACCEPT** → `incident_205` (kubectl NotReady output + SystemOOM node events) |

## Captured samples (what the detector saw)

### 1. Google (54 log-like lines, via fulltext)
https://status.cloud.google.com/incidents/fmEL9i2fArADKawkZAa2

```
2022-07-19 06:33
2022-07-20 21:20
 2022-07-19 06:33
 2022-07-20 21:20
The issue with Multiple Cloud products experiencing elevated error rates, latencies or service unavailability in europe-west2 has been resolved for all affected users as of Wednesday, 2022-07-20 21:20 US/Pacific.
We will provide more information by Wednesday, 2022-07-20 23:30 US/Pacific.
We will provide more information by Wednesday, 2022-07-20 21:30 US/Pacific.
We will provide more information by Wednesday, 2022-07-20 21:30 U
```

### 2. Stack Exchange (53 log-like lines, via fulltext)
https://meta.stackoverflow.com/q/340960/2422776

```
2017-01-05 17:19:21 +00:00
2017-01-05 17:45:33 +00:00
2017-01-05 18:03:37 +00:00
2017-01-05 18:22:44 +00:00
2017-01-05 18:40:57 +00:00
2017-01-05 18:55:39 +00:00
2017-01-05 18:59:08 +00:00
2017-01-05 19:08:10 +00:00
2017-01-06 09:54:17 +00:00
2017-01-06 10:16:11 +00:00
```

### 3. Intermittent delays in Kubernetes - MindTickle - blog post 2019 (45 log-like lines, via fulltext)
https://medium.com/techmindtickle/intermittent-delays-in-kubernetes-e9de8239e2fa

```
18:09:09.252168 IP tcpdump-1565114940-8h4g5.36319 > kube-dns.kube-system.svc.cluster.local.domain: 10118+ AAAA? sample-svc.prod.svc.cluster.local.prod.svc.cluster.local. (84)
18:09:09.252433 IP tcpdump-1565114940-8h4g5.36319 > kube-dns.kube-system.svc.cluster.local.domain: 32141+ A? sample-svc.prod.svc.cluster.local.prod.svc.cluster.local. (84)
18:09:09.277656 IP kube-dns.kube-system.svc.cluster.local.domain > tcpdump-1565114940-8h4g5.36319: 10118 NXDomain*- 0/1/0 (177)
18:09:09.277731 IP tcpdum
```

### 4. Elastic (25 log-like lines, via fulltext)
https://www.elastic.co/blog/elastic-cloud-incident-report-feburary-4-2019

```
2019-02-04 02:25-02:45
2019-02-04 02:45
2019-02-04 02:50
2019-02-04 02:50
2019-02-04 02:55
2019-02-04 03:22
2019-02-04 03:31
2019-02-04 04:07
2019-02-04 04:15
2019-02-04 04:39
```

### 5. Google (18 log-like lines, via fulltext)
https://status.cloud.google.com/incident/storage/19002

```
2019-03-12 18:40
2019-03-12 22:50
The issue with Google Cloud Storage has been resolved for all affected projects as of Tuesday, 2019-03-12 23:18 US/Pacific. We will conduct an internal investigation of this issue and make appropriate improvements to our systems to help prevent or minimize future recurrence.  We will provide a more detailed analysis of this incident once we have completed our internal investigation.
The issue with Google Cloud Storage has been resolved for all affected projects 
```

### 6. Google (17 log-like lines, via fulltext)
https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW

```
2025-06-12 10:51
2025-06-12 18:18
We will provide an update by Thursday, 2025-06-12 19:45 PDT with current details.
We will provide an update by Thursday, 2025-06-12 22:00 PDT with current details.
We will provide an update by Thursday, 2025-06-12 17:45 PDT with current details.
We will provide an update by Thursday, 2025-06-12 17:00 PDT with current details.
We will provide an update by Thursday, 2025-06-12 16:00 PDT with current details.
We will provide an update by Thursday, 2025-06-12 15:00 
```

### 7. [ref (15 log-like lines, via fulltext)
https://space.stackexchange.com/a/20241

```
2017-02-20 17:04:27 +00:00
2017-02-20 23:54:59 +00:00
2017-02-21 09:19:47 +00:00
2017-02-21 09:32:21 +00:00
2017-02-21 09:35:48 +00:00
2018-10-07 22:36:10 +00:00
2018-10-09 07:48:50 +00:00
2024-09-10 10:03:20 +00:00
2017-02-21 10:30:19 +00:00
2017-02-21 17:18:15 +00:00
```

### 8. Google (14 log-like lines, via fulltext)
https://status.cloud.google.com/incident/cloud-networking/19009

```
2019-06-02 11:45
2019-06-02 15:40
The network congestion issue affecting Google Cloud, G Suite, and YouTube is resolved for the vast majority of users, and we expect a full resolution in the near future. We will provide another status update by Sunday, 2019-06-02 17:00 US/Pacific with current details.
The network congestion issue affecting Google Cloud, G Suite, and YouTube is resolved for the vast majority of users, and we expect a full resolution in the near future. We will provide another sta
```

### 9. The shipwreck of GKE Cluster Upgrade - loveholidays - blog post 2019 (14 log-like lines, via codeblock)
https://deploy.live/blog/the-shipwreck-of-gke-cluster-upgrade/

```
# Individually
gcloud compute instance-groups managed delete-instances $YOUR_MIG_NAME --instances=INSTANCE_1 --project $YOUR_PROJECT_NAME --zone YOUR_MIG_ZONE

# In groups
gcloud compute instance-groups managed delete-instances $YOUR_MIG_NAME --instances=INSTANCE_1,INSTANCE_2,INSTANCE_3 --project $YOUR_PROJECT_NAME --zone YOUR_MIG_ZONE
```

### 10. Cloudflare (12 log-like lines, via fulltext)
https://blog.cloudflare.com/cloudflare-incident-on-january-24th-2023/

```
At 2023-01-24 16:55 the Access engineering team initiated the release that inadvertently began to overwrite service token metadata, causing the incident.
At 2023-01-24 17:05 a member of the Access engineering team noticed an unrelated issue and rolled back the release which stopped any further overwrites of service token metadata.
2023-01-24 17:50: The first invalid service token for Cloudflare WARP was synced to our global network. 
At 2023-01-24 18:12 an incident was declared due to the large 
```

### 11. Google (12 log-like lines, via fulltext)
https://status.cloud.google.com/incidents/1xkAB1KmLrh5g3v9ZEZ7

```
2021-11-12 00:30
2021-11-12 02:14
The issue with Google Cloud infrastructure components has been resolved for all affected products as of Friday, 2021-11-12 03:38 US/Pacific.
We will provide an update by Friday, 2021-11-12 04:10 US/Pacific with current details.
We will provide an update by Friday, 2021-11-12 03:30 US/Pacific with current details.
We will provide an update by Friday, 2021-11-12 03:15 US/Pacific with current details.
Description: We are experiencing an issue with Google Cloud infr
```

### 12. When GKE ran out of IP addresses - loveholidays - blog post 2020 (12 log-like lines, via codeblock)
https://deploy.live/blog/when-gke-ran-out-of-ip-addresses/

```
# Check autoscaler status
kubectl describe -n kube-system configmap cluster-autoscaler-status

# Check maximum pods configuration for the node
kubectl get node NODE-NAME -ojson | jq .status.allocatable.pods
```

### 13. NRE Labs Outage Post-Mortem - NRE Labs - blog post 2018 (12 log-like lines, via codeblock)
https://keepingitclassless.net/2018/12/december-4-nre-labs-outage-post-mortem/

```
2018-12-04 22:47:14.729606 I | embed: serving client requests on 127.0.0.1:2379
2018-12-04 22:48:46.050580 N | pkg/osutil: received terminated signal, shutting down...
```

### 14. Tarsnap (10 log-like lines, via codeblock)
https://mail.tarsnap.com/tarsnap-announce/msg00035.html

```
At approximately 2016-07-24 10:15:19 UTC, the Tarsnap service went offline
due to a sequence of events culminating in a filesystem becoming full.  All
Tarsnap customer data remained safely stored for the duration, but archives
which were in the process of being created at that time would have failed
("too many network failures") and no further archives could be created or
retrieved until the service came back online 85 minutes later at approximately
2016-07-24 11:40:40 UTC.

While Tarsnap does n
```

### 15. ESLint (9 log-like lines, via fulltext)
https://eslint.org/blog/2018/07/postmortem-for-malicious-package-publishes

```
 all access tokens issued before 2018-07-12 12:30 UTC. As a result, all access tokens compromised by this attack should no longer be usable.
2018-07-12 10:25 UTC
2018-07-12 10:40 UTC
2018-07-12 11:17 UTC
2018-07-12 12:27 UTC
2018-07-12 12:37 UTC
2018-07-12 17:41 UTC
2018-07-12 18:42 UTC
: npm revoked all access tokens generated before 2018-07-12 12:30 UTC.
```

### 16. Kubernetes Networking Problems Due to the Conntrack - loveholidays - b (8 log-like lines, via codeblock)
https://deploy.live/blog/kubernetes-networking-problems-due-to-the-conntrack/

```
# Daemon-set which will run on node-startup on node matching on nodekey: nodevalue.
# Sleep is a hacky way to prevent DaemonSet termination.
apiVersion: apps/v1
kind: DaemonSet
metadata:
  name: sysctl-conntrack
spec:
  template:
    spec:
      nodeSelector:
        nodekey: nodevalue
      containers:
      - name: sysctl-buddy
        image: marketplace.gcr.io/google/centos7
        securityContext:
          privileged: true
        command: ["/bin/sh"]
        args:
          - -c
         
```

### 17. incident.io (4 log-like lines, via codeblock)
https://incident.io/blog/database-performance

```
--- /tmp/sql.go	2022-08-01 23:45:55.000000000 +0100
+++ /opt/homebrew/Cellar/go/1.19/libexec/src/database/sql/sql.go	2022-09-16 13:06:58.000000000 +0100
@@ -28,6 +28,8 @@
 	"sync"
 	"sync/atomic"
 	"time"
+
+	"go.opencensus.io/trace"
 )
 
 var (
@@ -1324,6 +1326,9 @@
 		return conn, nil
 	}
 
+	ctx, span := trace.StartSpan(ctx, "database.sql.ConnectionPoolWait")
+	defer span.End()
+
 	// Out of free connections or we were asked not to use one. If we're not
 	// allowed to open any more connectio
```

### 18. Kubernetes made my latency 10x higher - Adevinta - blog post 2019 (4 log-like lines, via codeblock)
https://srvaroa.github.io/kubernetes/migration/latency/dns/java/aws/microservices/2019/10/22/kubernetes-added-a-0-to-my-latency.html

```
/ # curl http://169.254.169.254/latest/meta-data/iam/security-credentials/arn:aws:iam::<account_id>:role/some_role`
{
    "Code" : "Success",
    "LastUpdated" : "2012-04-26T16:39:16Z",
    "Type" : "AWS-HMAC",
    "AccessKeyId" : "ASIAIOSFODNN7EXAMPLE",
    "SecretAccessKey" : "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    "Token" : "token",
    "Expiration" : "2017-05-17T15:09:54Z"
}

```

### 19. Maximize learnings from a Kubernetes cluster failure - NU.nl - blog po (4 log-like lines, via codeblock)
https://www.tibobeijen.nl/2019/02/01/learning-from-kubernetes-cluster-failure/

```
$: kubectl get nodes
NAME                                          STATUS     ROLES     AGE       VERSION
ip-10-150-34-78.eu-west-1.compute.internal    Ready      master    43d       v1.10.6
ip-10-150-35-189.eu-west-1.compute.internal   Ready      node      2h        v1.10.6
ip-10-150-36-156.eu-west-1.compute.internal   Ready      node      2h        v1.10.6
ip-10-150-37-179.eu-west-1.compute.internal   NotReady   node      2h        v1.10.6
ip-10-150-37-37.eu-west-1.compute.internal    Ready   
```

## Second pass (2026-07-04): curated sources beyond the mined lists

Checked by hand for genuine incident telemetry: GitLab 2017 DB outage, Sentry
XID wraparound, Monzo 2019-07-29, GoCardless 2017-10-10, Let's Encrypt CAA
bug, Slack 2021-01-04, Allegro 2018, ESLint — all prose-only (REJECT).
Cloudflare 2022-06-21 has a genuine Juniper config diff but the diff IS the
root-cause change (would reintroduce answer leakage) — REJECT on principle.
Honeycomb blog posts 404/moved; stackstatus.net 2016 unreachable (archive
blocked). Reddit Pi-Day 2023 — genuine 503/load-shed log block, crisp root
cause → **ACCEPT** → `incident_221`.

Wikimedia incident documentation (592 reports) mined systematically →
see `wikitech_log_candidates_review.md`: 15 ACCEPT → `incident_206..220`.

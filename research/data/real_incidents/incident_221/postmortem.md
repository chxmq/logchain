# Reddit: You Broke Reddit — The Pi-Day Outage (2023-03-14)
Root Cause: an in-place upgrade of the primary Kubernetes cluster from 1.23 to 1.24 removed the node-role.kubernetes.io/master node label (renamed upstream to control-plane). Calico's route reflectors used nodeSelector/peerSelector targeting the old master label — configuration that was not committed anywhere — so route reflection silently stopped and pod networking collapsed cluster-wide. Total outage ~314 minutes (fittingly, on Pi Day).
Evidence: application logs flooded with `[WARNING] Failed to download listing due to HTTP 503: No healthy backends` / `backend read error`, ending in `HTTP 777: Load shedding backend`.
Remediation: restore from backup, re-annotate route reflector nodes (kubectl annotate node ... RouteReflectorClusterID), full workload restart.
Source: https://www.reddit.com/r/RedditEng/comments/11xx5o0/you_broke_reddit_the_piday_outage/

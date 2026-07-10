# loveholidays: When GKE Ran Out of IP Addresses (2020)
Root Cause: GKE reserves a /24 (256 IPs) per node from the pod secondary range (~2x the 110-pod maximum, for address reuse as pods cycle). A /16 secondary range (65,536 addresses) therefore supports only 256 nodes. At that ceiling the cluster autoscaler could not add nodes.
Evidence: scheduler events `0/256 nodes are available` (Insufficient memory/cpu across all nodes) and cluster-autoscaler events `ScaleUpFailed ... IP space of 'projects/.../subnetworks/...' is exhausted`.
Fix: recreate cluster with larger pod range / reduce per-node pod maximum (halving max pods halves the reserved block).
Source: https://deploy.live/blog/when-gke-ran-out-of-ip-addresses/

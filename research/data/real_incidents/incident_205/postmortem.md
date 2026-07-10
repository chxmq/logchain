# NU.nl: Learning from a Kubernetes Cluster Failure (2019)
Root Cause: a newly introduced ElastAlert rule (alert if Cloudfront-* indexes stop receiving documents; those indexes ingest millions of requests/hour) caused an enormous memory ramp-up in ElastAlert pods, which had no memory limits. Resulting system OOM kills destabilized nodes (Ready/NotReady flapping) across the production cluster.
Evidence: `kubectl get nodes` shows multiple NotReady nodes; `kubectl describe node` events show repeated `Warning SystemOOM ... System OOM encountered` and `NodeNotReady` transitions; Grafana pod-memory dashboard identified ElastAlert pods "going up into nowhere".
Fix: fixed/limited the alert query (use_count_query / max_query_size), added resource limits.
Source: https://www.tibobeijen.nl/2019/02/01/learning-from-kubernetes-cluster-failure/

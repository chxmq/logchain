# Adevinta: Kubernetes Made My Latency 10x Higher (2019)
Root Cause: interaction between KIAM and the AWS Java SDK — KIAM hands pods credentials that expire in 15 minutes, and the SDK force-refreshes any credential with <15 minutes left, so every single request paid a synchronous credential refresh via the metadata proxy (~10x latency vs the EC2 baseline).
Evidence: dig loops against the same endpoint show ~30-40ms query times inside the pod vs ~0ms on EC2; tcpdump captures and metadata-endpoint curls from the affected container trace the per-request refresh calls.
Fix: increase KIAM session duration so issued credentials outlive the SDK's refresh threshold.
Note: sparse log volume (investigation terminal excerpts) — marginal inclusion, flagged at verification.
Source: https://srvaroa.github.io/kubernetes/migration/latency/dns/java/aws/microservices/2019/10/22/kubernetes-added-a-0-to-my-latency.html (now varoa.net)

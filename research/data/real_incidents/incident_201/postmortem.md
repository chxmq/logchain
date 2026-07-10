# MindTickle: Intermittent Delays in Kubernetes (2019)
Root Cause: Kernel conntrack race during DNAT — glibc sends A and AAAA DNS queries in parallel from the same socket; one response is dropped, causing 5s resolver timeout + retry (intermittent multi-second delays in production services).
Evidence: tcpdump on port 53 shows the A query (id 32141) at 18:09:09.252433 receiving no response until its retry at 18:09:15.251741 — a 6-second gap — while sibling AAAA queries complete in milliseconds.
Fix: dnsConfig option `single-request-reopen` (serializes A/AAAA over separate sockets); post-fix capture on the source page shows all queries answered in <10 ms.
Source: https://medium.com/techmindtickle/intermittent-delays-in-kubernetes-e9de8239e2fa

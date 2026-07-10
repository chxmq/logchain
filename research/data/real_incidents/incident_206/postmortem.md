# Wikimedia: sessionstore + Kubernetes outage (2020-06-11)
Root Cause: The sessionstore service (Kask on Kubernetes/Cassandra) had insufficient capacity to absorb a sudden increase in requests reaching MediaWiki; the saturated service failed session reads/writes, preventing logged-in users from submitting edits (~32 million requests lost between 18:36 and 19:20).
Evidence: Icinga alert stream shows Prometheus job availability collapse, PyBal backend and sessionstore health checks going CRITICAL across eqiad while MediaWiki edit submissions failed.
Source: https://wikitech.wikimedia.org/wiki/Incidents/2020-06-11_sessionstore+kubernetes (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

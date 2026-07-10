# GitLab: consul SSL certificates expired fleet-wide (2019-08-03)
Root Cause: The internal SSL certificate used by consul on all staging and production hosts expired on August 3 with no expiry monitoring; the failure surfaced days later when a restarted Patroni database node could not rejoin the consul cluster.
Evidence: consul TLS log excerpts showing x509 certificate-expired errors when the patroni host attempts to rejoin.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/issues/1037 (GitLab public production incident tracker; logs copied verbatim from the issue description)

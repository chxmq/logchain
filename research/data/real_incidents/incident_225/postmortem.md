# GitLab: accidental promotion of Patroni cluster (2018-12-03)
Root Cause: An operator accidentally ran pg_ctl promote on the production-shadowing Patroni cluster, promoting it out of replication; production traffic was unaffected (near-miss), but the cluster had to be resynced and the GCS WAL archive cleaned up.
Evidence: pg_ctl promote command output at 10:58 on patroni-01 and subsequent replication-slot cleanup steps recorded verbatim.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/issues/594 (GitLab public production incident tracker; logs copied verbatim from the issue description)

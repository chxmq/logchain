# GitLab: automated database backups silently missing (2018-08-14)
Root Cause: Automated wal-e PostgreSQL backups silently stopped after the GCP migration on August 11; nothing alerted, and the gap was discovered only by manually inspecting the automated restore host, whose restore had halted because the newest backup was too old.
Evidence: wal-e backup-list terminal output on postgres-03-db-gprd showing the latest base backup dated to the manual pre-migration run.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/issues/414 (GitLab public production incident tracker; logs copied verbatim from the issue description)

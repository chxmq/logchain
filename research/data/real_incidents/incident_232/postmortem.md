# GitLab: staging deploys blocked by migration statement timeout (2020-08-02)
Root Cause: A weekend post-deployment database migration in staging exceeded the PostgreSQL statement timeout (likely cold caches on the affected table), failing the migration job and blocking all subsequent staging deployments until the job was retried successfully on Monday.
Evidence: deployer/ansible fatal output showing the post-deploy migration job failing on PG statement timeout.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/issues/2475 (GitLab public production incident tracker; logs copied verbatim from the issue description)

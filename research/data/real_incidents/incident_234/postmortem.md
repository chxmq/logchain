# GitLab: production post-deploy migration statement timeout (2021-03-30)
Root Cause: A post-deployment database migration (gitlab-org/gitlab MR 57580) ran into statement timeouts in production, leaving the deployment incomplete and blocking all further production deployments for about three hours until the migration was dealt with.
Evidence: deployer fatal output for the post-deploy migration job on deploy-cny-01 showing the failing migration and timeout.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/4116 (GitLab public production incident tracker; logs copied verbatim from the issue description)

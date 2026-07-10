# GitLab: unclean Patroni failover (2018-12-30)
Root Cause: Patroni initiated a failover from an unhealthy node but the failover was not clean: the demoted node remained in the load balancer while failing to restart PostgreSQL, leaving it serving errors and unable to ever become leader again.
Evidence: patroni ERROR touch_member log lines at 13:07:08 during leader election, followed by postgres startup failures on the old node.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/issues/637 (GitLab public production incident tracker; logs copied verbatim from the issue description)

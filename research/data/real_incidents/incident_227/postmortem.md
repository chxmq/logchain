# GitLab: registry node drain timeout during deploy (2019-02-12)
Root Cause: During a registry deployment, node registry-04 failed to drain from the HAProxy load balancer; the deploy tooling continued after its drain timeout expired, restarting the node while it still had live traffic and producing a spike of registry errors.
Evidence: ansible haproxy_wait_drain output showing the drain check looping until timeout on registry-04-sv-gprd.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/issues/684 (GitLab public production incident tracker; logs copied verbatim from the issue description)

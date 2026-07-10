# GitLab: Puma failing to restart on HUP during deploys (2021-01-26)
Root Cause: Puma did not actually restart when sent HUP during deployments (identical PID before and after), so the canary web node returned to rotation in a DOWN state and failed the deploy; the restart-validation check that relied on PID change gave false confidence.
Evidence: Puma/runit log lines showing 'Received HUP from runit, sending INT signal to perform graceful restart' with no subsequent successful worker replacement.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/3434 (GitLab public production incident tracker; logs copied verbatim from the issue description)

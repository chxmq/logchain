# GitLab: Gitaly file-51 down from GCE host error (2021-11-05)
Root Cause: GCE terminated the VM hosting Gitaly storage node file-51-stor-gprd due to a host error; the platform rebooted the instance automatically and Gitaly recovered within about seven minutes.
Evidence: Gitaly/monitoring JSON log excerpts during the outage window; GCE operation log records instance termination due to Host error at 19:50.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5881 (GitLab public production incident tracker; logs copied verbatim from the issue description)

# GitLab: Gitaly node reboot from GCP host error (2019-09-20)
Root Cause: A GCP host error caused the hypervisor under Gitaly storage node file-09-stor-gprd to fail; the VM was automatically restarted by the platform, giving ~10 minutes of Gitaly unavailability for repositories on that shard.
Evidence: Stackdriver compute.instances.hostError log event for the instance, followed by reboot and recovery.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/issues/1174 (GitLab public production incident tracker; logs copied verbatim from the issue description)

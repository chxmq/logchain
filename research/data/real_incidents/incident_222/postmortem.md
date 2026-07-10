# GitLab: Azure host update takes out storage nodes (2018-07-02)
Root Cause: Unannounced Azure host maintenance updated the hypervisors under many GitLab.com VMs, making storage (NFS) and monitoring hosts temporarily unavailable and causing elevated errors until the affected hosts recovered.
Evidence: kernel hv_utils/Hyper-V heartbeat log lines on affected hosts around the maintenance window; timeline of nfs-* and prometheus-02 unreachability pages.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/issues/22 (GitLab public production incident tracker; logs copied verbatim from the issue description)

# GitLab: memory/CPU saturation on Gitaly file-42 (2020-07-27)
Root Cause: A batch of git processes on Gitaly node file-42, each holding 200 MB to 2 GB of memory, saturated the node's memory and CPU; the kernel OOM killer terminated processes (including some unrelated ones) until pressure receded.
Evidence: kern.log OOM-killer lines ('Killed process ... (git)') enumerating the git processes and their RSS.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/issues/2457 (GitLab public production incident tracker; logs copied verbatim from the issue description)

# GitLab: rails-ro console access broken by Teleport client upgrade (2023-02-14)
Root Cause: tsh (Teleport client) v12+ enabled the Device Trust feature, incompatible with GitLab's server-side Teleport version; connections to the production rails read-only console failed until users downgraded the client.
Evidence: tsh error output and debug logs in the incident issue showing the failing handshake.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/issues/8395 (GitLab public production incident tracker; logs copied verbatim)

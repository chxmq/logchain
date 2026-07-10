# GitLab: customers.gitlab.com down after bad merge (2020-07-03)
Root Cause: A recently merged change to the customers.gitlab.com Salesforce integration broke the application on deploy, taking the site down; rolling back the merge request and restarting the service restored it.
Evidence: ruby/bootsnap stack traces from the customers host at 02:25 showing the application failing to boot.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/issues/2366 (GitLab public production incident tracker; logs copied verbatim from the issue description)

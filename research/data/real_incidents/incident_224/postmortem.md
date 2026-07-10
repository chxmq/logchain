# GitLab: Pages outage from parallel fleet restart during deploy (2018-10-15/17)
Root Cause: A takeoff deployment executed gitlab-ctl restart simultaneously across the entire GitLab Pages fleet instead of rolling; Pages daemons take ~4 minutes to start, producing ~5-minute full outages of the Pages service on both deploy days.
Evidence: auth.log entries showing the deploy user issuing gitlab-ctl restart on all web-pages nodes within the same minute.
Source: https://gitlab.com/gitlab-com/gl-infra/production/-/issues/518 (GitLab public production incident tracker; logs copied verbatim from the issue description)

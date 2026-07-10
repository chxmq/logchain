# GitLab production-incident log candidates

2 of 2000 scanned incident issues contain log-like fenced blocks (same detector family as the wikitech/danluu miners). Sorted: root-cause-section first, then log volume. Verify each is GENUINE incident telemetry with a documented root cause (not config, runbook commands, or the causal diff itself), then create `incident_2XX` entries.

| # | Score | RC section? | Issue | Verdict |
|---|---|---|---|---|
| 1 | 5 | no | [2025-08-12: post deploy migration failing on production](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/20333) | |
| 2 | 4 | no | [2025-01-18: WebServiceLoadbalancerErrorSLOViolation - increased error ](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/19136) | |

## Captured samples

### 1. 2025-08-12: post deploy migration failing on production (5 log-like lines, 2025-08-12)
https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/20333

```
stderr: |-
    rake aborted!
    StandardError: An error has occurred, this and all later migrations canceled:
  
    PG::InFailedSqlTransaction: ERROR:  current transaction is aborted, commands ignored until end of transaction block
    /opt/gitlab/embedded/service/gitlab-rails/lib/gitlab/database/migrations/timeout_helpers.rb:33:in `ensure in disable_statement_timeout'
    /opt/gitlab/embedded/service/gitlab-rails/lib/gitlab/database/migrations/timeout_helpers.rb:33:in `disable_statement_timeout'
    /opt/gitlab/embedded/service/gitlab-rails/lib/gitlab/database/migrations/constraints_helpers
```

### 2. 2025-01-18: WebServiceLoadbalancerErrorSLOViolation - increased error rate on GPRD cny and (4 log-like lines, 2025-01-18)
https://gitlab.com/gitlab-com/gl-infra/production/-/issues/19136

```
$ git clone https://gitlab.com/gitlab-org/gitlab-runner/tree/v17.3.0.git
Cloning into 'v17.3.0'...
remote: Internal Server Error
fatal: unable to access 'https://gitlab.com/gitlab-org/gitlab-runner/tree/v17.3.0.git/': The requested URL returned error: 500

```


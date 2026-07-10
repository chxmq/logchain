# Hachyderm: global 504 outage from full root filesystem (2022-12-13)
Root Cause: The root filesystem on the primary database server filled up completely; Redis could no longer persist RDB snapshots and began rejecting writes (MISCONF), which cascaded into 5xx responses and 504 timeouts across the entire service edge.
Evidence: syslog line with Redis::CommandError MISCONF 'unable to persist to disk' and the monitoring DOWN alert for the streaming service.
Source: https://community.hachyderm.io/blog/2022/12/13/global-outage-504-timeouts/ (logs copied verbatim from the published post)

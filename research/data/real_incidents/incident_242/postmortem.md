# Cloudflare: hung-task alerts from dm-crypt workqueue configuration
Root Cause: Kernel hung-task alerts on storage servers traced to disk-encryption I/O: dm-crypt was configured without the no_read_workqueue/no_write_workqueue flags, so encrypted I/O was queued through workqueues and XFS journal writes stalled long enough for kworker threads to exceed the hung-task threshold.
Evidence: production hung-task kernel trace showing kworker blocked >11 seconds in xlog_grant_head_wait during XFS journal writes.
Source: https://blog.cloudflare.com/searching-for-the-cause-of-hung-tasks-in-the-linux-kernel/ (logs copied verbatim from the published post)

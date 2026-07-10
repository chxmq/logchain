# Cloudflare: RTNL-lock hung tasks from WireGuard peer removal
Root Cause: Hung-task alerts during network configuration changes: WireGuard's wg_set_device() held the global RTNL lock while peer_remove_after_dead() waited on napi_disable(), so any process needing the RTNL lock (here calico-node) blocked past the hung-task threshold -- an upstream kernel issue surfaced by Calico-driven WireGuard reconfiguration.
Evidence: dmesg hung-task trace with rtnetlink_rcv_msg frames and bpftrace output identifying rtnl_mutex->owner = calico-node.
Source: https://blog.cloudflare.com/searching-for-the-cause-of-hung-tasks-in-the-linux-kernel/ (logs copied verbatim from the published post)

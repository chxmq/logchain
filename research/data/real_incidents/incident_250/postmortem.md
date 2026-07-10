# Cloudflare: latency spikes from tcp_collapse under large receive buffers (2015)
Root Cause: Intermittent 100ms+ latency spikes on production edge servers were caused by the kernel's tcp_collapse function: with tcp_rmem allowing 32 MiB receive buffers, memory-pressure garbage collection over fragmented receive queues ran for up to ~21 ms with softirqs blocked, stalling all packet processing; capping receive buffer maximums resolved it.
Evidence: ping statistics showing max RTT 122ms outliers, tcpdump ICMP timing, and SystemTap histograms measuring net_rx_action and tcp_collapse durations up to 23ms.
Source: https://blog.cloudflare.com/the-story-of-one-latency-spike/ (logs copied verbatim from the published post)

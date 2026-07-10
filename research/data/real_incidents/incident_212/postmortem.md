# Wikimedia: poolcounter conntrack overflow (2015-08-06)
Root Cause: A merged firewall change failed to start the ferm service on helium (the poolcounter host); when iptables rules loaded, connection tracking engaged and the conntrack table filled up, dropping packets and connections to poolcounter and causing an API outage for uncached requests.
Evidence: kernel log shows iptables/x_tables module loads including 'NOTRACK target: only valid in raw table, not filter' — the ferm rule failure that left conntrack enabled on all traffic.
Source: https://wikitech.wikimedia.org/wiki/Incidents/20150806-poolcounter (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

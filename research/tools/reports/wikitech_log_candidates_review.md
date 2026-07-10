# Wikitech incident-report log candidates

23 of 591 incident reports contain log-like content (same detector as real_log_candidates_review.md). Verify each page contains GENUINE incident telemetry (not config snippets, remediation commands, or the root-cause diff itself -- the latter would reintroduce answer leakage), then create `incident_2XX` entries.

| # | Score | Report | Verdict |
|---|---|---|---|
| 1 | 40 | [Incidents/2020-06-11 sessionstore+kubernetes](https://wikitech.wikimedia.org/wiki/Incidents/2020-06-11_sessionstore+kubernetes) | **ACCEPT** → `incident_206` (icinga alert stream; capacity exhaustion) |
| 2 | 22 | [Incidents/2023-01-14 asw-b2-codfw failure](https://wikitech.wikimedia.org/wiki/Incidents/2023-01-14_asw-b2-codfw_failure) | **ACCEPT** → `incident_207` (host-DOWN flood; switch hardware failure) |
| 3 | 13 | [Incidents/20140714-Etherpad](https://wikitech.wikimedia.org/wiki/Incidents/20140714-Etherpad) | **ACCEPT** → `incident_208` (apache scanner probes + etherpad assertion crash) |
| 4 | 12 | [Incidents/2017-05-25 MediaWiki](https://wikitech.wikimedia.org/wiki/Incidents/2017-05-25_MediaWiki) | **REJECT** — root cause never crisply determined (train-deploy suspicion only) |
| 5 | 12 | [Incidents/2018-10-01 DeleteLocalPasswords](https://wikitech.wikimedia.org/wiki/Incidents/2018-10-01_DeleteLocalPasswords) | **ACCEPT** → `incident_209` (MariaDB slave-lag alerts; script w/o waitForReplication) |
| 6 | 11 | [Incidents/2024-02-28 etcd-mirror](https://wikitech.wikimedia.org/wiki/Incidents/2024-02-28_etcd-mirror) | **ACCEPT** → `incident_210` (etcdmirror CRITICAL journal; index compacted away) |
| 7 | 10 | [Incidents/2021-04-27 Commons wiki primary db](https://wikitech.wikimedia.org/wiki/Incidents/2021-04-27_Commons_wiki_primary_db) | **ACCEPT** → `incident_211` (InnoDB semaphore-wait mysqld logs) |
| 8 | 9 | [Incidents/20150217-LabsOutage](https://wikitech.wikimedia.org/wiki/Incidents/20150217-LabsOutage) | **REJECT** — blocks are a remediation-script diff, not incident telemetry |
| 9 | 9 | [Incidents/20150812-LabsOutage](https://wikitech.wikimedia.org/wiki/Incidents/20150812-LabsOutage) | **REJECT** — report says ultimate cause unclear (no reliable ground truth) |
| 10 | 8 | [Incidents/20150806-poolcounter](https://wikitech.wikimedia.org/wiki/Incidents/20150806-poolcounter) | **ACCEPT** → `incident_212` (kernel iptables/NOTRACK logs; flush script excluded) |
| 11 | 8 | [Incidents/2019-12-10 updateCategoryCounts](https://wikitech.wikimedia.org/wiki/Incidents/2019-12-10_updateCategoryCounts) | **REJECT** — "logs" are human IRC chat, not machine telemetry |
| 12 | 8 | [Incidents/2021-04-06 partial rack codfw](https://wikitech.wikimedia.org/wiki/Incidents/2021-04-06_partial_rack_codfw) | **ACCEPT** → `incident_213` (icinga host-DOWN alerts; faulty switch) |
| 13 | 7 | [Incidents/20160214-labsdb1002](https://wikitech.wikimedia.org/wiki/Incidents/20160214-labsdb1002) | **ACCEPT** → `incident_214` (XFS I/O-error kernel logs; disk failure) |
| 14 | 7 | [Incidents/2020-05-05 wdqs-deploy](https://wikitech.wikimedia.org/wiki/Incidents/2020-05-05_wdqs-deploy) | **ACCEPT** → `incident_215` (systemd degraded + port-down alerts; serialVersionUID bug) |
| 15 | 7 | [Incidents/2021-09-06 Wikifeeds](https://wikitech.wikimedia.org/wiki/Incidents/2021-09-06_Wikifeeds) | **REJECT** — root cause not crisply documented (restart fixed it) |
| 16 | 7 | [Incidents/2024-09-28 cr2-eqsin down](https://wikitech.wikimedia.org/wiki/Incidents/2024-09-28_cr2-eqsin_down) | **ACCEPT** → `incident_216` (router host-DOWN alerts; disk-0 hardware failure) |
| 17 | 5 | [Incidents/2022-04-26 cr2-eqord down](https://wikitech.wikimedia.org/wiki/Incidents/2022-04-26_cr2-eqord_down) | **ACCEPT** → `incident_217` (Juniper MAC Remote Fault logs; fiber cut, sparse) |
| 18 | 4 | [Incidents/20151214-Math-and-Mathoid](https://wikitech.wikimedia.org/wiki/Incidents/20151214-Math-and-Mathoid) | **ACCEPT** → `incident_218` (mathoid endpoint alerts; sparse) |
| 19 | 4 | [Incidents/2017-01-19 Labstore](https://wikitech.wikimedia.org/wiki/Incidents/2017-01-19_Labstore) | **REJECT** — report says "we are not sure why this happened" |
| 20 | 4 | [Incidents/2017-03-23 wikibase](https://wikitech.wikimedia.org/wiki/Incidents/2017-03-23_wikibase) | **ACCEPT** → `incident_219` (HHVM 500 alerts; bad class reference, sparse) |
| 21 | 4 | [Incidents/2018-07-28 eventlogging](https://wikitech.wikimedia.org/wiki/Incidents/2018-07-28_eventlogging) | **ACCEPT** → `incident_220` (gdb py-bt GIL stall dump; regex pathology) |
| 22 | 4 | [Incidents/2022-09-15 sessionstore quorum issues](https://wikitech.wikimedia.org/wiki/Incidents/2022-09-15_sessionstore_quorum_issues) | **REJECT** — root cause only hypothesized (outstanding bug suspected) |
| 23 | 4 | [Incidents/2023-01-24 sessionstore quorum issues](https://wikitech.wikimedia.org/wiki/Incidents/2023-01-24_sessionstore_quorum_issues) | **REJECT** — actionables list "determine root cause" (still open) |

## Captured samples

### 1. Incidents/2020-06-11 sessionstore+kubernetes (40 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2020-06-11_sessionstore+kubernetes

```

18:41:46 <icinga-wm> PROBLEM - Prometheus jobs reduced availability on icinga1001 is CRITICAL: job={swagger_check_eventgate_analytics_cluster_eqiad,swagger_check_eventgate_analytics_external_cluster_eqiad,swagger_check_eventgate_main_cluster_eqiad,swagger_check_mathoid_cluster_eqiad,swagger_check_sessionstore_eqiad} site=eqiad https://wikitech.wikimedia.org/wiki/Prometheus%23Prometheus_job_unavailable https://grafana.wikimedia.org/d/NEJu05xZz/prometh
18:42:08 <icinga-wm> PROBLEM - PyBal backends health check on lvs1015 is CRITICAL: PYBAL CRITICAL - CRITICAL - sessionstore_8081: Servers kubern
```

### 2. Incidents/2023-01-14 asw-b2-codfw failure (22 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2023-01-14_asw-b2-codfw_failure

```

<icinga-wm> PROBLEM - Host cp2031 is DOWN: PING CRITICAL - Packet loss = 100%
<icinga-wm> PROBLEM - Host ms-be2046 is DOWN: PING CRITICAL - Packet loss =
<icinga-wm> PROBLEM - Host elastic2041 is DOWN: PING CRITICAL - Packet loss =
	    100%
<icinga-wm> PROBLEM - Host kafka-logging2002 is DOWN: PING CRITICAL - Packet
	    loss = 100%
<icinga-wm> PROBLEM - Host mc2043 is DOWN: PING CRITICAL - Packet loss = 100%
<icinga-wm> PROBLEM - Host thanos-fe2002 is DOWN: PING CRITICAL - Packet loss
	    = 100%
<icinga-wm> PROBLEM - Host elastic2063 is DOWN: PING CRITICAL - Packet loss =
	    100%  [08:19
```

### 3. Incidents/20140714-Etherpad (13 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/20140714-Etherpad

```
 [Mon Jul 14 19:59:42 2014] [error] [client 83.206.173.212] File does not exist: /var/www/planet/en/webavis
 [Mon Jul 14 19:59:43 2014] [error] [client 83.206.173.212] File does not exist: /var/www/planet/en/webmail
 [Mon Jul 14 19:59:43 2014] [error] [client 83.206.173.212] File does not exist: /var/www/planet/en/webnews
 [Mon Jul 14 19:59:43 2014] [error] [client 83.206.173.212] File does not exist: /var/www/planet/en/webroot
 [Mon Jul 14 19:59:44 2014] [error] [client 83.206.173.212] File does not exist: /var/www/planet/en/webyep-system
```

### 4. Incidents/2017-05-25 MediaWiki (12 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2017-05-25_MediaWiki

```
19:22:56        icinga-wm PROBLEM - HHVM rendering on mw2168 is CRITICAL: CRITICAL - Socket timeout after 10 seconds
19:22:56        icinga-wm PROBLEM - HHVM rendering on mw2131 is CRITICAL: CRITICAL - Socket timeout after 10 seconds
19:22:56        icinga-wm PROBLEM - HHVM rendering on mw2195 is CRITICAL: CRITICAL - Socket timeout after 10 seconds
19:22:56        icinga-wm PROBLEM - HHVM rendering on mw2120 is CRITICAL: CRITICAL - Socket timeout after 10 seconds
19:22:56        icinga-wm PROBLEM - HHVM rendering on mw2112 is CRITICAL: CRITICAL - Socket timeout after 10 seconds
19:22:56       
```

### 5. Incidents/2018-10-01 DeleteLocalPasswords (12 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2018-10-01_DeleteLocalPasswords

```
11:17:01 <icinga-wm>	 PROBLEM - MariaDB Slave Lag: s5 on db1102 is CRITICAL: CRITICAL slave_sql_lag Replication lag: 440.58 seconds
11:17:01 <icinga-wm>	 PROBLEM - MariaDB Slave Lag: s5 on db1110 is CRITICAL: CRITICAL slave_sql_lag Replication lag: 441.13 seconds
11:17:01 <icinga-wm>	 PROBLEM - MariaDB Slave Lag: s5 on db1124 is CRITICAL: CRITICAL slave_sql_lag Replication lag: 445.59 seconds
11:17:01 <icinga-wm>	 PROBLEM - MariaDB Slave Lag: s5 on db1082 is CRITICAL: CRITICAL slave_sql_lag Replication lag: 452.27 seconds
11:17:01 <icinga-wm>	 PROBLEM - MariaDB Slave Lag: s5 on db1097 is CRITI
```

### 6. Incidents/2024-02-28 etcd-mirror (11 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2024-02-28_etcd-mirror

```
Feb 28 02:07:22 conf2005 systemd[1]: Started Etcd mirrormaker.
Feb 28 02:07:23 conf2005 etcdmirror-conftool-eqiad-wmnet[3349905]: [etcd-mirror] INFO: Current index read from /__replication/conftool
Feb 28 02:07:23 conf2005 etcdmirror-conftool-eqiad-wmnet[3349905]: [etcd-mirror] INFO: Starting replication at 3020127
Feb 28 02:07:23 conf2005 etcdmirror-conftool-eqiad-wmnet[3349905]: CRITICAL: The current replication index is not available anymore in the etcd source cluster.
Feb 28 02:07:23 conf2005 etcdmirror-conftool-eqiad-wmnet[3349905]: [etcd-mirror] CRITICAL: The current replication index is
```

### 7. Incidents/2021-04-27 Commons wiki primary db (10 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2021-04-27_Commons_wiki_primary_db

```
Apr 27 10:29:59 db1138 mysqld[3848]: 2021-04-27 10:29:59 139919263487744 [Note] Threadpool has  
been blocked for 30 seconds
Apr 27 10:30:14 db1138 mysqld[3848]: InnoDB: Warning: a long semaphore wait:
Apr 27 10:30:14 db1138 mysqld[3848]: --Thread 139901381777152 has waited at fut0fut.ic line 51  
for 241.00 seconds the semaphore:
Apr 27 10:30:14 db1138 mysqld[3848]: X-lock on RW-latch at 0x7f51d3e0c898 '&block->lock'
Apr 27 10:30:14 db1138 mysqld[3848]: a writer (thread id 139927395628800) has reserved it in mo
de  exclusive
Apr 27 10:30:14 db1138 mysqld[3848]: number of readers 0, waiters fl
```

### 8. Incidents/20150217-LabsOutage (9 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/20150217-LabsOutage

```

 root@virt1000:~# diff cold-migrate cold-migrate-virt1005 
 12,16c12,15
 < INSTANCENAME=$1
 < TOHOST=$2
 < PROJECT=$3
 < FROMHOST=`OS_TENANT_NAME=${PROJECT} nova show ${INSTANCENAME} | grep 'OS-EXT-SRV-ATTR:host' | awk '{ print $4 }'`
 < INSTANCE=`OS_TENANT_NAME=${PROJECT} nova show ${INSTANCENAME} | grep ' id ' | awk '{ print $4 }'`
 ---
 > INSTANCE=$1
 > TOHOST='virt1012'
 > FROMHOST=`nova show ${INSTANCE} | grep 'OS-EXT-SRV-ATTR:host' | awk '{ print $4 }'`
 > INSTANCENAME=`nova show ${INSTANCE} | grep ' name ' | awk '{ print $4 }'`
 41,43c40,42
 < echo "Rebooting the instance"
 < echo ""
 
```

### 9. Incidents/20150812-LabsOutage (9 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/20150812-LabsOutage

```
2015-08-12 22:44:42.125 55787 TRACE nova.openstack.common.periodic_task   File "/usr/lib/python2.7/dist-packages/oslo/messaging/_drivers/amqpdriver.py", line 412, in send
2015-08-12 22:44:42.125 55787 TRACE nova.openstack.common.periodic_task     return self._send(target, ctxt, message, wait_for_reply, timeout)
2015-08-12 22:44:42.125 55787 TRACE nova.openstack.common.periodic_task   File "/usr/lib/python2.7/dist-packages/oslo/messaging/_drivers/amqpdriver.py", line 403, in _send
2015-08-12 22:44:42.125 55787 TRACE nova.openstack.common.periodic_task     result = self._waiter.wait(msg_id, time
```

### 10. Incidents/20150806-poolcounter (8 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/20150806-poolcounter

```

867 Aug 6 20:29:51 helium kernel: [2422180.176691] ip6_tables: (C) 2000-2006 Netfilter Core Team
868 Aug 6 20:29:52 helium kernel: [2422181.102840] x_tables: ip_tables: NOTRACK target: only valid in raw table, not filter
869 Aug 6 20:29:52 helium kernel: [2422181.123525] x_tables: ip6_tables: NOTRACK target: only valid in raw table, not filter
870 Aug 6 20:29:52 helium puppet-agent[10048]: (/Stage[main]/Ferm/Service[ferm]) Failed to call refresh: Could not start Service[f erm]: Execution of '/etc/init.d/ferm start' returned 1:
871 Aug 6 20:29:52 helium puppet-agent[10048]: (/Stage[main]/Ferm/
```

### 11. Incidents/2019-12-10 updateCategoryCounts (8 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2019-12-10_updateCategoryCounts

```
2019-12-10 22:32:36 	<Amir1> 	I'm getting db locked for Special:UploadWizard on commons: https://commons.wikimedia.org/wiki/Special:UploadWizard
2019-12-10 22:32:48 	<Amir1> 	non stop, for minutes now
2019-12-10 22:33:09 	<Amir1> 	ok now
2019-12-10 22:33:30 	<Reedy> 	https://commons.wikimedia.org/w/api.php?format=xml&action=query&meta=siteinfo&siprop=dbrepllag&sishowalldb=1
2019-12-10 22:33:32 	<Reedy> 	There seems to be lag 
2019-12-10 22:34:38 	<cdanis> 	there is a _lot_ of read traffic on s4 right now
2019-12-10 22:35:01 	<wikibugs> 	(PS17) Jbond: puppet-merge: refactor [puppet] - https://g
```

### 12. Incidents/2021-04-06 partial rack codfw (8 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2021-04-06_partial_rack_codfw

```
[17:01:22] <icinga-wm>	 PROBLEM - Host cp2036 is DOWN: PING CRITICAL - Packet loss = 100%
[17:01:26] <icinga-wm>	 PROBLEM - Host elastic2045 is DOWN: PING CRITICAL - Packet loss = 100%
[17:01:28] <icinga-wm>	 PROBLEM - Host ms-be2034 is DOWN: PING CRITICAL - Packet loss = 100%
[17:01:28] <icinga-wm>	 PROBLEM - Host ms-be2035 is DOWN: PING CRITICAL - Packet loss = 100%
[17:01:56] <icinga-wm>	 PROBLEM - Host elastic2046 is DOWN: PING CRITICAL - Packet loss = 100%
[17:02:44] <icinga-wm>	 PROBLEM - Host elastic2047 is DOWN: PING CRITICAL - Packet loss = 100%
[17:03:14] <icinga-wm>	 PROBLEM - Host 
```

### 13. Incidents/20160214-labsdb1002 (7 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/20160214-labsdb1002

```
Feb 14 22:24:55 labsdb1002 kernel: [21554975.965750] XFS (dm-1): Log I/O Error Detected.  Shutting down filesystem
Feb 14 22:24:55 labsdb1002 kernel: [21554975.965752] XFS (dm-1): Please umount the filesystem and rectify the problem(s)
Feb 14 22:24:55 labsdb1002 kernel: [21554975.965754] XFS (dm-1): metadata I/O error: block 0xc00f2fb0 ("xlog_iodone") error 5 numblks 64
Feb 14 22:24:55 labsdb1002 kernel: [21554975.965757] XFS (dm-1): xfs_do_force_shutdown(0x2) called from line 1170 of file /build/buildd/linux-3.13.0/fs/xfs/xfs_log.c.  Return address = 0xffffffffa02db801
```

### 14. Incidents/2020-05-05 wdqs-deploy (7 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2020-05-05_wdqs-deploy

```
PROBLEM - Check systemd state on wdqs1003 is CRITICAL: CRITICAL - degraded: The system is operational but one or more units failed. https://wikitech.wikimedia.org/wiki/Monitoring/check_systemd_state
09:43 PROBLEM - Query Service HTTP Port on wdqs2003 is CRITICAL: HTTP CRITICAL: HTTP/1.1 500 Server Error - 9597 bytes in 0.006 second response time https://wikitech.wikimedia.org/wiki/Wikidata_query_service
09:43 PROBLEM - Query Service HTTP Port on wdqs2001 is CRITICAL: HTTP CRITICAL: HTTP/1.1 500 Server Error - 9597 bytes in 0.008 second response time https://wikitech.wikimedia.org/wiki/Wikidata
```

### 15. Incidents/2021-09-06 Wikifeeds (7 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2021-09-06_Wikifeeds

```

17:32 +<icinga-wm> PROBLEM - wikifeeds codfw on wikifeeds.svc.codfw.wmnet is CRITICAL: /{domain}/v1/page/featured/{year}/{month}/{day} 
                   (retrieve title of the featured article for April 29, 2016) is CRITICAL: Test retrieve title of the featured article for 
                   April 29, 2016 returned the unexpected status 504 (expecting: 200): 
                   /{domain}/v1/media/image/featured/{year}/{month}/{day} (retrieve featured image data for April 29, 2016) is CRITICAL: 
                   Test retrieve featu
17:32 +<icinga-wm> e data for April 29, 2016 returned the
```

### 16. Incidents/2024-09-28 cr2-eqsin down (7 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2024-09-28_cr2-eqsin_down

```

20:24:51 <+icinga-wm> PROBLEM - Host cr2-eqsin.mgmt is DOWN: PING CRITICAL - Packet loss = 100%
20:24:52 <+icinga-wm> PROBLEM - Host cr2-eqsin is DOWN: PING CRITICAL - Packet loss = 100%
20:24:52 <+icinga-wm> PROBLEM - Host cr2-eqsin IPv6 is DOWN: PING CRITICAL - Packet loss = 100%
20:25:12 <+jinxer-wm> FIRING: [2x] SystemdUnitFailed: prometheus-ethtool-exporter.service on kubestage2001:9100 -
                	https://wikitech.wikimedia.org/wiki/Monitoring/check_systemd_state - https://grafana.wikimedia.org/d/g-AaZRFWk/systemd-status -
                	https://alerts.wikimedia.org/?q=alertnam
```

### 17. Incidents/2022-04-26 cr2-eqord down (5 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2022-04-26_cr2-eqord_down

```
Apr 25 17:32:42 cr2-eqord fpc0 MQSS(0): CHMAC0: Detected Ethernet MAC Remote Fault Delta Event for Port 5 (xe-0/1/5) 
Apr 26 05:11:57 cr2-eqord fpc0 MQSS(0): CHMAC0: Detected Ethernet MAC Remote Fault Delta Event for Port 3 (xe-0/1/3)
Apr 26 05:11:57 cr2-eqord fpc0 MQSS(0): CHMAC0: Detected Ethernet MAC Local Fault Delta Event for Port 0 (xe-0/1/0)
Apr 26 07:15:19 cr2-eqord fpc0 MQSS(0): CHMAC0: Cleared Ethernet MAC Remote Fault Delta Event for Port 3 (xe-0/1/3)
Apr 26 07:15:47 cr2-eqord fpc0 MQSS(0): CHMAC0: Cleared Ethernet MAC Local Fault Delta Event for Port 0 (xe-0/1/0)
```

### 18. Incidents/20151214-Math-and-Mathoid (4 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/20151214-Math-and-Mathoid

```

[2015-12-14T11:03:44Z] PROBLEM - mathoid endpoints health on sca1001 is CRITICAL: / is CRITICAL: Could not fetch url http://10.64.32.153:10042/: Timeout on connection while downloading http://10.64.32.153:10042/
[2015-12-14T11:05:33Z] RECOVERY - mathoid endpoints health on sca1001 is OK: All endpoints are healthy
[2015-12-14T11:23:43Z] PROBLEM - mathoid endpoints health on sca1002 is CRITICAL: CHECK_NRPE: Socket timeout after 10 seconds.
[2015-12-14T12:25:33Z] RECOVERY - mathoid endpoints health on sca1002 is OK: All endpoints are healthy

```

### 19. Incidents/2017-01-19 Labstore (4 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2017-01-19_Labstore

```

Jan 19 21:35:29  asw-c-eqiad fpc1 MRVL-L2:mrvl_fdb_mac_entry_mc_set(),1089:Sanity Checks Failed(Invalid Params:-2)
Jan 19 21:35:29  asw-c-eqiad fpc3 MRVL-L2:mrvl_fdb_mac_entry_mc_set(),1089:Sanity Checks Failed(Invalid Params:-2)
Jan 19 21:35:29  asw-c-eqiad fpc3 MRVL-L2:mrvl_fdb_mac_entry_rebake(),482:fdb_mac_entry_mc_set() failed(-1)
Jan 19 21:35:29  asw-c-eqiad fpc3 RT-HAL,rt_entry_topo_handler,4121: l2_halp_vectors->l2_entry_rebake failed

```

### 20. Incidents/2017-03-23 wikibase (4 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2017-03-23_wikibase

```

02:05 <icinga-wm> PROBLEM - HHVM rendering on mw1256 is CRITICAL: HTTP CRITICAL: HTTP/1.1 500 Internal Server Error - 50620 bytes in 7.848 second response time
02:05 <icinga-wm> PROBLEM - HHVM rendering on mw1237 is CRITICAL: HTTP CRITICAL: HTTP/1.1 500 Internal Server Error - 50620 bytes in 7.895 second response time
02:05 <icinga-wm> PROBLEM - HHVM rendering on mw1189 is CRITICAL: HTTP CRITICAL: HTTP/1.1 500 Internal Server Error - 50620 bytes in 7.998 second response time
02:05 <icinga-wm> PROBLEM - HHVM rendering on mw1245 is CRITICAL: HTTP CRITICAL: HTTP/1.1 500 Internal Server Error - 5
```

### 21. Incidents/2018-07-28 eventlogging (4 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2018-07-28_eventlogging

```

(gdb) thread apply all py-bt

Thread 18 (Thread 0x7f406e435700 (LWP 2053)):
Traceback (most recent call first):
  Waiting for the GIL
  File "/usr/lib/python2.7/threading.py", line 359, in wait
    _sleep(delay)
  File "/usr/lib/python2.7/dist-packages/kafka/coordinator/base.py", line 965, in _run_once
    self.coordinator._lock.wait(self.coordinator.config['retry_backoff_ms'] / 1000)
  File "/usr/lib/python2.7/dist-packages/kafka/coordinator/base.py", line 910, in run
    self._run_once()
  File "/usr/lib/python2.7/threading.py", line 801, in __bootstrap_inner
    self.run()
  File "/usr/lib
```

### 22. Incidents/2022-09-15 sessionstore quorum issues (4 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2022-09-15_sessionstore_quorum_issues

```

12:31 <+icinga-wm> PROBLEM - Sessionstore eqiad on sessionstore.svc.eqiad.wmnet is CRITICAL: /sessions/v1/{key} (Store value for key) is CRITICAL: Test Store value for key returned the unexpected status 500 (expecting: 201) https://www.mediawiki.org/wiki/
Kask
12:35 <+icinga-wm> PROBLEM - MediaWiki centralauth errors on graphite1004 is CRITICAL: CRITICAL: 60.00% of data above the critical threshold [1.0] https://wikitech.wikimedia.org/wiki/Application_servers https://grafana.wikimedia.org/d/000000438/mediawiki-
alerts?panelId=3&fullscreen&orgId=1
12:40 <+icinga-wm> PROBLEM - MediaWiki edit se
```

### 23. Incidents/2023-01-24 sessionstore quorum issues (4 log-like lines)
https://wikitech.wikimedia.org/wiki/Incidents/2023-01-24_sessionstore_quorum_issues

```

...
{"msg":"Error writing to storage (Cannot achieve consistency level LOCAL_QUORUM)","appname":"sessionstore","time":"2023-01-24T21:10:27Z","level":"ERROR","request_id":"ea9a0eef-256d-4eb1-bfd5-863a66aacee9"}
{"msg":"Error reading from storage (Cannot achieve consistency level LOCAL_QUORUM)","appname":"sessionstore","time":"2023-01-24T21:10:27Z","level":"ERROR","request_id":"58ad97ee-0025-4701-b288-4df39a38eb8a"}
...

```


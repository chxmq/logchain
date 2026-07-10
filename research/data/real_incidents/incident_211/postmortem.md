# Wikimedia: Commons primary database contention (2021-04-27)
Root Cause: Severe InnoDB contention (long semaphore waits blocking the thread pool) on the s4 primary db1138 made Wikimedia Commons unavailable or slow from 10:28 to 11:43 and forced unscheduled read-only mode; the primary required a restart with a forced kill before service recovered.
Evidence: mysqld journal shows 'Threadpool has been blocked for 30 seconds' and 'InnoDB: Warning: a long semaphore wait'; replica alerts show MariaDB Replica IO errors reconnecting to db1138.
Source: https://wikitech.wikimedia.org/wiki/Incidents/2021-04-27_Commons_wiki_primary_db (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

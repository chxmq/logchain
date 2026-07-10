# Wikimedia: DeleteLocalPasswords replication lag (2018-10-01)
Root Cause: The MediaWiki maintenance script DeleteLocalPasswords.php lacked a waitForReplication call; run against commons and dewiki it updated over a million rows in large transactions, saturating replication and forcing an extended read-only period and slow requests on Commons and other wikis.
Evidence: Icinga MariaDB slave-lag alerts climbing past 300-440 seconds across s4/s5 replicas (db2090, db2073, db1102, db1110, ...).
Source: https://wikitech.wikimedia.org/wiki/Incidents/2018-10-01_DeleteLocalPasswords (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

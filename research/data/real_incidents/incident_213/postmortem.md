# Wikimedia: partial rack failure in codfw (2021-04-06)
Root Cause: A faulty network switch caused partial failure of one codfw rack around 17:00 UTC: eight hosts (elastic, swift ms-be, kafka-logging, memcached, thanos-fe, cp) became unreachable for about an hour until they were moved to new switch ports, reducing redundancy or capacity for the affected services.
Evidence: Icinga host-DOWN alerts at 17:01 for cp2036, elastic2045, ms-be2034 and five more hosts, all with 100% packet loss.
Source: https://wikitech.wikimedia.org/wiki/Incidents/2021-04-06_partial_rack_codfw (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

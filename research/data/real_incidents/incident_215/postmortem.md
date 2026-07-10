# Wikimedia: WDQS failed deployment (2020-05-05)
Root Cause: A failed deployment took all Wikidata Query Service instances down for about 5 minutes: the deployed code had removed the serialVersionUID field from Blazegraph's WKTSerializer class (breaking serialization compatibility Blazegraph depended on), compounded by an incorrectly executed deployment procedure following a failed deploy the previous day.
Evidence: Icinga shows 'Check systemd state ... degraded' and Query Service HTTP port CRITICAL across wdqs hosts in both data centers.
Source: https://wikitech.wikimedia.org/wiki/Incidents/2020-05-05_wdqs-deploy (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

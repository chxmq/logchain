# Wikimedia: Etherpad crash under scanner traffic (2014-07-14)
Root Cause: An external client ran a scanner script against the service host; scanner-driven requests triggered a failed assertion in Etherpad's Changeset code ("Can't have op.lines of 2 in attribution lines"), crashing the backend daemon twice for ~10 minutes total downtime.
Evidence: Apache error log shows a single client (83.206.173.212) probing hundreds of nonexistent paths; Etherpad console log shows the assertion error and graceful shutdown at 19:50:31.
Source: https://wikitech.wikimedia.org/wiki/Incidents/20140714-Etherpad (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

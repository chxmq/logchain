# Wikimedia: Wikibase bad class reference fatals (2017-03-23)
Root Cause: A Wikibase commit that also moved unrelated magic-word code contained a bad class reference (missing namespace declaration); executing that code path produced PHP fatal errors. The magic word had no unit tests, so CI did not catch it, and affected pages returned HTTP 500 from HHVM app servers.
Evidence: Icinga 'HHVM rendering' CRITICAL alerts with HTTP/1.1 500 responses across mw app servers at 02:05.
Source: https://wikitech.wikimedia.org/wiki/Incidents/2017-03-23_wikibase (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

# Wikimedia: asw-b2-codfw switch failure (2023-01-14)
Root Cause: Access switch asw-b2-codfw suffered a hardware failure; the virtual-chassis master failed over to b7 as designed, but every server in rack B2 stayed offline, and lvs2008 reached all of row B via the failed switch, complicating recovery. Swift and Thanos frontends in B2 were depooled, leaving the site at reduced redundancy.
Evidence: Icinga host-DOWN alert flood (cp2031, ms-be2046, elastic2041, kafka-logging2002, mc2043, thanos-fe2002, ...) with 100% packet loss — the classic single-switch blast radius signature.
Source: https://wikitech.wikimedia.org/wiki/Incidents/2023-01-14_asw-b2-codfw_failure (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

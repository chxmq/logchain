# Wikimedia: cr2-eqsin core router failure (2024-09-28)
Root Cause: Core router cr2-eqsin went down due to hardware failure (disk 0); recovery was prolonged because the router came back with a very outdated configuration loaded from the past, requiring the site to stay depooled until the config was restored.
Evidence: Icinga host-DOWN alerts for cr2-eqsin, its management interface, and IPv6 address at 20:24, followed by OSPF and RIPE-probe alerts.
Source: https://wikitech.wikimedia.org/wiki/Incidents/2024-09-28_cr2-eqsin_down (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

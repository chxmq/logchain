# Wikimedia: cr2-eqord isolated by fiber cut plus maintenance (2022-04-26)
Root Cause: A fiber cut took down the Telia transport from eqord to eqiad on April 25; a scheduled Telia maintenance at 05:00 the next morning then took down the remaining eqord transports (to codfw and ulsfo), leaving the eqord network equipment entirely unreachable. No end-user impact: traffic naturally routed to codfw and ulsfo directly.
Evidence: router logs show 'CHMAC0: Detected Ethernet MAC Remote Fault Delta Event' on xe-0/1/5 at the fiber cut (Apr 25 17:32) and on xe-0/1/3 at the maintenance window (Apr 26 05:11).
Source: https://wikitech.wikimedia.org/wiki/Incidents/2022-04-26_cr2-eqord_down (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

# Hachyderm: cascading failures from two dying disks under viral growth (2022-11)
Root Cause: Two failing 2TB drives (/dev/sdg, /dev/sdh) on the primary on-premises server hosted both media storage and PostgreSQL via ZFS; their IOPS saturated to 100% under November 2022's 30,000-user growth, making NFS clients pathologically slow and cascading into site-wide failures, which forced an emergency migration to Hetzner.
Evidence: df -h output from the primary server (alice) during the incident and the drive inventory notes; IOPS saturation was identified on the two drives moments before each cascade.
Source: https://community.hachyderm.io/blog/2022/12/03/leaving-the-basement/ (logs copied verbatim from the published post)

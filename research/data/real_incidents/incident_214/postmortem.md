# Wikimedia: labsdb1002 disk failure (2016-02-14)
Root Cause: labsdb1002 suffered a disk failure: XFS detected log I/O errors and shut down the filesystem hosting several tools databases; the volume could not be remounted and the database server was depooled pending disk replacement.
Evidence: kernel log 'XFS (dm-1): Log I/O Error Detected. Shutting down filesystem'; Icinga shows mysqld process count zero and /srv inaccessible with input/output errors.
Source: https://wikitech.wikimedia.org/wiki/Incidents/20160214-labsdb1002 (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

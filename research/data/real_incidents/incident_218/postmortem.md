# Wikimedia: Math/Mathoid rendering failures (2015-12-14)
Root Cause: A MathJax bug in Mathoid, combined with a bug introduced in the Math extension when switching to RESTBase, caused wiki pages containing nested TeX constructs to fail to render for logged-in users who had selected MathML rendering.
Evidence: Icinga alerts for mathoid endpoint health on sca1001 (connection timeouts) flapping PROBLEM/RECOVERY.
Source: https://wikitech.wikimedia.org/wiki/Incidents/20151214-Math-and-Mathoid (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

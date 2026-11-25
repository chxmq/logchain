"""The hardened analysis pipeline the web service runs.

It wraps the parsing/correlation core (``app.log_parser``,
``app.graph_generator``), which stays exactly as the benchmark experiments
measured it, with the steps a service facing untrusted input needs: bounded
ingestion, secret redaction, checking model output against the source,
level and timestamp repair, context budgeting, and tenant-scoped retrieval.

Every regular expression in this package is written to run in time linear
in its input; ``tests/test_regex_safety.py`` holds them to that.
"""

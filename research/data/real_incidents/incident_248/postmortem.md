# Slack: EOFError storm from undetected remote connection closes (2024-07)
Root Cause: AWS database proxies close connections 24 hours after creation regardless of activity, and Slack's asyncio MySQL client detected closure only via StreamWriter.is_closing() -- which stays false on a remote-initiated close -- instead of StreamReader.at_eof(); queries then reused dead connections and failed with EOFError across the fleet.
Evidence: production Python traceback in core/mysql.py __read_result_set raising EOFError while reading the result set from a connection the proxy had already closed.
Source: https://slack.engineering/were-all-just-looking-for-connection/ (logs copied verbatim from the published post)

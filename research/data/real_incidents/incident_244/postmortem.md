# pckt: outage from unbounded goroutine fan-out exhausting ephemeral ports (2026-04)
Root Cause: The GetPostRecord endpoint spawned an unbounded goroutine per record (no errgroup limit); large batches created 15,000-20,000 concurrent connections whose TIME_WAIT sockets exhausted ephemeral TCP ports, so memcached dials failed with 'bind: address already in use' and the service spiraled through excessive logging, GC pressure, and OOM kills.
Evidence: production ERROR log showing memcached dial failure 'bind: address already in use' on the loopback ephemeral range.
Source: https://pckt.blog/b/jcalabro/april-2026-outage-post-mortem-219ebg2 (logs copied verbatim from the published post)

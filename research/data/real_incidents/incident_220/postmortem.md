# Wikimedia: EventLogging regex GIL stall (2018-07-28)
Root Cause: EventLogging processors stopped when a user-agent-recognition regex took pathologically long on certain Kafka events; the regex kept the consuming thread busy holding the Python GIL, starving the Kafka heartbeat thread, so consumers fell out of the consumer group and processing halted.
Evidence: gdb py-bt thread dump shows worker threads 'Waiting for the GIL' while the consumer thread is stuck in regex matching inside the Kafka consumer loop.
Source: https://wikitech.wikimedia.org/wiki/Incidents/2018-07-28_eventlogging (Wikimedia incident documentation, CC BY-SA; logs copied verbatim)

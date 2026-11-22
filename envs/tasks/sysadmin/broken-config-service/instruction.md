# metrics-agent won't start

`metricsctl start` should start the metrics agent, which serves Prometheus metrics on port 9100. It exits right away instead. It logs to `/var/log/metrics-agent.log`; its config is `/etc/metrics/agent.ini`.

Fix the configuration so `metricsctl start` works and `http://127.0.0.1:9100/metrics` is served. Keep a 30-second collection interval and keep all the other settings. Do not edit the agent's code in `/opt/metrics`.

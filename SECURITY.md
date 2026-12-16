# Security policy

trafficmap reads data that attackers control and keeps a log of visitors, so security reports are welcome.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's private vulnerability reporting: the **Security** tab of this repository, then **Report a vulnerability**. Include what an attacker can do, the steps to reproduce and the version (commit) you tested.

We aim to answer within 7 days. Fixed issues are credited in the release notes unless you prefer otherwise.

## Scope

In scope: anything in this repository, including the default configuration (for example a way for a crafted request line to break the log pipeline, reach a service on the internal network or leak data from Grafana).

Out of scope: vulnerabilities in Grafana, Loki, Alloy, Prometheus or docker-socket-proxy themselves (report those upstream), and setups that publish Grafana, Loki or Prometheus against the advice in the README.

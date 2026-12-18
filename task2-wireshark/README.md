# Task 2 – Wireshark Analysis and Firewall Rules

Analysis of the provided capture `exam.pcap` (22,650 frames, about 14.6 MB, about 200 seconds). Scenario from the brief: the capture was taken from our network, which has two redundant Internet connections, because of unusual external traffic.

| File | Content |
|---|---|
| [`analysis/methodology.md`](analysis/methodology.md) | Tools, views and filters used |
| [`analysis/findings.md`](analysis/findings.md) | Findings per layer, with the evidence for each |
| [`analysis/firewall-rules.md`](analysis/firewall-rules.md) | Ordered PERMIT/DROP rule set with reasons |
| [`analysis/report-summary.md`](analysis/report-summary.md) | Short summary used in the report |
| [`screenshots/`](screenshots/) | Evidence |

## Screenshots

| File | Wireshark view |
|---|---|
| `protocol-hierarchy.png` | Statistics → Protocol Hierarchy |
| `endpoints-ethernet.png` | Statistics → Endpoints → Ethernet |
| `conversations-ipv4.png` | Statistics → Conversations → IPv4 |
| `dns-filter.png` | Display filter `dns` |
| `http-filter.png` | Display filter `http` |
| `unusual-traffic.png` | Display filter `tcp.port != 80 && tcp.port != 443 && tcp.port != 53` (XMPP on 5222) |

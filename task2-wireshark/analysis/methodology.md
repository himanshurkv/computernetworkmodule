# Methodology

The capture `exam.pcap` was opened in Wireshark and analysed layer by layer: from overall statistics down to individual packets.

## 1. Overview statistics

| Wireshark view | Purpose | Screenshot |
|---|---|---|
| Statistics → Capture File Properties | Duration, number of frames, size | – |
| Statistics → Protocol Hierarchy | Which protocols exist and their share of frames and bytes | `protocol-hierarchy.png` |
| Statistics → Endpoints → Ethernet | MAC addresses, vendors, traffic volume (identifies the gateway) | `endpoints-ethernet.png` |
| Statistics → Endpoints → IPv4 | Internal vs external hosts | – |
| Statistics → Conversations → IPv4 / TCP | Who talks to whom, how much, how long, in which direction | `conversations-ipv4.png` |
| Statistics → I/O Graph | Traffic over time, bursts | – |

## 2. Display filters

| Filter | Purpose |
|---|---|
| `dns` | Domain lookups → applications and websites used |
| `dns && ip.src == 10.0.2.3` | DNS behaviour of the misconfigured host |
| `http` | Unencrypted web traffic: URLs, User-Agent, cookies |
| `http.request.uri contains "q="` | Search queries visible in plain text |
| `tls.handshake.extensions_server_name` | Server names (SNI) of encrypted connections |
| `tcp.port != 80 && tcp.port != 443 && tcp.port != 53` | Non-standard services (found XMPP on 5222) |
| `tcp.flags.syn == 1 && tcp.flags.ack == 0` | New TCP connections and who started them |
| `tcp.flags.syn == 1 && tcp.flags.ack == 0 && !(ip.src == 10.0.2.0/24)` | Inbound connection attempts from the Internet |
| `ftp` / `ftp.request.command == "USER"` | Plain-text file transfer and credentials |
| `rtmpt`, `xmpp` | Flash streaming, chat |
| `ssdp || nbns || llmnr || mdns || browser` | Local discovery protocols |
| `data || _ws.malformed` | Undecoded or malformed payloads |

## 3. Interpretation rules

* Addresses in `10.0.0.0/8`, `172.16.0.0/12` and `192.168.0.0/16` are private (RFC 1918) and treated as internal.
* The MAC address seen in almost every frame is taken as the default gateway.
* Vendors were read from the MAC OUI prefix (Wireshark name resolution).
* External IPs were attributed to organisations via the DNS answers in the capture (e.g. `ad.doubleclick.net → 74.125.225.156`), not guessed.
* A finding is only reported when a screenshot or filter result supports it. Open questions are marked **[verify]** in `findings.md`.

## 4. From findings to firewall rules

Each unwanted protocol or behaviour in `findings.md` maps to at least one rule in `firewall-rules.md`. The rule set is stateful and default-deny, and is applied to both Internet uplinks.

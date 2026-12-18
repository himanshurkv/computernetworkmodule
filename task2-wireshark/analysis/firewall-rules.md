# Firewall Rules

## Assumptions

* Internal LAN: `10.0.2.0/24`. Gateway and internal DNS resolver: `10.0.2.1`.
* Two redundant Internet uplinks: **WAN1** and **WAN2**. The same rule set is applied to both, so traffic is filtered identically whichever link is active.
* The firewall is **stateful**: rules are checked top to bottom, the first match wins, and replies to allowed connections are matched by rule 1.
* Default policy: **deny** (rule 30). Everything not explicitly allowed is dropped and logged.

## Rule set

| # | Action | Interface / direction | Source | Destination | Protocol / port | Reason (evidence) |
|---:|---|---|---|---|---|---|
| 1 | PERMIT | any | any | any | state ESTABLISHED, RELATED | Replies to connections started from inside. Without this, rule 30 would block all answers |
| 2 | DROP | any | any | any | state INVALID | Packets that belong to no connection (e.g. stray ACKs, malformed packets) |
| **Anti-spoofing (WAN1 and WAN2, inbound)** | | | | | | |
| 3 | DROP + LOG | WAN in | 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 | any | any | Private source addresses can never legally arrive from the Internet |
| 4 | DROP + LOG | WAN in | 127.0.0.0/8, 0.0.0.0/8, 169.254.0.0/16, 224.0.0.0/4 | any | any | Loopback, "this network", link-local and multicast sources are spoofed |
| 5 | DROP + LOG | LAN in | NOT 10.0.2.0/24 | any | any | Egress anti-spoofing: only our own addresses may leave |
| **Block inbound connections (WAN1 and WAN2)** | | | | | | |
| 6 | DROP + LOG | WAN in | any | 10.0.2.0/24 | TCP flags SYN (new) | No internal host offers services to the Internet; inbound connection attempts are the "unusual external traffic" |
| **Local protocols must not cross the border** | | | | | | |
| 7 | DROP | WAN in/out | any | any | UDP 137–138, TCP 139, TCP 445 | NetBIOS/SMB (seen: NetBIOS-NS, SMB MailSlot) |
| 8 | DROP | WAN in/out | any | any | UDP 1900 | SSDP/UPnP (seen: 57 frames); blocks UPnP abuse |
| 9 | DROP | WAN in/out | any | any | UDP 5353, UDP 5355 | mDNS and LLMNR (seen) |
| 10 | DROP | WAN in/out | any | any | TCP/UDP 17500 | Dropbox LAN sync (seen: 28 frames) |
| **DNS: internal resolver only** | | | | | | |
| 11 | PERMIT | LAN in | 10.0.2.0/24 | 10.0.2.1 | UDP/TCP 53 | Clients resolve names via the internal resolver |
| 12 | PERMIT | WAN out | 10.0.2.1 | approved upstream DNS servers | UDP/TCP 53 | Only the resolver talks to Internet DNS |
| 13 | DROP + LOG | LAN in | 10.0.2.0/24 | any | UDP/TCP 53 | Blocks hard-coded foreign DNS (seen: 10.0.2.3 → 192.168.1.1) and DNS tunnelling |
| **Insecure or unwanted applications** | | | | | | |
| 14 | DROP + LOG | LAN → WAN | 10.0.2.0/24 | any | TCP 20–21 | FTP, plain-text passwords (seen: 22 frames). Use SFTP/FTPS instead |
| 15 | DROP | LAN → WAN | 10.0.2.0/24 | any | TCP 23 | Telnet, plain text |
| 16 | DROP | LAN → WAN | 10.0.2.0/24 | any | TCP 1935 | RTMP / Flash streaming (seen: 12 frames) |
| 17 | DROP | LAN → WAN | 10.0.2.0/24 | any | TCP 5222–5223 | XMPP/Google Talk (seen). Change to PERMIT if company policy allows chat |
| 18 | DROP + LOG | LAN → WAN | 10.0.2.0/24 | any | TCP 25 | Outbound SMTP: only the mail server may send mail (stops spam bots) |
| **Allowed outbound services** | | | | | | |
| 19 | PERMIT | LAN → WAN | 10.0.2.0/24 | any | TCP 443, UDP 443 | HTTPS and QUIC |
| 20 | PERMIT | LAN → WAN | 10.0.2.0/24 | any | TCP 80 | HTTP, still needed by many sites. Better: force through a web proxy |
| 21 | PERMIT | LAN → WAN | 10.0.2.0/24 | approved NTP servers | UDP 123 | Time synchronisation |
| 22 | PERMIT | LAN → WAN | 10.0.2.0/24 | any | TCP 587, 993 | Mail submission and IMAPS (encrypted mail) |
| **Network control** | | | | | | |
| 23 | PERMIT | LAN in | 0.0.0.0, 10.0.2.0/24 | 255.255.255.255, 10.0.2.1 | UDP 67–68 | DHCP on the LAN only (seen: 15 frames) |
| 24 | PERMIT | LAN → WAN | 10.0.2.0/24 | any | ICMP echo-request | Outgoing ping for troubleshooting |
| 25 | PERMIT | WAN in | any | WAN addresses | ICMP types 3 (unreachable), 11 (time exceeded) | Needed for path-MTU discovery and traceroute; echo-request from outside is not allowed |
| 26 | PERMIT | WAN in | ISP monitoring addresses | WAN addresses | ICMP echo-request | Lets each ISP check its uplink, needed for failover between WAN1 and WAN2 |
| **Default** | | | | | | |
| 30 | DROP + LOG | any | any | any | any | Default deny |

## Notes

* **Order matters.** The specific DROP rules (13–18) come before the general PERMIT rules (19–22). Otherwise, for example, rule 19 would never stop DNS-over-TCP-443 tricks, and rule 13 must come after rule 11 so the internal resolver still works.
* **Domain-based blocking** (ad and tracking domains such as `ad.doubleclick.net`) cannot be done in a packet filter, because these services share IP addresses with useful Google services. It belongs in the DNS resolver on `10.0.2.1` (a blocklist) or in a web proxy.
* **Both uplinks:** the rules are written per *zone* (WAN, LAN), not per physical link, so failover does not open a gap. NAT on each WAN interface hides the internal addresses.
* **Logging** on the DROP rules for spoofing, inbound SYN, foreign DNS and FTP gives early warning if the unusual traffic returns.

## Example (Linux nftables, excerpt)

```text
table inet filter {
  chain forward {
    type filter hook forward priority 0; policy drop;
    ct state established,related accept                       # rule 1
    ct state invalid drop                                      # rule 2
    iifname { "wan1", "wan2" } ip saddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 } log prefix "SPOOF " drop  # rule 3
    iifname { "wan1", "wan2" } ct state new log prefix "IN-NEW " drop                                          # rule 6
    udp dport { 137, 138, 1900, 5353, 5355, 17500 } drop      # rules 7-10
    tcp dport { 139, 445, 17500 } drop
    iifname "lan" ip saddr 10.0.2.0/24 ip daddr != 10.0.2.1 meta l4proto { tcp, udp } th dport 53 log prefix "DNS-BYPASS " drop  # rule 13
    iifname "lan" tcp dport { 20, 21, 23, 25, 1935, 5222, 5223 } drop   # rules 14-18
    iifname "lan" oifname { "wan1", "wan2" } tcp dport { 80, 443, 587, 993 } accept    # rules 19-22
    iifname "lan" oifname { "wan1", "wan2" } udp dport { 443, 123 } accept
    log prefix "DEFAULT-DROP " drop                           # rule 30
  }
}
```

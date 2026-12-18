# Wireshark Findings

Every finding names the screenshot it comes from. Items marked **[verify]** are leads that still need to be checked in the capture file itself before they go into the final report.

## 1. Overview (protocol-hierarchy.png)

| Measure | Value |
|---|---|
| Frames | 22,650 |
| Bytes | 14,654,556 (about 14.6 MB) |
| IPv4 / IPv6 | 99.7% / 0.2% of frames |
| TCP / UDP (IPv4) | 96.0% / 3.7% of frames |

Application protocols found, grouped by layer:

| Layer | Protocol | Frames | Comment |
|---|---|---|---|
| Link | ARP | 34 | Normal LAN address resolution |
| Network | IPv6 (UDP only) | 43 | SSDP, mDNS, LLMNR, DHCPv6 – hosts have IPv6 enabled |
| App (UDP) | DNS | 708 | Name resolution, details in section 4 |
| App (UDP) | DHCP | 15 | Address assignment |
| App (UDP) | SSDP (UPnP) | 39 + 18 | Device discovery; must never reach the Internet |
| App (UDP) | NetBIOS-NS, SMB MailSlot / Windows Browser | 22 + 6 | Windows host discovery – Windows machine on the LAN |
| App (UDP) | mDNS, LLMNR | 7 + 12 | Local name resolution (Apple/Windows) |
| App (UDP) | Dropbox LAN sync discovery | 28 | Dropbox client installed; broadcasts on UDP 17500 |
| App (TCP) | HTTP | 2,196 frames, **16.9% of bytes** | Unencrypted web traffic; includes the largest transfers |
| App (TCP) | TLS | 1,426 frames, 12.3% of bytes | Encrypted web/mail/chat |
| App (TCP) | XMPP | 5 | Google Talk / Gmail chat, port 5222 |
| App (TCP) | RTMP | 12 | Real Time Messaging Protocol – Flash video/streaming, normally TCP 1935 |
| App (TCP) | FTP | 22 | Plain-text file transfer (credentials sent unencrypted) |
| – | Malformed packets | 4 | Packets Wireshark could not decode **[verify]** |
| – | TCP "Data" (no dissector) | 187 | Payload on ports Wireshark does not recognise **[verify: which ports/hosts]** |

Inside HTTP, the content types are images (JPEG 210, PNG 109, GIF 150 frames), JSON, XML, form posts and Action Message Format (Flash). "Line-based text data" is 85% of the HTTP bytes, i.e. web pages and scripts.

**Meaning:** this is a capture of ordinary desktop users browsing the web, with background services (Dropbox, Google Talk, Windows/UPnP discovery). Plain-text protocols (HTTP, FTP) and Flash (RTMP/AMF) are the main security concerns.

## 2. Hosts and topology (endpoints-ethernet.png, conversations-ipv4.png, http-filter.png)

### Link layer (MAC addresses)

| MAC | Vendor (OUI) | Frames | Interpretation |
|---|---|---|---|
| `00:26:08:e5:66:07` | Apple | 22,507 | In almost every frame → the **router/default gateway** |
| `04:0c:ce:d8:0f:fa` | Apple | 19,744 | Busiest client → most likely `10.0.2.2` **[verify with `eth.addr == 04:0c:ce:d8:0f:fa`]** |
| `8c:a9:82:50:f0:a6` | Intel | 2,846 | Laptop with Intel Wi-Fi card; shown in http-filter.png as source of `10.0.2.3` |
| `00:12:17:31:10:7c`, `00:1f:6d:e8:18:00` | – | 10 each | Receive only; other LAN devices **[verify]** |
| `01:00:5e:…`, `33:33:…`, `ff:ff:…` | – | – | IPv4 multicast, IPv6 multicast and broadcast |

### Network layer (IP addresses)

| Address | Role | Evidence |
|---|---|---|
| `10.0.2.0/24` | Internal LAN | All internal hosts |
| `10.0.2.1` | Gateway and DNS resolver for `10.0.2.2` | Answers DNS queries (dns-filter.png) |
| `10.0.2.2` | Internal client, most traffic | NYTimes browsing, ads, Gmail/XMPP |
| `10.0.2.3` | Internal client (Windows 7 laptop, Intel NIC) | HTTP User-Agent `Windows NT 6.1; WOW64` |
| `10.0.2.255`, `255.255.255.255` | Broadcast | NetBIOS, DHCP, Dropbox discovery |
| `224.0.0.251`, `224.0.0.252`, `239.255.255.250` | Multicast | mDNS, LLMNR, SSDP |
| `192.168.1.1` | DNS server configured on `10.0.2.3` – **never answers** | See section 3 |

### Topology (reconstructed)

```mermaid
flowchart LR
    ISP1(("Internet<br/>uplink 1"))
    ISP2(("Internet<br/>uplink 2<br/>[verify]"))
    R["Router / gateway<br/>10.0.2.1<br/>MAC 00:26:08:e5:66:07 (Apple)"]
    H2["10.0.2.2<br/>MAC 04:0c:ce:d8:0f:fa<br/>web, Gmail/XMPP"]
    H3["10.0.2.3<br/>Windows 7, Intel NIC<br/>Dropbox, web, ads"]
    X["192.168.1.1<br/>(not reachable)"]
    ISP1 --- R
    ISP2 -.- R
    R --- H2
    R --- H3
    H3 -. "35 DNS queries,<br/>0 replies" .-> X
```

The capture shows a single gateway MAC, so both uplinks probably terminate on the same router, or the second uplink was idle during the capture. This should be stated as an assumption in the report.

## 3. Misconfigured host 10.0.2.3 (dns-filter.png, conversations-ipv4.png)

* `10.0.2.3` sends its DNS queries to `192.168.1.1`. The conversations table shows **35 packets from 10.0.2.3 to 192.168.1.1 and 0 packets back**.
* Its queries carry the search suffix `eecs.umich.edu` (e.g. `d.dropbox.com.eecs.umich.edu`, `notify20.dropbox.com.eecs.umich.edu`).
* It also keeps re-sending the same query (`notify20.dropbox.com` at 11.2 s, 16.2 s and 21.2 s).

**Interpretation:** this laptop was configured on another network (a University of Michigan department network, 192.168.1.x) and brought into ours. Its DNS server and search domain are stale. It works only partly. This is a classic "foreign device on the LAN" finding: the device was not provisioned by our DHCP, or it ignores it.

**[verify]** Does `10.0.2.3` get any DNS answers from another server? Filter: `ip.src == 10.0.2.3 && dns.flags.response == 0`, then `dns && ip.dst == 10.0.2.3`.

## 4. Applications and users (dns-filter.png, http-filter.png, unusual-traffic.png)

| Application | Host | Evidence | What it reveals |
|---|---|---|---|
| Dropbox | 10.0.2.3 | DNS `d.dropbox.com`, `notify20.dropbox.com`; LAN sync broadcasts | Cloud file sync; data can leave the company |
| News browsing | 10.0.2.2 | DNS `nytimes.com`, `css.nyt.com`, `js.nyt.com`, `graphics8.nytimes.com` | Private web use |
| Advertising/tracking | both | `ad.doubleclick.net`, `pagead2.googlesyndication.com`, `s0.2mdn.net`; HTTP `GET /BurstingPipe/adServer.bs` to 63.241.108.124 with a `usercookie` | Tracking cookies sent in plain text |
| Google search | 10.0.2.3 | HTTP `GET /s?...pq=get off my wifi&q=is my wi...` to 74.125.225.212 | **Search queries readable in plain text** |
| Gmail / Google Talk | 10.0.2.2 | TCP 5222 to 74.125.142.125: `STREAM gmail.com` → `STARTTLS` → TLS `Client Hello (SNI=gmail.com)` | XMPP chat; upgraded to TLS, so content is protected |
| Flash content | – | RTMP, AMF in protocol hierarchy | Outdated plug-in, common malware vector |

**The user had just searched "get off my wifi"** (`pq=`, previous query) and was typing a new query, "is my wi…" (`q=`), which the autocomplete requests reveal character by character. This suggests the user had noticed an unknown device on the network, which fits the brief's "unusual traffic" scenario and the stray laptop `10.0.2.3` in section 3. **[verify:** which host sent these requests – the screenshot shows `10.0.2.3`.**]**

Security implications:

1. **Privacy leak:** HTTP exposes search terms, URLs, cookies and the browser/OS version (`Windows NT 6.1` = Windows 7, out of support since 2020). Anyone on the path can read or modify them.
2. **FTP** sends user name and password in plain text **[verify: `ftp.request.command == "USER" || ftp.request.command == "PASS"`]**.
3. **Discovery protocols** (SSDP, NetBIOS, LLMNR, mDNS) leak host names and services. LLMNR/NetBIOS are known credential-theft vectors (responder attacks) on a LAN.
4. **Unmanaged device** with stale configuration on the LAN.

## 5. Transport layer (conversations-ipv4.png, unusual-traffic.png)

* 211 IPv4 conversations, mostly short TCP sessions to Google (74.125.x.x), Akamai (23.x), Yahoo (98.139.x) and other CDNs.
* Many conversations from `10.0.2.3` last about 180 s with only 5 packets each way (e.g. 192.122.184.x, 204.11.109.x, 23.63.x). This pattern means long-lived idle connections with keep-alives, typical of a browser holding connections open after loading a page.
* XMPP session shows a normal TCP handshake (`SYN`, `SYN-ACK`, `ACK`, MSS 1460/1430, SACK permitted, window scaling).
* **[verify]** Look for SYNs from outside to inside: `tcp.flags.syn == 1 && tcp.flags.ack == 0 && !(ip.src == 10.0.2.0/24)`. Any hit is an inbound connection attempt and the strongest evidence for "unusual external traffic".
* **[verify]** The 187 "Data" frames and 4 malformed frames: *Statistics → Conversations → TCP* with the filter `data || _ws.malformed` to find their ports and hosts.

## 6. Summary of unusual or unwanted traffic

| # | Traffic | Why it does not belong | Firewall response |
|---|---|---|---|
| 1 | Foreign laptop 10.0.2.3 using DNS 192.168.1.1 | Stale configuration, unmanaged device | Only allow the internal resolver; NAC/DHCP reservations |
| 2 | Plain HTTP | Leaks searches, cookies, OS info | Allow but push to HTTPS; proxy for HTTP |
| 3 | FTP | Plain-text credentials | DROP |
| 4 | RTMP / Flash | Obsolete, malware vector | DROP TCP 1935 |
| 5 | Dropbox LAN sync | Data leaves company control | DROP UDP/TCP 17500 at the border |
| 6 | SSDP, NetBIOS, LLMNR, mDNS | Must never cross the border | DROP at both WAN interfaces |
| 7 | Ads/trackers | Privacy, malvertising | DNS filtering (not a packet filter) |
| 8 | XMPP 5222 | Allowed only if company policy permits chat | DROP unless approved |

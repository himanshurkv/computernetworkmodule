# Report Summary

The capture (22,650 frames, about 200 s) shows a small LAN `10.0.2.0/24` with one router (`10.0.2.1`, Apple MAC `00:26:08:e5:66:07`) and two active clients. `10.0.2.2` browses news sites and runs Gmail/Google Talk over XMPP with STARTTLS. `10.0.2.3` is a Windows 7 laptop with an Intel network card that runs Dropbox and browses over plain HTTP.

Three findings stand out:

1. **A foreign, misconfigured device.** `10.0.2.3` sends 35 DNS queries to `192.168.1.1` and gets no answer, and appends the search domain `eecs.umich.edu`. It was configured on another network and does not use our resolver.
2. **Plain-text leaks.** HTTP exposes search terms (the user had searched "get off my wifi" and was typing "is my wi…", suggesting they had noticed an intruder), tracking cookies and the outdated OS. FTP sends credentials unencrypted.
3. **Protocols that must stay local**, such as NetBIOS/SMB, SSDP/UPnP, LLMNR, mDNS and Dropbox LAN sync, are active and would be dangerous if allowed across the border.

The firewall response is a stateful, default-deny rule set applied identically to both uplinks. It includes anti-spoofing, a block on inbound connection attempts, DNS only through the internal resolver, drops for FTP, Telnet, RTMP, XMPP and outbound SMTP, and permits only HTTPS, HTTP, NTP, encrypted mail, DHCP and limited ICMP. Advertising domains are blocked at the DNS resolver, not in the packet filter.

# System Architecture

## Overview

The application is a real-time messaging system built on a **client-server architecture** over **TCP/IPv4**. One central server authenticates users, stores accounts, contacts and rooms in SQLite, and routes all traffic: room messages, private messages, invitations, presence updates and photo/file transfers. Clients never connect to each other directly.

## Architecture diagram

```mermaid
flowchart LR
    subgraph Clients
        C1["Client A<br/>client.py"]
        C2["Client B<br/>client.py"]
        C3["Client C<br/>client.py"]
    end

    subgraph Server["Chat server (server.py)"]
        L["Listener<br/>socket.accept()"]
        T["One handler thread<br/>per connection"]
        D["Dispatcher<br/>type -> handler"]
        S["Shared state (RLock)<br/>online users, rooms,<br/>active transfers"]
        LOG["logs/server.log"]
    end

    DB[("SQLite<br/>users, contacts, rooms")]

    C1 <-->|"TCP :5000<br/>length-prefixed JSON"| L
    C2 <-->|TCP| L
    C3 <-->|TCP| L
    L --> T --> D
    D <--> S
    D <--> DB
    D --> LOG
```

## Layers

| Layer | Technology | Role in this project |
|---|---|---|
| Application | Own protocol: length-prefixed JSON (`protocol.py`) | Commands, chat, contacts, file chunks |
| Transport | TCP | Reliable, ordered byte stream between client and server |
| Network | IPv4 | Addressing; works on localhost or across a LAN |
| Link/Physical | Ethernet / Wi-Fi | Provided by the operating system |

## Components

| File | Responsibility |
|---|---|
| `src/server.py` | Accepts connections, one thread per client, dispatches messages to handlers, holds shared state |
| `src/client.py` | Console UI. Main thread reads input; receiver thread prints incoming messages and writes incoming files |
| `src/protocol.py` | Frame encoding/decoding, `recv_exact`, size limits, `Connection` class with a send lock |
| `src/database.py` | SQLite access: accounts (PBKDF2 hashes), contacts, rooms |
| `src/config.py` | Defaults, `config.json`, command-line overrides, logging setup |
| `config.json` | Port, host, limits, paths, log level |
| `tests/test_chat.py` | Integration tests over real sockets |

## Concurrency model

* The server uses **one thread per client**. Each thread blocks on `recv()` for its own socket, so the code reads top to bottom and stays simple.
* All shared dictionaries (`online`, `rooms`, `transfers`) are protected by one re-entrant lock (`threading.RLock`).
* Several threads may send to the same client at once, so every socket is wrapped in a `Connection` object whose `send()` holds a per-socket lock. Without it, frames from two threads could interleave and corrupt the stream.
* The client uses two threads, so incoming messages appear while the user is typing. File uploads run in a third, short-lived thread so the user can keep chatting during a transfer.

## Why client-server instead of peer-to-peer

| Need | Client-server | Peer-to-peer |
|---|---|---|
| Unique usernames and login | One authority checks them | Needs a distributed agreement or a tracker |
| Room membership and invites | One consistent copy of state | State must be synchronised between peers |
| Users behind NAT/firewalls | Clients only make outgoing connections | Needs NAT traversal (STUN/TURN, hole punching) |
| Logging and moderation | Everything passes one point | No central view |
| Contacts and offline storage | Central database | Each peer stores its own; hard to sync |

**Trade-offs we accept:** the server is a single point of failure and a potential bottleneck, and every message takes two hops (sender → server → receiver). The server can also read every message (there is no end-to-end encryption). For a course-scale system those costs are small, and they are discussed further in `protocol.md`.

## Scalability limits

Thread-per-client works well for tens to a few hundred users. Beyond that, the memory cost of one thread per connection matters, and an event-driven design (`asyncio` or `selectors`) would scale better. SQLite also allows only one writer at a time. Both are documented as future work rather than hidden.

# Network Communication Flow

## 1. Connection, login and room chat

```mermaid
sequenceDiagram
    participant A as Client A (alice)
    participant S as Server
    participant DB as SQLite
    participant B as Client B (bob)

    Note over A,S: TCP 3-way handshake (SYN, SYN-ACK, ACK)
    A->>S: login {username, password}
    S->>DB: SELECT hash, salt
    DB-->>S: row
    S-->>A: response ok {room: general, rooms}
    S-->>B: system "alice joined the room"
    S-->>B: presence {alice, online} (if alice is in bob's contacts)

    A->>S: chat {content: "Hello"}
    S-->>A: chat {sender: alice, room: general}
    S-->>B: chat {sender: alice, room: general}
```

## 2. Private room, invitation and private message

```mermaid
sequenceDiagram
    participant A as alice
    participant S as Server
    participant B as bob

    A->>S: create_room {room: project, private: true}
    S-->>A: response ok
    A->>S: invite {to: bob, room: project}
    S-->>B: invite {sender: alice, room: project}
    S-->>A: response ok
    B->>S: join_room {room: project}
    S-->>B: response ok {users}
    A->>S: private {to: bob, content: "see you there"}
    S-->>B: private {sender: alice}
    S-->>A: response ok "Delivered to bob"
```

## 3. Photo/file transfer

```mermaid
sequenceDiagram
    participant A as alice (sender)
    participant S as Server
    participant B as bob (receiver)

    A->>A: SHA-256 of file
    A->>S: file_start {id, filename, size, sha256, to: bob}
    S->>S: check size limit, bob online
    S-->>B: file_start {id, sender, filename, size, sha256}
    S-->>A: response ok
    loop every 32 KiB
        A->>S: file_chunk {id, seq, data}
        S->>S: seq in order? bytes <= size?
        S-->>B: file_chunk {id, seq, data}
        B->>B: decode, write .part, update hash
    end
    A->>S: file_end {id}
    S->>S: received == size?
    S-->>B: file_end {id}
    B->>B: hash matches? rename .part -> file
    S-->>A: response ok "delivered"
```

If the sender disconnects mid-transfer, or a chunk arrives out of order or exceeds the announced size, the server sends `file_cancel` and the receiver deletes the partial file.

## 4. Disconnect

```mermaid
sequenceDiagram
    participant A as alice
    participant S as Server
    participant B as bob

    A->>S: logout
    S-->>A: response ok "Goodbye"
    Note over A,S: TCP FIN / ACK
    S->>S: remove from online, room; cancel alice's transfers
    S-->>B: system "alice left the chat"
    S-->>B: presence {alice, offline}
```

The same clean-up runs when the connection drops without `logout` (`recv` returns 0 bytes, connection reset, or the 300-second idle timeout).

## 5. Text description

1. The client opens a TCP connection to the server (default port 5000).
2. The user registers or logs in. Until then, the server accepts only `register`, `login` and `ping`.
3. After login, the server places the user in the default room `general` and informs room members and contacts.
4. Each request from the client is a length-prefixed JSON frame. The server's per-client thread reads it, looks up the handler by `type`, and runs it.
5. Broadcasts and private messages are forwarded by the server. Clients never talk to each other directly.
6. Requests that change state get a `response` with `ok` true/false, so the client always knows whether its action worked.
7. On disconnect, the server removes the user from all shared state and notifies others.

# Protocol Specification and Analysis

## 1. Protocol stack

| Layer | Protocol | Choice made |
|---|---|---|
| Application | Own protocol: "B205 Chat Protocol" v1 | JSON messages with a 4-byte length prefix |
| Transport | TCP | Default port 5000 (configurable) |
| Network | IPv4 | Server listens on `0.0.0.0` (all interfaces) |

## 2. Framing

TCP delivers a stream of bytes, not messages. One `send()` can arrive split across several `recv()` calls, or several messages can arrive in one `recv()`. The application therefore needs its own rule for where one message ends.

Every message is sent as one **frame**:

```text
 0               1               2               3
 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1
+---------------------------------------------------------------+
|                 Body length N (uint32, big-endian)            |
+---------------------------------------------------------------+
|                 Body: N bytes of UTF-8 JSON  ...              |
+---------------------------------------------------------------+
```

Receiver algorithm (`protocol.read_frame`):

1. Read exactly 4 bytes. If the connection closes here, it was a clean disconnect.
2. Decode N. If `N == 0` or `N > max_message_bytes` (default 256 KiB), stop: protocol error, close the connection.
3. Read exactly N bytes, looping over `recv()` until all have arrived.
4. Decode UTF-8, parse JSON, check that it is an object with a string `type` field.

## 3. Common fields

| Field | Direction | Meaning |
|---|---|---|
| `type` | both | Message type, decides which handler runs (required) |
| `timestamp` | both | Sender's local time, `YYYY-MM-DD HH:MM:SS` |
| `request` | server → client | In a `response`: which request it answers |
| `ok` | server → client | In a `response`: success flag |
| `message` | server → client | In a `response`: human-readable result |
| `data` | server → client | In a `response`: structured result (lists etc.) |

## 4. Client → server messages

| `type` | Fields | Login needed | Server reaction |
|---|---|---|---|
| `register` | `username`, `password` | no | Create account, log in, `response` |
| `login` | `username`, `password` | no | Check password, `response` with `room`, `rooms` |
| `logout` | – | yes | `response`, then server closes the connection |
| `ping` | – | no | `pong` |
| `chat` | `content` | yes | `chat` to every member of the sender's room |
| `private` | `to`, `content` | yes | `private` to the target; `response` to sender |
| `list_rooms` | – | yes | `response` with `rooms: [{name, private, users}]` |
| `list_users` | – | yes | `response` with users in the current room |
| `list_online` | – | yes | `response` with all online users |
| `create_room` | `room`, `private` (bool) | yes | Room stored in DB, `response` |
| `join_room` | `room` | yes | Move user; `system` to old and new room |
| `invite` | `to`, `room` (optional) | yes | `invite` to target; target may now enter a private room |
| `add_contact` | `username` | yes | Row in `contacts`, `response` |
| `remove_contact` | `username` | yes | Row deleted, `response` |
| `list_contacts` | – | yes | `response` with `contacts: [{username, online}]` |
| `file_start` | `transfer_id`, `filename`, `size`, `sha256`, `to` (empty = room) | yes | Validate, forward `file_start` to recipients, `response` |
| `file_chunk` | `transfer_id`, `seq`, `data` (base64) | yes | Forward to recipients (no response, for speed) |
| `file_end` | `transfer_id` | yes | Check total size, forward `file_end`, `response` |

## 5. Server → client messages

| `type` | Fields | When |
|---|---|---|
| `response` | `request`, `ok`, `message`, `data` | Answer to a request |
| `chat` | `sender`, `room`, `content` | Room message |
| `private` | `sender`, `to`, `content` | Direct message |
| `system` | `content`, `room` | Join/leave notices, protocol errors |
| `invite` | `sender`, `room` | Someone invited you |
| `presence` | `username`, `online` | One of your contacts logged in or out |
| `file_start` / `file_chunk` / `file_end` | as above, plus `sender` | Incoming file |
| `file_cancel` | `transfer_id`, `reason` | Transfer aborted (sender left, size mismatch, chunk out of order) |
| `pong` | – | Answer to `ping` |

### Examples

```json
{"type": "login", "timestamp": "2027-01-05 10:00:00", "username": "alice", "password": "secret123"}

{"type": "response", "timestamp": "2027-01-05 10:00:00", "request": "login", "ok": true,
 "message": "Welcome alice! You are in room 'general'.",
 "data": {"username": "alice", "room": "general", "rooms": ["general", "random"]}}

{"type": "file_start", "transfer_id": "9f2c...", "to": "bob", "filename": "holiday.jpg",
 "size": 284113, "sha256": "4b1d...e0"}

{"type": "file_chunk", "transfer_id": "9f2c...", "seq": 0, "data": "/9j/4AAQSkZJRgABAQ..."}
```

## 6. Session state machine

```mermaid
stateDiagram-v2
    [*] --> Connected: TCP handshake
    Connected --> Connected: login/register failed
    Connected --> LoggedIn: login/register ok
    LoggedIn --> LoggedIn: chat, rooms, contacts, files
    LoggedIn --> [*]: logout / socket closed / idle timeout
    Connected --> [*]: protocol error / socket closed
```

Only `register`, `login` and `ping` are accepted in the *Connected* state. Anything else gets `{"ok": false, "message": "Please log in first."}`.

## 7. File and photo transfer

```text
Sender                       Server                        Receiver(s)
  | file_start(id,name,size,sha256,to) |                         |
  |----------------------------------->| validate size, target   |
  |<-- response ok ---------------------| file_start ------------>| opens name.part
  | file_chunk(id, seq=0, base64)      |                         |
  |----------------------------------->| check order, count bytes|
  |                                    | file_chunk ------------>| decode, write, hash
  |  ... repeated, 32 KiB per chunk ...|                         |
  | file_end(id)                       |                         |
  |----------------------------------->| total == size?          |
  |<-- response "delivered" ------------| file_end -------------->| sha256 matches? rename
```

* **Chunking (32 KiB):** a large file never sits in memory as one message, chat messages can still pass between chunks, and the frame limit stays small.
* **SHA-256 checksum:** TCP's 16-bit checksum catches most transmission errors but not all, and it does not protect against bugs in the application. The receiver hashes what it wrote and only keeps the file if the hash matches; otherwise the `.part` file is deleted.
* **Server-side checks:** size limit (20 MB default), file name reduced to its base name (prevents `../../` path traversal), chunks must arrive in order, total must match the announced size.
* **Relay, not storage:** the server forwards chunks and never writes the file to disk.

## 8. Protocol analysis

### 8.1 Transport: TCP vs UDP

| Criterion | TCP (chosen) | UDP |
|---|---|---|
| Delivery | Guaranteed, retransmits lost segments | Best effort, packets can be lost |
| Order | Preserved | Not preserved |
| Connection state | Yes (3-way handshake); server knows who is online | No; presence needs our own keep-alives |
| Flow/congestion control | Built in; a slow receiver slows the sender during file transfer | Must be written by hand |
| Message boundaries | None (byte stream) – we add length prefixes | Preserved per datagram |
| Overhead | 20+ byte header, handshake, ACKs | 8 byte header |
| Head-of-line blocking | A lost segment delays later data | No |

A chat message that is lost or arrives out of order is a functional bug, and a file with one missing byte is corrupt. Rebuilding reliability, ordering and flow control on top of UDP would mean reimplementing most of TCP. TCP's costs (handshake latency, head-of-line blocking) matter for live voice and video, which this application does not have. **TCP is therefore the right fit.**

### 8.2 Framing: length prefix vs newline delimiter

The first version of this project used newline-delimited JSON. It was replaced because:

| Problem with newline framing | How the length prefix solves it |
|---|---|
| The receiver decoded each `recv()` chunk separately, so a UTF-8 character split between two chunks raised `UnicodeDecodeError` and dropped the user | Bytes are decoded only after a full frame has arrived |
| A client that never sends `\n` makes the buffer grow forever (memory exhaustion) | Length is checked *before* reading; oversized frames are rejected |
| Binary data (files) can contain `\n` | Payload length is explicit |
| The receiver must scan every byte for the delimiter | Two fixed-size reads per message |

Cost: the length prefix is not human-readable in a raw capture. The body is still plain JSON, so it remains easy to inspect in Wireshark (Follow TCP Stream).

### 8.3 Encoding: JSON vs a binary format

| | JSON (chosen) | Binary (e.g. struct, Protocol Buffers) |
|---|---|---|
| Readability / debugging | Readable in logs and Wireshark | Needs a decoder |
| Extensibility | New optional fields do not break old clients | Needs schema versioning |
| Size | Larger; base64 file data adds about 33% | Compact |
| Dependencies | Python standard library | Extra library or hand-written packing |

The 33% overhead on file chunks is the biggest cost. For files up to 20 MB on a LAN this is acceptable. A future version could send raw binary chunks after a JSON header to remove it.

### 8.4 Security analysis

| Threat | Current protection | Remaining risk / future work |
|---|---|---|
| Password theft from the database | PBKDF2-HMAC-SHA256, 200,000 iterations, random salt, constant-time compare | – |
| Eavesdropping on the network | **None** – traffic is plain TCP | Wrap sockets with TLS (`ssl` module); passwords and messages are currently visible in a capture |
| Oversized/malformed frames | Length limit, JSON validation, connection closed on error | – |
| Path traversal in file names | `os.path.basename()` on server and client | – |
| Corrupted or tampered files | SHA-256 check on receive | The hash travels on the same channel, so TLS is needed against an active attacker |
| Brute-force login | Failed logins are logged | No rate limit yet |
| Idle/half-open connections | Socket timeout (300 s) | – |
| Server crash from one bad client | Each client in its own thread with `try/except`; errors logged | – |

### 8.5 Architecture: client-server vs P2P

See `architecture.md`. In short, client-server makes authentication, unique names, rooms, invitations and contacts simple and consistent, and works behind NAT because clients only connect outwards. The costs are a single point of failure, an extra hop per message, and a server that can read all traffic.

# B205 Computer Networks – Reassessment Project

**Student:** Himanshu Ramkishan Verma (GH1041795)
**Module:** B205 Computer Networks, Gisma University of Applied Sciences

| Folder | Content |
|---|---|
| [`task1-chat/`](task1-chat/) | Task 1: Python messaging application (client-server, TCP) |
| [`task2-wireshark/`](task2-wireshark/) | Task 2: Wireshark capture analysis and firewall rules |
| [`report/`](report/) | References for the written report |

---

## Task 1 – Messaging application

A console messaging application in pure Python (standard library only) using a client-server architecture over TCP.

### Features

| Requirement in brief | Implementation |
|---|---|
| Real-time text messaging | Room messages and private messages (`/msg`) |
| Photo and file transfer | `/send <user> <file>` and `/sendroom <file>`; 32 KiB chunks, SHA-256 integrity check, 20 MB limit |
| User authentication and registration | Accounts in SQLite, PBKDF2-salted password hashes |
| Contact management | `/add`, `/remove`, `/contacts` with live online/offline status and presence notifications |
| Client-server architecture | Central server: authentication, routing, rooms, contacts, file relay |
| Error handling and logging | Protocol validation, per-client isolation, `logs/server.log` and `logs/client.log` |
| Configuration management | `config.json` plus command-line options |
| Extra | Public and invite-only rooms, online list, automated tests |

### Quick start

```bash
cd task1-chat/src
python server.py          # terminal 1
python client.py          # terminal 2, 3, ...
```

Full instructions: [`task1-chat/docs/usage.md`](task1-chat/docs/usage.md)

### Structure

```text
task1-chat/
├── config.json             settings (port, limits, paths)
├── src/
│   ├── server.py           server: threads, dispatcher, handlers
│   ├── client.py           console client, file sending/receiving
│   ├── protocol.py         length-prefixed JSON framing
│   ├── database.py         SQLite: users, contacts, rooms
│   └── config.py           config loading and logging setup
├── tests/test_chat.py      integration tests over real sockets
└── docs/
    ├── architecture.md     architecture diagram and design
    ├── protocol.md         protocol specification and analysis
    ├── communication-flow.md  sequence diagrams
    └── usage.md            how to install, run and demo
```

Created at run time (ignored by git): `data/chat.db`, `logs/`, `downloads/`.

### Tests

```bash
cd task1-chat
python -m unittest discover tests -v
```

---

## Task 2 – Wireshark analysis and firewall

See [`task2-wireshark/README.md`](task2-wireshark/README.md).

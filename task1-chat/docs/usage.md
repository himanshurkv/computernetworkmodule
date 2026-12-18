# Installation and Usage Guide

## Requirements

* Python 3.9 or newer
* No external libraries (only the standard library: `socket`, `threading`, `sqlite3`, `json`, `hashlib`, `logging`, `argparse`)

## Start the server

```bash
cd task1-chat/src
python server.py
```

Options:

```bash
python server.py --port 6000                 # another port
python server.py --host 127.0.0.1            # only accept local connections
python server.py --config ../my_config.json  # another config file
python server.py --log-level DEBUG
```

By default the server listens on all interfaces (`0.0.0.0`), so clients on other machines in the same network can connect. Your firewall may need to allow incoming TCP on the chosen port.

## Start clients

In new terminal windows:

```bash
cd task1-chat/src
python client.py                        # connects to 127.0.0.1:5000
python client.py --host 192.168.0.23    # server on another machine
```

The client asks:

```text
[l]ogin or [r]egister? r
Username: alice
Password:
Welcome alice! You are in room 'general'.
```

Usernames: 3–20 characters (letters, digits, `_`). Passwords: at least 6 characters.

## Commands

| Command | What it does |
|---|---|
| `<text>` | Send a message to your current room |
| `/msg <user> <text>` | Private message |
| `/rooms` | List rooms (with private flag and number of users) |
| `/users` | Users in your current room |
| `/online` | All online users |
| `/create <room> [private]` | Create a room; `private` means invite only |
| `/join <room>` | Switch room |
| `/invite <user> [room]` | Invite a user (to your current room if no room is given) |
| `/contacts` | Your contacts and whether they are online |
| `/add <user>` | Add a contact |
| `/remove <user>` | Remove a contact |
| `/send <user> <path>` | Send a photo or file to one user |
| `/sendroom <path>` | Send a photo or file to everyone in your room |
| `/help` | Show commands |
| `/quit` | Log out and exit |

Received files are saved in `task1-chat/downloads/<your username>/`. An existing file is never overwritten (`photo(1).png`, `photo(2).png`, ...).

## Demo script (about 5 minutes)

1. Start the server.
2. Start three clients and register `alice`, `bob` and `charlie`.
3. alice: `Hello everyone` → bob and charlie see it.
4. alice: `/add bob`, then `/contacts` → bob shows as *online*. Close bob's client → alice sees "Contact bob went offline". Log bob in again.
5. alice: `/msg bob only for you` → only bob sees it.
6. alice: `/create project private` → charlie: `/join project` is refused.
7. alice: `/invite bob project` → bob: `/join project` works.
8. alice (still in general): `/send bob <path to a photo>` → bob gets "Photo ... saved to ...". Open the file to show it arrived intact.
9. bob: `/join general`, then `/sendroom <path to a PDF>` → everyone in general receives it.
10. Show `logs/server.log` and the `data/chat.db` tables.

## Configuration (`task1-chat/config.json`)

| Key | Default | Meaning |
|---|---|---|
| `server_host` | `0.0.0.0` | Interface the server listens on |
| `client_host` | `127.0.0.1` | Server address the client connects to |
| `port` | `5000` | TCP port |
| `max_connections` | `50` | Listen backlog |
| `max_message_bytes` | `262144` | Largest accepted frame |
| `max_file_bytes` | `20971520` | Largest file (20 MB) |
| `file_chunk_bytes` | `32768` | Bytes per file chunk |
| `default_rooms` | `["general", "random"]` | Rooms that always exist; the first is where users start |
| `database_file` | `data/chat.db` | SQLite database |
| `download_dir` | `downloads` | Where received files go |
| `log_dir` | `logs` | `server.log` and `client.log` |
| `log_level` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `socket_timeout_seconds` | `300` | Server drops connections idle this long |

Command-line options override `config.json`.

## Running the tests

```bash
cd task1-chat
python -m unittest discover tests -v
```

The tests start a real server on a free port and check login, wrong passwords, duplicate names, room chat with non-ASCII text, private messages, private rooms and invites, contacts, byte-exact file transfer, the file size limit, and that malformed frames do not crash the server.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Could not connect ... Connection refused` | Server not running, or wrong `--host`/`--port` |
| `Cannot bind ... Address already in use` | Another program uses the port: `python server.py --port 5001` |
| Other machine cannot connect | Use the server's LAN IP; allow the port in the OS firewall |
| "Password input may be echoed" warning | Your terminal does not support hidden input (e.g. some IDE consoles). Use a normal terminal |

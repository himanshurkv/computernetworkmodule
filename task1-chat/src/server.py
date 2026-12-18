"""
Chat server (client-server architecture over TCP).

Responsibilities of the server:
    * accept TCP connections, one thread per client
    * authenticate users (register / login, stored in SQLite)
    * route messages: room broadcasts, private messages, invitations
    * manage rooms (public and private) and per-user contact lists
    * relay photo/file transfers chunk by chunk between clients
    * log every important event to logs/server.log

Run:  python server.py [--host 0.0.0.0] [--port 5000] [--config file.json]
"""

import os
import socket
import threading
import uuid

from config import parse_args, setup_logging
from database import ROOM_PATTERN, Database
from protocol import Connection, ProtocolError, make_message

# Message types a client may send before it has logged in.
PUBLIC_TYPES = {"register", "login", "ping"}


class Room:
    def __init__(self, name, owner=None, is_private=False):
        self.name = name
        self.owner = owner
        self.is_private = is_private
        self.members = set()   # usernames currently inside the room
        self.invited = set()   # usernames allowed into a private room


class Transfer:
    """Book-keeping for one file being relayed through the server."""

    def __init__(self, transfer_id, sender, recipients, filename, size, sha256):
        self.id = transfer_id
        self.sender = sender
        self.recipients = recipients   # list of usernames
        self.filename = filename
        self.size = size
        self.sha256 = sha256
        self.received = 0              # bytes relayed so far
        self.next_seq = 0              # chunks must arrive in order


class ClientSession:
    def __init__(self, connection, address):
        self.conn = connection
        self.address = address
        self.username = None   # set after successful login
        self.room = None       # name of the current room


class ChatServer:
    def __init__(self, settings):
        self.settings = settings
        self.log = setup_logging(settings, "server")
        self.db = Database(settings["database_file"])

        # Shared state. Every access goes through self.lock because many
        # client threads read and modify it at the same time.
        self.lock = threading.RLock()
        self.online = {}      # username -> ClientSession
        self.rooms = {}       # room name -> Room
        self.transfers = {}   # transfer id -> Transfer

        for name in settings["default_rooms"]:
            self.rooms[name] = Room(name)
        for name, owner, is_private in self.db.load_rooms():
            self.rooms.setdefault(name, Room(name, owner, is_private))

        # Dispatch table: message type -> handler method
        self.handlers = {
            "register": self.handle_register,
            "login": self.handle_login,
            "logout": self.handle_logout,
            "ping": self.handle_ping,
            "chat": self.handle_chat,
            "private": self.handle_private,
            "list_rooms": self.handle_list_rooms,
            "list_users": self.handle_list_users,
            "list_online": self.handle_list_online,
            "create_room": self.handle_create_room,
            "join_room": self.handle_join_room,
            "invite": self.handle_invite,
            "add_contact": self.handle_add_contact,
            "remove_contact": self.handle_remove_contact,
            "list_contacts": self.handle_list_contacts,
            "file_start": self.handle_file_start,
            "file_chunk": self.handle_file_chunk,
            "file_end": self.handle_file_end,
        }

    # ================= networking =================

    def serve_forever(self):
        host, port = self.settings["server_host"], self.settings["port"]
        server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        # Allow an immediate restart without "address already in use".
        server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            server_socket.bind((host, port))
        except OSError as error:
            print(f"Cannot bind {host}:{port}: {error}")
            self.log.error("Bind failed on %s:%s: %s", host, port, error)
            return
        server_socket.listen(self.settings["max_connections"])
        self.listening_socket = server_socket

        print(f"Server listening on {host}:{port}  (Ctrl+C to stop)")
        print(f"Rooms: {', '.join(sorted(self.rooms))}")
        self.log.info("Server started on %s:%s", host, port)

        try:
            while True:
                try:
                    client_socket, address = server_socket.accept()
                except OSError:
                    break   # socket closed by stop()
                client_socket.settimeout(self.settings["socket_timeout_seconds"])
                thread = threading.Thread(
                    target=self.handle_client, args=(client_socket, address), daemon=True,
                    name=f"client-{address[0]}:{address[1]}",
                )
                thread.start()
        except KeyboardInterrupt:
            print("\nServer stopped.")
        finally:
            server_socket.close()
            self.log.info("Server shutdown")

    def stop(self):
        try:
            self.listening_socket.close()
        except (AttributeError, OSError):
            pass

    def handle_client(self, client_socket, address):
        """Runs in its own thread for the whole life of one connection."""
        session = ClientSession(Connection(client_socket, self.settings["max_message_bytes"]), address)
        self.log.info("Connection from %s:%s", *address)
        reason = "client closed connection"

        try:
            while True:
                message = session.conn.receive()
                if message is None:
                    break
                if not self.dispatch(session, message):
                    reason = "logout"
                    break
        except socket.timeout:
            reason = "idle timeout"
        except ProtocolError as error:
            reason = f"protocol error: {error}"
            session.conn.send(make_message("system", content=f"Protocol error: {error}"))
        except (ConnectionResetError, BrokenPipeError):
            reason = "connection reset"
        except Exception:   # never let one client kill the server
            reason = "unexpected server error"
            self.log.exception("Unhandled error for %s:%s", *address)
        finally:
            username = session.username
            self.remove_session(session)
            session.conn.close()
            self.log.info("Disconnected %s:%s (%s, user=%s)", address[0], address[1], reason, username)

    def dispatch(self, session, message):
        """Call the handler for this message. Returns False to end the session."""
        msg_type = message["type"]
        handler = self.handlers.get(msg_type)
        if handler is None:
            self.reply(session, msg_type, False, f"Unknown message type '{msg_type}'.")
            return True
        if session.username is None and msg_type not in PUBLIC_TYPES:
            self.reply(session, msg_type, False, "Please log in first.")
            return True
        result = handler(session, message)
        return result is not False

    # ================= helpers =================

    def reply(self, session, request, ok, text, **data):
        """Standard answer to a request: {"type": "response", "ok": ..., ...}"""
        session.conn.send(make_message("response", request=request, ok=ok, message=text, data=data))

    def send_to_user(self, username, message):
        with self.lock:
            session = self.online.get(username)
        return session.conn.send(message) if session else False

    def broadcast_room(self, room_name, message, exclude=None):
        with self.lock:
            room = self.rooms.get(room_name)
            members = list(room.members) if room else []
        for member in members:
            if member != exclude:
                self.send_to_user(member, message)

    def notify_presence(self, username, online):
        """Tell everyone who has `username` in their contacts that it went on/offline."""
        with self.lock:
            others = [name for name in self.online if name != username]
        for other in others:
            if username in self.db.list_contacts(other):
                self.send_to_user(other, make_message("presence", username=username, online=online))

    @staticmethod
    def text_field(message, key, limit=4000):
        value = message.get(key, "")
        if not isinstance(value, str):
            return ""
        return value.strip()[:limit]

    # ================= session lifecycle =================

    def enter_room(self, session, room_name):
        """Move a user into a room (caller holds self.lock)."""
        old = session.room
        if old in self.rooms:
            self.rooms[old].members.discard(session.username)
        self.rooms[room_name].members.add(session.username)
        session.room = room_name
        return old

    def login_session(self, session, username):
        with self.lock:
            if username in self.online:
                return False
            self.online[username] = session
            session.username = username
            self.enter_room(session, self.settings["default_rooms"][0])
        return True

    def remove_session(self, session):
        username = session.username
        if username is None:
            return
        with self.lock:
            if self.online.get(username) is session:
                del self.online[username]
            room = session.room
            if room in self.rooms:
                self.rooms[room].members.discard(username)
            # Cancel transfers this user was sending.
            cancelled = [t for t in self.transfers.values() if t.sender == username]
            for transfer in cancelled:
                del self.transfers[transfer.id]
        session.username = None

        for transfer in cancelled:
            for recipient in transfer.recipients:
                self.send_to_user(recipient, make_message(
                    "file_cancel", transfer_id=transfer.id, reason=f"{username} disconnected"))
        if room:
            self.broadcast_room(room, make_message("system", room=room, content=f"{username} left the chat."))
        self.notify_presence(username, False)
        self.log.info("User logged out: %s", username)

    # ================= account handlers =================

    def handle_register(self, session, message):
        if session.username:
            return self.reply(session, "register", False, "You are already logged in.")
        username = self.text_field(message, "username", 20)
        ok, text = self.db.register_user(username, message.get("password", ""))
        self.log.info("Register attempt for '%s': %s", username, text)
        if not ok:
            return self.reply(session, "register", False, text)
        return self.handle_login(session, message, request="register")

    def handle_login(self, session, message, request="login"):
        if session.username:
            return self.reply(session, request, False, "You are already logged in.")
        username = self.text_field(message, "username", 20)
        if not self.db.check_login(username, message.get("password", "")):
            self.log.warning("Failed login for '%s' from %s", username, session.address[0])
            return self.reply(session, request, False, "Wrong username or password.")
        if not self.login_session(session, username):
            return self.reply(session, request, False, "This account is already logged in elsewhere.")

        room = session.room
        self.log.info("User logged in: %s from %s", username, session.address[0])
        self.reply(session, request, True, f"Welcome {username}! You are in room '{room}'.",
                   username=username, room=room, rooms=sorted(self.rooms))
        self.broadcast_room(room, make_message("system", room=room, content=f"{username} joined the room."),
                            exclude=username)
        self.notify_presence(username, True)

    def handle_logout(self, session, message):
        self.reply(session, "logout", True, "Goodbye.")
        return False

    def handle_ping(self, session, message):
        session.conn.send(make_message("pong"))

    # ================= messaging handlers =================

    def handle_chat(self, session, message):
        content = self.text_field(message, "content")
        if not content:
            return self.reply(session, "chat", False, "Empty message.")
        room = session.room
        self.broadcast_room(room, make_message("chat", sender=session.username, room=room, content=content))
        self.log.info("[%s] %s: %d chars", room, session.username, len(content))

    def handle_private(self, session, message):
        target = self.text_field(message, "to", 20)
        content = self.text_field(message, "content")
        if not content:
            return self.reply(session, "private", False, "Empty message.")
        if target == session.username:
            return self.reply(session, "private", False, "You cannot message yourself.")
        packet = make_message("private", sender=session.username, to=target, content=content)
        if not self.send_to_user(target, packet):
            return self.reply(session, "private", False, f"'{target}' is not online.")
        self.reply(session, "private", True, f"Delivered to {target}.")
        self.log.info("Private message %s -> %s", session.username, target)

    # ================= room handlers =================

    def handle_list_rooms(self, session, message):
        with self.lock:
            rooms = [{"name": r.name, "private": r.is_private, "users": len(r.members)}
                     for r in sorted(self.rooms.values(), key=lambda r: r.name)]
        self.reply(session, "list_rooms", True, "Rooms", rooms=rooms)

    def handle_list_users(self, session, message):
        with self.lock:
            users = sorted(self.rooms[session.room].members)
        self.reply(session, "list_users", True, f"Users in '{session.room}'", room=session.room, users=users)

    def handle_list_online(self, session, message):
        with self.lock:
            users = sorted(self.online)
        self.reply(session, "list_online", True, "Online users", users=users)

    def handle_create_room(self, session, message):
        name = self.text_field(message, "room", 30).lower()
        private = bool(message.get("private", False))
        if not ROOM_PATTERN.match(name):
            return self.reply(session, "create_room", False, "Room name: 2-30 chars, a-z 0-9 _ -.")
        with self.lock:
            if name in self.rooms:
                return self.reply(session, "create_room", False, f"Room '{name}' already exists.")
            room = Room(name, session.username, private)
            room.invited.add(session.username)
            self.rooms[name] = room
        self.db.save_room(name, session.username, private)
        kind = "private" if private else "public"
        self.log.info("%s created %s room %s", session.username, kind, name)
        self.reply(session, "create_room", True, f"Created {kind} room '{name}'. Use /join {name}.")

    def handle_join_room(self, session, message):
        name = self.text_field(message, "room", 30).lower()
        with self.lock:
            room = self.rooms.get(name)
            if room is None:
                return self.reply(session, "join_room", False, f"Room '{name}' does not exist.")
            if name == session.room:
                return self.reply(session, "join_room", False, f"You are already in '{name}'.")
            if room.is_private and session.username not in room.invited:
                return self.reply(session, "join_room", False, f"'{name}' is private. You need an invitation.")
            old = self.enter_room(session, name)
            users = sorted(room.members)
        user = session.username
        self.broadcast_room(old, make_message("system", room=old, content=f"{user} left the room."))
        self.broadcast_room(name, make_message("system", room=name, content=f"{user} joined the room."), exclude=user)
        self.reply(session, "join_room", True, f"You are now in '{name}'.", room=name, users=users)
        self.log.info("%s moved %s -> %s", user, old, name)

    def handle_invite(self, session, message):
        target = self.text_field(message, "to", 20)
        name = (self.text_field(message, "room", 30) or session.room).lower()
        with self.lock:
            room = self.rooms.get(name)
            if room is None:
                return self.reply(session, "invite", False, f"Room '{name}' does not exist.")
            if room.is_private and session.username not in room.invited:
                return self.reply(session, "invite", False, "Only members of a private room can invite.")
            if target not in self.online:
                return self.reply(session, "invite", False, f"'{target}' is not online.")
            room.invited.add(target)
        self.send_to_user(target, make_message("invite", sender=session.username, room=name))
        self.reply(session, "invite", True, f"Invited {target} to '{name}'.")
        self.log.info("%s invited %s to %s", session.username, target, name)

    # ================= contact handlers =================

    def handle_add_contact(self, session, message):
        ok, text = self.db.add_contact(session.username, self.text_field(message, "username", 20))
        self.reply(session, "add_contact", ok, text)

    def handle_remove_contact(self, session, message):
        ok, text = self.db.remove_contact(session.username, self.text_field(message, "username", 20))
        self.reply(session, "remove_contact", ok, text)

    def handle_list_contacts(self, session, message):
        names = self.db.list_contacts(session.username)
        with self.lock:
            contacts = [{"username": n, "online": n in self.online} for n in names]
        self.reply(session, "list_contacts", True, "Contacts", contacts=contacts)

    # ================= file transfer handlers =================
    # Flow: file_start (metadata) -> file_chunk x N (base64 data) -> file_end
    # The server checks size and order and forwards each step to the
    # recipients. It never stores the file; it only relays it.

    def handle_file_start(self, session, message):
        filename = os.path.basename(self.text_field(message, "filename", 200))
        size = message.get("size")
        sha256 = self.text_field(message, "sha256", 64)
        target = self.text_field(message, "to", 20)
        transfer_id = self.text_field(message, "transfer_id", 64) or uuid.uuid4().hex

        if not filename or filename in (".", ".."):
            return self.reply(session, "file_start", False, "Invalid file name.", transfer_id=transfer_id)
        if not isinstance(size, int) or size < 0 or size > self.settings["max_file_bytes"]:
            limit_mb = self.settings["max_file_bytes"] // (1024 * 1024)
            return self.reply(session, "file_start", False, f"File too large (limit {limit_mb} MB).",
                              transfer_id=transfer_id)

        with self.lock:
            if transfer_id in self.transfers:
                return self.reply(session, "file_start", False, "Duplicate transfer id.", transfer_id=transfer_id)
            if target:
                if target not in self.online or target == session.username:
                    return self.reply(session, "file_start", False, f"'{target}' is not online.",
                                      transfer_id=transfer_id)
                recipients = [target]
            else:
                recipients = [u for u in self.rooms[session.room].members if u != session.username]
                if not recipients:
                    return self.reply(session, "file_start", False, "Nobody else is in this room.",
                                      transfer_id=transfer_id)
            self.transfers[transfer_id] = Transfer(transfer_id, session.username, recipients, filename, size, sha256)

        notice = make_message("file_start", transfer_id=transfer_id, sender=session.username,
                              filename=filename, size=size, sha256=sha256,
                              room=None if target else session.room)
        for user in recipients:
            self.send_to_user(user, notice)
        self.reply(session, "file_start", True, f"Sending '{filename}' to {', '.join(recipients)}.",
                   transfer_id=transfer_id)
        self.log.info("File transfer %s started: %s -> %s, %s (%d bytes)",
                      transfer_id, session.username, recipients, filename, size)

    def _get_own_transfer(self, session, message):
        transfer_id = self.text_field(message, "transfer_id", 64)
        with self.lock:
            transfer = self.transfers.get(transfer_id)
        if transfer is None or transfer.sender != session.username:
            return None
        return transfer

    def _abort_transfer(self, transfer, reason):
        with self.lock:
            self.transfers.pop(transfer.id, None)
        for user in transfer.recipients:
            self.send_to_user(user, make_message("file_cancel", transfer_id=transfer.id, reason=reason))
        self.send_to_user(transfer.sender, make_message("file_cancel", transfer_id=transfer.id, reason=reason))
        self.log.warning("File transfer %s aborted: %s", transfer.id, reason)

    def handle_file_chunk(self, session, message):
        transfer = self._get_own_transfer(session, message)
        if transfer is None:
            return self.reply(session, "file_chunk", False, "Unknown transfer.")
        data = message.get("data", "")
        seq = message.get("seq")
        if seq != transfer.next_seq or not isinstance(data, str):
            return self._abort_transfer(transfer, "chunk out of order or invalid")

        # base64 expands data by 4/3; estimate the raw size without decoding.
        raw_size = len(data) * 3 // 4 - data[-2:].count("=")
        transfer.received += raw_size
        transfer.next_seq += 1
        if transfer.received > transfer.size:
            return self._abort_transfer(transfer, "more data than announced")

        packet = make_message("file_chunk", transfer_id=transfer.id, seq=seq, data=data)
        for user in transfer.recipients:
            self.send_to_user(user, packet)

    def handle_file_end(self, session, message):
        transfer = self._get_own_transfer(session, message)
        if transfer is None:
            return self.reply(session, "file_end", False, "Unknown transfer.")
        if transfer.received != transfer.size:
            return self._abort_transfer(transfer, f"size mismatch ({transfer.received}/{transfer.size} bytes)")
        with self.lock:
            self.transfers.pop(transfer.id, None)
        for user in transfer.recipients:
            self.send_to_user(user, make_message("file_end", transfer_id=transfer.id))
        self.reply(session, "file_end", True, f"'{transfer.filename}' delivered.", transfer_id=transfer.id)
        self.log.info("File transfer %s completed (%d bytes)", transfer.id, transfer.size)


def main():
    settings = parse_args("server")
    ChatServer(settings).serve_forever()


if __name__ == "__main__":
    main()

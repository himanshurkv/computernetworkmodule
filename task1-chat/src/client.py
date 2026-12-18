"""
Console chat client.

Two threads:
    * main thread     - reads what the user types and sends requests
    * receiver thread - waits for messages from the server and prints them

Run:  python client.py [--host 192.168.0.10] [--port 5000]
"""

import base64
import getpass
import hashlib
import os
import socket
import threading
import uuid

from config import parse_args, setup_logging
from protocol import Connection, ProtocolError, make_message

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"}

HELP_TEXT = """
Commands
  <text>                         send a message to your current room
  /msg <user> <text>             private message
  /rooms                         list rooms
  /users                         users in your room
  /online                        all online users
  /create <room> [private]       create a room (private = invite only)
  /join <room>                   switch room
  /invite <user> [room]          invite a user to a room
  /contacts                      your contacts and who is online
  /add <user>                    add a contact
  /remove <user>                 remove a contact
  /send <user> <path>            send a photo/file to one user
  /sendroom <path>               send a photo/file to everyone in your room
  /help                          show this help
  /quit                          log out and exit
"""


class IncomingFile:
    """A file being received: written to a .part file, verified at the end."""

    def __init__(self, folder, info):
        self.sender = info.get("sender", "?")
        self.filename = os.path.basename(info.get("filename", "file")) or "file"
        self.size = info.get("size", 0)
        self.expected_sha256 = info.get("sha256", "")
        self.hasher = hashlib.sha256()
        self.received = 0
        os.makedirs(folder, exist_ok=True)
        self.final_path = self._free_path(os.path.join(folder, self.filename))
        self.part_path = self.final_path + ".part"
        self.handle = open(self.part_path, "wb")

    @staticmethod
    def _free_path(path):
        """Never overwrite: photo.png -> photo(1).png -> photo(2).png ..."""
        base, ext = os.path.splitext(path)
        counter = 1
        while os.path.exists(path):
            path = f"{base}({counter}){ext}"
            counter += 1
        return path

    def write(self, data):
        self.handle.write(data)
        self.hasher.update(data)
        self.received += len(data)

    def finish(self):
        """Close the file and check integrity. Returns (ok, text)."""
        self.handle.close()
        if self.received != self.size or self.hasher.hexdigest() != self.expected_sha256:
            os.remove(self.part_path)
            return False, f"'{self.filename}' failed the integrity check and was discarded."
        os.replace(self.part_path, self.final_path)
        kind = "Photo" if os.path.splitext(self.filename)[1].lower() in IMAGE_EXTENSIONS else "File"
        return True, f"{kind} '{self.filename}' from {self.sender} saved to {self.final_path}"

    def cancel(self):
        self.handle.close()
        if os.path.exists(self.part_path):
            os.remove(self.part_path)


class ChatClient:
    def __init__(self, settings):
        self.settings = settings
        self.log = setup_logging(settings, "client")
        self.conn = None
        self.username = None
        self.room = None
        self.running = False
        self.incoming = {}   # transfer_id -> IncomingFile
        self.pending = {}    # transfer_id -> [Event, accepted?] for files we send

    # ================= connection and login =================

    def connect(self):
        host, port = self.settings["client_host"], self.settings["port"]
        try:
            sock = socket.create_connection((host, port), timeout=10)
        except OSError as error:
            print(f"Could not connect to {host}:{port} - {error}")
            self.log.error("Connect to %s:%s failed: %s", host, port, error)
            return False
        sock.settimeout(None)   # block normally once connected
        self.conn = Connection(sock, self.settings["max_message_bytes"])
        print(f"Connected to {host}:{port}")
        self.log.info("Connected to %s:%s", host, port)
        return True

    def authenticate(self):
        """Ask for login/register until it succeeds. Runs before the receiver thread starts."""
        while True:
            choice = input("[l]ogin or [r]egister? ").strip().lower()
            if choice not in ("l", "r", "login", "register"):
                continue
            msg_type = "register" if choice.startswith("r") else "login"
            username = input("Username: ").strip()
            password = getpass.getpass("Password: ")
            if not self.conn.send(make_message(msg_type, username=username, password=password)):
                print("Connection lost.")
                return False

            reply = self.conn.receive()
            while reply is not None and reply.get("type") != "response":
                reply = self.conn.receive()   # skip anything that is not our answer
            if reply is None:
                print("Server closed the connection.")
                return False
            print(reply.get("message", ""))
            if reply.get("ok"):
                data = reply.get("data", {})
                self.username = data.get("username")
                self.room = data.get("room")
                self.log.info("Logged in as %s", self.username)
                return True

    # ================= receiving =================

    def receive_loop(self):
        while self.running:
            try:
                message = self.conn.receive()
            except ProtocolError as error:
                print(f"\n[!] Protocol error from server: {error}")
                self.log.error("Protocol error: %s", error)
                break
            except OSError:
                break
            if message is None:
                break
            try:
                self.show(message)
            except Exception:
                self.log.exception("Could not handle message %s", message.get("type"))
        if self.running:
            print("\n[!] Disconnected from server. Press Enter to exit.")
        self.running = False
        for transfer in self.incoming.values():
            transfer.cancel()

    def show(self, msg):
        kind = msg["type"]
        time = msg.get("timestamp", "")[11:16]   # HH:MM

        if kind == "chat":
            print(f"[{time}] ({msg['room']}) {msg['sender']}: {msg['content']}")
        elif kind == "private":
            print(f"[{time}] [PM from {msg['sender']}] {msg['content']}")
        elif kind == "system":
            print(f"[{time}] * {msg['content']}")
        elif kind == "invite":
            print(f"[{time}] * {msg['sender']} invited you to '{msg['room']}'. Type /join {msg['room']}")
        elif kind == "presence":
            state = "is now online" if msg.get("online") else "went offline"
            print(f"[{time}] * Contact {msg['username']} {state}")
        elif kind == "response":
            self.show_response(msg)
        elif kind == "file_start":
            folder = os.path.join(self.settings["download_dir"], self.username)
            self.incoming[msg["transfer_id"]] = IncomingFile(folder, msg)
            where = f"room {msg['room']}" if msg.get("room") else "you"
            print(f"[{time}] * Receiving '{msg['filename']}' ({msg['size']:,} bytes) from {msg['sender']} to {where}...")
        elif kind == "file_chunk":
            transfer = self.incoming.get(msg["transfer_id"])
            if transfer:
                transfer.write(base64.b64decode(msg["data"]))
        elif kind == "file_end":
            transfer = self.incoming.pop(msg["transfer_id"], None)
            if transfer:
                ok, text = transfer.finish()
                print(f"[{time}] * {text}")
                self.log.info(text) if ok else self.log.warning(text)
        elif kind == "file_cancel":
            transfer = self.incoming.pop(msg["transfer_id"], None)
            if transfer:
                transfer.cancel()
            print(f"[{time}] * File transfer cancelled: {msg.get('reason', '')}")
        elif kind == "pong":
            print("pong")

    def show_response(self, msg):
        request, data = msg.get("request"), msg.get("data", {})
        prefix = "" if msg.get("ok") else "[!] "
        if not msg.get("ok") or request in ("create_room", "invite", "add_contact", "remove_contact",
                                             "private", "file_start", "file_end", "logout", "join_room"):
            print(prefix + msg.get("message", ""))
        if request == "file_start":
            waiter = self.pending.get(data.get("transfer_id"))
            if waiter:
                waiter[1] = bool(msg.get("ok"))
                waiter[0].set()
        if not msg.get("ok"):
            return

        if request == "join_room":
            self.room = data.get("room")
            print("Users here: " + ", ".join(data.get("users", [])))
        elif request == "list_rooms":
            for room in data.get("rooms", []):
                lock = " (private)" if room["private"] else ""
                here = "  <- you" if room["name"] == self.room else ""
                print(f"  {room['name']}{lock} - {room['users']} online{here}")
        elif request in ("list_users", "list_online"):
            print("  " + ", ".join(data.get("users", [])))
        elif request == "list_contacts":
            contacts = data.get("contacts", [])
            if not contacts:
                print("  No contacts yet. Use /add <user>.")
            for contact in contacts:
                status = "online" if contact["online"] else "offline"
                print(f"  {contact['username']:<20} {status}")

    # ================= sending files =================

    def send_file(self, path, to_user=None):
        """Runs in a background thread so the user can keep chatting."""
        path = os.path.expanduser(path.strip().strip('"'))
        if not os.path.isfile(path):
            print(f"[!] File not found: {path}")
            return
        size = os.path.getsize(path)
        if size > self.settings["max_file_bytes"]:
            print(f"[!] File is larger than the {self.settings['max_file_bytes'] // 1048576} MB limit.")
            return

        # First pass: checksum, so the receiver can verify the file.
        hasher = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(65536), b""):
                hasher.update(block)

        transfer_id = uuid.uuid4().hex
        waiter = [threading.Event(), False]
        self.pending[transfer_id] = waiter
        self.conn.send(make_message("file_start", transfer_id=transfer_id, to=to_user or "",
                                    filename=os.path.basename(path), size=size, sha256=hasher.hexdigest()))
        # Wait for the server to accept (recipient online, size OK) before
        # streaming any data. The receiver thread sets the event.
        accepted = waiter[0].wait(timeout=15) and waiter[1]
        self.pending.pop(transfer_id, None)
        if not accepted:
            return   # the server's reason has already been printed

        # Second pass: send the data in chunks.
        chunk_size = self.settings["file_chunk_bytes"]
        try:
            with open(path, "rb") as handle:
                seq = 0
                for block in iter(lambda: handle.read(chunk_size), b""):
                    data = base64.b64encode(block).decode("ascii")
                    if not self.conn.send(make_message("file_chunk", transfer_id=transfer_id, seq=seq, data=data)):
                        print("[!] Connection lost during file transfer.")
                        return
                    seq += 1
        except OSError as error:
            print(f"[!] Could not read file: {error}")
            self.log.error("Reading %s failed: %s", path, error)
            return
        self.conn.send(make_message("file_end", transfer_id=transfer_id))
        self.log.info("Sent file %s (%d bytes, id %s)", path, size, transfer_id)

    # ================= user input =================

    def handle_command(self, line):
        """Turn one typed line into a request. Returns False to quit."""
        parts = line.split(maxsplit=2)
        command = parts[0].lower()
        args = parts[1:]

        def need(count, usage):
            if len(args) < count:
                print(f"Usage: {usage}")
                return False
            return True

        if command in ("/quit", "/exit"):
            self.conn.send(make_message("logout"))
            return False
        if command == "/help":
            print(HELP_TEXT)
        elif command == "/msg":
            if need(2, "/msg <user> <text>"):
                self.conn.send(make_message("private", to=args[0], content=args[1]))
        elif command == "/rooms":
            self.conn.send(make_message("list_rooms"))
        elif command == "/users":
            self.conn.send(make_message("list_users"))
        elif command == "/online":
            self.conn.send(make_message("list_online"))
        elif command == "/create":
            if need(1, "/create <room> [private]"):
                private = len(args) > 1 and args[1].lower() == "private"
                self.conn.send(make_message("create_room", room=args[0], private=private))
        elif command == "/join":
            if need(1, "/join <room>"):
                self.conn.send(make_message("join_room", room=args[0]))
        elif command == "/invite":
            if need(1, "/invite <user> [room]"):
                self.conn.send(make_message("invite", to=args[0], room=args[1] if len(args) > 1 else ""))
        elif command == "/contacts":
            self.conn.send(make_message("list_contacts"))
        elif command == "/add":
            if need(1, "/add <user>"):
                self.conn.send(make_message("add_contact", username=args[0]))
        elif command == "/remove":
            if need(1, "/remove <user>"):
                self.conn.send(make_message("remove_contact", username=args[0]))
        elif command == "/send":
            if need(2, "/send <user> <path>"):
                threading.Thread(target=self.send_file, args=(args[1], args[0]), daemon=True).start()
        elif command == "/sendroom":
            if need(1, "/sendroom <path>"):
                path = line.split(maxsplit=1)[1]   # keep spaces in the path
                threading.Thread(target=self.send_file, args=(path,), daemon=True).start()
        elif command == "/ping":
            self.conn.send(make_message("ping"))
        else:
            print("Unknown command. Type /help.")
        return True

    def run(self):
        if not self.connect():
            return
        try:
            if not self.authenticate():
                return
        except (KeyboardInterrupt, EOFError):
            print()
            self.conn.close()
            return

        print(HELP_TEXT)
        self.running = True
        threading.Thread(target=self.receive_loop, daemon=True, name="receiver").start()

        try:
            while self.running:
                line = input().strip()
                if not line or not self.running:
                    continue
                if line.startswith("/"):
                    if not self.handle_command(line):
                        break
                elif not self.conn.send(make_message("chat", content=line)):
                    print("[!] Message could not be sent.")
                    break
        except (KeyboardInterrupt, EOFError):
            self.conn.send(make_message("logout"))
        finally:
            self.running = False
            self.conn.close()
            self.log.info("Client closed")
            print("You left the chat.")


def main():
    ChatClient(parse_args("client")).run()


if __name__ == "__main__":
    main()

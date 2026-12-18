"""
Integration tests: start a real server on a free port and talk to it
over real TCP sockets, exactly like the client does.

Run from the task1-chat folder:   python -m unittest discover tests -v
"""

import base64
import hashlib
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from config import load_config               # noqa: E402
from protocol import Connection, make_message  # noqa: E402
from server import ChatServer                 # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TestClient:
    """Minimal client used by the tests."""

    def __init__(self, port):
        self.conn = Connection(socket.create_connection(("127.0.0.1", port), timeout=5), 262144)

    def send(self, msg_type, **fields):
        self.conn.send(make_message(msg_type, **fields))

    def expect(self, msg_type, request=None):
        """Read until a message of this type (and request) arrives."""
        while True:
            message = self.conn.receive()
            if message is None:
                raise AssertionError("connection closed")
            if message["type"] == msg_type and (request is None or message.get("request") == request):
                return message

    def request(self, msg_type, **fields):
        self.send(msg_type, **fields)
        return self.expect("response", msg_type)

    def close(self):
        self.conn.close()


class ChatServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.port = free_port()
        settings = load_config(overrides={
            "server_host": "127.0.0.1", "port": cls.port,
            "database_file": os.path.join(cls.tmp.name, "test.db"),
            "log_dir": os.path.join(cls.tmp.name, "logs"),
            "max_file_bytes": 1024 * 1024,
        })
        cls.server = ChatServer(settings)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        time.sleep(0.3)

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        cls.tmp.cleanup()

    def login(self, name, register=True):
        client = TestClient(self.port)
        reply = client.request("register" if register else "login", username=name, password="secret123")
        self.assertTrue(reply["ok"], reply["message"])
        self.addCleanup(client.close)
        return client

    # ---------------- accounts ----------------

    def test_register_login_and_bad_password(self):
        alice = self.login("alice1")
        alice.request("logout")
        again = TestClient(self.port)
        self.addCleanup(again.close)
        self.assertFalse(again.request("login", username="alice1", password="wrong!!")["ok"])
        self.assertTrue(again.request("login", username="alice1", password="secret123")["ok"])

    def test_duplicate_username_rejected(self):
        self.login("dupe1")
        other = TestClient(self.port)
        self.addCleanup(other.close)
        self.assertFalse(other.request("register", username="dupe1", password="secret123")["ok"])

    def test_commands_need_login(self):
        guest = TestClient(self.port)
        self.addCleanup(guest.close)
        reply = guest.request("chat", content="hi")
        self.assertFalse(reply["ok"])

    # ---------------- messaging ----------------

    def test_room_chat_and_unicode(self):
        a, b = self.login("chat_a"), self.login("chat_b")
        a.send("chat", content="Grüße 👋")
        self.assertEqual(b.expect("chat")["content"], "Grüße 👋")

    def test_private_message(self):
        a, b = self.login("pm_a"), self.login("pm_b")
        self.assertTrue(a.request("private", to="pm_b", content="secret")["ok"])
        message = b.expect("private")
        self.assertEqual((message["sender"], message["content"]), ("pm_a", "secret"))
        self.assertFalse(a.request("private", to="nobody", content="x")["ok"])

    def test_private_room_needs_invite(self):
        owner, guest = self.login("room_owner"), self.login("room_guest")
        self.assertTrue(owner.request("create_room", room="secretroom", private=True)["ok"])
        self.assertFalse(guest.request("join_room", room="secretroom")["ok"])
        self.assertTrue(owner.request("invite", to="room_guest", room="secretroom")["ok"])
        guest.expect("invite")
        self.assertTrue(guest.request("join_room", room="secretroom")["ok"])

    # ---------------- contacts ----------------

    def test_contacts_persist_and_show_status(self):
        a = self.login("con_a")
        self.login("con_b")
        self.assertTrue(a.request("add_contact", username="con_b")["ok"])
        self.assertFalse(a.request("add_contact", username="con_b")["ok"])
        self.assertFalse(a.request("add_contact", username="ghost_user")["ok"])
        contacts = a.request("list_contacts")["data"]["contacts"]
        self.assertEqual(contacts, [{"username": "con_b", "online": True}])
        self.assertTrue(a.request("remove_contact", username="con_b")["ok"])
        self.assertEqual(a.request("list_contacts")["data"]["contacts"], [])

    # ---------------- files ----------------

    def send_file(self, sender, payload, to):
        transfer_id = "t-" + hashlib.md5(payload + to.encode()).hexdigest()
        sha = hashlib.sha256(payload).hexdigest()
        reply = sender.request("file_start", transfer_id=transfer_id, to=to, filename="photo.png",
                               size=len(payload), sha256=sha)
        if not reply["ok"]:
            return reply
        for seq, start in enumerate(range(0, len(payload), 1000)):
            sender.send("file_chunk", transfer_id=transfer_id, seq=seq,
                        data=base64.b64encode(payload[start:start + 1000]).decode())
        return sender.request("file_end", transfer_id=transfer_id)

    def test_file_transfer_is_byte_exact(self):
        a, b = self.login("file_a"), self.login("file_b")
        payload = os.urandom(5000)
        self.assertTrue(self.send_file(a, payload, "file_b")["ok"])
        start = b.expect("file_start")
        received = b""
        while True:
            message = b.conn.receive()
            if message["type"] == "file_chunk":
                received += base64.b64decode(message["data"])
            elif message["type"] == "file_end":
                break
        self.assertEqual(received, payload)
        self.assertEqual(hashlib.sha256(received).hexdigest(), start["sha256"])

    def test_oversized_file_refused(self):
        a = self.login("big_a")
        self.login("big_b")
        reply = a.request("file_start", transfer_id="big", to="big_b", filename="x.bin",
                          size=10 * 1024 * 1024, sha256="0")
        self.assertFalse(reply["ok"])

    # ---------------- robustness ----------------

    def test_garbage_frame_does_not_crash_server(self):
        raw = socket.create_connection(("127.0.0.1", self.port))
        raw.sendall(struct.pack("!I", 5) + b"\xff\xfe{{{")
        raw.recv(4096)   # server answers with a protocol error and closes
        raw.close()
        raw = socket.create_connection(("127.0.0.1", self.port))
        raw.sendall(struct.pack("!I", 999_999_999))   # absurd length
        raw.recv(4096)
        raw.close()
        self.login("still_alive")   # server keeps working


if __name__ == "__main__":
    unittest.main()

"""
Application protocol: length-prefixed JSON frames over TCP.

Wire format of one frame:

    +----------------------+------------------------------------+
    | 4 bytes, big-endian  | N bytes                            |
    | unsigned length N    | UTF-8 encoded JSON object          |
    +----------------------+------------------------------------+

Why a length prefix instead of newline-separated JSON?
    * TCP is a byte stream with no message boundaries. The receiver needs
      a rule for where one message ends. With a length prefix it reads
      exactly 4 bytes, then exactly N bytes. No searching for delimiters.
    * The receiver can reject an oversized frame BEFORE reading it
      (protection against memory exhaustion).
    * Bytes are decoded only after a whole frame has arrived, so a
      multi-byte UTF-8 character split across two recv() calls can never
      cause a decode error.

Every JSON object has a "type" field (the command) plus fields that
depend on the type. See docs/protocol.md for the full list.
"""

import json
import socket
import struct
import threading
from datetime import datetime

HEADER = struct.Struct("!I")   # network byte order, unsigned 32-bit int
PROTOCOL_VERSION = 1


class ProtocolError(Exception):
    """Raised when the peer sends something that breaks the protocol."""


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def make_message(msg_type, **fields):
    """Build a message dict with the common fields filled in."""
    message = {"type": msg_type, "timestamp": now()}
    message.update(fields)
    return message


def encode_frame(message):
    """dict -> bytes ready to send (header + body)."""
    body = json.dumps(message, ensure_ascii=False).encode("utf-8")
    return HEADER.pack(len(body)) + body


def recv_exact(sock, count):
    """
    Read exactly `count` bytes. recv() may return fewer bytes than asked,
    so we loop. Returns None if the peer closed the connection cleanly
    before any byte of this read arrived.
    """
    chunks = []
    received = 0
    while received < count:
        chunk = sock.recv(count - received)
        if not chunk:
            if received == 0:
                return None
            raise ProtocolError("connection closed in the middle of a frame")
        chunks.append(chunk)
        received += len(chunk)
    return b"".join(chunks)


def read_frame(sock, max_bytes):
    """
    Read one frame and return the decoded dict, or None on clean close.
    Raises ProtocolError for oversized or malformed frames.
    """
    header = recv_exact(sock, HEADER.size)
    if header is None:
        return None

    (length,) = HEADER.unpack(header)
    if length == 0 or length > max_bytes:
        raise ProtocolError(f"invalid frame length {length} (limit {max_bytes})")

    body = recv_exact(sock, length)
    if body is None:
        raise ProtocolError("connection closed before frame body")

    try:
        message = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProtocolError(f"frame is not valid UTF-8 JSON: {error}") from error

    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise ProtocolError("frame must be a JSON object with a 'type' string")
    return message


class Connection:
    """
    Wraps a socket and serialises writes with a lock.

    Several server threads may send to the same client at once (e.g. two
    users chatting in the same room). Without the lock, sendall() calls
    from different threads could interleave and corrupt the frame stream.
    """

    def __init__(self, sock, max_bytes):
        self.sock = sock
        self.max_bytes = max_bytes
        self._send_lock = threading.Lock()
        self.closed = False

    def send(self, message):
        """Send one message. Returns False instead of raising on failure."""
        frame = encode_frame(message)
        if len(frame) - HEADER.size > self.max_bytes:
            raise ProtocolError("outgoing message exceeds max_message_bytes")
        try:
            with self._send_lock:
                self.sock.sendall(frame)
            return True
        except OSError:
            self.closed = True
            return False

    def receive(self):
        return read_frame(self.sock, self.max_bytes)

    def close(self):
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

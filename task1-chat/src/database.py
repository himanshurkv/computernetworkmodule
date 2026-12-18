"""
Persistent storage with SQLite (part of the Python standard library).

Tables:
    users     - registered accounts with salted password hashes
    contacts  - one row per (owner, contact) pair, i.e. each user's contact list
    rooms     - rooms created by users (default rooms are created at start-up)

Passwords are never stored in plain text. We store PBKDF2-HMAC-SHA256
hashes with a random 16-byte salt per user.

A new SQLite connection is opened for every operation and a lock makes
sure only one thread writes at a time. This is simple and safe for a
small server; a busy production server would use a connection pool or a
database server instead.
"""

import hashlib
import hmac
import os
import re
import sqlite3
import threading

PBKDF2_ITERATIONS = 200_000
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{3,20}$")
ROOM_PATTERN = re.compile(r"^[a-z0-9_-]{2,30}$")


class Database:
    def __init__(self, path):
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._create_tables()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=10)
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _create_tables(self):
        with self._lock, self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    username      TEXT PRIMARY KEY,
                    password_hash BLOB NOT NULL,
                    salt          BLOB NOT NULL,
                    created_at    TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS contacts (
                    owner   TEXT NOT NULL REFERENCES users(username),
                    contact TEXT NOT NULL REFERENCES users(username),
                    added_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (owner, contact)
                );
                CREATE TABLE IF NOT EXISTS rooms (
                    name       TEXT PRIMARY KEY,
                    owner      TEXT,
                    is_private INTEGER NOT NULL DEFAULT 0
                );
                """
            )

    # ---------------- accounts ----------------

    @staticmethod
    def _hash_password(password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)

    def register_user(self, username, password):
        """Returns (ok, reason)."""
        if not USERNAME_PATTERN.match(username or ""):
            return False, "Username must be 3-20 characters: letters, digits or _."
        if not password or len(password) < 6:
            return False, "Password must be at least 6 characters."

        salt = os.urandom(16)
        password_hash = self._hash_password(password, salt)
        try:
            with self._lock, self._connect() as db:
                db.execute(
                    "INSERT INTO users (username, password_hash, salt) VALUES (?, ?, ?)",
                    (username, password_hash, salt),
                )
            return True, "Account created."
        except sqlite3.IntegrityError:
            return False, "Username already taken."

    def check_login(self, username, password):
        with self._connect() as db:
            row = db.execute(
                "SELECT password_hash, salt FROM users WHERE username = ?", (username,)
            ).fetchone()
        if row is None:
            # Still hash once so a wrong username takes as long as a wrong
            # password (avoids revealing which usernames exist by timing).
            self._hash_password(password or "", b"0" * 16)
            return False
        stored_hash, salt = row
        # compare_digest runs in constant time
        return hmac.compare_digest(stored_hash, self._hash_password(password or "", salt))

    def user_exists(self, username):
        with self._connect() as db:
            return db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone() is not None

    # ---------------- contacts ----------------

    def add_contact(self, owner, contact):
        if owner == contact:
            return False, "You cannot add yourself."
        if not self.user_exists(contact):
            return False, f"User '{contact}' does not exist."
        try:
            with self._lock, self._connect() as db:
                db.execute("INSERT INTO contacts (owner, contact) VALUES (?, ?)", (owner, contact))
            return True, f"'{contact}' added to your contacts."
        except sqlite3.IntegrityError:
            return False, f"'{contact}' is already in your contacts."

    def remove_contact(self, owner, contact):
        with self._lock, self._connect() as db:
            cursor = db.execute("DELETE FROM contacts WHERE owner = ? AND contact = ?", (owner, contact))
        if cursor.rowcount:
            return True, f"'{contact}' removed from your contacts."
        return False, f"'{contact}' is not in your contacts."

    def list_contacts(self, owner):
        with self._connect() as db:
            rows = db.execute(
                "SELECT contact FROM contacts WHERE owner = ? ORDER BY contact COLLATE NOCASE", (owner,)
            ).fetchall()
        return [row[0] for row in rows]

    # ---------------- rooms ----------------

    def save_room(self, name, owner, is_private):
        with self._lock, self._connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO rooms (name, owner, is_private) VALUES (?, ?, ?)",
                (name, owner, int(is_private)),
            )

    def load_rooms(self):
        with self._connect() as db:
            rows = db.execute("SELECT name, owner, is_private FROM rooms").fetchall()
        return [(name, owner, bool(private)) for name, owner, private in rows]

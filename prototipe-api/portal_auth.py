"""Login dan sesi untuk portal Tencent."""

from collections import OrderedDict
from hashlib import pbkdf2_hmac, sha256
from hmac import compare_digest
from http.cookies import CookieError, SimpleCookie
import json
import re
from secrets import token_urlsafe
from threading import BoundedSemaphore, Lock
from time import monotonic, time


COOKIE_NAME = "__Host-uas_session"
SESSION_SECONDS = 8 * 3600


def password_hash(password, salt):
    return pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 600_000)


def cookie_header(token="", max_age=0):
    return f"{COOKIE_NAME}={token}; Max-Age={max_age}; Path=/; Secure; HttpOnly; SameSite=Lax"


class PortalAuth:
    def __init__(self, accounts_path, origin, app_dir, ingest_token):
        self.accounts = {}
        for username, row in json.loads(accounts_path.read_text()).items():
            role, salt, digest = row["role"], bytes.fromhex(row["salt"]), bytes.fromhex(row["digest"])
            if role == "warga":
                continue
            if role != "teknisi" or len(salt) != 16 or len(digest) != 32:
                raise ValueError("Data akun portal tidak valid.")
            self.accounts[username] = (role, salt, digest)
        if not self.accounts:
            raise ValueError("Akun teknisi diperlukan.")
        self.origin = origin
        self.app_dir = app_dir
        self.ingest_token = ingest_token
        self.attempts = OrderedDict()
        self.lock = Lock()
        self.password_slots = BoundedSemaphore(4)

    @staticmethod
    def session_digest(headers):
        jar = SimpleCookie()
        try:
            jar.load(headers.get("Cookie", ""))
        except CookieError:
            return None
        cookie = jar.get(COOKIE_NAME)
        if cookie and re.fullmatch(r"[A-Za-z0-9_-]{43}", cookie.value):
            return sha256(cookie.value.encode("ascii")).hexdigest()
        return None

    @staticmethod
    def session_role(db, digest):
        row = db.execute(
            "SELECT role FROM portal_sessions WHERE digest = ? AND expires > ? AND role = 'teknisi'",
            (digest, int(time()))
        ).fetchone()
        return row[0] if row else None

    def verify_login(self, username, password, client_ip):
        now = monotonic()
        with self.lock:
            attempts = [stamp for stamp in self.attempts.pop(client_ip, []) if now - stamp < 60]
            if len(attempts) < 8:
                attempts.append(now)
                allowed = True
            else:
                allowed = False
            self.attempts[client_ip] = attempts
            if len(self.attempts) > 2048:
                self.attempts.popitem(last=False)
        if not allowed or not self.password_slots.acquire(blocking=False):
            return 429, None
        try:
            role, salt, digest = self.accounts.get(username, (None, bytes(16), bytes(32)))
            correct = compare_digest(password_hash(password, salt), digest)
            return (200, role) if role and correct else (401, None)
        finally:
            self.password_slots.release()

    @staticmethod
    def start_session(db, role, previous):
        token = token_urlsafe(32)
        digest = sha256(token.encode("ascii")).hexdigest()
        now = int(time())
        db.execute("DELETE FROM portal_sessions WHERE expires <= ? OR digest = ?", (now, previous))
        db.execute("INSERT INTO portal_sessions VALUES (?, ?, ?)", (digest, role, now + SESSION_SECONDS))
        return token

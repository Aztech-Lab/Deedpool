"""Accounts and sign-in for the web front end. Only the Python standard library.

Watching is open to everyone. Starting or stopping anything that runs (a live game, later an
RSI run) needs a signed-in account: "admin mode". People sign up on the page with the team's
invite code (the "initial password"); without a code set, sign-up is closed. Signed-in people
can change their own display name and password on the page.

    .venv/bin/python web/auth.py add NAME        # make an account, print a random password once
    .venv/bin/python web/auth.py add NAME --admin  # ... that also manages accounts (the /#admin page)
    .venv/bin/python web/auth.py role NAME admin|member
    .venv/bin/python web/auth.py add NAME --ask  # ... or type the password yourself
    .venv/bin/python web/auth.py passwd NAME     # new password (signs that account out everywhere)
    .venv/bin/python web/auth.py remove NAME     # delete the account and its sessions
    .venv/bin/python web/auth.py list
    .venv/bin/python web/auth.py invite          # show the invite code
    .venv/bin/python web/auth.py invite set CODE # set it (open sign-up)
    .venv/bin/python web/auth.py invite off      # close sign-up

Everything lives in <project>/.auth/ (git-ignored, owner-only permissions):
  accounts.json  name -> scrypt hash of the password (never the password itself), display name
  invite.json    the invite code for sign-up (meant to be shared with the team, so kept as is)
  sessions.json  sha256 of each sign-in token -> account and expiry (never the token itself)
  audit.log      one line per sign-in, sign-out and admin action

The module knows nothing about the game, so another tool (the planned paper editor) can reuse
it: make an Auth(folder), call login() / user_for() / logout(), and send the cookie.
"""
import argparse
import base64
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DIR = os.path.abspath(os.path.join(HERE, "..", ".auth"))

DISPLAY_MAX = 40
ROLES = ("admin", "member")  # admin: also the accounts page; member: start and stop runs
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
SESSION_DAYS = 14
COOKIE = "dt_session"
MAX_FAILS = {"name": 5, "addr": 20}  # wrong passwords per account / per address ...
FAIL_WINDOW = 15 * 60    # ... within this many seconds lock it for the rest of the window
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
MIN_PASSWORD = 6  # typed passwords; random ones are 16 characters


def normalize(name):
    return str(name or "").strip().lower()


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32, **SCRYPT)
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${b64(salt)}${b64(digest)}"


def check_password(password, stored):
    try:
        kind, n, r, p, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        got = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), dklen=32,
                             n=int(n), r=int(r), p=int(p))
        return hmac.compare_digest(got, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


_DUMMY = hash_password("not a real password")  # so an unknown name costs as long as a wrong password


def _token_key(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Auth:
    def __init__(self, folder=DEFAULT_DIR):
        self.folder = folder
        self.lock = threading.Lock()
        self.fails = {}  # "name:x" / "addr:x" -> [failure times]

    # --- files ---------------------------------------------------------------
    def _path(self, name):
        return os.path.join(self.folder, name)

    def _load(self, name):
        try:
            with open(self._path(name), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, name, data):
        os.makedirs(self.folder, mode=0o700, exist_ok=True)
        tmp = self._path(name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        os.replace(tmp, self._path(name))

    def audit(self, user, action):
        os.makedirs(self.folder, mode=0o700, exist_ok=True)
        fd = os.open(self._path("audit.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{user or '-'}\t{action}\n")

    # --- accounts ------------------------------------------------------------
    def accounts(self):
        return self._load("accounts.json")

    def has_accounts(self):
        return bool(self.accounts())

    def add(self, name, password=None, role="member"):
        """Make an account. Returns the password (a random one unless given)."""
        if role not in ROLES:
            raise ValueError("role is admin or member")
        name = normalize(name)
        if not NAME_RE.match(name):
            raise ValueError("a name is 1-32 characters: a-z, 0-9, dot, dash or underscore")
        password = password or secrets.token_urlsafe(12)
        if len(password) < MIN_PASSWORD:
            raise ValueError(f"a password needs at least {MIN_PASSWORD} characters")
        with self.lock:
            accounts = self.accounts()
            if name in accounts:
                raise ValueError(f"{name} already exists (use passwd to give a new password)")
            accounts[name] = {"hash": hash_password(password), "display": name, "role": role,
                              "created": time.strftime("%Y-%m-%d %H:%M")}
            self._save("accounts.json", accounts)
        self.audit(name, f"account added ({role})")
        return password

    def set_password(self, name, password=None):
        name = normalize(name)
        password = password or secrets.token_urlsafe(12)
        if len(password) < MIN_PASSWORD:
            raise ValueError(f"a password needs at least {MIN_PASSWORD} characters")
        with self.lock:
            accounts = self.accounts()
            if name not in accounts:
                raise ValueError(f"no account called {name}")
            accounts[name]["hash"] = hash_password(password)
            self._save("accounts.json", accounts)
            self._drop_sessions(name)
        self.audit(name, "password changed")
        return password

    def remove(self, name):
        name = normalize(name)
        with self.lock:
            accounts = self.accounts()
            if name not in accounts:
                raise ValueError(f"no account called {name}")
            if accounts[name].get("role") == "admin" and \
                    sum(1 for a in accounts.values() if a.get("role") == "admin") == 1:
                raise ValueError("the last admin cannot be removed")
            del accounts[name]
            self._save("accounts.json", accounts)
            self._drop_sessions(name)
        self.audit(name, "account removed")

    def role(self, name):
        account = self.accounts().get(name)
        return (account.get("role") or "member") if account else None

    def set_role(self, name, role):
        if role not in ROLES:
            raise ValueError("role is admin or member")
        with self.lock:
            accounts = self.accounts()
            if name not in accounts:
                raise ValueError(f"no account called {name}")
            if role != "admin" and accounts[name].get("role") == "admin" and \
                    sum(1 for a in accounts.values() if a.get("role") == "admin") == 1:
                raise ValueError("the last admin cannot be demoted")
            accounts[name]["role"] = role
            self._save("accounts.json", accounts)
        self.audit(name, f"role set to {role}")

    def rename(self, old, new):
        """Rename an account, keeping its password, role and display name (if it was the old name)."""
        old, new = normalize(old), normalize(new)
        if not NAME_RE.match(new):
            raise ValueError("bad name")
        with self.lock:
            accounts = self.accounts()
            if old not in accounts or new in accounts:
                raise ValueError("unknown old name or taken new name")
            info = accounts.pop(old)
            if info.get("display") in (None, old):
                info["display"] = new
            accounts[new] = info
            self._save("accounts.json", accounts)
            self._drop_sessions(old)
        self.audit(new, f"renamed from {old}")

    def summary(self):
        """Every account for the admin page: no hashes."""
        return [{"name": n, "display": a.get("display") or n, "role": a.get("role") or "member",
                 "created": a.get("created"), "last_login": a.get("last_login"), "logins": a.get("logins", 0)}
                for n, a in sorted(self.accounts().items())]

    def audit_tail(self, n=200):
        try:
            with open(self._path("audit.log"), encoding="utf-8") as f:
                lines = f.readlines()[-n:]
        except OSError:
            return []
        out = []
        for line in reversed(lines):
            parts = line.rstrip("\n").split("\t", 2)
            if len(parts) == 3:
                out.append({"time": parts[0], "user": None if parts[1] == "-" else parts[1], "action": parts[2]})
        return out

    def _seen(self, name):  # caller holds the lock
        accounts = self.accounts()
        if name in accounts:
            accounts[name]["last_login"] = time.strftime("%Y-%m-%d %H:%M")
            accounts[name]["logins"] = accounts[name].get("logins", 0) + 1
            self._save("accounts.json", accounts)

    def display(self, name):
        account = self.accounts().get(name)
        return (account.get("display") or name) if account else None

    def set_display(self, name, display):
        display = re.sub(r"\s+", " ", str(display or "")).strip()
        if not display or len(display) > DISPLAY_MAX or any(ord(c) < 32 for c in display):
            raise ValueError("display")
        with self.lock:
            accounts = self.accounts()
            if name not in accounts:
                raise ValueError("no account")
            accounts[name]["display"] = display
            self._save("accounts.json", accounts)
        self.audit(name, f"display name set to {display!r}")
        return display

    def change_password(self, name, old, new):
        """The person changes their own password. Ends their other sign-ins; returns a fresh token.
        Raises ValueError('bad') for a wrong current password, ValueError('short') for a short one."""
        account = self.accounts().get(name)
        if not account or not check_password(str(old or ""), account["hash"]):
            raise ValueError("bad")
        if len(str(new or "")) < MIN_PASSWORD:
            raise ValueError("short")
        self.set_password(name, str(new))
        with self.lock:
            return self._new_session(name)

    # --- sign-up with the invite code ------------------------------------------
    def invite(self):
        return self._load("invite.json").get("code") or None

    def set_invite(self, code):
        code = str(code or "").strip()
        if len(code) < MIN_PASSWORD:
            raise ValueError(f"an invite code needs at least {MIN_PASSWORD} characters")
        with self.lock:
            self._save("invite.json", {"code": code, "since": time.strftime("%Y-%m-%d %H:%M")})
        self.audit(None, "invite code set")

    def close_invite(self):
        with self.lock:
            self._save("invite.json", {})
        self.audit(None, "sign-up closed")

    def register(self, name, password, code, addr="?"):
        """(token, None), or (None, problem): 'closed', 'code', 'name', 'short', 'taken', 'locked:<s>'.
        Wrong codes count against the address, like wrong passwords."""
        now = time.time()
        key = f"addr:{addr}"
        with self.lock:
            wait = self._locked_for([key], now)
        if wait:
            return None, f"locked:{wait}"
        invite = self.invite()
        if not invite:
            return None, "closed"
        if not hmac.compare_digest(str(code or "").strip().encode("utf-8"), invite.encode("utf-8")):
            with self.lock:
                self.fails.setdefault(key, []).append(now)
            return None, "code"
        name, password = normalize(name), str(password or "")
        if not NAME_RE.match(name):
            return None, "name"
        if len(password) < MIN_PASSWORD:
            return None, "short"
        try:
            self.add(name, password)
        except ValueError:
            return None, "taken"
        self.audit(name, f"signed up with the invite code from {addr}")
        with self.lock:
            self._seen(name)
            return self._new_session(name), None

    def _new_session(self, name):  # caller holds the lock
        now = time.time()
        token = secrets.token_urlsafe(32)
        sessions = {k: s for k, s in self._load("sessions.json").items() if s.get("expires", 0) > now}
        sessions[_token_key(token)] = {"user": name, "expires": now + SESSION_DAYS * 86400}
        self._save("sessions.json", sessions)
        return token

    def _drop_sessions(self, name):  # caller holds the lock
        sessions = self._load("sessions.json")
        kept = {k: s for k, s in sessions.items() if s.get("user") != name}
        if kept != sessions:
            self._save("sessions.json", kept)

    # --- sign-in -------------------------------------------------------------
    def _locked_for(self, keys, now):
        wait = 0
        for key in keys:
            recent = [t for t in self.fails.get(key, []) if now - t < FAIL_WINDOW]
            self.fails[key] = recent
            if len(recent) >= MAX_FAILS[key.split(":", 1)[0]]:
                wait = max(wait, int(FAIL_WINDOW - (now - recent[0])) + 1)
        return wait

    def login(self, name, password, addr="?"):
        """(token, None) on success, else (None, problem). problem is 'bad' or 'locked:<seconds>'."""
        name, password = normalize(name), str(password or "")
        now = time.time()
        keys = [f"name:{name}", f"addr:{addr}"]
        with self.lock:
            wait = self._locked_for(keys, now)
        if wait:
            return None, f"locked:{wait}"
        account = self.accounts().get(name)
        ok = check_password(password, account["hash"] if account else _DUMMY) and account is not None
        with self.lock:
            if not ok:
                for key in keys:
                    self.fails.setdefault(key, []).append(now)
                return None, "bad"
            self.fails.pop(f"name:{name}", None)
            token = self._new_session(name)
            self._seen(name)
        self.audit(name, f"signed in from {addr}")
        return token, None

    def user_for(self, token):
        """The account a sign-in token belongs to, or None (unknown, expired, account removed)."""
        if not token or len(token) > 200:
            return None
        session = self._load("sessions.json").get(_token_key(token))
        if not session or session.get("expires", 0) <= time.time():
            return None
        user = session.get("user")
        return user if user in self.accounts() else None

    def logout(self, token):
        if not token:
            return
        with self.lock:
            sessions = self._load("sessions.json")
            session = sessions.pop(_token_key(token), None)
            if session:
                self._save("sessions.json", sessions)
        if session:
            self.audit(session.get("user"), "signed out")


def cookie_header(token, secure=False, clear=False):
    """The Set-Cookie value: HttpOnly (page scripts cannot read it), SameSite=Strict (other sites
    cannot send it), Secure when the page came over HTTPS."""
    value = "" if clear else token
    age = 0 if clear else SESSION_DAYS * 86400
    return f"{COOKIE}={value}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict" + ("; Secure" if secure else "")


def _ask_password():
    first = getpass.getpass(f"Password (at least {MIN_PASSWORD} characters): ")
    if getpass.getpass("Again: ") != first:
        sys.exit("The two passwords differ. Nothing changed.")
    return first


def main(argv=None):
    p = argparse.ArgumentParser(description="Accounts for the web front end's admin mode.")
    p.add_argument("--dir", default=DEFAULT_DIR, help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd", required=True)
    for cmd in ("add", "passwd"):
        s = sub.add_parser(cmd)
        s.add_argument("name")
        s.add_argument("--ask", action="store_true", help="type the password instead of a random one")
        if cmd == "add":
            s.add_argument("--admin", action="store_true", help="also manage accounts on the page")
    r = sub.add_parser("role")
    r.add_argument("name")
    r.add_argument("role", choices=list(ROLES))
    sub.add_parser("remove").add_argument("name")
    sub.add_parser("list")
    inv = sub.add_parser("invite")
    inv.add_argument("action", nargs="?", choices=["set", "off"])
    inv.add_argument("code", nargs="?")
    args = p.parse_args(argv)
    auth = Auth(args.dir)
    try:
        if args.cmd == "invite":
            if args.action == "set":
                auth.set_invite(args.code)
            elif args.action == "off":
                auth.close_invite()
            code = auth.invite()
            print(f"Invite code: {code}" if code else "Sign-up is closed (no invite code).")
        elif args.cmd == "list":
            accounts = auth.accounts()
            for name, info in sorted(accounts.items()):
                print(f"{name}\t{info.get('role') or 'member'}\t{info.get('display') or name}\tsince {info.get('created', '?')}")
            if not accounts:
                print("No accounts yet. Make one: .venv/bin/python web/auth.py add NAME")
        elif args.cmd == "role":
            auth.set_role(normalize(args.name), args.role)
            print(f"{normalize(args.name)} is now {args.role}")
        elif args.cmd == "remove":
            auth.remove(args.name)
            print(f"Removed {normalize(args.name)}; their sign-ins no longer work.")
        else:
            given = _ask_password() if args.ask else None
            if args.cmd == "add":
                password = auth.add(args.name, given, "admin" if args.admin else "member")
            else:
                password = auth.set_password(args.name, given)
            print(f"{'Account' if args.cmd == 'add' else 'New password for'} {normalize(args.name)}"
                  + ("" if given else f"\nPassword: {password}\n(shown once: hand it over privately)"))
    except ValueError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()

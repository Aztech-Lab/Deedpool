"""The game's web front end: watch saved games, or start a live one, in the browser.

    .venv/bin/python web/server.py                # then open http://localhost:8765
    .venv/bin/python web/server.py --port 9000

Only the Python standard library. Listens on 127.0.0.1 only (in VS Code Remote, the port is
forwarded to your own machine automatically).

Saved games: every log in logs/ and every game of an RSI run (runs/*/gen_*/ and runs/*/eval/*/).
Logs written before the timeline existed (before 2026-12-11) are rebuilt on the fly by
replaying the recorded decisions on the same dice (web/replay.py); nothing on disk changes.

Live games run in a subprocess (web/live.py) and stream events; one at a time. AI games
use the local Ollama server and cost tokens on your Ollama plan; rule-bot games are free.

Watching is open to everyone. Starting or stopping a game needs a signed-in account (admin
mode, web/auth.py): make one with  .venv/bin/python web/auth.py add NAME
"""
import argparse
import csv
import difflib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.abspath(os.path.join(HERE, ".."))
STATIC = os.path.join(HERE, "static")
sys.path.insert(0, os.path.join(PROJECT, "monopoly"))
sys.path.insert(0, HERE)

from board import LAYOUTS, Board  # noqa: E402
from gameManager import GameManager  # noqa: E402
from tile import PropertyTile, SafeTile, TaxTile  # noqa: E402
import auth  # noqa: E402
import replay  # noqa: E402

OLLAMA_URL = "http://localhost:11434"
AUTH = auth.Auth()
MODEL_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,100}$")
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
                 ".json": "application/json; charset=utf-8"}


# ---------------------------------------------------------------------------
# Boards
# ---------------------------------------------------------------------------
def board_payload(layout):
    board = Board(layout)
    game = GameManager(["x", "y"], board=layout)
    squares = []
    for t in board.tiles:
        sq = {"i": t.index, "name": t.name}
        if isinstance(t, PropertyTile):
            sq.update(kind="property", group=t.colorGroup, price=t.price, rent=t.rentLevels[0],
                      by_count=t.rentByCount, rents=t.rentLevels[:4] if t.rentByCount else None)
        elif isinstance(t, TaxTile):
            sq.update(kind="tax", amount=t.taxAmount)
        elif t.index == 0:
            sq.update(kind="start")
        elif t.index % 10 == 0:
            sq.update(kind="corner")
        elif isinstance(t, SafeTile):
            sq.update(kind="empty")
        else:
            sq.update(kind="card")  # classic7's Chance / Community Chest (they do nothing)
        squares.append(sq)
    groups = {g: {"bonus": game.setBonuses()[g], "members": [t.index for t in tiles]}
              for g, tiles in game.colorGroups().items()}
    return {"layout": layout, "squares": squares, "groups": groups}


BOARDS = {layout: board_payload(layout) for layout in LAYOUTS}


# ---------------------------------------------------------------------------
# Saved games
# ---------------------------------------------------------------------------
_index_cache = {}  # path -> (mtime, summary)


def _game_files():
    found = []
    logs = os.path.join(PROJECT, "logs")
    if os.path.isdir(logs):
        found += [os.path.join(logs, f) for f in os.listdir(logs) if f.endswith(".json")]
    runs = os.path.join(PROJECT, "runs")
    if os.path.isdir(runs):
        for run in os.listdir(runs):
            base = os.path.join(runs, run)
            if not os.path.isdir(base):
                continue
            for sub in sorted(os.listdir(base)):
                folder = os.path.join(base, sub)
                if sub.startswith("gen_") and os.path.isdir(folder):
                    found += [os.path.join(folder, f) for f in os.listdir(folder)
                              if f.startswith("game_") and f.endswith(".json")]
                elif sub in ("eval", "eval_dry") and os.path.isdir(folder):
                    for cond in os.listdir(folder):
                        cdir = os.path.join(folder, cond)
                        if os.path.isdir(cdir):
                            found += [os.path.join(cdir, f) for f in os.listdir(cdir) if f.endswith(".json")]
    return found


STAMP_RE = re.compile(r"(\d{8})_(\d{6})")


def _stamp(path):
    """When a game or run was recorded: the YYYYMMDD_HHMMSS in its name (local time where it was
    played), else the file's modification time. Names survive copies and git checkouts; mtimes do not."""
    m = STAMP_RE.search(os.path.relpath(path, PROJECT))
    if m:
        try:
            return time.mktime(time.strptime(m[1] + m[2], "%Y%m%d%H%M%S"))
        except (ValueError, OverflowError):
            pass
    return os.path.getmtime(path)


def _summary(path):
    mtime = os.path.getmtime(path)
    cached = _index_cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        with open(path, encoding="utf-8") as f:
            log = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(log, dict) or "final" not in log:
        return None  # not a game log (e.g. an eval summary)
    rel = os.path.relpath(path, PROJECT)
    settings = log.get("settings", {})
    parts = rel.split(os.sep)
    if parts[0] == "runs":
        source, label = parts[1], "/".join(parts[2:]).replace(".json", "")
    else:
        source, label = "logs", parts[-1].replace(".json", "")
    final = log.get("final", {})
    summary = {
        "id": rel.replace(os.sep, "/"), "source": source, "label": label, "mtime": _stamp(path),
        "board": log.get("board") or settings.get("board") or "classic7",
        "players": list(final), "turns": log.get("turns_played"), "winner": log.get("winner"),
        "end_reason": log.get("end_reason"), "stopped_early": bool(log.get("stopped_early")),
        "mode": settings.get("mode"), "model": settings.get("model") if settings.get("mode") not in ("mock", "dry-run") else None,
        "tokens": log.get("tokens_used", 0), "seed": settings.get("seed"),
        "has_timeline": bool(log.get("timeline")),
        "scores": {n: f.get("strategic_value") for n, f in final.items()},
    }
    _index_cache[path] = (mtime, summary)
    return summary


def list_games():
    games = [s for s in (_summary(p) for p in _game_files()) if s]
    games.sort(key=lambda g: (-g["mtime"], g["id"]))
    return games


def load_game(game_id):
    """The log for a game id from the list (never an arbitrary path)."""
    known = {g["id"]: g for g in list_games()}
    if game_id not in known:
        return None, "unknown game"
    with open(os.path.join(PROJECT, *game_id.split("/")), encoding="utf-8") as f:
        log = json.load(f)
    meta = known[game_id]
    timeline, note = log.get("timeline"), None
    if not timeline:
        timeline, note = replay.rebuild_timeline(log, meta["board"])
    return {"meta": meta, "settings": log.get("settings", {}), "timeline": timeline,
            "rebuilt": note, "winner": log.get("winner")}, None


# ---------------------------------------------------------------------------
# RSI runs (runs/<run>/: config.json, gen_*/game_*.json, lineages/<X>/v*.md, metrics.csv, ...)
# ---------------------------------------------------------------------------
CHANGELOG_RE = re.compile(r"^## v(\d+)[^\n]*\n(.*?)(?=^## v\d+|\Z)", re.M | re.S)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _read_csv(path):
    if not os.path.isfile(path):
        return []
    rows = []
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            out = {}
            for k, v in row.items():
                try:
                    out[k] = None if v in ("", None) else (float(v) if re.search(r"[.eE]", v) else int(v))
                except ValueError:
                    out[k] = v
            rows.append(out)
    return rows


def _run_dirs():
    runs = os.path.join(PROJECT, "runs")
    if not os.path.isdir(runs):
        return []
    return sorted(d for d in os.listdir(runs)
                  if os.path.isfile(os.path.join(runs, d, "config.json")))


def _run_games(base):
    """Every self-play game of a run: generation, seats, versions and final scores."""
    games = []
    for sub in sorted(os.listdir(base)):
        m = re.fullmatch(r"gen_(\d+)", sub)
        folder = os.path.join(base, sub)
        if not m or not os.path.isdir(folder):
            continue
        for f in sorted(os.listdir(folder)):
            if not (f.startswith("game_") and f.endswith(".json")):
                continue
            log = _read_json(os.path.join(folder, f))
            if not isinstance(log, dict) or "final" not in log:
                continue
            rsi = log.get("rsi", {})
            games.append({
                "id": os.path.relpath(os.path.join(folder, f), PROJECT).replace(os.sep, "/"),
                "gen": int(m[1]), "game": rsi.get("game"), "seed": rsi.get("seed", log.get("settings", {}).get("seed")),
                "order": rsi.get("order") or list(log["final"]), "versions": rsi.get("versions", {}),
                "scores": {n: v.get("strategic_value") for n, v in log["final"].items()},
                "winner": log.get("winner"), "tokens": log.get("tokens_used", 0),
                "deals": sum(1 for n in log.get("negotiations", []) if n.get("trade")),
                "board": log.get("board") or log.get("settings", {}).get("board") or "classic7",
            })
    return games


def _run_summary(run):
    base = os.path.join(PROJECT, "runs", run)
    config = _read_json(os.path.join(base, "config.json")) or {}
    games = _run_games(base)
    gens = sorted({g["gen"] for g in games})
    index, per_lineage = [], {}
    for gen in gens:
        scores = [s for g in games if g["gen"] == gen for s in g["scores"].values() if s is not None]
        index.append({"gen": gen, "mean": sum(scores) / len(scores) if scores else None,
                      "high": max(scores, default=None), "low": min(scores, default=None)})
        for name in config.get("lineages", []):
            mine = [g["scores"][name] for g in games
                    if g["gen"] == gen and g["scores"].get(name) is not None]
            versions = {g["versions"].get(name) for g in games if g["gen"] == gen} - {None}
            if mine:
                per_lineage.setdefault(name, []).append({
                    "gen": gen, "v": min(versions) if versions else gen, "n": len(mine),
                    "mean": sum(mine) / len(mine), "high": max(mine), "low": min(mine)})
    return config, games, {
        "id": run, "label": config.get("label") or run, "started": config.get("started"),
        "model": config.get("model") or config.get("ollama"), "dry_run": bool(config.get("dry_run")),
        "planned_generations": config.get("generations"), "generations": len(gens),
        "games_per_gen": config.get("games"), "turns": config.get("turns"), "players": config.get("players"),
        "lineages": config.get("lineages", []), "board": games[0]["board"] if games else None,
        "tokens": sum(g["tokens"] for g in games), "game_count": len(games), "index": index,
        "per_lineage": per_lineage,
        "mtime": _stamp(os.path.join(base, "config.json")),
    }


def list_runs():
    runs = [_run_summary(r)[2] for r in _run_dirs()]
    runs.sort(key=lambda r: -r["mtime"])
    return runs


def _words(text):
    return re.findall(r"\S+", text or "")


def _words_changed(a, b):
    """Words added plus words removed going from notes a to notes b (a word-level diff)."""
    sm = difflib.SequenceMatcher(a=_words(a), b=_words(b), autojunk=False)
    return sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in sm.get_opcodes() if op != "equal")


def load_run(run_id):
    """One run for the RSI explorer (only runs from the list, never an arbitrary path)."""
    if run_id not in _run_dirs():
        return None, "unknown run"
    base = os.path.join(PROJECT, "runs", run_id)
    config, games, summary = _run_summary(run_id)
    lineages = {}
    for name in summary["lineages"]:
        folder = os.path.join(base, "lineages", name.split()[-1])
        if not os.path.isdir(folder):
            continue
        changes = {}
        try:
            with open(os.path.join(folder, "changelog.md"), encoding="utf-8") as f:
                changes = {int(v): body.strip() for v, body in CHANGELOG_RE.findall(f.read())}
        except OSError:
            pass
        versions, previous = [], ""
        for f in sorted(os.listdir(folder)):
            m = re.fullmatch(r"v(\d+)\.md", f)
            if not m:
                continue
            with open(os.path.join(folder, f), encoding="utf-8") as fh:
                notes = fh.read().strip()
            v = int(m[1])
            versions.append({"v": v, "notes": notes, "change": changes.get(v, ""),
                             "words": len(_words(notes)), "changed": _words_changed(previous, notes) if v else 0})
            previous = notes
        lineages[name] = versions
    eval_games = []
    eval_dir = os.path.join(base, "eval")
    if os.path.isdir(eval_dir):
        for cond in sorted(os.listdir(eval_dir)):
            cdir = os.path.join(eval_dir, cond)
            if not os.path.isdir(cdir):
                continue
            for f in sorted(os.listdir(cdir)):
                log = _read_json(os.path.join(cdir, f)) if f.endswith(".json") else None
                if isinstance(log, dict) and "final" in log:
                    eval_games.append({
                        "id": os.path.relpath(os.path.join(cdir, f), PROJECT).replace(os.sep, "/"),
                        "cond": cond, "game": f[:-5], "seed": log.get("settings", {}).get("seed"),
                        "scores": {n: v.get("strategic_value") for n, v in log["final"].items()},
                        "winner": log.get("winner")})
    analyst = _read_json(os.path.join(base, "analyst", "results.json"))
    analyst = [{k: m.get(k) for k in ("name", "meaning", "why", "values")}
               for m in analyst if isinstance(m, dict) and isinstance(m.get("values"), dict)] \
        if isinstance(analyst, list) else []
    keep = ("label", "model", "ollama", "players", "generations", "games", "turns", "seed_base", "thinking",
            "notes_word_limit", "max_negotiation_turns", "max_calls_per_turn", "started", "dry_run")
    return {"summary": summary, "config": {k: config.get(k) for k in keep if k in config},
            "lineages": lineages, "games": games, "eval": eval_games,
            "metrics": _read_csv(os.path.join(base, "metrics.csv")),
            "decisions": _read_csv(os.path.join(base, "decisions.csv")),
            "analyst": analyst}, None


# ---------------------------------------------------------------------------
# Live games
# ---------------------------------------------------------------------------
class LiveGame:
    def __init__(self, cmd, params):
        self.id = time.strftime("live_%Y%m%d_%H%M%S")
        self.params = params
        self.events = []
        self.lock = threading.Lock()
        self.stderr_tail = deque(maxlen=40)
        self.proc = subprocess.Popen(cmd, cwd=PROJECT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, bufsize=1)
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read_out(self):
        for line in self.proc.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            with self.lock:
                self.events.append(event)
        code = self.proc.wait()
        if code not in (0, None) and not any(e["type"] == "saved" for e in self.events):
            with self.lock:
                tail = "\n".join(list(self.stderr_tail)[-8:])
                self.events.append({"type": "error", "turn": None,
                                    "message": "stopped" if code < 0 else f"the game process failed:\n{tail}"})

    def _read_err(self):
        for line in self.proc.stderr:
            self.stderr_tail.append(line.rstrip())

    @property
    def running(self):
        return self.proc.poll() is None

    def since(self, n):
        with self.lock:
            return self.events[n:], len(self.events)

    def stop(self):
        if self.running:
            self.proc.terminate()


LIVE = {}
LIVE_LOCK = threading.Lock()


def ollama_models():
    try:
        with urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=2) as r:
            data = json.load(r)
        return [m["name"] for m in data.get("models", [])], None
    except Exception as error:  # noqa: BLE001  (Ollama not running, etc.)
        return [], f"Ollama is not reachable at {OLLAMA_URL} ({error.__class__.__name__})"


def start_live(body):
    def num(key, default, low, high):
        value = body.get(key, default)
        if value in (None, ""):
            return None
        value = int(value)
        if not low <= value <= high:
            raise ValueError(f"{key} must be {low} to {high}")
        return value

    mode = body.get("mode", "mock")
    if mode not in ("mock", "llm"):
        raise ValueError("mode must be mock or llm")
    board = body.get("board", "city20")
    if board not in LAYOUTS:
        raise ValueError("unknown board")
    players = num("players", 4, 2, 6)
    turns = num("turns", 40, 4, 120)
    seed = num("seed", None, 0, 10**9)
    deal = num("deal", None, 0, 5)
    props = sum(1 for s in BOARDS[board]["squares"] if s["kind"] == "property")
    if deal and deal * players > props:
        raise ValueError(f"cannot deal {deal} each to {players} players: the board has {props} properties")
    cmd = [sys.executable, os.path.join(HERE, "live.py"), "--mode", mode, "--players", str(players),
           "--turns", str(turns), "--board", board]
    if seed is not None:
        cmd += ["--seed", str(seed)]
    if deal is not None:
        cmd += ["--deal", str(deal)]
    if body.get("hide_horizon"):
        cmd.append("--hide-horizon")
    if mode == "llm":
        model = str(body.get("model", ""))
        if not MODEL_RE.match(model):
            raise ValueError("pick a model")
        models, problem = ollama_models()
        if problem:
            raise ValueError(problem)
        if model not in models:
            raise ValueError(f"Ollama has no model called {model}")
        cmd += ["--ollama", model]
    with LIVE_LOCK:
        running = [g for g in LIVE.values() if g.running]
        if running:
            return None, running[0].id
        game = LiveGame(cmd, {"mode": mode, "board": board, "players": players, "turns": turns})
        LIVE[game.id] = game
        return game, None


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "Deedpool/1"

    def log_message(self, fmt, *args):  # quiet: only errors
        if not str(args[1] if len(args) > 1 else "").startswith(("2", "3")):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code, body, ctype="application/json; charset=utf-8", cookie=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(data)

    def _token(self):
        try:
            morsel = SimpleCookie(self.headers.get("Cookie") or "").get(auth.COOKIE)
        except CookieError:
            return None
        return morsel.value if morsel else None

    def _user(self):
        """The signed-in account, or None. Signed in = admin mode."""
        return AUTH.user_for(self._token())

    def _https(self):  # behind an HTTPS proxy or tunnel the cookie gets the Secure flag
        return (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"

    def _static(self, name):
        name = os.path.basename(name) or "index.html"
        path = os.path.join(STATIC, name)
        if not os.path.isfile(path):
            return self._send(404, {"error": "not found"})
        with open(path, "rb") as f:
            self._send(200, f.read(), CONTENT_TYPES.get(os.path.splitext(name)[1], "application/octet-stream"))

    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if url.path in ("/", "/index.html"):
                return self._static("index.html")
            if url.path.startswith("/static/"):
                return self._static(url.path[len("/static/"):])
            if url.path == "/api/boards":
                return self._send(200, BOARDS)
            if url.path == "/api/games":
                return self._send(200, {"games": list_games()})
            if url.path == "/api/game":
                game, problem = load_game(q.get("id", ""))
                return self._send(404 if problem else 200, {"error": problem} if problem else game)
            if url.path == "/api/runs":
                return self._send(200, {"runs": list_runs()})
            if url.path == "/api/run":
                run, problem = load_run(q.get("id", ""))
                return self._send(404 if problem else 200, {"error": problem} if problem else run)
            if url.path == "/api/models":
                models, problem = ollama_models()
                return self._send(200, {"models": models, "problem": problem})
            if url.path == "/api/live":
                game = LIVE.get(q.get("id", ""))
                if not game:
                    return self._send(404, {"error": "no such live game"})
                events, total = game.since(int(q.get("since", 0)))
                return self._send(200, {"events": events, "next": total, "running": game.running,
                                        "params": game.params})
            if url.path == "/api/live/current":
                running = [g.id for g in LIVE.values() if g.running]
                return self._send(200, {"id": running[0] if running else None})
            if url.path == "/api/me":
                user = self._user()
                return self._send(200, {"user": user, "display": AUTH.display(user) if user else None,
                                        "role": AUTH.role(user) if user else None, "signup": bool(AUTH.invite())})
            if url.path == "/api/admin":
                user = self._user()
                if AUTH.role(user) != "admin":
                    return self._send(403 if user else 401, {"error": "admins only"})
                return self._send(200, {"accounts": AUTH.summary(), "invite": AUTH.invite(),
                                        "audit": AUTH.audit_tail(), "me": user})
            return self._send(404, {"error": "not found"})
        except Exception as error:  # noqa: BLE001
            return self._send(500, {"error": f"{error.__class__.__name__}: {error}"})

    def do_POST(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            # JSON only: a form on another site cannot send this content type without asking first
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return self._send(415, {"error": "send JSON"})
            length = min(int(self.headers.get("Content-Length") or 0), 10000)
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                return self._send(400, {"error": "send a JSON object"})
            if url.path == "/api/login":
                token, problem = AUTH.login(body.get("name"), body.get("password"), self.client_address[0])
                if problem:
                    wait = int(problem.split(":")[1]) if problem.startswith("locked:") else 0
                    return self._send(429 if wait else 401, {"error": "locked" if wait else "bad", "wait": wait})
                return self._send(200, {"user": AUTH.user_for(token)}, cookie=auth.cookie_header(token, self._https()))
            if url.path == "/api/register":
                token, problem = AUTH.register(body.get("name"), body.get("password"), body.get("code"),
                                               self.client_address[0])
                if problem:
                    wait = int(problem.split(":")[1]) if problem.startswith("locked:") else 0
                    return self._send(429 if wait else 400, {"error": "locked" if wait else problem, "wait": wait})
                user = AUTH.user_for(token)
                return self._send(200, {"user": user, "display": AUTH.display(user)},
                                  cookie=auth.cookie_header(token, self._https()))
            if url.path == "/api/logout":
                AUTH.logout(self._token())
                return self._send(200, {"ok": True}, cookie=auth.cookie_header("", self._https(), clear=True))
            user = self._user()
            if url.path in ("/api/live", "/api/live/stop", "/api/account", "/api/account/password") and not user:
                return self._send(401, {"error": "sign in first"})
            if url.path == "/api/admin":
                if AUTH.role(user) != "admin":
                    return self._send(403 if user else 401, {"error": "admins only"})
                action, name = body.get("action"), auth.normalize(body.get("name"))
                try:
                    if action in ("remove", "role", "reset") and name == user:
                        raise ValueError("not on your own account (use your settings)")
                    if action == "remove":
                        AUTH.remove(name)
                    elif action == "role":
                        AUTH.set_role(name, body.get("role"))
                    elif action == "reset":
                        return self._send(200, {"ok": True, "password": AUTH.set_password(name)})
                    elif action == "invite":
                        AUTH.set_invite(body.get("code"))
                    elif action == "invite-off":
                        AUTH.close_invite()
                    else:
                        raise ValueError("unknown action")
                except ValueError as error:
                    return self._send(400, {"error": str(error)})
                AUTH.audit(user, f"admin: {action} {name or ''}".rstrip())
                return self._send(200, {"ok": True})
            if url.path == "/api/account":
                try:
                    return self._send(200, {"user": user, "display": AUTH.set_display(user, body.get("display"))})
                except ValueError:
                    return self._send(400, {"error": "display"})
            if url.path == "/api/account/password":
                try:
                    token = AUTH.change_password(user, body.get("old"), body.get("new"))
                except ValueError as error:
                    return self._send(400, {"error": str(error)})
                return self._send(200, {"ok": True}, cookie=auth.cookie_header(token, self._https()))
            if url.path == "/api/live":
                try:
                    game, running_id = start_live(body)
                except (ValueError, TypeError) as error:
                    return self._send(400, {"error": str(error)})
                if running_id:
                    return self._send(409, {"error": "a live game is already running", "id": running_id})
                AUTH.audit(user, f"started {game.id} ({game.params['mode']}, {game.params['board']}, "
                                 f"{game.params['turns']} rolls)")
                return self._send(200, {"id": game.id})
            if url.path == "/api/live/stop":
                game = LIVE.get(q.get("id", ""))
                if game:
                    game.stop()
                    AUTH.audit(user, f"stopped {game.id}")
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "not found"})
        except Exception as error:  # noqa: BLE001
            return self._send(500, {"error": f"{error.__class__.__name__}: {error}"})


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--port", type=int, default=8765)
    args = p.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Deedpool: http://localhost:{args.port}   (Ctrl+C to stop)")
    if not AUTH.has_accounts():
        print("No accounts yet: everyone can watch, nobody can start a game. "
              "Make one with  .venv/bin/python web/auth.py add NAME")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for game in LIVE.values():
            game.stop()


if __name__ == "__main__":
    main()

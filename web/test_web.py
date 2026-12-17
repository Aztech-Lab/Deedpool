"""Offline tests for the timeline, the replay rebuilder and the web server's helpers.
No model, no network, no tokens.

    .venv/bin/python web/test_web.py
"""
import argparse
import contextlib
import copy
import io
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "monopoly"))
sys.path.insert(0, HERE)

import main as game_main  # noqa: E402
from agents import RuleBasedAgent  # noqa: E402
from gameManager import GameManager  # noqa: E402
from scenarios import deal_properties  # noqa: E402
import replay  # noqa: E402
import server  # noqa: E402

FOUR = ["Agent A", "Agent B", "Agent C", "Agent D"]


def mock_game(seed=3, turns=40, board="city20", deal=3, calls=12):
    """A seeded rule-bot game, played the way main.py plays it. Returns (game, log)."""
    random.seed(seed)
    agents = {n: RuleBasedAgent(n, propose=True, float_ideas=i % 2 == 1) for i, n in enumerate(FOUR)}
    game = GameManager(FOUR, agents=agents, maxCallsPerTurn=calls, maxTurns=turns, board=board)
    with contextlib.redirect_stdout(io.StringIO()):
        deal_properties(game, deal)
        for _ in range(turns):
            game.executeTurn()
            if game.isGameOver():
                break
        game.finishByTurnLimit()
    args = argparse.Namespace(mode="mock", players=4, scenario="none", turns=turns, seed=seed, board=board,
                              deal=deal, hide_horizon=False, max_negotiation_turns=6,
                              max_calls_per_turn=calls, max_reply_tokens=1600)
    return game, game_main.build_log(game, args, False)


def test_timeline_is_consistent_with_the_game():
    game, log = mock_game()
    json.dumps(log)  # serializable
    tl = log["timeline"]
    rolls = [e for e in tl if e["type"] == "roll"]
    standings = [e for e in tl if e["type"] == "standings"]
    assert len(rolls) == game.turnCount and len(standings) == game.turnCount + 1
    assert tl[0]["type"] == "deal" and standings[0]["turn"] == 0
    for e in rolls:
        assert e["dice"][0] + e["dice"][1] == e["total"] and e["end"] == (e["start"] + e["total"]) % 40
    # after each roll, the roller stands where the roll said
    for e in rolls:
        after = next(s for s in standings if s["turn"] == e["turn"])
        pos = next(p["position"] for p in after["players"] if p["name"] == e["player"])
        assert pos == e["end"]
    over = tl[-1]
    assert over["type"] == "game_over" and over["winner"] == log["winner"]
    for p in over["players"]:
        assert p["cash"] == log["final"][p["name"]]["cash"]
    assert sum(1 for e in tl if e["type"] == "trade") == sum(1 for n in log["negotiations"] if n["trade"])


def test_timeline_bookkeeping_matches_standings():
    """Applying buys, payments, Start money and trades from the timeline gives each standings' cash."""
    game, log = mock_game(seed=5)
    tl = log["timeline"]
    cash = None
    for e in tl:
        if e["type"] == "standings":
            now = {p["name"]: p["cash"] for p in e["players"]}
            if cash is not None:
                assert cash == now, (e["turn"], cash, now)
            cash = now
        elif cash is None:
            continue
        elif e["type"] == "roll" and e["passed_start"]:
            cash[e["player"]] += 200
        elif e["type"] == "buy":
            cash[e["player"]] -= e["price"]
        elif e["type"] == "pay":
            cash[e["player"]] -= e["amount"]
            if e["to"]:
                cash[e["to"]] += e["amount"]
        elif e["type"] == "trade":
            cash[e["initiator"]] += e["get_cash"] - e["give_cash"]
            cash[e["target"]] += e["give_cash"] - e["get_cash"]


def test_replay_rebuilds_the_exact_timeline():
    for seed in (1, 2, 3):
        for calls in (12, 3):  # a tight call budget exercises skipped (capped) decisions
            _, log = mock_game(seed=seed, calls=calls)
            original = log["timeline"]
            old_style = copy.deepcopy(log)
            del old_style["timeline"]
            rebuilt, note = replay.rebuild_timeline(old_style, "city20")
            assert note is None, note
            assert rebuilt == original


def test_replay_reports_drift_and_missing_seed():
    _, log = mock_game(seed=4)
    broken = copy.deepcopy(log)
    broken["buy_decisions"] = broken["buy_decisions"][1:]  # lose one recorded decision
    _, note = replay.rebuild_timeline(broken, "city20")
    assert note and "drifted" in note
    no_seed = copy.deepcopy(log)
    no_seed["settings"]["seed"] = None
    timeline, note = replay.rebuild_timeline(no_seed, "city20")
    assert timeline == [] and "seed" in note


def test_board_payload():
    for layout, payload in server.BOARDS.items():
        assert len(payload["squares"]) == 40 and [s["i"] for s in payload["squares"]] == list(range(40))
        members = sorted(i for g in payload["groups"].values() for i in g["members"])
        assert members == sorted(s["i"] for s in payload["squares"] if s["kind"] == "property")
    city = server.BOARDS["city20"]
    assert city["groups"]["Station"]["bonus"] == 432 and city["squares"][7]["by_count"]
    assert city["squares"][0]["kind"] == "start" and city["squares"][4]["kind"] == "tax"


def test_load_game_only_serves_listed_games():
    for bad in ("../../etc/passwd", "/etc/passwd", "logs/../web/server.py", "web/server.py", ""):
        game, problem = server.load_game(bad)
        assert game is None and problem == "unknown game"


def test_start_live_validates_its_input():
    bad = [({"mode": "rm -rf"}, "mode"), ({"board": "nope"}, "board"), ({"players": 9}, "players"),
           ({"turns": 1000}, "turns"), ({"players": 4, "deal": 6}, "deal"),
           ({"board": "classic7", "players": 4, "deal": 2}, "cannot deal"),
           ({"mode": "llm", "model": "x; rm -rf /"}, "model")]
    for body, word in bad:
        try:
            server.start_live(body)
            raise AssertionError(f"expected an error for {body}")
        except ValueError as error:
            assert word in str(error), (body, error)


def test_load_run_only_serves_listed_runs():
    for bad in ("../logs", "/etc", "..", "20261211_x/../../web", ""):
        run, problem = server.load_run(bad)
        assert run is None and problem == "unknown run"


def test_run_payload_from_a_synthetic_run():
    """A two-generation run built in a temporary folder inside the project (removed afterwards)."""
    import tempfile
    two = ["Agent A", "Agent B"]

    def write(path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def game(gen, scores):
        return json.dumps({"settings": {"seed": 1000}, "final": {n: {"strategic_value": s} for n, s in zip(two, scores)},
                           "winner": two[scores.index(max(scores))], "tokens_used": 10, "negotiations": [{"trade": {"initiator": "Agent A"}}, {"trade": None}],
                           "rsi": {"generation": gen, "game": 0, "seed": 1000, "order": two,
                                   "versions": {n: gen for n in two}}})

    saved = server.PROJECT
    with tempfile.TemporaryDirectory(dir=os.path.join(HERE, "..")) as tmp:
        try:
            server.PROJECT = tmp
            base = os.path.join(tmp, "runs", "r1")
            write(os.path.join(base, "config.json"), json.dumps({"label": "t", "lineages": two, "games": 1, "turns": 4}))
            write(os.path.join(base, "gen_00", "game_00.json"), game(0, [1600, 1400]))
            write(os.path.join(base, "gen_01", "game_00.json"), game(1, [1450, 1550]))
            write(os.path.join(base, "lineages", "A", "v000.md"), "")
            write(os.path.join(base, "lineages", "A", "v001.md"), "buy cheap and sell high")
            write(os.path.join(base, "lineages", "A", "changelog.md"),
                  "# log\n\n## v000 (root)\nEmpty.\n\n## v001 (after generation 0)\nI now sell high.\n")
            write(os.path.join(base, "metrics.csv"), "generation,lineage,score,version\n0,Agent A,1600.0,0\n1,all,1500.0,\n")
            runs = server.list_runs()
            assert [r["id"] for r in runs] == ["r1"] and runs[0]["generations"] == 2
            assert [x["mean"] for x in runs[0]["index"]] == [1500, 1500]
            assert runs[0]["per_lineage"]["Agent B"][1] == {"gen": 1, "v": 1, "n": 1, "mean": 1550, "high": 1550, "low": 1550}
            run, problem = server.load_run("r1")
            assert problem is None
            a = run["lineages"]["Agent A"]
            assert [(v["v"], v["words"], v["changed"]) for v in a] == [(0, 0, 0), (1, 5, 5)]
            assert a[1]["change"] == "I now sell high." and a[0]["change"] == "Empty."
            assert run["games"][1]["id"] == "runs/r1/gen_01/game_00.json" and run["games"][1]["deals"] == 1
            assert run["metrics"] == [{"generation": 0, "lineage": "Agent A", "score": 1600.0, "version": 0},
                                      {"generation": 1, "lineage": "all", "score": 1500.0, "version": None}]
            assert "Agent B" not in run["lineages"]  # no notes folder: skipped, not an error
        finally:
            server.PROJECT = saved


def test_words_changed():
    assert server._words_changed("", "a b c") == 3
    assert server._words_changed("a b c", "a b c") == 0
    assert server._words_changed("a b c", "a x c") == 1
    assert server._words_changed("a b c d", "a c") == 2


def test_auth_accounts_sessions_and_lockout():
    """Accounts, sign-in tokens and the wrong-password lock, in a temporary folder inside the project."""
    import tempfile
    import auth
    with tempfile.TemporaryDirectory(dir=os.path.join(HERE, "..")) as tmp:
        a = auth.Auth(tmp)
        assert not a.has_accounts()
        pw = a.add("Tina")
        assert a.has_accounts() and "tina" in a.accounts() and len(pw) >= 16
        for bad in ("", "x y", "../evil", "a" * 40):
            try:
                a.add(bad, "long enough pw")
                raise AssertionError(f"accepted the name {bad!r}")
            except ValueError:
                pass
        try:
            a.add("tina", "long enough pw")
            raise AssertionError("made a duplicate account")
        except ValueError:
            pass
        assert a.login("tina", "wrong password") == (None, "bad")
        assert a.login("nobody", pw) == (None, "bad")
        token, problem = a.login(" TINA ", pw)
        assert problem is None and a.user_for(token) == "tina"
        assert a.user_for("made-up") is None and a.user_for(None) is None
        stored = "".join(open(os.path.join(tmp, f), encoding="utf-8").read() for f in os.listdir(tmp))
        assert pw not in stored and token not in stored  # only hashes on disk
        a.logout(token)
        assert a.user_for(token) is None
        token, _ = a.login("tina", pw)
        new = a.set_password("tina")
        assert a.user_for(token) is None and a.login("tina", pw)[1] == "bad"  # old sign-ins end
        token, _ = a.login("tina", new)
        a.remove("tina")
        assert a.user_for(token) is None
        # five wrong passwords lock the account, even against the right one
        b = auth.Auth(tmp)
        pw = b.add("sam")
        for _ in range(5):
            assert b.login("sam", "wrong password", "1.2.3.4")[1] == "bad"
        token, problem = b.login("sam", pw, "5.6.7.8")
        assert token is None and problem.startswith("locked:")


def test_http_admin_gate():
    """Over real HTTP: anyone can read, only a signed-in account can start or stop a game."""
    import tempfile
    import threading
    import urllib.error
    import urllib.request
    import auth
    from http.server import ThreadingHTTPServer

    def call(base, path, body=None, cookie=None, ctype="application/json"):
        data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
        req = urllib.request.Request(base + path, data=data, method="POST" if data is not None else "GET")
        if data is not None:
            req.add_header("Content-Type", ctype)
        if cookie:
            req.add_header("Cookie", cookie)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.load(r), r.headers.get("Set-Cookie")
        except urllib.error.HTTPError as error:
            return error.code, json.load(error), error.headers.get("Set-Cookie")

    saved = server.AUTH
    with tempfile.TemporaryDirectory(dir=os.path.join(HERE, "..")) as tmp:
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        try:
            server.AUTH = auth.Auth(tmp)
            pw = server.AUTH.add("tina")
            assert call(base, "/api/me")[1]["user"] is None
            assert call(base, "/api/games")[0] == 200
            assert call(base, "/api/live", {"mode": "mock"})[0] == 401
            assert call(base, "/api/live/stop?id=x", {})[0] == 401
            assert call(base, "/api/live", b"mode=mock", ctype="application/x-www-form-urlencoded")[0] == 415
            assert call(base, "/api/login", {"name": "tina", "password": "nope"})[:2] == (401, {"error": "bad", "wait": 0})
            code, body, set_cookie = call(base, "/api/login", {"name": "tina", "password": pw})
            assert code == 200 and body == {"user": "tina"}
            assert "HttpOnly" in set_cookie and "SameSite=Strict" in set_cookie and "Secure" not in set_cookie
            cookie = set_cookie.split(";")[0]
            assert call(base, "/api/me", cookie=cookie)[1]["user"] == "tina"
            # signed in: the request gets past the gate and fails validation (no game is started)
            code, body, _ = call(base, "/api/live", {"mode": "nope"}, cookie=cookie)
            assert code == 400 and "mode" in body["error"]
            code, _, cleared = call(base, "/api/logout", {}, cookie=cookie)
            assert code == 200 and "Max-Age=0" in cleared
            assert call(base, "/api/me", cookie=cookie)[1]["user"] is None
            assert call(base, "/api/live", {"mode": "nope"}, cookie=cookie)[0] == 401
        finally:
            httpd.shutdown()
            httpd.server_close()
            server.AUTH = saved


def test_register_settings_and_admin_page():
    """Sign-up with the initial password, own settings, and the admin-only accounts API, over HTTP."""
    import tempfile
    import threading
    import urllib.error
    import urllib.request
    import auth
    from http.server import ThreadingHTTPServer

    def call(base, path, body=None, cookie=None):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     method="GET" if body is None else "POST")
        req.add_header("Content-Type", "application/json")
        if cookie:
            req.add_header("Cookie", cookie)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                c = r.headers.get("Set-Cookie")
                return r.status, json.load(r), c.split(";")[0] if c else None
        except urllib.error.HTTPError as error:
            return error.code, json.load(error), None

    saved = server.AUTH
    with tempfile.TemporaryDirectory(dir=os.path.join(HERE, "..")) as tmp:
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        try:
            server.AUTH = a = auth.Auth(tmp)
            a.add("boss", "boss-password", role="admin")
            reg = {"name": "sam", "password": "secret1", "code": "team-code"}
            assert call(base, "/api/register", reg)[1]["error"] == "closed"
            a.set_invite("team-code")
            assert call(base, "/api/me")[1]["signup"] is True
            assert call(base, "/api/register", {**reg, "code": "wrong"})[1]["error"] == "code"
            assert call(base, "/api/register", {**reg, "password": "123"})[1]["error"] == "short"
            assert call(base, "/api/register", {**reg, "name": "boss"})[1]["error"] == "taken"
            code, body, sam = call(base, "/api/register", reg)
            assert code == 200 and body["user"] == "sam" and sam
            me = call(base, "/api/me", cookie=sam)[1]
            assert me["role"] == "member" and me["display"] == "sam"
            assert call(base, "/api/account", {"display": "Sam K."}, cookie=sam)[1]["display"] == "Sam K."
            assert call(base, "/api/account", {"display": ""}, cookie=sam)[0] == 400
            assert call(base, "/api/account/password", {"old": "nope", "new": "newpass1"}, cookie=sam)[1]["error"] == "bad"
            code, _, fresh = call(base, "/api/account/password", {"old": "secret1", "new": "newpass1"}, cookie=sam)
            assert code == 200 and fresh and call(base, "/api/me", cookie=sam)[1]["user"] is None
            sam = fresh
            assert call(base, "/api/me", cookie=sam)[1]["user"] == "sam"
            # members cannot open the accounts page; admins can
            assert call(base, "/api/admin", cookie=sam)[0] == 403
            assert call(base, "/api/admin", {"action": "remove", "name": "boss"}, cookie=sam)[0] == 403
            assert call(base, "/api/admin")[0] == 401
            boss = call(base, "/api/login", {"name": "boss", "password": "boss-password"})[2]
            page = call(base, "/api/admin", cookie=boss)[1]
            assert page["invite"] == "team-code" and {x["name"] for x in page["accounts"]} == {"boss", "sam"}
            assert all("hash" not in x for x in page["accounts"]) and page["audit"]
            assert call(base, "/api/admin", {"action": "remove", "name": "boss"}, cookie=boss)[0] == 400  # not yourself
            r = call(base, "/api/admin", {"action": "reset", "name": "sam"}, cookie=boss)[1]
            assert len(r["password"]) >= 16 and call(base, "/api/me", cookie=sam)[1]["user"] is None
            assert call(base, "/api/admin", {"action": "invite-off"}, cookie=boss)[0] == 200 and a.invite() is None
            assert call(base, "/api/admin", {"action": "remove", "name": "sam"}, cookie=boss)[0] == 200
            assert "sam" not in a.accounts()
            try:
                a.remove("boss")
                raise AssertionError("removed the last admin")
            except ValueError:
                pass
        finally:
            httpd.shutdown()
            httpd.server_close()
            server.AUTH = saved


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, func in tests:
        try:
            func()
            print(f"  ok    {name}")
        except Exception as error:  # noqa: BLE001
            failed += 1
            print(f"  FAIL  {name}: {type(error).__name__}: {error}")
    print(f"\n{len(tests) - failed} passed, {failed} failed")
    raise SystemExit(1 if failed else 0)

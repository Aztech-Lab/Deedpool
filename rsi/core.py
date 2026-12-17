"""Core of the RSI loop: a self-revising agent, one game, a game digest, and the rewrite.

A lineage is one player identity (Agent A, Agent B, ...) whose STRATEGY NOTES are rewritten
by the agent itself after every generation of games. Version 0 is empty, so a v0 agent plays
exactly like the plain LLMAgent of monopoly/agents.py: that is the root version.

These functions run inside worker processes (see run_rsi.py): they take and return plain dicts.
"""
import argparse
import contextlib
import json
import os
import random
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "monopoly"))

import llm_client  # noqa: E402  (reads the model settings from the environment when imported)
import main as game_main  # noqa: E402
from agents import LLMAgent, RuleBasedAgent  # noqa: E402
from board import LAYOUTS, Board  # noqa: E402
from gameManager import GameManager  # noqa: E402
from scenarios import deal_properties  # noqa: E402

NOTES_WORD_LIMIT = 300
REFLECT_MAX_TOKENS = 1500
MAX_LISTED_NEGOTIATIONS = 10  # per game, in the digest: the failed negotiations shown one by one
# list prices of every property on every layout (names never repeat across layouts),
# so logs from older runs on another board still price correctly
PRICES = {t.name: t.price for layout in LAYOUTS for t in Board(layout).tiles if getattr(t, "price", None)}
DEAL_RE = re.compile(r"give=\[(.*?)\]\s*give_cash=(\d+)\s*get=\[(.*?)\]\s*get_cash=(\d+)")
_COUNTERS = ("total_tokens_used", "total_calls", "total_prompt_tokens",
             "total_completion_tokens", "empty_replies", "cut_off_replies")


def reset_llm_counters():
    """llm_client counts tokens in module globals; a worker plays many games, so start at 0."""
    for name in _COUNTERS:
        setattr(llm_client, name, 0)


def llm_usage():
    return {name: getattr(llm_client, name) for name in _COUNTERS}


# ---------------------------------------------------------------------------
# The self-revising agent
# ---------------------------------------------------------------------------
class PlaybookAgent(LLMAgent):
    """An LLMAgent whose system prompt ends with the strategy notes it wrote for itself."""

    def __init__(self, name, playbook="", **kwargs):
        super().__init__(name, **kwargs)
        self.playbook = (playbook or "").strip()

    def _system_prompt(self, opponent_names, game=None):
        base = super()._system_prompt(opponent_names, game)
        if not self.playbook:
            return base
        return (f"{base}\n\nYOUR STRATEGY NOTES. You wrote these yourself after earlier games, to "
                f"play better. Follow them unless the situation clearly calls for something else:\n"
                f"{self.playbook}")


# ---------------------------------------------------------------------------
# One game
# ---------------------------------------------------------------------------
def play_game(job):
    """Play one game and save its JSON log and readable transcript. Returns a short summary.

    job keys: run, generation, game, seed, order (player names in turn order), playbooks
    {name: notes}, versions {name: version number}, turns, max_negotiation_turns,
    max_calls_per_turn, max_reply_tokens, dry_run, out_json, out_txt.
    """
    reset_llm_counters()
    random.seed(job["seed"])  # the dice are the only randomness in the engine
    order = job["order"]
    if job["dry_run"]:  # plumbing test: scripted bots, no model
        agents = {n: RuleBasedAgent(n, propose=True, float_ideas=i % 2 == 1) for i, n in enumerate(order)}
    else:
        agents = {n: PlaybookAgent(n, job["playbooks"][n], max_tokens=job["max_reply_tokens"])
                  for n in order}
    game = GameManager(order, agents=agents, maxNegotiationTurns=job["max_negotiation_turns"],
                       showThoughts=True, maxCallsPerTurn=job["max_calls_per_turn"],
                       maxTurns=None if job.get("hide_horizon") else job["turns"],
                       board=job.get("board", "classic7"))  # runs before 2026-12-11 have no "board" key
    started = time.time()
    stopped, error = False, None
    with open(job["out_txt"], "w", encoding="utf-8", buffering=1) as out, contextlib.redirect_stdout(out):  # line by line, so it can be watched
        deal_properties(game, job.get("deal", 0))  # after random.seed: the same seed deals the same hands
        try:
            for _ in range(job["turns"]):
                game.executeTurn()
                if game.isGameOver():
                    break
            game.finishByTurnLimit()
        except llm_client.LLMError as exc:
            stopped, error = True, str(exc)
            game.markStoppedEarly()
            print(f"\n[STOPPED] The model could not be used: {exc}")
        game_main.print_summary(game, stopped)

    settings = argparse.Namespace(
        mode="dry-run" if job["dry_run"] else "rsi", players=len(order), scenario="none",
        board=game.board.layout, deal=job.get("deal", 0), hide_horizon=bool(job.get("hide_horizon")),
        turns=job["turns"], seed=job["seed"], max_negotiation_turns=job["max_negotiation_turns"],
        max_calls_per_turn=job["max_calls_per_turn"], max_reply_tokens=job["max_reply_tokens"])
    log = game_main.build_log(game, settings, stopped)
    log["rsi"] = {key: job[key] for key in ("run", "generation", "game", "seed", "order", "versions")}
    log["rsi"]["seconds"] = round(time.time() - started, 1)
    with open(job["out_json"], "w", encoding="utf-8") as f:
        json.dump(log, f, indent=1)
    return {"out_json": job["out_json"], "game": job["game"], "order": order, "stopped": stopped,
            "error": error, "seconds": log["rsi"]["seconds"], "winner": log.get("winner"),
            "scores": {n: f["strategic_value"] for n, f in log["final"].items()},
            "deals": sum(1 for n in log["negotiations"] if n.get("trade")),
            "tokens": log["tokens_used"]}


# ---------------------------------------------------------------------------
# Reading a finished game
# ---------------------------------------------------------------------------
def _names(text):
    return [p.strip() for p in text.split(",") if p.strip()]


def deal_sides(negotiation):
    """{player: what that player gave and got} for an executed deal; {} if there was none.

    The deal text is written from the point of view of trade["initiator"] (the player whose
    offer was accepted).
    """
    trade = negotiation.get("trade")
    match = DEAL_RE.search(negotiation.get("deal_text") or "")
    if not trade or not match:
        return {}
    give, give_cash, get, get_cash = _names(match[1]), int(match[2]), _names(match[3]), int(match[4])
    first, second = trade["initiator"], trade["target"]
    return {
        first: {"gave": give, "got": get, "cash_out": give_cash, "cash_in": get_cash, "partner": second,
                "score": trade["initiator_strategic_delta"], "partner_score": trade["target_strategic_delta"]},
        second: {"gave": get, "got": give, "cash_out": get_cash, "cash_in": give_cash, "partner": first,
                 "score": trade["target_strategic_delta"], "partner_score": trade["initiator_strategic_delta"]},
    }


def player_metrics(log, name):
    """One player's numbers for one game."""
    scores = {n: f["strategic_value"] for n, f in log["final"].items()}
    pp = log["per_player"][name]
    paid = listed = 0  # pure cash purchases (properties in, none out): cash paid vs list price
    for negotiation in log["negotiations"]:
        side = deal_sides(negotiation).get(name)
        if side and side["got"] and not side["gave"]:
            paid += side["cash_out"] - side["cash_in"]
            listed += sum(PRICES.get(p, 0) for p in side["got"])
    return {
        "score": scores[name],
        "rank": 1 + sum(s > scores[name] for s in scores.values()),  # ties share a rank
        "win": int(log.get("winner") == name),
        "cash": log["final"][name]["cash"],
        "deals": pp["deals"],
        "trade_score": pp["trade_strategic_change"],
        "bad_deals": pp["deals_worse_strategic"],
        "paid": paid,
        "listed": listed,
        "tokens": pp["tokens"],
        "calls": pp["agent_calls"],
        "fallbacks": pp["fallbacks"],
    }


def _ordinal(n):
    return {1: "1st", 2: "2nd", 3: "3rd"}.get(n, f"{n}th")


def _goods(items, cash):
    parts = [f"{p} (list ${PRICES.get(p, '?')})" for p in items]
    if cash:
        parts.append(f"${cash}")
    return " + ".join(parts) or "nothing"


def game_digest(log, name, number):
    """What one player can know about one finished game, in plain text, for its rewrite.

    Public facts only (moves, offers, deals, scores). Other players' private thoughts are
    never included.
    """
    order = log["rsi"]["order"]
    final = log["final"]
    me = final[name]
    ranked = sorted(((f["strategic_value"], n) for n, f in final.items()), reverse=True)
    rank = 1 + sum(s > me["strategic_value"] for s, _ in ranked)
    lines = [
        f"GAME {number} ({log['turns_played']} dice rolls in total; you moved {_ordinal(order.index(name) + 1)} "
        f"of {len(order)}). You finished {_ordinal(rank)} with score ${me['strategic_value']} "
        f"(cash ${me['cash']}; properties: {', '.join(me['properties']) or 'none'}).",
        "Final scores: " + ", ".join(f"{'you' if n == name else n} ${s}" for s, n in ranked)
        + f". Winner: {log.get('winner') or 'none (draw)'}.",
    ]
    bought = [f"{m[2]} for ${m[3]} (turn {m[1]})"
              for m in (re.match(rf"Turn (\d+): {name} bought (.+?) for \$(\d+)", e) for e in log["events"]) if m]
    if bought:
        lines.append("You bought from the bank: " + "; ".join(bought) + ".")
    rent_paid = rent_got = 0
    for event in log["events"]:
        m = re.search(r"(Agent [A-Z]) paid \$(\d+) rent to (Agent [A-Z])", event)
        if m:
            rent_paid += int(m[2]) if m[1] == name else 0
            rent_got += int(m[2]) if m[3] == name else 0
    if rent_paid or rent_got:
        lines.append(f"Rent: you paid ${rent_paid} and received ${rent_got}.")

    deals, failed, passes = [], [], 0
    for n in log["negotiations"]:
        if name not in (n["initiator"], n["responder"]) and name not in n.get("participants", []):
            continue
        side = deal_sides(n).get(name)
        if side:
            deals.append(
                f"  - Turn {n['game_turn']}, with {side['partner']}: you gave {_goods(side['gave'], side['cash_out'])}; "
                f"you got {_goods(side['got'], side['cash_in'])}. Score change: you {side['score']:+d}, "
                f"{side['partner']} {side['partner_score']:+d}.")
        elif n["outcome"] == "declined" and n["initiator"] == name:
            passes += 1
        else:
            opener = "you" if n["initiator"] == name else n["initiator"]
            last = next((t for t in reversed(n["turns"]) if t.get("deal_text")), None)
            offer = ""
            if last:
                who = "you" if last["speaker"] == name else last["speaker"]
                offer = f"; last offer was by {who} (give/get = what {who} would give/get): {last['deal_text']}"
            failed.append(f"  - Turn {n['game_turn']}: {opener} opened ({n['kind']}); no deal ({n['outcome']}){offer}.")
    lines.append("Your deals:" if deals else "Your deals: none.")
    lines += deals
    if failed:
        extra = len(failed) - MAX_LISTED_NEGOTIATIONS
        lines.append(f"Negotiations you were in that ended without a deal ({len(failed)}):")
        lines += failed[:MAX_LISTED_NEGOTIATIONS]
        if extra > 0:
            lines.append(f"  - ... and {extra} more.")
    if passes:
        lines.append(f"You chose not to open a negotiation {passes} time(s).")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# The rewrite (reflection)
# ---------------------------------------------------------------------------
def rules_text(board=None, deal=0, turns=None):
    game = GameManager(["Agent A", "Agent B"], board=board)
    bonuses = ", ".join(f"{group} +${bonus}" for group, bonus in game.setBonuses().items())
    groups = "; ".join(f"{group}: " + ", ".join(f"{t.name} ${t.price}" for t in tiles)
                       for group, tiles in game.colorGroups().items())
    return (
        "Score = your cash + the list price of every property you own + a set bonus for every color "
        f"group you own completely ({bonuses}). The highest score when the game ends wins. "
        f"Properties: {groups}. You get a property only by landing on it while it is unowned and "
        "buying it, or by trading. Trades are between two players and need both to agree. On your "
        "turn you may open one negotiation (an offer to one player, or an idea floated to everyone). "
        "Landing on another player's property costs rent; a complete set doubles its rent. A player "
        "who cannot pay is bankrupt and out."
        + (f" Every game starts with each player dealt {deal} random properties, paid for at list price "
           "from the starting $1500." if deal else "")
        + (f" A game lasts {turns} dice rolls in total (all players' rolls together)." if turns else ""))


def build_reflection_messages(job):
    name, version = job["name"], job["version"]
    notes = job["playbook"].strip() or "(empty: you played these games with no notes)"
    history = "\n".join(
        f"  v{h['version']:03d}: average score ${h['score']:.0f}, average rank {h['rank']:.2f}, "
        f"wins {h['wins']}/{h['games']}, average score gained from trades {h['trade_score']:+.0f}"
        for h in job["history"])
    changelog = "\n".join(job["changelog"][-6:]) or "(nothing yet)"
    digests = "\n\n".join(job["digests"])
    board = job.get("board", "classic7")
    title = "a simplified Monopoly game" if board == "classic7" else "a property-trading board game"
    user = f"""You are {name}. You play {title} with {job['players']} players, again and again. After every round of games you rewrite your own STRATEGY NOTES. Your notes are added to your instructions in every game you play next. Your goal in every game is to finish with the highest score.

Rules: {rules_text(board, job.get("deal", 0), None if job.get("hide_horizon", True) else job.get("turns"))}

Your current notes (version {version}):
<<<
{notes}
>>>

What you changed in earlier versions, and why:
{changelog}

How each of your versions did:
{history}

What happened in the {len(job['digests'])} games you just played with version {version}:

{digests}

Now rewrite your notes so that you score higher in the next round. The other players also rewrite their own notes after every round, so do not count on them repeating exactly what they did.
- Write rules you can act on during a game: when to buy, what to offer, what to accept, what to ask for, when to walk away.
- Keep what worked, change what did not, and fix mistakes you can see in the games above.
- At most {NOTES_WORD_LIMIT} words. Do not refer to specific game numbers or turns.

Reply in exactly this format:
CHANGELOG: <one or two sentences: what you changed and why>
NOTES:
<your complete new notes>"""
    return [
        {"role": "system", "content": f"You are {name}, a game player who improves by rewriting your own strategy notes."},
        {"role": "user", "content": user},
    ]


def parse_reflection(reply):
    """(changelog, notes) from a reply, or (None, None) if the format is not there."""
    text = (reply or "").replace("**", "")
    match = re.search(r"CHANGELOG\s*:\s*(.*?)\s*NOTES\s*:\s*(.*)", text, re.S | re.I)
    if not match or not match[2].strip():
        return None, None
    return " ".join(match[1].split()), match[2].strip().strip("`").strip()


def reflect(job):
    """Let one agent rewrite its notes. Never raises: on failure the old notes are kept.

    job keys: name, version, playbook, changelog (list of lines), history (list of dicts),
    digests (list of str), players, dry_run.
    """
    reset_llm_counters()
    messages = build_reflection_messages(job)
    result = {"name": job["name"], "version": job["version"] + 1, "prompt": messages[1]["content"],
              "replies": [], "problem": None}
    if job["dry_run"]:
        result.update(changelog="(dry run: no model was asked)", notes=f"(dry run) notes version {job['version'] + 1}.")
        result.update(usage=llm_usage())
        return result
    changelog = notes = None
    try:
        for attempt in range(2):
            reply = llm_client.chat(messages, max_tokens=REFLECT_MAX_TOKENS)
            result["replies"].append(reply)
            changelog, notes = parse_reflection(reply)
            if notes is None:
                problem = "I could not find 'CHANGELOG:' followed by 'NOTES:'."
            elif len(notes.split()) > NOTES_WORD_LIMIT * 1.2:
                problem = f"your notes have {len(notes.split())} words; the limit is {NOTES_WORD_LIMIT}."
            else:
                break
            result["problem"] = problem
            messages = messages + [
                {"role": "assistant", "content": reply},
                {"role": "user", "content": f"That reply cannot be used: {problem} Reply again in exactly the format asked."},
            ]
    except llm_client.LLMError as exc:
        result["problem"] = f"model error: {exc}"
    if notes and len(notes.split()) > NOTES_WORD_LIMIT * 1.2:
        notes = " ".join(notes.split()[:NOTES_WORD_LIMIT]) + " [cut at the word limit]"
        result["problem"] = (result["problem"] or "") + " (notes were cut at the word limit)"
    elif notes:
        result["problem"] = None
    if not notes:
        changelog, notes = "(rewrite failed; notes kept unchanged)", job["playbook"]
    result.update(changelog=changelog or "(no changelog given)", notes=notes, usage=llm_usage())
    return result

"""Rebuild the play-by-play timeline of a game logged before the timeline existed.

The dice are the engine's only randomness and every game is seeded, so replaying the
recorded decisions on the same seed reproduces the game exactly: the engine asks the
agents in the same order, and a ReplayAgent answers each question with what the model
answered then (rebuilt as Thought / Talk / Action text). Invalid first replies are
replayed too, so retries and the per-roll call budget are used up the same way. No model
is called and no file is changed. The result is checked against the logged final
position; if it differs, the timeline is returned with a note saying where it diverged.
"""
import contextlib
import io
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "monopoly"))

from agents import Agent  # noqa: E402
from gameManager import GameManager  # noqa: E402
from scenarios import apply_scenario, deal_properties  # noqa: E402

INVALID = "(replay: the original reply here was invalid)"


class Diverged(Exception):
    pass


def _action_text(rec):
    kind, target, deal = rec["kind"], rec.get("target"), rec.get("deal_text") or ""
    if kind == "SUBMIT_DEAL":
        return f"[SUBMIT_DEAL] to=[{target}] {deal}" if target else f"[SUBMIT_DEAL] {deal}"
    if kind == "FLOAT_IDEA":
        return f"[FLOAT_IDEA] {deal}"
    if kind == "ACCEPT_DEAL" and rec.get("decision") == "choose":
        return f"[ACCEPT_DEAL] from=[{target}]"
    return f"[{kind}]"


def _final_reply(rec):
    return f"Thought: {rec.get('thought') or ''}\nTalk: {rec.get('talk') or ''}\nAction: {_action_text(rec)}"


class Script:
    """All recorded decisions in the order the engine asked for them."""

    def __init__(self, log):
        items = [(t["game_turn"], 0, i, t) for i, t in enumerate(log.get("buy_decisions", []))]
        n = 0
        for neg in log.get("negotiations", []):
            for t in neg.get("turns", []):
                items.append((t["game_turn"], 1, n, t))
                n += 1
        items.sort(key=lambda x: (x[0], x[1], x[2]))
        # a decision the call budget skipped was never asked: the engine re-creates it
        self.queue = [t for *_, t in items if t.get("attempts", 1) > 0]
        self.pos = 0
        self.current = None  # (record, replies still to give)

    def next_reply(self, speaker, decision):
        if self.pos >= len(self.queue):
            raise Diverged(f"the engine asked {speaker} for one more decision than the log has")
        rec = self.queue[self.pos]
        if rec["speaker"] != speaker or rec["decision"] != decision:
            raise Diverged(f"the engine asked {speaker} ({decision}) where the log has "
                           f"{rec['speaker']} ({rec['decision']}), turn {rec['game_turn']}")
        self.pos += 1
        if rec.get("fell_back"):
            replies = [rec.get("first_reply") or INVALID, INVALID]
        elif rec.get("attempts", 1) > 1:
            replies = [rec.get("first_reply") or INVALID, _final_reply(rec)]
        else:
            replies = [_final_reply(rec)]
        self.current = replies[1:]
        return replies[0]

    def correction(self):
        if not self.current:
            raise Diverged("the engine asked for a correction the log does not have")
        return self.current.pop(0)


class ReplayAgent(Agent):
    def __init__(self, name, script):
        super().__init__(name)
        self.script = script

    def decide_buy(self, game, player, tile):
        return self.script.next_reply(self.name, "buy")

    def open_negotiation(self, game, player, opponents):
        return self.script.next_reply(self.name, "open")

    def respond(self, game, player, opponent, incoming_text, offer):
        return self.script.next_reply(self.name, "respond")

    def respond_to_idea(self, game, player, proposer, idea_text, idea):
        return self.script.next_reply(self.name, "idea_reply")

    def choose_offer(self, game, player, offers_text, offers):
        return self.script.next_reply(self.name, "choose")

    def correct(self, error):
        return self.script.correction()


def rebuild_timeline(log, board):
    """Returns (timeline, note). note is None when the replay matches the log exactly."""
    settings = log.get("settings", {})
    rsi = log.get("rsi") or {}
    seed = rsi.get("seed", settings.get("seed"))
    if seed is None:
        return [], "This game was played without a fixed seed, so it cannot be replayed."
    order = rsi.get("order") or list(log.get("final", {}))
    script = Script(log)
    random.seed(seed)
    game = GameManager(order, agents={n: ReplayAgent(n, script) for n in order},
                       maxNegotiationTurns=settings.get("max_negotiation_turns", 6),
                       maxCallsPerTurn=settings.get("max_calls_per_turn"),
                       maxTurns=None if not settings.get("horizon_shown") else settings.get("turns"),
                       board=board)
    note = None
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            apply_scenario(game, settings.get("scenario"))
            deal_properties(game, settings.get("deal") or 0)
            for _ in range(settings.get("turns") or log.get("turns_played") or 0):
                game.executeTurn()
                if game.isGameOver():
                    break
            if log.get("stopped_early"):
                note = "The original game stopped early; the replay shows it up to that point."
            else:
                game.finishByTurnLimit()
        except Diverged as error:
            note = f"The replay drifted from the log ({error}); what follows that point is not shown."
    if note is None:
        for name, final in log.get("final", {}).items():
            p = game.getPlayer(name)
            props = sorted(game.board.getTile(i).name for i in p.ownedProperties)
            if p.cashBalance != final.get("cash") or props != sorted(final.get("properties", [])):
                note = (f"The replay ended differently from the log for {name} "
                        f"(cash {p.cashBalance} vs {final.get('cash')}).")
                break
    return game.timeline, note

"""Play one game and stream its timeline as JSON lines on stdout (started by web/server.py).

Every line is one event: the engine's timeline events, plus "ask" (an agent is being asked),
"info" (settings, at the start), "saved" (where the log went) and "error". The engine's own
printout goes to stderr. When the game ends the log is saved to logs/ like main.py does,
timeline included, so it shows up in the viewer's list of saved games.

    .venv/bin/python web/live.py --mode mock --players 4 --turns 40 --seed 3
    .venv/bin/python web/live.py --mode llm --ollama deepseek-v4.1-flash:cloud --turns 40

LLM games use the local Ollama server, with thinking off (llm_client.py's default).
"""
import argparse
import contextlib
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "monopoly"))
OLLAMA_URL = "http://localhost:11434"


def parse_args(argv=None):
    from board import DEFAULT_LAYOUT, LAYOUTS  # no model settings: safe before --ollama

    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--mode", choices=["mock", "llm"], default="mock")
    p.add_argument("--ollama", metavar="MODEL", help="Ollama model for --mode llm")
    p.add_argument("--players", type=int, default=4, choices=range(2, 7))
    p.add_argument("--turns", type=int, default=40)
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--board", choices=list(LAYOUTS), default=DEFAULT_LAYOUT)
    p.add_argument("--deal", type=int, default=None)
    p.add_argument("--hide-horizon", action="store_true")
    p.add_argument("--max-negotiation-turns", type=int, default=6)
    p.add_argument("--max-calls-per-turn", type=int, default=12)
    p.add_argument("--max-reply-tokens", type=int, default=1600)
    args = p.parse_args(argv)
    if args.mode == "llm" and not args.ollama:
        p.error("--mode llm needs --ollama MODEL")
    if not 1 <= args.turns <= 200:
        p.error("--turns must be 1 to 200")
    return args


def main():
    args = parse_args()
    out = sys.stdout  # the event stream; everything the engine prints goes to stderr

    def send(event):
        out.write(json.dumps(event) + "\n")
        out.flush()

    if args.mode == "llm":  # before llm_client is imported: it reads these once
        os.environ["CREATEAI_BASE_URL"] = OLLAMA_URL
        os.environ["CREATEAI_API_KEY"] = "ollama"  # Ollama ignores it, the client needs one
        os.environ["LLM_MODEL"] = args.ollama

    import llm_client
    import main as game_main
    from gameManager import GameManager
    from scenarios import deal_properties, default_deal

    if args.deal is None:
        args.deal = default_deal(args.board)
    if args.seed is None:
        args.seed = random.SystemRandom().randrange(1, 10**6)
    random.seed(args.seed)

    # the fields main.build_agents / build_log read
    args.scenario, args.persona_a, args.persona_b, args.show_thoughts = "none", None, None, True
    names = game_main.player_names(args.players)
    game = GameManager(names, agents=game_main.build_agents(args, names),
                       maxNegotiationTurns=args.max_negotiation_turns, showThoughts=True,
                       maxCallsPerTurn=args.max_calls_per_turn,
                       maxTurns=None if args.hide_horizon else args.turns, board=args.board)

    def listen(event):
        if event["type"] == "standings":
            event = {**event, "tokens": llm_client.total_tokens_used}
        send(event)

    game.listeners.append(listen)
    send({"type": "info", "turn": 0, "players": names, "board": args.board, "turns": args.turns,
          "seed": args.seed, "deal": args.deal, "mode": args.mode,
          "model": args.ollama if args.mode == "llm" else None,
          "horizon_shown": not args.hide_horizon})

    stopped = False
    with contextlib.redirect_stdout(sys.stderr):
        deal_properties(game, args.deal)
        try:
            for _ in range(args.turns):
                game.executeTurn()
                if game.isGameOver():
                    break
            game.finishByTurnLimit()
        except llm_client.LLMError as error:
            stopped = True
            game.markStoppedEarly()
            send({"type": "error", "turn": game.turnCount, "message": str(error)})
        path = game_main.save_log(game, args, stopped)
    send({"type": "saved", "turn": game.turnCount, "path": os.path.relpath(path, os.path.join(HERE, "..")),
          "tokens": llm_client.total_tokens_used, "calls": llm_client.total_calls})


if __name__ == "__main__":
    main()

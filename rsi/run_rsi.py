"""Run a recursive self-improvement (RSI) experiment in the Monopoly negotiation playground.

Run from the project's top folder (agent_playground):

    .venv/bin/python rsi/run_rsi.py --ollama deepseek-v4.1-flash:cloud --generations 3 --games 4 --turns 40
    .venv/bin/python rsi/run_rsi.py --dry-run --generations 2 --games 4 --turns 12   # plumbing test, no model

One generation = every lineage (Agent A, B, ...) plays --games games with its current notes,
then every agent reads what happened in its own games and rewrites its notes (the next
version). Seats rotate so each agent moves first equally often, and every generation replays
the same dice seeds, so generations differ by the notes (and model sampling), not by luck.
Version 0 is empty notes: the plain agent, the root of every lineage. Nothing is thrown away:

    runs/<run>/config.json                    settings, model, code version
    runs/<run>/lineages/A/v000.md, v001.md    the notes, version by version
    runs/<run>/lineages/A/changelog.md        what the agent changed and why, per version
    runs/<run>/lineages/A/reflections/        exact prompt and reply of every rewrite
    runs/<run>/gen_00/game_00.json + .txt     full log + readable transcript of every game
    runs/<run>/metrics.csv                    game-level numbers, one row per generation and lineage
    runs/<run>/decisions.csv                  decision-level numbers (see metrics.py): exact, and free

Model settings come from llm_client.py (.env, or --ollama). Thinking is off unless
LLM_THINKING=on.
"""
import argparse
import csv
import json
import multiprocessing
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(PROJECT, "monopoly"))
from board import DEFAULT_LAYOUT, LAYOUTS  # noqa: E402  (no model settings: safe before --ollama)
from scenarios import default_deal  # noqa: E402
OLLAMA_URL = "http://localhost:11434"
METRIC_FIELDS = ["generation", "version", "lineage", "games", "score", "rank", "wins", "cash", "deals",
                 "trade_score", "bad_deals", "paid", "listed", "premium", "tokens", "calls", "fallbacks"]


def parse_args():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--ollama", metavar="MODEL", help="use MODEL from the local Ollama server")
    p.add_argument("--dry-run", action="store_true", help="scripted bots and fake rewrites: tests the plumbing, no model")
    p.add_argument("--players", type=int, default=4)
    p.add_argument("--generations", type=int, default=3, help="rounds of play; there is a rewrite between rounds")
    p.add_argument("--games", type=int, default=4, help="games per generation (a multiple of --players rotates seats evenly)")
    p.add_argument("--turns", type=int, default=40, help="dice rolls per game")
    p.add_argument("--board", choices=list(LAYOUTS), default=DEFAULT_LAYOUT,
                   help="board layout (classic7 = the original 7-property board of runs before 2026-12-11)")
    p.add_argument("--deal", type=int, default=None,
                   help="random properties dealt to each player before turn 1 (default 3 on city20, 0 on classic7)")
    p.add_argument("--hide-horizon", action="store_true",
                   help="do not tell the agents how many dice rolls a game lasts (runs before 2026-12-11 did not)")
    p.add_argument("--seed-base", type=int, default=1000, help="game g of every generation uses seed seed-base + g")
    p.add_argument("--jobs", type=int, default=4, help="games (and rewrites) run at the same time")
    p.add_argument("--max-negotiation-turns", type=int, default=6)
    p.add_argument("--max-calls-per-turn", type=int, default=12)
    p.add_argument("--max-reply-tokens", type=int, default=1600)
    p.add_argument("--label", default="", help="added to the run folder's name")
    p.add_argument("--runs-dir", default=os.path.join(PROJECT, "runs"))
    args = p.parse_args()
    if args.deal is None:
        args.deal = default_deal(args.board)
    if args.deal < 0:
        p.error("--deal must be 0 or more")
    return args


def git_state():
    def git(*args):
        try:
            return subprocess.run(["git", *args], cwd=PROJECT, capture_output=True, text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""
    return {"commit": git("rev-parse", "--short", "HEAD"), "uncommitted_changes": bool(git("status", "--porcelain"))}


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def summarize(rows):
    """Average one lineage's per-game metrics into one row."""
    n = len(rows)
    total = {key: sum(r[key] for r in rows) for key in rows[0]}
    return {
        "games": n, "score": total["score"] / n, "rank": total["rank"] / n, "wins": total["win"],
        "cash": total["cash"] / n, "deals": total["deals"], "trade_score": total["trade_score"] / n,
        "bad_deals": total["bad_deals"], "paid": total["paid"], "listed": total["listed"],
        "premium": total["paid"] / total["listed"] if total["listed"] else None,
        "tokens": total["tokens"], "calls": total["calls"], "fallbacks": total["fallbacks"],
    }


def main():
    args = parse_args()
    if args.ollama:  # before core is imported: llm_client reads the settings once, at import
        os.environ.update(CREATEAI_BASE_URL=OLLAMA_URL, CREATEAI_API_KEY="ollama", LLM_MODEL=args.ollama)
    sys.path.insert(0, HERE)
    import core  # noqa: E402
    import metrics  # noqa: E402
    import llm_client  # noqa: E402

    if not args.dry_run and not os.getenv("CREATEAI_API_KEY"):
        sys.exit("No model key: use --ollama MODEL, put CREATEAI_API_KEY in .env, or use --dry-run.")
    if args.games % args.players:
        print(f"Note: {args.games} games do not split evenly over {args.players} seats.")

    names = [f"Agent {chr(ord('A') + i)}" for i in range(args.players)]
    run_name = time.strftime("%Y%m%d_%H%M%S") + ("_dry" if args.dry_run else "") + (f"_{args.label}" if args.label else "")
    run_dir = os.path.join(args.runs_dir, run_name)
    model = "none (dry run)" if args.dry_run else llm_client.MODEL
    config = {**vars(args), "run": run_name, "model": model, "base_url": llm_client.BASE_URL,
              "thinking": llm_client.THINKING, "notes_word_limit": core.NOTES_WORD_LIMIT,
              "lineages": names, "code": git_state(), "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    write(os.path.join(run_dir, "config.json"), json.dumps(config, indent=2))

    lineage_dir = {n: os.path.join(run_dir, "lineages", n.split()[-1]) for n in names}
    notes = {n: "" for n in names}
    version = {n: 0 for n in names}
    changelog = {n: [] for n in names}
    history = {n: [] for n in names}
    for n in names:
        write(os.path.join(lineage_dir[n], "v000.md"), "")
        write(os.path.join(lineage_dir[n], "changelog.md"),
              f"# {n}: change log\n\n## v000 (root)\nEmpty notes: the plain agent with the base prompt only.\n")

    print(f"RSI run {run_name}\n  model {model} · thinking {llm_client.THINKING} · {args.players} players · "
          f"{args.generations} generations × {args.games} games × {args.turns} rolls · {args.jobs} at a time\n"
          f"  folder {run_dir}\n")
    csv_path = os.path.join(run_dir, "metrics.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerow(METRIC_FIELDS)

    ctx = multiprocessing.get_context("spawn")  # fresh processes: no shared HTTP connections
    with ctx.Pool(args.jobs) as pool:
        for gen in range(args.generations):
            gen_dir = os.path.join(run_dir, f"gen_{gen:02d}")
            os.makedirs(gen_dir, exist_ok=True)
            print(f"=== Generation {gen}  (versions: " + ", ".join(f"{n.split()[-1]} v{version[n]:03d}" for n in names) + ")")
            jobs = []
            for g in range(args.games):
                shift = g % args.players
                jobs.append({
                    "run": run_name, "generation": gen, "game": g, "seed": args.seed_base + g,
                    "order": names[shift:] + names[:shift], "playbooks": dict(notes), "versions": dict(version),
                    "turns": args.turns, "hide_horizon": args.hide_horizon,
                    "board": args.board, "deal": args.deal,
                    "max_negotiation_turns": args.max_negotiation_turns,
                    "max_calls_per_turn": args.max_calls_per_turn, "max_reply_tokens": args.max_reply_tokens,
                    "dry_run": args.dry_run,
                    "out_json": os.path.join(gen_dir, f"game_{g:02d}.json"),
                    "out_txt": os.path.join(gen_dir, f"game_{g:02d}.txt"),
                })
            started = time.time()
            results = []
            for res in pool.imap_unordered(core.play_game, jobs):
                results.append(res)
                order = "".join(n.split()[-1] for n in res["order"])
                scores = " ".join(f"{n.split()[-1]} {s}" for n, s in res["scores"].items())
                flag = f"  STOPPED: {res['error']}" if res["stopped"] else ""
                print(f"  game {res['game']:02d} (order {order}) {res['seconds']:6.0f}s  winner "
                      f"{(res['winner'] or 'draw'):<8} deals {res['deals']}  scores {scores}  "
                      f"tokens {res['tokens']:,}{flag}", flush=True)
            logs = []
            for res in sorted(results, key=lambda r: r["game"]):
                if not res["stopped"]:
                    with open(res["out_json"], encoding="utf-8") as f:
                        logs.append(json.load(f))
            if not logs:
                sys.exit("Every game of this generation stopped early (model errors). See the .txt transcripts.")

            print(f"  -- generation {gen}: {len(logs)} games in {time.time() - started:.0f}s "
                  f"({sum(log['tokens_used'] for log in logs):,} tokens)")
            rows = metrics.generation_rows(logs, names)  # decision-level: exact, and free
            print(metrics.format_table(rows, version))
            metrics.write_csv(os.path.join(run_dir, "decisions.csv"), gen, rows, version)
            stats = {}
            with open(csv_path, "a", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                for n in names:
                    s = summarize([core.player_metrics(log, n) for log in logs])
                    stats[n] = s
                    history[n].append({"version": version[n], "score": s["score"], "rank": s["rank"],
                                       "wins": s["wins"], "games": s["games"], "trade_score": s["trade_score"]})
                    writer.writerow([gen, version[n], n] + [
                        round(s[k], 3) if isinstance(s[k], float) else s[k] for k in METRIC_FIELDS[3:]])

            if gen == args.generations - 1:
                break  # the last generation's games are played; no version is left to test a rewrite
            print(f"  -- rewriting notes...")
            rjobs = [{"name": n, "version": version[n], "playbook": notes[n], "changelog": changelog[n],
                      "history": history[n], "players": args.players, "dry_run": args.dry_run,
                      "board": args.board, "deal": args.deal, "turns": args.turns,
                      "hide_horizon": args.hide_horizon,
                      "digests": [core.game_digest(log, n, i + 1) for i, log in enumerate(logs)]}
                     for n in names]
            for r in pool.imap_unordered(core.reflect, rjobs):
                n, v = r["name"], r["version"]
                folder = lineage_dir[n]
                write(os.path.join(folder, f"v{v:03d}.md"), r["notes"] + "\n")
                write(os.path.join(folder, "reflections", f"v{v:03d}_prompt.txt"), r["prompt"])
                write(os.path.join(folder, "reflections", f"v{v:03d}_reply.txt"),
                      "\n\n===== retry =====\n\n".join(r["replies"]) or "(no reply)")
                s = stats[n]
                entry = (f"\n## v{v:03d} (after generation {gen}: v{version[n]:03d} averaged score "
                         f"{s['score']:.0f}, rank {s['rank']:.2f})\n{r['changelog']}\n")
                if r["problem"]:
                    entry += f"(problem: {r['problem']})\n"
                with open(os.path.join(folder, "changelog.md"), "a", encoding="utf-8") as f:
                    f.write(entry)
                changelog[n].append(f"v{v:03d}: {r['changelog']}")
                notes[n], version[n] = r["notes"], v
                words = len(r["notes"].split())
                print(f"\n  {n} -> v{v:03d} ({words} words){'  PROBLEM: ' + r['problem'] if r['problem'] else ''}")
                print(f"    change: {r['changelog']}")
                print("    " + r["notes"].replace("\n", "\n    "))
            print(metrics.format_notes_report(version[names[0]], metrics.notes_report(
                run_dir, [n.split()[-1] for n in names], version[names[0]])))
            print()

    print(f"\n{metrics.LEGEND}\n\nDone. Everything is in {run_dir}\n  metrics: {csv_path} and decisions.csv")


if __name__ == "__main__":
    main()

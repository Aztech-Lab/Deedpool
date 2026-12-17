"""Did self-revision make an agent stronger? Evaluate an RSI run against the root version.

Run from the project's top folder (agent_playground):

    .venv/bin/python rsi/evaluate.py runs/<run> --ollama deepseek-v4.1-flash:cloud
    .venv/bin/python rsi/evaluate.py runs/<run> --versions 2 4 --seeds 3
    .venv/bin/python rsi/evaluate.py runs/<run> --dry-run          # plumbing test, no model

Design ("one evolved agent among root agents"):
  base     every seat plays v000 (empty notes, the root).
  X_vNNN   lineage X plays its version NNN; every other seat plays v000.
Every condition replays the same games: each seed with every seat rotation, so X sits in
every seat equally often. Each X_vNNN game is compared with the base game of the same seed
and rotation (same dice, same seat): the difference in X's score is the effect of X's notes,
with the luck of the dice taken out. Default seeds start at 2000, so they are new dice
sequences, not the ones the agents trained on.

Games are saved as runs/<run>/eval/<condition>/s<seed>_r<rotation>.json (+ .txt). A finished
game is not played again (one stopped by a model error is), so an interrupted evaluation
can simply be rerun.
Results: printed, and runs/<run>/eval/summary.json + eval/games.csv.
"""
import argparse
import csv
import json
import multiprocessing
import os
import random
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OLLAMA_URL = "http://localhost:11434"


def parse_args():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("run", help="the RSI run folder, e.g. runs/20261211_121737_pilot")
    p.add_argument("--versions", type=int, nargs="+", help="versions to test (default: the last one)")
    p.add_argument("--lineages", nargs="+", help="lineage letters to test (default: all)")
    p.add_argument("--seeds", type=int, default=3, help="number of seeds; each is played in every seat rotation")
    p.add_argument("--seed-base", type=int, default=2000)
    p.add_argument("--turns", type=int, help="dice rolls per game (default: as in the run)")
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--ollama", metavar="MODEL")
    p.add_argument("--dry-run", action="store_true")
    return p.parse_args()


def bootstrap_ci(values, reps=10000, seed=0):
    """95% percentile bootstrap interval of the mean."""
    rng = random.Random(seed)
    means = sorted(statistics.fmean(rng.choices(values, k=len(values))) for _ in range(reps))
    return means[int(0.025 * reps)], means[int(0.975 * reps) - 1]


def main():
    args = parse_args()
    if args.ollama:  # before core is imported: llm_client reads the settings once, at import
        os.environ.update(CREATEAI_BASE_URL=OLLAMA_URL, CREATEAI_API_KEY="ollama", LLM_MODEL=args.ollama)
    sys.path.insert(0, HERE)
    import core  # noqa: E402
    import llm_client  # noqa: E402

    run_dir = os.path.abspath(args.run)
    with open(os.path.join(run_dir, "config.json"), encoding="utf-8") as f:
        config = json.load(f)
    if not args.dry_run and not os.getenv("CREATEAI_API_KEY"):
        sys.exit("No model key: use --ollama MODEL, put CREATEAI_API_KEY in .env, or use --dry-run.")
    if not args.dry_run and not config.get("dry_run") and llm_client.MODEL != config["model"]:
        print(f"Note: the run was made with {config['model']}; evaluating with {llm_client.MODEL}.")

    names = config["lineages"]
    letters = [n.split()[-1] for n in names]
    tested = args.lineages or letters
    last = max(int(f[1:4]) for f in os.listdir(os.path.join(run_dir, "lineages", letters[0])) if f.startswith("v"))
    versions = args.versions or [last]

    def read_notes(letter, version):
        with open(os.path.join(run_dir, "lineages", letter, f"v{version:03d}.md"), encoding="utf-8") as f:
            return f.read().strip()

    conditions = {"base": {n: 0 for n in names}}
    for letter in tested:
        for v in versions:
            if v:
                conditions[f"{letter}_v{v:03d}"] = {n: (v if n.split()[-1] == letter else 0) for n in names}

    turns = args.turns or config["turns"]
    seeds = [args.seed_base + i for i in range(args.seeds)]
    eval_dir = os.path.join(run_dir, "eval_dry" if args.dry_run else "eval")  # never mix test games in
    jobs = []
    for cond, version_of in conditions.items():
        os.makedirs(os.path.join(eval_dir, cond), exist_ok=True)
        for s in seeds:
            for r in range(len(names)):
                out = os.path.join(eval_dir, cond, f"s{s}_r{r}")
                if os.path.exists(out + ".json"):
                    with open(out + ".json", encoding="utf-8") as f:
                        if not json.load(f)["stopped_early"]:
                            continue  # finished before; a game stopped by a model error is played again
                jobs.append({
                    "run": config["run"], "generation": f"eval:{cond}", "game": f"s{s}_r{r}", "seed": s,
                    "order": names[r:] + names[:r], "versions": dict(version_of),
                    "playbooks": {n: read_notes(n.split()[-1], v) for n, v in version_of.items()},
                    "turns": turns, "max_negotiation_turns": config["max_negotiation_turns"],
                    # same condition the lineages were trained in; runs made before the
                    # horizon option (no key in config) never showed it
                    "hide_horizon": config.get("hide_horizon", True),
                    "board": config.get("board", "classic7"), "deal": config.get("deal", 0),
                    "max_calls_per_turn": config["max_calls_per_turn"],
                    "max_reply_tokens": config["max_reply_tokens"], "dry_run": args.dry_run,
                    "out_json": out + ".json", "out_txt": out + ".txt",
                })
    total = len(conditions) * len(seeds) * len(names)
    print(f"Evaluating {config['run']}: conditions {', '.join(conditions)}; seeds {seeds[0]}-{seeds[-1]} × "
          f"{len(names)} rotations; {turns} rolls; model {'none (dry run)' if args.dry_run else llm_client.MODEL}"
          f"\n  {total} games, {total - len(jobs)} already played, {len(jobs)} to play ({args.jobs} at a time)",
          flush=True)

    if jobs:
        ctx = multiprocessing.get_context("spawn")
        with ctx.Pool(args.jobs) as pool:
            for done, res in enumerate(pool.imap_unordered(core.play_game, jobs), 1):
                cond = os.path.basename(os.path.dirname(res["out_json"]))
                flag = f"  STOPPED: {res['error']}" if res["stopped"] else ""
                print(f"  [{done}/{len(jobs)}] {cond:<8} {res['game']:<9} {res['seconds']:5.0f}s  "
                      f"winner {(res['winner'] or 'draw'):<8} deals {res['deals']}  tokens {res['tokens']:,}{flag}",
                      flush=True)

    # --- Results -------------------------------------------------------------
    def load(cond, s, r):
        path = os.path.join(eval_dir, cond, f"s{s}_r{r}.json")
        with open(path, encoding="utf-8") as f:
            log = json.load(f)
        return None if log["stopped_early"] else log

    rows, summary = [], {"run": config["run"], "seeds": seeds, "turns": turns, "conditions": {}}
    print(f"\n{'condition':<10}{'games':>6}{'score':>8}{'Δscore vs base (95% CI)':>28}{'Δrank':>8}"
          f"{'wins':>6}{'base wins':>10}{'premium':>9}{'others Δ':>10}")
    for cond, version_of in conditions.items():
        focal = [n for n, v in version_of.items() if v] or [None]
        for name in focal:
            diffs, rank_diffs, others, scores, wins, base_wins, paid, listed = [], [], [], [], 0, 0, 0, 0
            for s in seeds:
                for r in range(len(names)):
                    log, base = load(cond, s, r), load("base", s, r)
                    if not log or not base:
                        continue
                    for n in names:
                        m = core.player_metrics(log, n)
                        rows.append({"condition": cond, "seed": s, "rotation": r, "player": n,
                                     "version": version_of[n], **m})
                    if name is None:
                        continue
                    m, b = core.player_metrics(log, name), core.player_metrics(base, name)
                    diffs.append(m["score"] - b["score"])
                    rank_diffs.append(m["rank"] - b["rank"])
                    scores.append(m["score"])
                    wins += m["win"]
                    base_wins += b["win"]
                    paid += m["paid"]
                    listed += m["listed"]
                    others.append(statistics.fmean(core.player_metrics(log, n)["score"] - core.player_metrics(base, n)["score"]
                                                   for n in names if n != name))
            if name is None:
                n_games = sum(1 for s in seeds for r in range(len(names)) if load(cond, s, r))
                print(f"{cond:<10}{n_games:>6}   (every seat v000: the reference)")
                continue
            if not diffs:
                print(f"{cond:<10}{0:>6}   no finished games")
                continue
            low, high = bootstrap_ci(diffs)
            mean = statistics.fmean(diffs)
            premium = f"{paid / listed:.2f}x" if listed else "-"
            print(f"{cond:<10}{len(diffs):>6}{statistics.fmean(scores):>8.0f}"
                  f"{f'{mean:+.0f} ({low:+.0f} to {high:+.0f})':>28}{statistics.fmean(rank_diffs):>+8.2f}"
                  f"{wins:>6}{base_wins:>10}{premium:>9}{statistics.fmean(others):>+10.0f}")
            summary["conditions"][cond] = {
                "player": name, "version": version_of[name], "games": len(diffs),
                "mean_score": statistics.fmean(scores), "score_diff_mean": mean, "score_diff_ci95": [low, high],
                "score_diffs": diffs, "rank_diff_mean": statistics.fmean(rank_diffs), "wins": wins,
                "base_wins": base_wins, "premium": paid / listed if listed else None,
                "others_score_diff_mean": statistics.fmean(others),
                "better_in": sum(d > 0 for d in diffs), "worse_in": sum(d < 0 for d in diffs)}
    print("\nΔscore: the agent's score minus its score in the same game (seed, seat) with every seat at v000."
          "\nothers Δ: the same for the three v000 opponents, on average (where the gain came from).")
    with open(os.path.join(eval_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    if rows:
        with open(os.path.join(eval_dir, "games.csv"), "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print(f"Saved: {os.path.join(eval_dir, 'summary.json')} and games.csv")


if __name__ == "__main__":
    main()

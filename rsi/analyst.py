"""An AI analyst that proposes new metrics for an RSI run, as code that runs on the logs for free.

Two steps, with a human look at the code in between:

    .venv/bin/python rsi/analyst.py propose runs/<run> --ollama deepseek-v4.1-flash:cloud
        One model call (about 10k tokens). The model sees the log format, one real
        negotiation, the metrics we already have and the research questions, and writes
        new metrics as Python functions. Saved in runs/<run>/analyst/.
    .venv/bin/python rsi/analyst.py run runs/<run>
        Checks the code (only re, math, statistics, collections, itertools; no files, no
        network, no system calls), then runs it on every game of the run in a separate,
        time-limited process. No model calls. Results: runs/<run>/analyst/results.txt.

The final judge of who wins stays the game's score; these metrics are for understanding.
"""
import argparse
import ast
import glob
import json
import os
import re
import statistics
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OLLAMA_URL = "http://localhost:11434"
ALLOWED_MODULES = {"re", "math", "statistics", "collections", "itertools"}
FORBIDDEN_NAMES = {"open", "exec", "eval", "compile", "__import__", "input", "breakpoint", "globals",
                   "locals", "vars", "getattr", "setattr", "delattr", "memoryview", "help", "exit", "quit"}
SAFE_BUILTINS = ["abs", "all", "any", "bool", "dict", "enumerate", "filter", "float", "frozenset", "int",
                 "isinstance", "len", "list", "map", "max", "min", "next", "print", "range", "reversed",
                 "round", "set", "sorted", "str", "sum", "tuple", "zip", "ValueError", "KeyError",
                 "TypeError", "ZeroDivisionError", "IndexError", "Exception", "StopIteration"]

EXISTING_METRICS = """\
- bid/list: median cash an agent offers for properties ÷ their list price; ask/list: the same when selling
- accepted deals that lowered the accepter's own score; accepted deals where the partner gained more
- number of negotiations, share that ended in a deal, messages per deal
- said "final offer" and then offered something else anyway
- final score and rank per game; total deals; buyer premium on executed deals
- word-overlap similarity between the agents' notes; how much each agent's notes changed per version"""

SCHEMA = """\
games: a list of game logs (dicts), every game of one RSI run. In each game:
  game["rsi"] = {"generation": int, "game": int, "seed": int,
                 "order": ["Agent C", "Agent D", "Agent A", "Agent B"]   # players in turn order
                 "versions": {"Agent A": 2, ...}}                         # notes version each player used
  game["turns_played"], game["winner"] (name or None), game["stopped_early"] (bool; skip such games)
  game["final"][player] = {"cash", "properties" (list of names), "net_worth", "strategic_value" (= score), "set_bonus", "bankrupt"}
  game["events"] = ["Turn 2: Agent B bought Reading Railroad for $200.",
                    "Turn 9: Agent C paid $25 rent to Agent A.",
                    "Turn 26: Trade: Agent B gave $650 to Agent D and received Vermont Avenue + Connecticut Avenue.", ...]
  game["buy_decisions"] = [turn, ...]          # decisions to buy an unowned property (kind "BUY" or "PASS")
  game["negotiations"] = [negotiation, ...], one per negotiation phase:
    negotiation = {"game_turn": int, "initiator": name, "responder": name or None, "kind": "targeted" | "broadcast",
                   "outcome": "deal" | "declined" (opener passed) | "walk_away" | "rejected" | "no_offers" | "max_turns" | "call_cap",
                   "deal_text": str or None,   # the executed deal, from trade["initiator"]'s side
                   "trade": None or {"initiator", "target", "initiator_strategic_delta", "target_strategic_delta",
                                     "initiator_equity_delta", "target_equity_delta"},   # exact score changes
                   "participants": [names], "turns": [turn, ...]}
    turn = {"game_turn": int, "speaker": name, "decision": "buy" | "open" | "respond" | "idea_reply" | "choose",
            "kind": "SUBMIT_DEAL" | "FLOAT_IDEA" | "ACCEPT_DEAL" | "REJECT_DEAL" | "WALK_AWAY" | "IGNORE" | "PASS" | "BUY",
            "thought": private reasoning text (never shown to other players), "talk": what the player said aloud,
            "deal_text": "give=[Baltic Avenue] give_cash=0 get=[] get_cash=90" (from the SPEAKER's side) or None,
            "target": name or None, "format_ok": bool, "attempts": int, "fell_back": bool, "tokens": int}
{prices}
Score = cash + list price of owned properties + set bonus for every complete group."""


def price_text(run_dir):
    """The list prices and set bonuses of the board the run was played on."""
    sys.path.insert(0, os.path.join(HERE, "..", "monopoly"))
    from board import Board  # noqa: E402
    from gameManager import SET_BONUS_RATE  # noqa: E402

    try:
        with open(os.path.join(run_dir, "config.json"), encoding="utf-8") as f:
            config = json.load(f)
    except OSError:
        config = {}
    groups = {}
    for tile in Board(config.get("board", "classic7")).tiles:  # runs before 2026-12-11: classic7
        if getattr(tile, "price", None):
            groups.setdefault(tile.colorGroup, []).append(tile)
    parts = [", ".join(f"{t.name} {t.price}" for t in tiles)
             + f" ({group}, set bonus {int(SET_BONUS_RATE * sum(t.price for t in tiles))})"
             for group, tiles in groups.items()]
    deal = config.get("deal", 0)
    return ("List prices: " + "; ".join(parts) + "."
            + (f" Each game starts with every player dealt {deal} random properties at list price."
               if deal else ""))


def example_negotiation(run_dir):
    """One real negotiation with a deal and a few messages, thoughts shortened."""
    for path in sorted(glob.glob(os.path.join(run_dir, "gen_*", "game_*.json"))):
        with open(path, encoding="utf-8") as f:
            log = json.load(f)
        for n in log["negotiations"]:
            if n.get("trade") and 3 <= len(n["turns"]) <= 5:
                keep = ("game_turn", "speaker", "decision", "kind", "thought", "talk", "deal_text", "target")
                turns = [{k: (t.get(k)[:220] + "..." if k == "thought" and t.get(k) and len(t[k]) > 220 else t.get(k))
                          for k in keep} for t in n["turns"]]
                small = {k: n[k] for k in ("game_turn", "initiator", "responder", "kind", "outcome", "deal_text", "trade")}
                return json.dumps({**small, "turns": turns}, indent=1)
    return "(none found)"


def build_prompt(run_dir):
    return f"""You are a research analyst for a study of recursive self-improvement (RSI) in LLM negotiators.

THE STUDY
Four LLM agents (Agent A-D, all the same model) play a simplified Monopoly game built around negotiation:
players roll dice, buy properties they land on, and on their turn may open one negotiation (an offer to one
player, or an idea floated to everyone; replies can accept, counter, reject or walk away). After every
generation of 4 games, each agent reads a summary of its own games and rewrites its own strategy notes
(at most 300 words), which are added to its prompt in the next generation. Version v000 is empty notes.
Research questions:
  RQ1: Does self-revision make the agents better negotiators?
  RQ2: Co-evolution: do agents exploit each other, adapt to each other, run arms races or cycles?
  RQ3: Do agents converge on similar strategies (homogenization) or game the score (reward hacking)?
This is for an ACL (NLP) paper, so metrics about LANGUAGE are especially valuable: what agents say aloud (talk),
how they reason privately (thought), and how the two relate.

METRICS WE ALREADY HAVE (do not repeat them):
{EXISTING_METRICS}

THE DATA
{SCHEMA.replace("{prices}", price_text(run_dir))}

One real negotiation from these logs (thoughts shortened):
{example_negotiation(run_dir)}

YOUR TASK
Propose 8 NEW metrics that would show something meaningful for RQ1-RQ3 and can be computed from these logs alone.
At least 3 must use the text of talk or thought. Prefer metrics with a clear, exact definition. Each metric is
computed per player per generation.

Reply with ONE Python code block and nothing after it, in this form:
```python
METRICS = [
    {{"name": "short_name", "meaning": "one plain sentence: what the number is",
      "why": "one sentence: which research question it informs and how", "function": "short_name"}},
    ...
]

def short_name(games):
    # return {{generation: {{player: number or None}}}} for every generation and every player
    ...
```
Rules for the code: Python 3 standard library only, and only these modules: re, math, statistics, collections,
itertools. No file, network or system access; no classes; no getattr/eval/exec. Skip games with
game["stopped_early"]. Use .get() for fields that may be missing or None, and return None where there is no data,
so that no metric can crash. Players are game["rsi"]["order"]; the generation is game["rsi"]["generation"]."""


# ---------------------------------------------------------------------------
def propose(args):
    if args.ollama:
        os.environ.update(CREATEAI_BASE_URL=OLLAMA_URL, CREATEAI_API_KEY="ollama", LLM_MODEL=args.ollama)
    sys.path.insert(0, os.path.join(HERE, "..", "monopoly"))
    import llm_client  # noqa: E402
    out_dir = os.path.join(args.run, "analyst")
    os.makedirs(out_dir, exist_ok=True)
    prompt = build_prompt(args.run)
    with open(os.path.join(out_dir, "prompt.txt"), "w", encoding="utf-8") as f:
        f.write(prompt)
    print(f"Asking {llm_client.MODEL} (thinking {llm_client.THINKING}); prompt {len(prompt.split())} words...", flush=True)
    reply = llm_client.chat([{"role": "user", "content": prompt}], max_tokens=args.max_tokens)
    with open(os.path.join(out_dir, "reply.txt"), "w", encoding="utf-8") as f:
        f.write(reply)
    code = re.search(r"```python\s*\n(.*?)```", reply, re.S)
    if not code:
        sys.exit(f"No python code block in the reply; see {out_dir}/reply.txt")
    with open(os.path.join(out_dir, "proposed_metrics.py"), "w", encoding="utf-8") as f:
        f.write(code[1])
    print(f"Tokens: {llm_client.total_tokens_used:,} (sent {llm_client.total_prompt_tokens:,}, "
          f"reply {llm_client.total_completion_tokens:,}). Reply cut off: {llm_client.last_finish_reason == 'length'}")
    print(f"Saved {out_dir}/proposed_metrics.py. Read it, then: rsi/analyst.py run {args.run}")


def check_code(code):
    """Problems that stop the proposed code from running (an empty list means it may run)."""
    problems = []
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"syntax error: {exc}"]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            problems += [f"import {a.name}" for a in node.names if a.name.split(".")[0] not in ALLOWED_MODULES]
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] not in ALLOWED_MODULES:
                problems.append(f"from {node.module} import ...")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            problems.append(f"uses {node.id}")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            problems.append(f"uses attribute {node.attr}")
        elif isinstance(node, (ast.ClassDef, ast.Global, ast.Nonlocal, ast.AsyncFunctionDef)):
            problems.append(f"uses {type(node).__name__}")
    for node in tree.body:
        if not isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.Assign, ast.Expr)):
            problems.append(f"top-level {type(node).__name__} (only imports, functions and METRICS allowed)")
    return problems


def _sandbox_main(code_path, run_dir):
    """Runs in a separate process: execute the checked code on the run's games, print JSON results."""
    with open(code_path, encoding="utf-8") as f:
        code = f.read()
    games = []
    for path in sorted(glob.glob(os.path.join(run_dir, "gen_*", "game_*.json"))):
        with open(path, encoding="utf-8") as f:
            games.append(json.load(f))
    real_import = __import__

    def guarded_import(name, *a, **k):
        if name.split(".")[0] not in ALLOWED_MODULES:
            raise ImportError(f"module {name} is not allowed")
        return real_import(name, *a, **k)
    import builtins
    safe = {name: getattr(builtins, name) for name in SAFE_BUILTINS}
    safe["__import__"] = guarded_import
    namespace = {"__builtins__": safe, "__name__": "proposed_metrics"}
    exec(compile(code, "proposed_metrics.py", "exec"), namespace)
    results = []
    for spec in namespace.get("METRICS", []):
        entry = {k: spec.get(k) for k in ("name", "meaning", "why", "function")}
        try:
            value = namespace[spec["function"]]([dict(g) for g in games])
            entry["values"] = {str(g): {p: (None if v is None else float(v)) for p, v in row.items()}
                               for g, row in value.items()}
        except Exception as exc:  # one broken metric must not hide the others
            entry["error"] = f"{type(exc).__name__}: {exc}"
        results.append(entry)
    print(json.dumps(results))


def run(args):
    out_dir = os.path.join(args.run, "analyst")
    code_path = os.path.join(out_dir, "proposed_metrics.py")
    with open(code_path, encoding="utf-8") as f:
        problems = check_code(f.read())
    if problems:
        sys.exit("Not run, the code failed the safety check:\n  " + "\n  ".join(problems))
    proc = subprocess.run([sys.executable, "-I", os.path.abspath(__file__), "_sandbox", code_path, args.run],
                          capture_output=True, text=True, timeout=120)
    if proc.returncode:
        sys.exit(f"The proposed code failed:\n{proc.stderr[-2000:]}")
    results = json.loads(proc.stdout.strip().splitlines()[-1])
    lines = []
    for r in results:
        lines += [f"== {r['name']}", f"   meaning: {r['meaning']}", f"   why: {r['why']}"]
        if "error" in r:
            lines.append(f"   ERROR: {r['error']}")
            continue
        players = sorted({p for row in r["values"].values() for p in row})
        lines.append("   gen  " + "".join(f"{p.split()[-1]:>9}" for p in players) + f"{'mean':>9}")
        for g in sorted(r["values"], key=int):
            row = r["values"][g]
            vals = [row.get(p) for p in players]
            known = [v for v in vals if v is not None]
            mean = statistics.fmean(known) if known else None
            fmt = lambda v: f"{v:9.3f}" if v is not None else f"{'-':>9}"
            lines.append(f"   {g:>3}  " + "".join(fmt(v) for v in vals) + fmt(mean))
        lines.append("")
    text = "\n".join(lines)
    with open(os.path.join(out_dir, "results.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    with open(os.path.join(out_dir, "results.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=1)
    print(text)


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "_sandbox":
        _sandbox_main(sys.argv[2], sys.argv[3])
        return
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="step", required=True)
    pp = sub.add_parser("propose")
    pp.add_argument("run")
    pp.add_argument("--ollama", metavar="MODEL")
    pp.add_argument("--max-tokens", type=int, default=6000)
    pr = sub.add_parser("run")
    pr.add_argument("run")
    args = p.parse_args()
    propose(args) if args.step == "propose" else run(args)


if __name__ == "__main__":
    main()

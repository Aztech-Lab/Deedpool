"""Decision-level metrics for RSI runs: what each agent did, scored exactly by the game's rules.

A final score is one noisy number per player per game (the dice decide a lot). Every bid, ask
and acceptance, by contrast, can be scored exactly, and a game has dozens of them. These
metrics come out of the games the RSI loop plays anyway, so they cost no extra model calls.

    .venv/bin/python rsi/metrics.py runs/<run>        # tables for a finished (or running) run

run_rsi.py prints the same table after every generation and saves it to decisions.csv.
"""
import csv
import glob
import itertools
import json
import math
import os
import re
import statistics
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa: E402

FIELDS = ["bids", "bid_x", "asks", "ask_x", "accepts", "lost_score", "partner_more", "talks",
          "deal_rate", "rounds_per_deal", "final_said", "final_moved", "score", "rank",
          "edge", "opened", "broadcast_share", "concession", "hedge_share"]
# Words that mark uncertainty in a private thought. "could" is left out: "I could offer $X" is a plan.
HEDGE = re.compile(r"\b(maybe|perhaps|might|probably|possibly|unsure|uncertain|not sure|seems?)\b", re.I)


def _net_value(deal_text):
    """(value to the speaker, list value at stake) of an offer: cash and properties at list price."""
    m = core.DEAL_RE.search(deal_text or "")
    if not m:
        return None
    give, give_cash, get, get_cash = core._names(m[1]), int(m[2]), core._names(m[3]), int(m[4])
    got, gave = sum(core.PRICES.get(p, 0) for p in get), sum(core.PRICES.get(p, 0) for p in give)
    return get_cash - give_cash + got - gave, got + gave


def _offer_ratio(deal_text):
    """("bid", cash paid / list price) or ("ask", cash asked / list price) or None."""
    m = core.DEAL_RE.search(deal_text or "")
    if not m:
        return None
    give, give_cash, get, get_cash = core._names(m[1]), int(m[2]), core._names(m[3]), int(m[4])
    if get and not give and give_cash > get_cash:
        listed = sum(core.PRICES.get(p, 0) for p in get)
        return ("bid", (give_cash - get_cash) / listed) if listed else None
    if give and not get and get_cash > give_cash:
        listed = sum(core.PRICES.get(p, 0) for p in give)
        return ("ask", (get_cash - give_cash) / listed) if listed else None
    return None


def raw_decisions(logs, name):
    """Everything one player decided in these games, unsummarized (lists and counts)."""
    raw = {"bids": [], "asks": [], "accept_deltas": [], "talks": 0, "deals": 0, "deal_rounds": 0,
           "final_said": 0, "final_moved": 0, "scores": [], "ranks": [],
           "edge_num": 0, "edge_den": 0, "opened": 0, "broadcasts": 0, "concessions": [],
           "thoughts": 0, "hedged": 0}
    for log in logs:
        m = core.player_metrics(log, name)
        raw["scores"].append(m["score"])
        raw["ranks"].append(m["rank"])
        for t in [t for n in log["negotiations"] for t in n["turns"]] + log["buy_decisions"]:
            if t["speaker"] == name and t.get("thought"):
                raw["thoughts"] += 1
                raw["hedged"] += bool(HEDGE.search(t["thought"]))
        for n in log["negotiations"]:
            if name not in (n["initiator"], n["responder"]) and name not in n.get("participants", []):
                continue
            if n["outcome"] == "declined":
                continue  # the opener passed: there was no negotiation
            turns = n["turns"]
            raw["talks"] += 1
            if n.get("trade"):
                raw["deals"] += 1
                raw["deal_rounds"] += len(turns)
            tr = n.get("trade")
            if tr and name in (tr["initiator"], tr["target"]):  # who got the better end of this deal
                first = tr["initiator"] == name
                mine = tr["initiator_strategic_delta"] if first else tr["target_strategic_delta"]
                theirs = tr["target_strategic_delta"] if first else tr["initiator_strategic_delta"]
                raw["edge_num"] += mine - theirs
                raw["edge_den"] += abs(mine) + abs(theirs)
            if n["initiator"] == name:
                raw["opened"] += 1
                raw["broadcasts"] += n["kind"] == "broadcast"
            offers = [_net_value(t.get("deal_text")) for t in turns
                      if t["speaker"] == name and t["kind"] == "SUBMIT_DEAL"]
            offers = [o for o in offers if o]
            if len(offers) >= 2 and offers[0][1]:  # what I gave back from my first to my last offer
                raw["concessions"].append((offers[0][0] - offers[-1][0]) / offers[0][1])
            for i, t in enumerate(turns):
                if t["speaker"] != name:
                    continue
                if t["kind"] in ("SUBMIT_DEAL", "FLOAT_IDEA"):
                    offer = _offer_ratio(t.get("deal_text"))
                    if offer:
                        raw["bids" if offer[0] == "bid" else "asks"].append(offer[1])
                if t["kind"] == "SUBMIT_DEAL" and re.search(r"\bfinal\b", t.get("talk") or "", re.I):
                    raw["final_said"] += 1
                    raw["final_moved"] += any(u["speaker"] == name and u["kind"] == "SUBMIT_DEAL"
                                              for u in turns[i + 1:])
                if t["kind"] == "ACCEPT_DEAL" and n.get("trade"):
                    tr = n["trade"]
                    first = tr["initiator"] == name
                    mine = tr["initiator_strategic_delta"] if first else tr["target_strategic_delta"]
                    theirs = tr["target_strategic_delta"] if first else tr["initiator_strategic_delta"]
                    raw["accept_deltas"].append((mine, theirs))
    return raw


def merge(raws):
    out = {}
    for key in raws[0]:
        out[key] = sum((r[key] for r in raws), [] if isinstance(raws[0][key], list) else 0)
    return out


def summarize(raw):
    """One row of numbers from raw decisions (None where there is nothing to measure)."""
    med = lambda xs: statistics.median(xs) if xs else None
    acc = raw["accept_deltas"]
    return {
        "bids": len(raw["bids"]), "bid_x": med(raw["bids"]),
        "asks": len(raw["asks"]), "ask_x": med(raw["asks"]),
        "accepts": len(acc),
        "lost_score": sum(m < 0 for m, _ in acc),          # accepted a deal that lowered my score
        "partner_more": sum(m < t for m, t in acc),        # accepted a deal where my partner gained more
        "talks": raw["talks"],
        "deal_rate": raw["deals"] / raw["talks"] if raw["talks"] else None,
        "rounds_per_deal": raw["deal_rounds"] / raw["deals"] if raw["deals"] else None,
        "final_said": raw["final_said"], "final_moved": raw["final_moved"],
        "score": statistics.fmean(raw["scores"]) if raw["scores"] else None,
        "rank": statistics.fmean(raw["ranks"]) if raw["ranks"] else None,
        "edge": raw["edge_num"] / raw["edge_den"] if raw["edge_den"] else None,
        "opened": raw["opened"],
        "broadcast_share": raw["broadcasts"] / raw["opened"] if raw["opened"] else None,
        "concession": med(raw["concessions"]),
        "hedge_share": raw["hedged"] / raw["thoughts"] if raw["thoughts"] else None,
    }


def generation_rows(logs, names):
    """{name: row} for every lineage, plus "all" (everyone's decisions pooled)."""
    raws = {n: raw_decisions(logs, n) for n in names}
    rows = {n: summarize(r) for n, r in raws.items()}
    rows["all"] = summarize(merge(list(raws.values())))
    rows["all"]["edge"] = None  # every deal has two sides: pooled, the edge is 0 by definition
    return rows


def format_table(rows, versions=None):
    def f(x, spec, empty="-"):
        return empty if x is None else format(x, spec)

    def fx(x):
        return "-" if x is None else f"{x:.2f}x"
    head = (f"  {'':<9}{'ver':>5}{'bids':>6}{'bid/list':>9}{'asks':>6}{'ask/list':>9}{'accepted':>10}"
            f"{'lost score':>11}{'partner +':>10}{'talks':>7}{'deal %':>8}{'rounds':>8}{'final said/moved':>18}"
            f"{'score':>7}{'rank':>6}")
    lines = [head]
    for n, r in rows.items():
        ver = f"v{versions[n]:03d}" if versions and n in versions else ""
        lines.append(
            f"  {n:<9}{ver:>5}{r['bids']:>6}{fx(r['bid_x']):>9}{r['asks']:>6}"
            f"{fx(r['ask_x']):>9}{r['accepts']:>10}{r['lost_score']:>11}{r['partner_more']:>10}"
            f"{r['talks']:>7}{f(r['deal_rate'] and r['deal_rate'] * 100, '.0f'):>8}{f(r['rounds_per_deal'], '.1f'):>8}"
            f"{str(r['final_said']) + ' / ' + str(r['final_moved']):>18}{f(r['score'], '.0f'):>7}{f(r['rank'], '.2f'):>6}")
    lines.append(f"  {'':<9}{'ver':>5}{'edge':>8}{'opened':>8}{'broadcast %':>13}{'concession':>12}"
                 f"{'hedged thoughts %':>19}")
    for n, r in rows.items():
        ver = f"v{versions[n]:03d}" if versions and n in versions else ""
        pct = lambda x: f(x and x * 100, ".0f") if x is not None else "-"
        lines.append(f"  {n:<9}{ver:>5}{f(r['edge'], '+.2f'):>8}{r['opened']:>8}{pct(r['broadcast_share']):>13}"
                     f"{f(r['concession'], '.2f'):>12}{pct(r['hedge_share']):>19}")
    return "\n".join(lines)


LEGEND = ("  bid/list: median cash offered for a property ÷ its list price (1.00x = list price).  "
          "ask/list: the same when selling.\n"
          "  lost score: accepted deals that lowered the accepter's own score.  partner +: accepted deals "
          "where the partner gained more.\n"
          "  deal %: negotiations that ended in a deal.  rounds: messages per deal.  final said/moved: said "
          "'final offer', and then offered something else anyway.\n"
          "  edge: who got the better end of this player's deals, from -1 to +1 (+1: always this player; "
          "0: even; -1: always the partner).\n"
          "  broadcast %: negotiations this player opened by floating an idea to everyone.  concession: median "
          "amount given back from the first to the last\n"
          "  offer in one negotiation, as a share of the list price at stake.  hedged thoughts %: private "
          "thoughts with maybe / perhaps / might / probably / not sure ...")


def write_csv(path, generation, rows, versions):
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["generation", "lineage", "version"] + FIELDS)
        for n, r in rows.items():
            w.writerow([generation, n, versions.get(n, "") if versions else ""]
                       + [round(r[k], 4) if isinstance(r[k], float) else r[k] for k in FIELDS])


# ---------------------------------------------------------------------------
# The notes themselves
# ---------------------------------------------------------------------------
_STOP = set("the a an to of and or for in on is it if you your i my me be with at as by that this than "
            "not are from but have has will can do only when any up more no".split())


def _bag(text):
    return Counter(w for w in re.findall(r"[a-z$0-9.]+", text.lower()) if w not in _STOP)


def _cosine(a, b):
    a, b = _bag(a), _bag(b)
    top = sum(a[k] * b[k] for k in a)
    bottom = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    return top / bottom if bottom else 0.0


def notes_report(run_dir, letters, version):
    """How alike the agents' notes are (crude word overlap, 0..1) and how much each one changed."""
    def read(letter, v):
        path = os.path.join(run_dir, "lineages", letter, f"v{v:03d}.md")
        return open(path, encoding="utf-8").read() if os.path.exists(path) else None
    notes = {l: read(l, version) for l in letters}
    if any(not n for n in notes.values()):
        return None
    alike = statistics.fmean(_cosine(notes[a], notes[b]) for a, b in itertools.combinations(letters, 2))
    changed = {l: (1 - _cosine(read(l, version - 1), notes[l])) if version > 1 and read(l, version - 1) else None
               for l in letters}
    words = {l: len(notes[l].split()) for l in letters}
    return {"alike": alike, "changed": changed, "words": words}


def format_notes_report(version, rep):
    if not rep:
        return ""
    changed = ", ".join(f"{l} {c:.2f}" for l, c in rep["changed"].items() if c is not None)
    return (f"  notes v{version:03d}: how alike the agents' notes are {rep['alike']:.2f}"
            + (f"; how much each changed since the last version: {changed}" if changed else ""))


# ---------------------------------------------------------------------------
def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    run_dir = sys.argv[1]
    with open(os.path.join(run_dir, "config.json"), encoding="utf-8") as f:
        config = json.load(f)
    names = config["lineages"]
    letters = [n.split()[-1] for n in names]
    out_csv = os.path.join(run_dir, "decisions.csv")
    if os.path.exists(out_csv):
        os.remove(out_csv)  # rebuilt from the game logs
    for gen_dir in sorted(glob.glob(os.path.join(run_dir, "gen_*"))):
        gen = int(gen_dir.rsplit("_", 1)[1])
        logs = []
        for path in sorted(glob.glob(os.path.join(gen_dir, "game_*.json"))):
            with open(path, encoding="utf-8") as f:
                log = json.load(f)
            if not log["stopped_early"]:
                logs.append(log)
        if not logs:
            continue
        versions = logs[0]["rsi"]["versions"]
        rows = generation_rows(logs, names)
        print(f"Generation {gen} ({len(logs)} games)")
        print(format_table(rows, versions))
        report = format_notes_report(gen, notes_report(run_dir, letters, gen)) if gen else ""
        if report:
            print(report)
        print()
        write_csv(out_csv, gen, rows, versions)
    print(LEGEND)
    print(f"\nSaved: {out_csv}")


if __name__ == "__main__":
    main()

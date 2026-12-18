"""Build the read-only public site (GitHub Pages): every replay and RSI run, no server.

    .venv/bin/python web/build_static.py              # writes _site/
    .venv/bin/python web/build_static.py --out DIR

The site is the same page as web/server.py serves, in "static mode": the server's answers are
written out once as JSON files (data/), and the browser does all the playing back and drawing.
Old logs without a timeline are rebuilt here, once, by replaying them on the same dice
(web/replay.py), so visitors' browsers only read finished timelines. Live games, sign-in and the
accounts page need the server and are hidden.

It needs only what the engine needs (requirements.txt); GitHub Actions runs it on every push to main
and publishes the result (.github/workflows/pages.yml). No model is called and no tokens are spent.
"""
import argparse
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import server  # noqa: E402

STATIC_FILES = ["style.css", "i18n.js", "charts.js", "rsi.js", "app.js"]


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))


def build(out, data_url=""):
    if os.path.exists(out):
        if not os.path.isfile(os.path.join(out, ".deedpool-site")):
            sys.exit(f"{out} exists and is not a site this script built; pick another --out")
        shutil.rmtree(out)
    os.makedirs(os.path.join(out, "static"))
    open(os.path.join(out, ".deedpool-site"), "w").close()  # marks the folder as ours to replace
    open(os.path.join(out, ".nojekyll"), "w").close()        # serve files as they are

    for name in STATIC_FILES:
        shutil.copy(os.path.join(server.STATIC, name), os.path.join(out, "static", name))
    with open(os.path.join(server.STATIC, "index.html"), encoding="utf-8") as f:
        page = f.read()
    # relative paths (the site lives under /<repo>/), and the switch that turns on static mode
    page = page.replace('href="/static/', 'href="static/').replace('src="/static/', 'src="static/')
    switch = "window.DEEDPOOL_STATIC = true;"
    if data_url:  # live data from a dataset (web/publish_hf.py); this copy stays as the fallback
        switch += f" window.DEEDPOOL_DATA = {json.dumps(data_url)};"
    page = page.replace('<script src="static/i18n.js">',
                        f'<script>{switch}</script>\n<script src="static/i18n.js">', 1)
    assert "window.DEEDPOOL_STATIC" in page and "/static/" not in page
    with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)

    data = os.path.join(out, "data")
    write_json(os.path.join(data, "boards.json"), server.BOARDS)
    games = server.list_games()
    write_json(os.path.join(data, "games.json"), {"games": games})
    rebuilt = 0
    for g in games:
        game, problem = server.load_game(g["id"])
        if problem:
            sys.exit(f"{g['id']}: {problem}")
        rebuilt += bool(game.get("rebuilt") is not None or not g["has_timeline"])
        write_json(os.path.join(data, "games", *g["id"].split("/")), game)
    runs = server.list_runs()
    write_json(os.path.join(data, "runs.json"), {"runs": runs})
    for r in runs:
        run, problem = server.load_run(r["id"])
        if problem:
            sys.exit(f"{r['id']}: {problem}")
        write_json(os.path.join(data, "runs", r["id"] + ".json"), run)

    size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(out) for f in fs)
    print(f"Built {out}: {len(games)} games ({rebuilt} rebuilt from old logs), {len(runs)} RSI runs, "
          f"{size / 1e6:.1f} MB")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", default=os.path.join(server.PROJECT, "_site"))
    p.add_argument("--data-url", default=os.environ.get("DEEDPOOL_DATA_URL", ""),
                   help="read the data from this base URL (a dataset filled by web/publish_hf.py), falling back to the copy here")
    args = p.parse_args()
    build(os.path.abspath(args.out), args.data_url)


if __name__ == "__main__":
    main()

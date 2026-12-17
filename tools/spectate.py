"""Watch a Monopoly game live, in color.

Runs monopoly/main.py inside this process with private thoughts shown, and prints every
move as it happens: who rolled, who thinks what, who says what, every offer, every deal,
and the standings after each roll. All main.py options pass straight through, and the
JSON log is still saved to logs/ as usual.

Run from the project's top folder (agent_playground):

    .venv/bin/python tools/spectate.py --ollama deepseek-v4.1-flash:cloud --turns 8 --seed 1
    .venv/bin/python tools/spectate.py --ollama deepseek-v4.1-flash:cloud --players 2 --scenario swap
    .venv/bin/python tools/spectate.py --players 4 --turns 20          # offline rule-based bots, free
    .venv/bin/python tools/spectate.py --delay 1 ...                    # slower, easier to follow
    .venv/bin/python tools/spectate.py --follow runs/<run>              # watch an RSI run's games

Spectator options (everything else goes to main.py):
    --ollama MODEL   use MODEL from the local Ollama server (http://localhost:11434);
                     implies --mode llm unless you give --mode yourself
    --delay S        pause S seconds after every agent reply (default 0)
    --no-thoughts    hide the agents' private thoughts
    --follow PATH    do not start a game: show a game transcript as it is written. PATH is a
                     game_*.txt, or an RSI run folder: then game 0 of every generation, live,
                     and every agent's rewritten notes in between
"""
import argparse
import contextlib
import io
import json
import os
import re
import shutil
import sys
import textwrap
import time

MONOPOLY_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "monopoly")
OLLAMA_URL = "http://localhost:11434"

# --- Colors ---------------------------------------------------------------
USE_COLOR = sys.stdout.isatty() and not os.getenv("NO_COLOR")
AGENT_COLORS = ["94", "92", "93", "95", "96", "91"]  # A blue, B green, C yellow, D magenta, ...


def sgr(code):
    return f"\033[{code}m" if USE_COLOR else ""


RESET, BOLD, DIM, DIM_ITALIC = sgr("0"), sgr("1"), sgr("2"), sgr("2;3")
RED, GREEN, YELLOW, CYAN, MAGENTA = sgr("91"), sgr("92"), sgr("93"), sgr("96"), sgr("95")
AGENT_RE = re.compile(r"\bAgent ([A-Z])\b")


def agent_color(name):
    match = AGENT_RE.search(name or "")
    if not match:
        return ""
    return sgr("1;" + AGENT_COLORS[(ord(match.group(1)) - ord("A")) % len(AGENT_COLORS)])


def paint_agents(text, base=""):
    """Color every 'Agent X' in text, then go back to the line's own style."""
    return AGENT_RE.sub(lambda m: f"{agent_color(m.group(0))}{m.group(0)}{RESET}{base}", text)


def width():
    return min(shutil.get_terminal_size((100, 20)).columns, 110)


# --- Output ---------------------------------------------------------------
class Spectator:
    """Replaces sys.stdout: colors each finished line from the engine before printing it."""

    def __init__(self, real, total_turns):
        self.real = real
        self.total_turns = total_turns
        self.game = None  # the running game, set when a turn starts
        self.partial = ""
        self.in_summary = False
        self.rolls = 0  # rolls seen so far (used when there is no live game to ask)

    # file-like API ------------------------------------------------------
    def write(self, text):
        self.partial += text
        while "\n" in self.partial:
            line, self.partial = self.partial.split("\n", 1)
            self.emit(self.style(line))
        return len(text)

    def flush(self):
        self.real.flush()

    def isatty(self):
        return self.real.isatty()

    def emit(self, text):
        self.real.write(text + "\n")
        self.real.flush()

    # styling ------------------------------------------------------------
    def style(self, line):
        s = line.strip()
        if not s:
            return ""
        if "GAME SUMMARY" in s:
            self.in_summary = True
        if self.in_summary:
            return paint_agents(line)

        m = re.match(r"(Agent [A-Z]) rolled a (\d+)\s*(.*)", s)
        if m:
            self.rolls += 1
            roll = self.game.turnCount if self.game else self.rolls
            of = f"/{self.total_turns}" if self.total_turns else ""
            title = f" Roll {roll}{of} · {m.group(1)} rolled {m.group(2)} {m.group(3)}".rstrip() + " "
            return f"{agent_color(m.group(1))}━━━{title}{'━' * max(3, width() - len(title) - 3)}{RESET}"
        rules = [
            ("-> Landed on:", "  📍 ", ""),
            ("-> [DECISION]", "  🤔 ", ""),
            ("-> TRANSACTION:", "  💸 ", YELLOW),
            ("-> BANKRUPTCY", "  💀 ", BOLD + RED),
            ("[NEGOTIATION] Outcome:", "  🏁 ", CYAN),
            ("[NEGOTIATION]", "  🤝 ", CYAN),
            ("-> TRADE REFUSED", "  ❌ ", RED),
            ("-> ACTION: Trade Accepted", "  ✅ ", BOLD + GREEN),
            ("[LLM]", "  ⚠️  ", DIM + YELLOW),
            ("*** GAME OVER", "\n🏆 ", BOLD + MAGENTA),
        ]
        for start, icon, color in rules:
            if s.startswith(start):
                text = s.replace("-> ", "", 1) if start.startswith("->") else s
                text = re.sub(r"^\[(DECISION|NEGOTIATION)\] ", "", text)
                if start == "[NEGOTIATION] Outcome:" and "deal" in s.split(":", 1)[1]:
                    color = BOLD + GREEN
                return f"{icon}{color}{paint_agents(text, color)}{RESET}"
        if s.startswith("-> ACTION:"):
            text = s[len("-> ACTION: "):]
            if " bought " in text:
                return f"  🏠 {GREEN}{paint_agents(text, GREEN)}{RESET}"
            if "drew a card" in text:
                return f"  🃏 {paint_agents(text)}"
            return f"  ·  {DIM}{paint_agents(text, DIM)}{RESET}"
        if s.startswith("--- TRADE PROPOSAL"):
            return f"  {BOLD}📜 Trade proposal{RESET}"
        if s.startswith(("GIVING:", "FOR:", "-> [BATNA", "Strategic value")) or "Equity Shift" in s:
            return f"     {DIM}{paint_agents(s, DIM)}{RESET}"
        # Agent replies as they appear in a saved transcript (--follow); live games never get here.
        if s.startswith("[thought]"):
            indent = " " * 8
            body = textwrap.fill(s[len("[thought]"):].strip(), width(), initial_indent=indent, subsequent_indent=indent)
            return f"     💭 {DIM}thinks:{RESET}\n{DIM_ITALIC}{body}{RESET}"
        m = re.match(r'(Agent [A-Z]): (".*)', s)
        if m:
            return f"     🗣️  {agent_color(m.group(1))}{m.group(1)}:{RESET} {BOLD}{m.group(2)}{RESET}"
        if s.startswith("-> ["):
            main_part, _, note = s[3:].partition("   (")
            note = f"\n        {DIM}({note}{RESET}" if note else ""
            color = RED if "(!)" in s else ""
            return f"     ▶  {color}{paint_agents(main_part, color)}{RESET}{note}"
        return paint_agents(line)

    # agent replies --------------------------------------------------------
    def thought(self, speaker, text):
        indent = " " * 8
        body = "\n".join(
            textwrap.fill(p, width(), initial_indent=indent, subsequent_indent=indent)
            for p in text.splitlines() if p.strip()
        )
        self.emit(f"     💭 {agent_color(speaker)}{speaker}{RESET} {DIM}thinks:{RESET}")
        self.emit(f"{DIM_ITALIC}{body}{RESET}")

    def talk(self, speaker, text):
        indent = " " * 8
        wrapped = textwrap.fill(text, width(), initial_indent=" " * 8,
                                subsequent_indent=indent)[len(indent):]
        self.emit(f"     🗣️  {agent_color(speaker)}{speaker}:{RESET} {BOLD}{wrapped}{RESET}")

    def action(self, speaker, text):
        main_part, _, note = text.partition("   (")
        if main_part.startswith(f"{speaker}: "):  # idea replies name the speaker again
            main_part = main_part[len(speaker) + 2:]
        note = f"\n        {DIM}({note}{RESET}" if note else ""
        color = RED if "(!)" in text else ""
        self.emit(f"     ▶  {agent_color(speaker)}{speaker}{RESET} {color}{paint_agents(main_part, color)}{RESET}{note}")

    def standings(self, game):
        parts = []
        for p in game.players:
            if p.isBankrupt:
                parts.append(f"{agent_color(p.playerName)}{p.playerName}{RESET} {RED}bankrupt{RESET}")
            else:
                parts.append(f"{agent_color(p.playerName)}{p.playerName}{RESET} {game.calculateStrategicValue(p)}"
                             f"{DIM} (${p.cashBalance}){RESET}")
        self.emit(f"  📊 {DIM}score (cash):{RESET} " + " │ ".join(parts))


def follow_file(path, delay):
    """Show one game transcript, colored, while it is still being written; return when it ends."""
    spectator = Spectator(sys.stdout, None)
    spectator.emit(f"{BOLD}🎲 Following{RESET} {DIM}{os.path.relpath(path)}{RESET}")
    idle, pending = 0.0, ""
    with open(path, encoding="utf-8") as f:
        while True:
            chunk = f.readline()
            if chunk:
                pending += chunk
                if pending.endswith("\n"):  # only whole lines; a half-written one waits
                    spectator.emit(spectator.style(pending.rstrip("\n")))
                    if delay and pending.lstrip().startswith("-> ["):
                        time.sleep(delay)
                    pending = ""
                idle = 0.0
                continue
            if spectator.in_summary and idle >= 2:
                return
            time.sleep(0.3)
            idle += 0.3


def show_new_notes(run_dir, version, shown):
    """Print each agent's rewrite (change log entry + notes) once its v<version>.md exists."""
    lineages = os.path.join(run_dir, "lineages")
    for letter in sorted(os.listdir(lineages)) if os.path.isdir(lineages) else []:
        notes_path = os.path.join(lineages, letter, f"v{version:03d}.md")
        if version == 0 or (letter, version) in shown or not os.path.exists(notes_path):
            continue
        shown.add((letter, version))
        name = f"Agent {letter}"
        with open(os.path.join(lineages, letter, "changelog.md"), encoding="utf-8") as f:
            entry = f.read().split(f"## v{version:03d}")[-1].split("\n## ")[0].strip()
        with open(notes_path, encoding="utf-8") as f:
            notes = f.read().strip()
        title = f" {name} rewrites its notes → v{version:03d} "
        print(f"\n{agent_color(name)}✍️ {title}{'─' * max(3, width() - len(title) - 3)}{RESET}")
        print(textwrap.indent(f"{DIM}{paint_agents(entry, DIM)}{RESET}", "  "))
        print(textwrap.indent(paint_agents(notes), "    "), flush=True)


def follow_run(run_dir, delay):
    """Watch an RSI run: game 0 of every generation live, and every rewrite in between."""
    with open(os.path.join(run_dir, "config.json"), encoding="utf-8") as f:
        generations = json.load(f)["generations"]
    shown = set()
    for gen in range(generations):  # version <gen> is played in generation <gen>; v000 is empty
        path = os.path.join(run_dir, f"gen_{gen:02d}", "game_00.txt")
        while not os.path.exists(path):
            show_new_notes(run_dir, gen, shown)
            time.sleep(1)
        show_new_notes(run_dir, gen, shown)
        print(f"\n{BOLD}══ Generation {gen} · game 0 of {generations} generations ══{RESET}")
        follow_file(path, delay)
    print(f"\n{BOLD}The run has played its last generation.{RESET}")


# --- Wiring ---------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--ollama", metavar="MODEL")
    parser.add_argument("--delay", type=float, default=0.0)
    parser.add_argument("--no-thoughts", action="store_true")
    parser.add_argument("--follow", metavar="PATH")
    parser.add_argument("-h", "--help", action="store_true")
    mine, rest = parser.parse_known_args()
    if mine.help:
        print(__doc__)
        return
    if mine.follow:
        try:
            if os.path.isdir(mine.follow):
                follow_run(mine.follow, mine.delay)
            else:
                follow_file(mine.follow, mine.delay)
        except KeyboardInterrupt:
            pass
        return

    if mine.ollama:  # must be set before llm_client is imported: it reads the settings then
        os.environ["CREATEAI_BASE_URL"] = OLLAMA_URL
        os.environ["CREATEAI_API_KEY"] = "ollama"  # Ollama ignores the key, but the client needs one
        os.environ["LLM_MODEL"] = mine.ollama
        if not any(a == "--mode" or a.startswith("--mode=") for a in rest):
            rest = ["--mode", "llm"] + rest
    if not mine.no_thoughts and "--show-thoughts" not in rest:
        rest.append("--show-thoughts")

    turns_parser = argparse.ArgumentParser(add_help=False)
    turns_parser.add_argument("--turns", type=int, default=10)  # main.py's defaults
    turns_parser.add_argument("--mode", default="mock")
    known = turns_parser.parse_known_args(rest)[0]
    total_turns = known.turns

    sys.path.insert(0, os.path.abspath(MONOPOLY_DIR))
    import gameManager
    import llm_client
    import negotiation
    import main as game_main

    spectator = Spectator(sys.stdout, total_turns)

    original_print_turn = negotiation._print_turn

    def print_turn(game, turn):
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            original_print_turn(game, turn)
        for line in captured.getvalue().splitlines():
            s = line.strip()
            if s.startswith("[thought]"):
                spectator.thought(turn.speaker, s[len("[thought]"):].strip())
            elif s.startswith("->"):
                spectator.action(turn.speaker, s[2:].strip())
            elif s.startswith(f"{turn.speaker}:"):
                spectator.talk(turn.speaker, s.split(":", 1)[1].strip())
            elif s:
                spectator.emit(paint_agents(line))
        if mine.delay:
            time.sleep(mine.delay)

    negotiation._print_turn = print_turn

    original_execute_turn = gameManager.GameManager.executeTurn

    def execute_turn(game):
        spectator.game = game
        original_execute_turn(game)
        spectator.standings(game)

    gameManager.GameManager.executeTurn = execute_turn

    if known.mode == "mock":
        where = "rule-based bots, no model"
    else:
        where = f"Ollama · {llm_client.MODEL}" if mine.ollama else llm_client.MODEL
        where += f" · thinking {llm_client.THINKING}"
    spectator.emit(f"{BOLD}🎲 Spectating{RESET} {DIM}({where}; main.py {' '.join(rest)}){RESET}")
    sys.argv = [os.path.join(MONOPOLY_DIR, "main.py")] + rest
    sys.stdout = spectator
    try:
        game_main.main()
    except KeyboardInterrupt:
        spectator.emit(f"\n{YELLOW}Stopped by you (Ctrl-C). No log was saved for this game.{RESET}")
    finally:
        sys.stdout = spectator.real


if __name__ == "__main__":
    main()

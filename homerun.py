"""Home nation run (planned test escape-home-run, autopilot review 2026-12-06; built OFF 2026-12-13).

Every post is one home nation against the next country on its list, with the same ring-escape
match and rules as the cup: "CAN SCOTLAND BEAT EVERY COUNTRY?". The run goes on while the home
nation keeps winning; the first loss ends it ("RUN OVER AT 6") and the next home nation starts
its own run. England, Scotland, Wales, Ireland in turn, then round again with a new shuffle.

Why: since 3 Nov, cup matches with a home nation got a median 2,807 views against 925 for the
rest (n=18/64), and a climax people wait for (a run ending, like @ccraces' FINAL parts) pulls
far more than one match among 31.

State lives in the shared posting log (entries with series "homerun", in order), like the
league and bounce-song posts, so the reconcile rewind replays it with no state file of its own.
It never touches the cup bracket. Pure functions; nothing here touches the network.

Switch: posting.json "homerun_alternate" (main.homerun_on). On since 2026-12-21, when Max asked for
the changes most likely to lift views: it takes every other slot (main.next_series).
"""
import random

import teams

SERIES = "homerun"
NATIONS = ("gb-eng", "gb-sct", "gb-wls", "ie")


def opponents(run):
    """The countries this run's home nation must get through, in order: every cup country that
    isn't a home nation, shuffled per run (the same run always gets the same order)."""
    pool = [c for c, _, _ in teams.TEAMS if c not in NATIONS]
    random.Random(f"homerun-{run}").shuffle(pool)
    return pool


def nation(run):
    return NATIONS[(run - 1) % len(NATIONS)]


def entries(log):
    return [e for e in log if e.get("series") == SERIES]


def position(log):
    """The next home-run match: {run, nation, opponent, streak (wins so far in this run),
    match (1-based), total}. A run ends at its first loss or after beating everyone."""
    es = entries(log)
    run = es[-1]["run"] if es else 1
    played = [e for e in es if e["run"] == run]
    over = bool(played) and (played[-1]["winner"] != nation(run) or len(played) >= len(opponents(run)))
    if over:
        run, played = run + 1, []
    opps = opponents(run)
    return {"run": run, "nation": nation(run), "opponent": opps[len(played)], "streak": len(played),
            "match": len(played) + 1, "total": len(opps)}


def after(pos, winner):
    """What comes next once this match is played: (same_run, nation, opponent, streak_now)."""
    if winner == pos["nation"]:
        streak = pos["streak"] + 1
        if streak < pos["total"]:
            return True, pos["nation"], opponents(pos["run"])[streak], streak
        return False, nation(pos["run"] + 1), opponents(pos["run"] + 1)[0], streak
    return False, nation(pos["run"] + 1), opponents(pos["run"] + 1)[0], pos["streak"]


def screen_lines(pos, winner):
    """Every on-screen line of the video, so tests can check them without rendering."""
    home = teams.name(pos["nation"]).upper()
    same, nxt, opp, streak = after(pos, winner)
    if winner == pos["nation"]:
        result = (f"{home} BEAT ALL {pos['total']} COUNTRIES!" if not same
                  else f"{home} WIN {streak} IN A ROW")
    else:
        result = (f"ENDS {home}'S RUN AT {pos['streak']}" if pos["streak"]
                  else f"KNOCKS {home} OUT IN MATCH 1")
    if same:
        next_label, next_line, cta = "NEXT", f"{home} vs {teams.name(opp).upper()}", f"CAN THEY MAKE IT {streak + 1}?"
    else:
        next_label = "NEXT RUN"
        next_line = f"CAN {teams.name(nxt).upper()} BEAT EVERY COUNTRY?"
        cta = "How far will they get? Comment below"
    return {"hook": f"CAN {home} BEAT\nEVERY COUNTRY?",
            "header": f"HOME NATION RUN #{pos['run']} · MATCH {pos['match']} OF {pos['total']}",
            "standing": f"{home} WIN STREAK: {pos['streak']}" if pos["streak"] else "ONE LOSS AND IT'S OVER",
            "result_line": result, "next_label": next_label, "next_line": next_line, "cta": cta}


HEADS = ["Can {A} get past every country? Match {k}: {A} vs {B}",
         "{A} vs {B}: match {k} of {A}'s run against every country",
         "Home nation run: {A} vs {B}, match {k}. How far can {A} go?"]
SECONDS = ["{A} has won {s} in a row so far · ball escape physics simulation",
           "Streak so far: {s} · one loss and {A}'s run is over · physics simulation"]
FIRSTS = ["Match 1 of {A}'s run · one loss and it's over · ball escape physics simulation"]
TEASES = ["How far will {A} get? Comment your guess 👇", "Which country ends {A}'s run? 👇",
          "{N} goes next when this run ends. Who gets further? 👇"]


def caption_body(pos, rng):
    """First three caption lines (main.py adds the music credit and hashtags)."""
    a, b = teams.name(pos["nation"]), teams.name(pos["opponent"])
    head = rng.choice(HEADS).format(A=a, B=b, k=pos["match"])
    second = rng.choice(SECONDS if pos["streak"] else FIRSTS).format(A=a, s=pos["streak"])
    tease = rng.choice(TEASES).format(A=a, N=teams.name(nation(pos["run"] + 1)))
    return f"{head}\n{second}\n{tease}"

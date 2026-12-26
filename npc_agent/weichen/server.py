"""A small local web app: play the scenario and look inside each NPC's memory.

    uvicorn weichen.server:app
"""
from __future__ import annotations

import os
import random
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from typing import Annotated

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .game import ACTIONS_PER_DAY, DAILY_BUDGET, Game
from .llm import ChatModel
from .memory import recall
from .minds import condition
from .rings import ALLOCATIONS, DEFAULT
from .scenario import DAYS
from .world import PLAYER, Action, IllegalAction, Person

PAGE = Path(__file__).resolve().parent.parent / "web" / "index.html"
KEEP = 50  # games held in memory; the oldest is dropped first

app = FastAPI(title="乱世微尘 NPC")
model = ChatModel.from_env()
budget = float(os.environ.get("WEICHEN_DAILY_BUDGET") or DAILY_BUDGET)
games: OrderedDict[str, tuple[Game, Lock]] = OrderedDict()


class NewGame(BaseModel):
    seed: int | None = Field(default=None, ge=0)
    allocation: str = DEFAULT


class Talk(BaseModel):
    person: str
    text: Annotated[str, Field(min_length=1, max_length=200)]


class Allocation(BaseModel):
    allocation: str


@app.exception_handler(IllegalAction)
def refused(_: Request, e: IllegalAction) -> JSONResponse:
    return JSONResponse({"detail": str(e)}, status_code=409)


def _find(game_id: str) -> tuple[Game, Lock]:
    if game_id not in games:
        raise HTTPException(404, "找不到这一局，请重新开始")
    return games[game_id]


def _known_allocation(name: str) -> str:
    if name not in ALLOCATIONS:
        raise HTTPException(422, "没有这种分配方式")
    return name


def _feeling(p: Person) -> str:
    n = p.trusts(PLAYER)
    return "很信任你" if n >= 5 else "对你有好感" if n >= 2 else "憎恨你" if n <= -4 else "提防你" if n < 0 else "和你不熟"


def view(game_id: str, g: Game) -> dict:
    w, you = g.world, g.world.people[PLAYER]
    income, tier = g.accounts.income, g.accounts.tier
    return {
        "id": game_id, "seed": g.seed, "day": min(w.day, DAYS), "days": DAYS, "over": g.over, "alive": you.alive, "offline": model is None,
        "allocation": g.allocation, "allocations": list(ALLOCATIONS), "actions_left": g.actions_left, "actions_per_day": ACTIONS_PER_DAY, "places": w.places,
        "you": {"food": you.food, "health": you.health, "stamina": you.stamina, "sick": you.sick, "place": you.place},
        "people": [
            {"id": p, "name": w.name(p), "role": w.people[p].role, "place": w.people[p].place, "here": w.people[p].place == you.place, "state": condition(w.people[p]),
             "sick": w.people[p].sick, "feeling": _feeling(w.people[p]), "in_party": w.people[p].in_party, "ring": g.rings.ring[p], "tier": tier(p)}
            for p in g.rings.order if w.people[p].alive
        ],
        "log": [{"day": e.day, "text": e.text, "weight": e.importance} for e in w.known(PLAYER) if e.kind not in ("tell", "forage", "rest") or PLAYER in (e.actor, e.target)][-60:],
        "budget": {
            "daily": g.accounts.daily, "spent": round(g.accounts.spent),
            "useless": round(sum(u for p, u in income.items() if tier(p) == "rule")),
        },
        "ending": g.epilogue() if g.over else None,
    }


@app.get("/")
def page() -> FileResponse:
    return FileResponse(PAGE)


@app.post("/api/games")
def new_game(body: NewGame) -> dict:
    seed = body.seed if body.seed is not None else random.randrange(1_000_000)
    game_id = f"{random.getrandbits(64):016x}"
    games[game_id] = (Game(seed, _known_allocation(body.allocation), model, budget), Lock())
    if len(games) > KEEP:
        games.popitem(last=False)
    return view(game_id, games[game_id][0])


@app.get("/api/games/{game_id}")
def get_game(game_id: str) -> dict:
    return view(game_id, _find(game_id)[0])


@app.post("/api/games/{game_id}/act")
def act(game_id: str, action: Action) -> dict:
    game, lock = _find(game_id)
    if action.verb not in ("give_food", "forage", "care", "travel", "rest", "invite", "steal"):
        raise HTTPException(422, "没有这个动作")
    with lock:
        event = game.player(action)
        return {"text": event.text, "game": view(game_id, game)}


@app.post("/api/games/{game_id}/talk")
def talk(game_id: str, body: Talk) -> dict:
    game, lock = _find(game_id)
    with lock:
        t = game.talk(body.person, body.text)
        return {"say": t.say, "note": t.note, "units": round(t.units), "game": view(game_id, game)}


@app.post("/api/games/{game_id}/end")
def end_day(game_id: str) -> dict:
    game, lock = _find(game_id)
    with lock:
        game.end_day()
        return view(game_id, game)


@app.put("/api/games/{game_id}/allocation")
def set_allocation(game_id: str, body: Allocation) -> dict:
    game, lock = _find(game_id)
    with lock:
        game.allocate(_known_allocation(body.allocation))
        return view(game_id, game)


@app.get("/api/games/{game_id}/people/{person}")
def inside(game_id: str, person: str) -> dict:
    """What this NPC could use to answer right now, under each kind of mind."""
    game, _ = _find(game_id)
    if person == PLAYER or person not in game.world.people:
        raise HTTPException(404, "没有这个人")
    last = next((t for t in reversed(game.trace) if t.person == person and t.action), None)
    return {
        "id": person, "tier": game.accounts.tier(person), "income": round(game.accounts.income.get(person, 0)), "balance": round(game.accounts.balance.get(person, 0)),
        "need": {t: round(game.accounts.need(t)) for t in ("full", "small")},
        "known": len(game.world.known(person)),
        "memory": {t: recall(game.world, person, t).lines for t in ("full", "small", "rule")},
        "last": last and {"day": last.day, "action": last.action, "say": last.say, "note": last.note, "units": round(last.units)},
    }

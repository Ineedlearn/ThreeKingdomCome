"""What an NPC may use: only events they witnessed or were told about."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from .world import PLAYER, Event, World

Tier = Literal["full", "small", "rule"]
FULL_ITEMS = 16
SUMMARY_CHARS = 200
RULE_DAYS = 3


@dataclass(frozen=True)
class Recall:
    lines: list[str]
    event_ids: list[int]
    best: str | None = None  # the line that fits the question, if any does


def line(e: Event, person: str, world: World) -> str:
    text = e.text if e.actor != person and e.target != person else e.text.replace(world.name(person), "我")
    if person in e.witnesses:
        return f"第 {e.day} 天，{text}"
    return f"第 {e.day} 天，{text}（听{world.name(e.heard[person][1])}说的）"


def _relevance(e: Event, about: str, world: World) -> float:
    if not about:
        return 0.0
    score = 3.0 if str(e.day) in re.findall(r"\d+", about) else 0.0
    for person in (e.actor, e.target):
        if person and person != PLAYER and world.name(person) in about:
            score += 2.0
    if PLAYER in (e.actor, e.target) and "你" in about:
        score += 1.0
    if e.kind in ("give_food", "ask_food", "steal") and "粮" in about:
        score += 1.5
    return score


def recall(world: World, person: str, tier: Tier, about: str = "") -> Recall:
    """The memory each tier puts in front of the mind.

    full   searches everything known for what fits the question
    small  a running digest: the weightiest facts that fit in 200 characters
    rule   the last three days only
    """
    known = [e for e in world.known(person) if e.kind not in ("rest", "forage") or e.actor == person]
    if tier == "rule":
        chosen = [e for e in known if world.day - e.day < RULE_DAYS]
    elif tier == "small":
        chosen, used = [], 0
        # Independent of the question: a digest is written before anyone asks.
        for e in sorted(known, key=lambda e: (-_weight(e, person), -e.id)):
            size = len(line(e, person, world))
            if used + size <= SUMMARY_CHARS:
                chosen.append(e)
                used += size
    else:
        def score(e: Event) -> float:
            return _relevance(e, about, world) + e.importance / 5 + 0.97 ** (world.day - e.day)

        chosen = sorted(known, key=lambda e: (-score(e), -e.id))[:FULL_ITEMS]
    chosen.sort(key=lambda e: e.id)
    fit = max(chosen, key=lambda e: (_relevance(e, about, world), e.id), default=None)
    best = line(fit, person, world) if fit and _relevance(fit, about, world) > 0 else None
    return Recall([line(e, person, world) for e in chosen], [e.id for e in chosen], best)


def for_prompt(lines: list[str]) -> str:
    """In a prompt "你" is the NPC, so the player goes by the name the villagers use."""
    return "\n".join(f"- {text.replace('你', '外乡人')}" for text in lines) or "- 没什么特别的"


def _weight(e: Event, person: str) -> float:
    return e.importance + (1.0 if person in (e.actor, e.target) else 0.0)

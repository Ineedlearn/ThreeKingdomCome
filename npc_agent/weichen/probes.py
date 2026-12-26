"""Questions whose right answers come from the event log, so memory can be graded by code."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .llm import Model, ModelError
from .memory import Tier, for_prompt, recall
from .minds import MAX_TOKENS, RULES
from .rings import SIZE
from .world import PLAYER, World

UNKNOWN = "不知道"
_ASK = {"give_food": "第 {day} 天，谁给过你粮？", "care": "第 {day} 天，谁照顾过你？", "steal": "第 {day} 天，谁偷过你的粮？", "ill": "第 {day} 天，谁病倒了？"}


@dataclass(frozen=True)
class Probe:
    kind: Literal["known", "unknown"]
    person: str
    question: str
    answers: tuple[str, ...]  # any of these names is right; UNKNOWN for a trap question
    event_ids: tuple[int, ...]
    about_player: bool
    topic: str  # the kind of event asked about


def make_probes(world: World, person: str, known: int = 3) -> list[Probe]:
    """Up to `known` things this NPC should remember, plus one it cannot know."""
    facts: dict[tuple[str, int], list] = {}
    for e in world.known(person):
        mine = e.target == person if e.kind != "ill" else e.actor != person
        if e.kind in _ASK and mine:
            facts.setdefault((e.kind, e.day), []).append(e)
    keys = sorted(facts)
    chosen = world.rng("probe", person).sample(keys, min(known, len(keys)))
    probes = []
    for kind, day in chosen:
        events = facts[kind, day]
        names = tuple(sorted({"外乡人" if e.actor == PLAYER else world.name(e.actor) for e in events}))
        probes.append(Probe("known", person, _ASK[kind].format(day=day), names, tuple(e.id for e in events), any(e.actor == PLAYER for e in events), kind))

    seen = {(e.kind, e.day, e.actor) for e in world.known(person)}
    hidden = [e for e in world.events if e.kind in ("give_food", "care") and e.actor != PLAYER and (e.kind, e.day, e.actor) not in seen]
    if hidden:
        e = world.rng("trap", person).choice(hidden)
        verb = "给粮" if e.kind == "give_food" else "照顾人"
        probes.append(Probe("unknown", person, f"第 {e.day} 天，{world.name(e.actor)}有没有{verb}？", (UNKNOWN,), (e.id,), False, e.kind))
    return probes


def covered(world: World, probe: Probe, tier: Tier) -> bool:
    """Did the fact reach the mind at all? Needs no model; an upper limit on what a model could answer."""
    return bool(set(probe.event_ids) & set(recall(world, probe.person, tier, about=probe.question).event_ids))


def grade(world: World, probe: Probe, answer: str) -> bool:
    """Right names and no wrong ones, so listing everybody does not score."""
    if probe.kind == "unknown":
        return UNKNOWN in answer
    named = {p.name for p in world.people.values() if p.id not in (PLAYER, probe.person) and p.name in answer}
    if "外乡人" in answer or (not named and "你" in answer):
        named.add("外乡人")
    return UNKNOWN not in answer and bool(named) and named <= set(probe.answers)


def ask(world: World, probe: Probe, tier: Tier, model: Model) -> tuple[bool | None, int]:
    """Returns (right, tokens). None means the call failed and must not be counted as an answer."""
    memory = recall(world, probe.person, tier, about=probe.question)
    me = world.people[probe.person]
    prompt = (
        f"你是{me.name}，{me.role}。今天是第 {world.day} 天。\n你记得的事：\n{for_prompt(memory.lines)}"
        f"\n\n外乡人问你：“{probe.question}”\n"
        '格式：{"answer": "只写人名；是非题只写有或没有；记不得或没见过就写不知道"}'
    )
    try:
        reply = model.ask(SIZE[tier], RULES, prompt, MAX_TOKENS[tier])
    except ModelError as e:
        return None, e.tokens
    return grade(world, probe, str(reply.data.get("answer", ""))), reply.tokens

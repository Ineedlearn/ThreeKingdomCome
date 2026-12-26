"""The 30-day scenario: Hebei, 184 CE. Every person and place is fictional."""
from __future__ import annotations

from collections.abc import Callable

from .world import PLAYER, Action, IllegalAction, Person, World

DAYS = 30
PLACES = {"village": "柳家集", "ferry": "青石渡", "temple": "山神庙"}

COMPANIONS = [
    ("ahe", "阿禾", "采药女", "心软，记恩，见不得人挨饿"),
    ("shidun", "石墩", "逃役的石匠", "话少，重承诺，最恨被骗"),
    ("qiniang", "沈七娘", "寡居的织工", "精明，护短，凡事先算粮食"),
]
REGULARS = [
    ("laoqiu", "老邱", "渡口船夫", "爱打听，嘴不严"),
    ("mengda", "孟大", "铁匠", "暴躁，讲公道"),
    ("cuisao", "崔嫂", "磨坊主", "吝啬，但不害人"),
    ("yuanxiu", "袁秀才", "塾师", "迂腐，胆小，好讲道理"),
    ("heizi", "黑子", "猎户", "谨慎，不信外人"),
    ("jingu", "金姑", "接生婆", "热心，记性好"),
    ("luosi", "罗四", "货郎", "滑头，见风使舵"),
    ("fanbo", "樊伯", "里正", "怕事，想保住村子"),
]
_PASSERSBY = (
    "周二狗 吴三娘 郑六 王木生 冯阿婆 陈驼子 褚小满 卫九 蒋大脚 韩麦子 "
    "杨瘸腿 朱豆儿 秦五嫂 尤长贵 许哑巴 何灯草 吕草根 施春妮 张铁锁 孔半斤 "
    "曹水生 严婆子 华秋儿 魏拴柱 陶七 姜小妹 戚老栓 谢阿牛 邹寡妇 喻石头"
).split()
_ROLES = ["流民", "佃户", "脚夫", "帮工", "乞儿"]

PRESSURES = {
    1: ("village", "里正说今年的粮价又涨了"),
    4: ("village", "一队头裹黄巾的人从村外经过"),
    7: ("ferry", "官军在渡口盘查过往行人"),
    10: ("village", "县里来人征丁，几户人家连夜搬走"),
    14: ("temple", "庙里挤满了逃难的人"),
    18: ("village", "磨坊起火，烧掉了一些存粮"),
    22: ("ferry", "渡船被征走，过河要等三天"),
    26: ("village", "有人说南边打起来了"),
}


def new_world(seed: int) -> World:
    people = [Person(PLAYER, "你", "流落至此的外乡人", "", "village", 6)]
    people += [Person(i, n, r, t, "village", 4, trust={PLAYER: 3}) for i, n, r, t in COMPANIONS]
    spots = ["ferry", "village", "village", "village", "temple", "village", "ferry", "village"]
    people += [Person(i, n, r, t, s, 5) for (i, n, r, t), s in zip(REGULARS, spots, strict=True)]
    world = World(people, PLACES, seed)
    for k, name in enumerate(_PASSERSBY):
        rng = world.rng("setup", k)
        pid = f"p{k + 1:02d}"
        world.people[pid] = Person(pid, name, _ROLES[k % 5], "普通人，只求活命", rng.choices(list(PLACES), [5, 2, 3])[0], rng.randint(1, 5))
    _befriend(world)
    world.pressures = PRESSURES
    world._announce()
    return world


def _befriend(world: World) -> None:
    """Everyone starts with a neighbour or two they would share food with."""
    for p in world.people.values():
        if p.id == PLAYER:
            continue
        near = [q for q in world.here(p.id) if q.id != PLAYER]
        for q in world.rng("friends", p.id).sample(near, min(1, len(near))):
            p.trust[q.id] = q.trust[p.id] = 3


# ---- scripted players: the same moves are replayed under every allocation ----
Script = Callable[[World], list[Action]]


def _pick(world: World, key: str, people: list[Person]) -> Person | None:
    return world.rng("script", key).choice(sorted(people, key=lambda p: p.id)) if people else None


def _keep_fed(world: World) -> list[Action]:
    you = world.people[PLAYER]
    if you.stamina < 4:
        return [Action(verb="rest")]
    return [Action(verb="forage")] if you.food < 4 else []


def _generous(world: World) -> list[Action]:
    t = _pick(world, "give", [p for p in world.here(PLAYER) if p.food < 3])
    return _keep_fed(world) + ([Action(verb="give_food", target=t.id)] if t and world.people[PLAYER].food > 1 else [])


def _close_knit(world: World) -> list[Action]:
    friends = [p for p in world.here(PLAYER) if p.id in {c[0] for c in COMPANIONS}]
    recruit = next((p for p in friends if not p.in_party and p.trusts(PLAYER) >= 4), None)
    if recruit:
        return [Action(verb="invite", target=recruit.id), *_keep_fed(world)]
    t = _pick(world, "friend", friends)
    if not t:
        return _keep_fed(world)
    give = world.day % 2 and world.people[PLAYER].food > 2
    return [*_keep_fed(world), Action(verb="give_food" if give else "talk", target=t.id)]


def _healer(world: World) -> list[Action]:
    ill = [p for p in world.here(PLAYER) if p.sick or p.health < 70]
    t = _pick(world, "ill", ill) or _pick(world, "chat", world.here(PLAYER))
    if not t:
        return _keep_fed(world)
    return [*_keep_fed(world), Action(verb="care" if t in ill else "talk", target=t.id)]


def _wanderer(world: World) -> list[Action]:
    if world.day % 4 == 0:
        order = list(PLACES)
        place = order[(order.index(world.people[PLAYER].place) + 1) % len(order)]
        return [Action(verb="travel", place=place)]
    t = _pick(world, "chat", world.here(PLAYER))
    return _keep_fed(world) + ([Action(verb="talk", target=t.id)] if t else [])


def _thief(world: World) -> list[Action]:
    rich = [p for p in world.here(PLAYER) if p.food > 2]
    t = _pick(world, "rich", rich)
    if t and world.day % 3 == 0:
        return [Action(verb="steal", target=t.id), Action(verb="rest")]
    return _generous(world)


SCRIPTS: dict[str, Script] = {"散粮": _generous, "护友": _close_knit, "行医": _healer, "游走": _wanderer, "偷粮": _thief}


def play_script(world: World, script: Script) -> None:
    """Up to two player actions a day. A move the rules refuse is simply lost."""
    if not world.people[PLAYER].alive:
        return
    for action in script(world)[:2]:
        try:
            world.act(PLAYER, action)
        except IllegalAction:
            continue

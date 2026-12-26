"""Does giving more to closer NPCs work, when the total budget is fixed?

Hypotheses, written before the first run (2026-12-25), tested at 14,000 units a day:
  H1  near NPCs remember more under "年轮 1/3" than under "平均"
  H2  near NPCs remember more under "年轮 1/3" than under "随机指定"
      (otherwise the gain comes from unequal shares, not from closeness)
  H3  over all NPCs, "年轮 1/3" is not worse than "平均"
      (the paper implied that cutting the outer rings costs little)
"保底加码" was designed after H3 failed, so it is scored on worlds not used in that first run.

Both modes finish a world with NPCs acting by rule, then ask every NPC about its past.
"coverage" checks whether the needed fact reached the NPC's memory. "model" sends that
memory to a real model and grades the answer. An answer depends only on the question and
the mind that gives it, so each is asked once and then scored under every allocation.

  python -m weichen.experiment coverage                       no model, no cost, about a minute
  python -m weichen.experiment model --max-tokens 200000      needs the WEICHEN_* variables
"""
from __future__ import annotations

import argparse
import random
import statistics
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .game import DAILY_BUDGET, Game
from .llm import ChatModel, Model, ModelError
from .memory import Tier
from .minds import MAX_TOKENS
from .probes import Probe, ask, covered, make_probes
from .rings import ALLOCATIONS, SIZE, geometric
from .scenario import SCRIPTS, play_script

RESULTS = Path(__file__).resolve().parent.parent / "results"
PROBE_DAY = 28
GROUPS = ("近圈", "中圈", "外圈", "全体", "与玩家有关")
SWEEP = (6_000, 8_000, 10_000, 12_000, 14_000, 16_000, 18_000, 20_000, 28_000, 40_000)
COMPARISONS = [
    ("H1 近圈：年轮 1/3 − 平均", "年轮 1/3", "平均", "近圈"),
    ("H2 近圈：年轮 1/3 − 随机指定", "年轮 1/3", "随机指定", "近圈"),
    ("H3 全体：年轮 1/3 − 平均", "年轮 1/3", "平均", "全体"),
    ("事后 近圈：保底加码 − 年轮 1/3", "保底加码", "年轮 1/3", "近圈"),
    ("事后 全体：保底加码 − 平均", "保底加码", "平均", "全体"),
    ("事后 全体：保底加码 − 年轮 1/3", "保底加码", "年轮 1/3", "全体"),
]

Scores = dict[str, float]  # group -> share answered correctly in one world
Table = dict[str, list[Scores]]  # allocation -> one Scores per world


def worlds(seeds: int) -> list[tuple[str, int]]:
    """Every world has its own seed, so worlds are independent samples. Scripts alternate, so stopping early stays balanced."""
    return [(script, 1000 * (i + 1) + k) for k in range(seeds) for i, script in enumerate(SCRIPTS)]


def collect(rows: list[tuple[int, bool, bool]]) -> Scores:
    """rows: (ring, about the player, right) for every question asked in one world."""
    by: dict[str, list[float]] = defaultdict(list)
    for ring, about_player, right in rows:
        for group in (GROUPS[ring - 1], "全体", *(["与玩家有关"] if about_player else [])):
            by[group].append(float(right))
    return {g: statistics.fmean(v) for g, v in by.items()}


def mean(scores: list[Scores], group: str) -> float | None:
    found = [s[group] for s in scores if group in s]
    return statistics.fmean(found) if found else None


def compare(a: list[Scores], b: list[Scores], group: str, rounds: int = 4000) -> tuple[float, float, float] | None:
    """Mean paired difference a − b over worlds, with a 95% bootstrap interval."""
    diffs = [x[group] - y[group] for x, y in zip(a, b, strict=True) if group in x and group in y]
    if len(diffs) < 2:
        return None
    rng = random.Random(0)
    means = sorted(statistics.fmean(rng.choices(diffs, k=len(diffs))) for _ in range(rounds))
    return statistics.fmean(diffs), means[int(0.025 * rounds)], means[int(0.975 * rounds) - 1]


@dataclass
class ModelUse:
    """What the real model did, kept beside the scores."""

    model: Model
    max_tokens: int
    tokens: dict[Tier, int] = field(default_factory=lambda: {"full": 0, "small": 0})
    calls: dict[Tier, int] = field(default_factory=lambda: {"full": 0, "small": 0})
    failed: int = 0
    made_up: dict[Tier, list[bool]] = field(default_factory=lambda: {"full": [], "small": []})

    @property
    def total(self) -> int:
        return sum(self.tokens.values())


Answers = dict[Tier, bool]  # was this question answered correctly by each kind of mind?


@dataclass
class Result:
    tables: dict[float, Table]  # daily budget -> scores
    worlds: int = 0
    topics: dict[str, list[Answers]] = field(default_factory=lambda: defaultdict(list))


def by_code(game: Game, probes: list[Probe]) -> list[Answers | None]:
    return [{tier: covered(game.world, p, tier) for tier in ("full", "small", "rule")} for p in probes]


def by_model(game: Game, probes: list[Probe], use: ModelUse) -> list[Answers | None]:
    """None where a call failed: that question is left out for every allocation alike."""
    jobs: list[tuple[int, Tier]] = [(i, tier) for i in range(len(probes)) for tier in ("full", "small")]
    with ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(lambda job: ask(game.world, probes[job[0]], job[1], use.model), jobs))
    out: list[Answers | None] = [{"rule": covered(game.world, p, "rule")} for p in probes]
    for (i, tier), (right, tokens) in zip(jobs, replies, strict=True):
        use.tokens[tier] += tokens
        use.calls[tier] += right is not None
        answers = out[i]
        if right is None:
            use.failed += 1
            out[i] = None
        elif answers is not None:
            answers[tier] = right
            if probes[i].kind == "unknown":
                use.made_up[tier].append(not right)
    return out


def run(seeds: int, budgets: tuple[float, ...], use: ModelUse | None = None) -> Result:
    result = Result({b: defaultdict(list) for b in budgets})
    schemes = ALLOCATIONS | {"年轮 1/2": geometric(2), "年轮 1/5": geometric(5)}
    for script, seed in worlds(seeds):
        if use and use.total >= use.max_tokens:
            break
        game = Game(seed)
        while game.world.day < PROBE_DAY and not game.over:
            play_script(game.world, SCRIPTS[script])
            game.end_day()
        ring = game.rings.ring
        probes = [p for person in sorted(ring) for p in make_probes(game.world, person) if use or p.kind == "known"]
        answers = by_model(game, probes, use) if use else by_code(game, probes)
        known = [(p, a) for p, a in zip(probes, answers, strict=True) if p.kind == "known" and a]
        for p, a in known:
            result.topics[p.topic].append(a)
        for budget, table in result.tables.items():
            game.accounts.daily = budget
            for name, scheme in schemes.items():
                game.accounts.set_shares(scheme(game.rings, game.accounts, seed))
                table[name].append(collect([(ring[p.person], p.about_player, a[game.accounts.tier(p.person)]) for p, a in known]))
            for name, tier in (("（全员完整记忆）", "full"), ("（全员简短摘要）", "small"), ("（全员只记三天）", "rule")):
                table[name].append(collect([(ring[p.person], p.about_player, a[tier]) for p, a in known]))
        result.worlds += 1
        if use:
            print(f"{result.worlds}. {script}，种子 {seed}：累计 {use.total:,} token", flush=True)
    return result


# ---- report ----
def pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:.0f}%"


def markdown(head: list[str], rows: list[list[str]]) -> str:
    return "\n".join("| " + " | ".join(r) + " |" for r in [head, ["---"] * len(head), *rows])


def score_table(table: Table) -> str:
    return markdown(["分配方式", *GROUPS], [[name, *(pct(mean(s, g)) for g in GROUPS)] for name, s in table.items()])


def difference_table(table: Table) -> str:
    rows = []
    for label, a, b, group in COMPARISONS:
        d = compare(table[a], table[b], group)
        rows.append([label, f"{d[0] * 100:+.1f}", f"{d[1] * 100:+.1f} 到 {d[2] * 100:+.1f}"] if d else [label, "—", "—"])
    return markdown(["比较", "差值（百分点）", "95% 区间"], rows)


TOPICS = {"give_food": "谁给过你粮", "care": "谁照顾过你", "steal": "谁偷过你的粮", "ill": "谁病倒了（别人的事）"}


def topic_table(topics: dict[str, list[Answers]]) -> str:
    total = sum(map(len, topics.values()))
    rows = []
    for topic, label in TOPICS.items():
        if found := topics.get(topic):
            rows.append([label, pct(len(found) / total), *(pct(statistics.fmean(a[tier] for a in found)) for tier in ("full", "small", "rule"))])
    return markdown(["问题", "占比", "完整记忆", "简短摘要", "只按规则"], rows)


def report(result: Result, budget: float, title: str, intro: list[str], file: str) -> None:
    sweep = [
        f"**{group}**\n\n" + markdown(["每日预算", *ALLOCATIONS], [[f"{b:,.0f}", *(pct(mean(t[a], group)) for a in ALLOCATIONS)] for b, t in result.tables.items()])
        for group in ("近圈", "全体")
    ]
    text = "\n\n".join([
        f"# {title}", *intro,
        f"## 主要结果：每日 {budget:,.0f} 单位", score_table(result.tables[budget]), difference_table(result.tables[budget]),
        "H1 到 H3 在第一次运行前写定。标“事后”的三行是看到 H3 不成立后才加的，用的世界没有在第一次运行里出现过。"
        "第一次运行后场景也改过一次（村民开始互相讨粮、接济），假设和判断方法没有改。",
        "## 差别出在哪类问题上", topic_table(result.topics),
        "## 换预算后的变化", *sweep,
    ])
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{file}.md").write_text(text + "\n", encoding="utf-8")
    print(f"{text}\n\n已保存 results/{file}.md")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["coverage", "model"])
    ap.add_argument("--seeds", type=int, help="每个剧本几个种子（coverage 默认 40，model 默认 3）")
    ap.add_argument("--budget", type=float, default=DAILY_BUDGET, help="每日单位，默认 14000")
    ap.add_argument("--max-tokens", type=int, help="model 模式必填。每个世界开始前检查，最多超出一个世界")
    args = ap.parse_args(argv)
    budgets = tuple(sorted({*map(float, SWEEP), args.budget}))

    if args.mode == "coverage":
        result = run(args.seeds or 40, budgets)
        report(result, args.budget, "记忆覆盖率（没有调用模型）", [
            f"{result.worlds} 个世界，{date.today()}。",
            "这里测的是：回答问题所需的事实，有没有进入这个 NPC 当时能用的记忆。它是正确率的上限，不是模型的表现。"
            "问题里都写明了第几天，完整记忆会按天检索，所以“全员完整记忆”接近 100% 只说明题目简单，不能当成效果。",
        ], "coverage")
        return

    model = ChatModel.from_env()
    if not model:
        raise SystemExit("请先设置 WEICHEN_BASE_URL、WEICHEN_API_KEY、WEICHEN_BIG_MODEL、WEICHEN_SMALL_MODEL。")
    if not args.max_tokens:
        raise SystemExit("请用 --max-tokens 设定总上限。")
    for size in ("small", "big"):  # two cheap calls, before hundreds of them
        try:
            model.ask(size, "只输出一个 JSON 对象。", '回答：{"answer": "好"}', max(MAX_TOKENS.values()))
        except ModelError as e:
            raise SystemExit(f"{model.names[size]} 用不了：{e}") from e
    use = ModelUse(model, args.max_tokens)
    result = run(args.seeds or 3, budgets, use)
    if not any(use.calls.values()):
        raise SystemExit("没有一次调用成功，请检查接口地址、密钥和模型名。")
    rows = []
    for tier, label in (("full", "完整"), ("small", "简短")):
        made_up = statistics.fmean(use.made_up[tier]) if use.made_up[tier] else None
        rows.append([label, model.names[SIZE[tier]], str(use.calls[tier]), f"{use.tokens[tier] / max(1, use.calls[tier]):.0f}", pct(made_up)])
    report(result, args.budget, "记忆正确率（真实模型）", [
        f"{result.worlds} 个世界，{date.today()}，共 {use.total:,} token，{use.failed} 次调用失败（失败的问题对所有分配方式都不计分）。",
        markdown(["思考方式", "模型", "调用", "平均 token", "对不知道的事作答"], rows),
        "世界由规则推进，模型只回答问题。这里没有测模型决定行动时的表现。",
    ], f"model-{date.today()}")


if __name__ == "__main__":
    main()

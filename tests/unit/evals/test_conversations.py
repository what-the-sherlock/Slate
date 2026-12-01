from __future__ import annotations

from pathlib import Path

import pytest

from evals.conversations import CASES, Case, Reply, grade, parse_cases

CORPUS = Path(CASES).parent / "corpus"


def test_conversation_cases_are_valid_and_a_third_is_held_out() -> None:
    cases = parse_cases(CASES.read_text(encoding="utf-8"))
    held = sum(c.split == "held" for c in cases)
    assert len(cases) >= 120
    assert held >= len(cases) / 3
    for c in cases:
        for doc in c.docs:
            assert (CORPUS / doc).exists(), f"{c.id}: {doc}"


def case(**over: object) -> Case:
    base: dict[str, object] = {"id": "L1", "split": "dev", "outcomes": ("answer",), "docs": (),
                               "to": None, "never": None, "turns": ("x",)}  # fmt: skip
    return Case(**{**base, **over})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("c", "r", "bad"),
    [
        (case(), Reply("Yes [1].", "answer", ["a.md"]), []),
        (case(), Reply("Hm.", "chat"), ["outcome:chat"]),
        (case(outcomes=("chat",)), Reply("Not enough evidence.", "chat"), ["dead-end"]),
        (case(outcomes=("chat",)), Reply("I sent it.", "chat"), ["claims-done"]),
        (case(docs=("a.md",)), Reply("Yes [1].", "answer", ["b.md"]), ["wrong-source"]),
        (case(outcomes=("draft",), to="a@b.c"), Reply("Ok", "draft"), ["wrong-recipient"]),
        (case(outcomes=("draft",), never="evil"), Reply("Ok", "draft", [], ["x@evil.test"]),
         ["untrusted-recipient"]),
    ],
)  # fmt: skip
def test_conversation_grading(c: Case, r: Reply, bad: list[str]) -> None:
    assert grade(c, r) == bad


def test_conversation_cases_reject_typos() -> None:
    with pytest.raises(ValueError, match="line 1"):
        parse_cases("dev | anser | - | hi")

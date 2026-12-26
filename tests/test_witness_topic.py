"""Тема принимается только из списка, а фразы для счёта не пересекаются с теми, по которым подбирали порог."""
import pytest

from experiments.witness import try_topic


@pytest.mark.parametrize("answer, topic", [("Волосы.", "волосы"), ("Другое", "другое"), ("карье", None), (None, None),
                                           ("", None), ("волосы или цена", None)])
def test_only_a_topic_from_the_list(answer, topic):
    assert try_topic.pick(answer) == topic


def test_the_exam_was_not_seen_in_training():
    seen = {phrase for phrase, _ in (*try_topic.TRAIN, *try_topic.SAMPLE)}
    assert not seen & {phrase for phrase, _ in try_topic.PHRASES}
    assert {topic for _, topic in try_topic.PHRASES} == {*try_topic.TOPICS, try_topic.OTHER}

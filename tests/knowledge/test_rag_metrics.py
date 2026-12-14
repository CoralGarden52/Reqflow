import math

import pytest

from evaluation.rag.metrics import mean_metrics, query_metrics


def test_multiple_relevant_documents_hit_is_not_recall():
    m = query_metrics(["irrelevant", "a", "a", "b"], {"a": 1, "b": 2}, cutoffs=(1, 2, 5))
    assert m["Hit@2"] == 1.0 and m["Recall@2"] == .5
    assert m["Recall@5"] == 1.0 and m["Precision@5"] == .4
    assert m["MRR@10"] == .5
    assert m["nDCG@10"] == pytest.approx((1 / math.log2(3) + 3 / math.log2(4)) / (3 + 1 / math.log2(3)))


def test_failures_stay_in_denominator_and_missing_judgments_fail():
    success = query_metrics(["a"], {"a": 1})
    failure = query_metrics([], {"a": 1})
    assert mean_metrics([success, failure])["Recall@5"] == .5
    assert failure["nDCG@10"] == 0.0
    with pytest.raises(ValueError, match="positive"):
        query_metrics(["a"], {"a": 0})

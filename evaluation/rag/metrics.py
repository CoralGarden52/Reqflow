"""Document-level metrics; all queries (including failures) count in the mean."""
import math


def query_metrics(ranking, qrels, cutoffs=(1, 5, 10, 20)):
    ranking = list(dict.fromkeys(ranking))
    relevant = {doc: rel for doc, rel in qrels.items() if rel > 0}
    if not relevant:
        raise ValueError("Cannot score a query without positive relevance judgments")
    result = {}
    for k in cutoffs:
        if k < 1:
            raise ValueError("Metric cutoffs must be positive")
        hits = sum(doc in relevant for doc in ranking[:k])
        result[f"Recall@{k}"] = hits / len(relevant)
        result[f"Hit@{k}"] = float(hits > 0)
        result[f"Precision@{k}"] = hits / k
    result["MRR@10"] = next((1 / rank for rank, doc in enumerate(ranking[:10], 1) if doc in relevant), 0.0)
    dcg = sum((2 ** relevant.get(doc, 0) - 1) / math.log2(rank + 1) for rank, doc in enumerate(ranking[:10], 1))
    ideal = sum((2 ** rel - 1) / math.log2(rank + 1) for rank, rel in enumerate(sorted(relevant.values(), reverse=True)[:10], 1))
    result["nDCG@10"] = dcg / ideal
    return result


def mean_metrics(rows):
    if not rows:
        raise ValueError("No evaluated queries")
    return {key: sum(row[key] for row in rows) / len(rows) for key in rows[0]}

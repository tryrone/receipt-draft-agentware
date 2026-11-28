"""Dependency-free multinomial naive Bayes, trained on synthetic context."""
import math
import re
from collections import Counter

CORPUS = {
    "receipt": [
        "paid in full purchase completed", "payment received thank you for shopping",
        "card payment approved items purchased", "settled retail purchase paid in full",
        "cash payment received goods collected", "purchase completed thank you",
        "payment approved thank you for your purchase", "paid purchase receipt",
        "sale complete payment settled", "goods delivered card payment confirmed",
    ],
    "review": [
        "estimate only not yet paid", "payment pending please check", "draft budget quotation",
        "refund pending cancelled purchase", "order cancelled no payment collected",
        "disputed amount incorrect total", "awaiting payment pro forma quote",
        "payment declined please retry", "void receipt duplicate refund", "deposit only balance due",
    ],
}
def tokens(text):
    return re.findall(r"[a-z]+", text.lower())

class ReceiptIntent:
    def __init__(self):
        self.counts = {k: Counter(t for doc in docs for t in tokens(doc)) for k, docs in CORPUS.items()}
        self.vocab = set().union(*self.counts.values())
        self.denoms = {k: sum(c.values()) + len(self.vocab) for k, c in self.counts.items()}

    def score(self, text):
        features = [t for t in tokens(text) if t in self.vocab]
        logs = {k: sum(math.log((c[t] + 1) / self.denoms[k]) for t in features)
                for k, c in self.counts.items()}
        return 1 / (1 + math.exp(logs["review"] - logs["receipt"]))

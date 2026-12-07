"""How likely a text recogniser's own output makes a given word.

PaddleOCR's recognisers give, for each slice of a text line, a probability for every character (and for "no character",
the blank), and the text read is the most likely character of each slice with repeats and blanks taken out (CTC). The
same probabilities say how likely any other text is: the sum over every way of laying it out along the slices (the CTC
forward sum). A known value that the probabilities make almost as likely as the text read, when the text read is no known
value, was what was printed: the reader hesitated between ج and ح, and the list settles it with the reader's own doubt.

Pure numpy; works on the (slices x characters) matrix of one line."""
from __future__ import annotations

import math


def _logsumexp(a: float, b: float) -> float:
    if a == -math.inf:
        return b
    if b == -math.inf:
        return a
    m = max(a, b)
    return m + math.log(math.exp(a - m) + math.exp(b - m))


def log_likelihood(probs, text: str, index: dict[str, int], blank: int = 0) -> float:
    """log P(text | probs) under CTC. probs: slices x characters (each row sums to 1). -inf when a character of the text is
    not one the recogniser knows, or the text cannot fit in the slices."""
    import numpy as np
    labels = []
    for ch in text:
        if ch not in index:
            return -math.inf
        labels.append(index[ch])
    p = np.clip(np.asarray(probs, dtype="float64"), 1e-12, 1.0)
    lp = np.log(p)
    slices = lp.shape[0]
    ext = [blank]
    for c in labels:
        ext += [c, blank]
    n = len(ext)
    if not labels:
        return float(lp[:, blank].sum())
    alpha = [-math.inf] * n
    alpha[0] = lp[0, ext[0]]
    alpha[1] = lp[0, ext[1]]
    for t in range(1, slices):
        new = [-math.inf] * n
        row = lp[t]
        for s in range(n):
            a = alpha[s]
            if s >= 1:
                a = _logsumexp(a, alpha[s - 1])
            if s >= 2 and ext[s] != blank and ext[s] != ext[s - 2]:
                a = _logsumexp(a, alpha[s - 2])
            new[s] = a + row[ext[s]] if a != -math.inf else -math.inf
        alpha = new
    return _logsumexp(alpha[n - 1], alpha[n - 2])


def greedy(probs, characters: list[str], blank: int = 0) -> str:
    """The text a recogniser reads from its probabilities: best character per slice, repeats and blanks removed."""
    import numpy as np
    best = np.asarray(probs).argmax(axis=1)
    out, prev = [], -1
    for k in best:
        k = int(k)
        if k != prev and k != blank:
            out.append(characters[k])
        prev = k
    return "".join(out)


def best_known(probs, characters: list[str], candidates: list[str], blank: int = 0,
               per_letter: float = 0.35) -> tuple[str, float] | None:
    """The known value the probabilities make most likely, when it is nearly as likely as the text read: on average no more
    than per_letter (natural log) less likely per letter. (value, how much less likely per letter), or None."""
    index = {ch: i for i, ch in enumerate(characters) if i != blank}
    read = greedy(probs, characters, blank)
    if not read:
        return None
    base = log_likelihood(probs, read, index, blank)
    scored = []
    for c in candidates:
        if not c or abs(len(c) - len(read)) > 3:
            continue
        ll = log_likelihood(probs, c, index, blank)
        if ll > -math.inf:
            scored.append((ll, c))
    if not scored:
        return None
    ll, value = max(scored)
    gap = max(0.0, (base - ll) / max(1, len(value)))
    return (value, round(gap, 3)) if gap <= per_letter else None

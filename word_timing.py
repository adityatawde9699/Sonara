"""Word timings for read-along highlighting.

A narration unit's audio is matched to the words of its *source* text, so
the reader can highlight the word being spoken. Each timing is
``[start, end, t0, t1]``: a code-point span of the source block (the same
convention as ``NarrationUnit``) and seconds from the start of the unit's
audio.

Timings come from the speech engine when it reports word boundaries that
map one-to-one onto the source words (Piper voices exported with phoneme
alignments). Otherwise they are estimated: the audio is shared out by word
length, with extra time after punctuation, where speakers pause.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable, Sequence

WordTiming = list  # [start, end, t0, t1]

ENGINE = "engine"
ESTIMATE = "estimate"

_WORD = re.compile(r"\S+")
# Weights in "characters of speech". A digit is read as several sounds:
# "2024" is "two thousand twenty four", about 18.
_SENTENCE_END = 6.0
_CLAUSE_END = 3.0
_WORD_GAP = 1.0
_DIGIT = 4.5
# FinishSettings pads: the speech starts and ends this far from the edges.
LEAD_PAD_SECONDS = 0.015
TRAIL_PAD_SECONDS = 0.040


def source_words(text: str) -> list[tuple[int, int]]:
    """Code-point spans of the whitespace-separated words in ``text``."""
    return [(match.start(), match.end()) for match in _WORD.finditer(text)]


def _sound(word: str) -> float:
    """How long a word takes to say, in characters of speech."""
    return max(1.0, sum(_DIGIT if char.isdigit() else 1.0 for char in word if char.isalnum()))


def _pause(word: str) -> float:
    """The gap after a word: longer after a clause, longest after a sentence."""
    stripped = word.rstrip("\"'”’)]}»")
    if stripped.endswith((".", "!", "?", "…")):
        return _WORD_GAP + _SENTENCE_END
    if stripped.endswith((",", ";", ":", "—", "–")):
        return _WORD_GAP + _CLAUSE_END
    return _WORD_GAP


def estimate(text: str, duration_seconds: float) -> list[WordTiming]:
    """Timings for the words of ``text`` spread over ``duration_seconds``.

    Offsets are relative to ``text``. Each word gets time for its sounds and
    the pause after it; the last word's pause is the audio's end.
    """
    spans = source_words(text)
    if not spans or duration_seconds <= 0:
        return []
    start = min(LEAD_PAD_SECONDS, duration_seconds / 4)
    end = max(start, duration_seconds - min(TRAIL_PAD_SECONDS, duration_seconds / 4))
    words = [text[a:b] for a, b in spans]
    sounds = [_sound(word) for word in words]
    pauses = [_pause(word) for word in words[:-1]] + [0.0]
    scale = (end - start) / (sum(sounds) + sum(pauses))
    timings: list[WordTiming] = []
    cursor = start
    for (a, b), sound, pause in zip(spans, sounds, pauses):
        timings.append([a, b, round(cursor, 3), round(cursor + sound * scale, 3)])
        cursor += (sound + pause) * scale
    timings[-1][3] = round(end, 3)
    return timings


def from_engine(text: str, word_times: Sequence[Sequence[float]], duration_seconds: float) -> list[WordTiming] | None:
    """Engine word times placed on the words of ``text``.

    ``word_times`` holds ``(t0, t1)`` or ``(t0, t1, size)`` per word the engine
    heard, in seconds; ``size`` is how many sounds it has. Engines do not
    always split words as the text does (espeak runs "as it is" together),
    so engine words are matched to runs of source words by their relative
    lengths, and a run sharing one engine word is split by the estimate's
    weights. None when the times are not ordered or the two cannot be
    matched.
    """
    spans = source_words(text)
    if not spans or not word_times:
        return None
    groups: list[tuple[float, float, float]] = []
    previous = 0.0
    for times in word_times:
        if len(times) not in (2, 3):
            return None
        t0, t1 = (max(0.0, min(float(value), duration_seconds)) for value in times[:2])
        if t1 < t0 or t0 < previous - 0.001:
            return None
        size = float(times[2]) if len(times) == 3 else max(t1 - t0, 0.001)
        groups.append((t0, t1, max(size, 0.001)))
        previous = t0
    words = [text[a:b] for a, b in spans]
    blocks = _match(
        [_sound(word) for word in words],
        [size for _, _, size in groups],
    )
    if blocks is None:
        return None
    timings: list[WordTiming] = []
    for (i0, i1), (j0, j1) in blocks:
        t0, t1 = groups[j0][0], groups[j1 - 1][1]
        if i1 - i0 == 1:
            a, b = spans[i0]
            timings.append([a, b, round(t0, 3), round(t1, 3)])
            continue
        sounds = [_sound(word) for word in words[i0:i1]]
        pauses = [_pause(word) for word in words[i0:i1 - 1]] + [0.0]
        scale = (t1 - t0) / (sum(sounds) + sum(pauses))
        cursor = t0
        for (a, b), sound, pause in zip(spans[i0:i1], sounds, pauses):
            timings.append([a, b, round(cursor, 3), round(cursor + sound * scale, 3)])
            cursor += (sound + pause) * scale
    return timings


# How many source words, or engine words, one matched run may hold.
_MAX_RUN = 4
# Cost of joining words into a run, so one-to-one is preferred.
_RUN_COST = 0.0004


def _match(sizes: list[float], groups: list[float]) -> list[tuple[tuple[int, int], tuple[int, int]]] | None:
    """Pair consecutive runs of source words with runs of engine words.

    Each pair has one source word or one engine word on a side. The cost
    is the squared difference of their shares of the whole, so long words
    pair with long sounds. None when no pairing covers both.
    """
    n, m = len(sizes), len(groups)
    if n > m * _MAX_RUN or m > n * _MAX_RUN:
        return None
    total_n, total_m = sum(sizes), sum(groups)
    prefix_n = [0.0]
    for size in sizes:
        prefix_n.append(prefix_n[-1] + size / total_n)
    prefix_m = [0.0]
    for size in groups:
        prefix_m.append(prefix_m[-1] + size / total_m)
    inf = float("inf")
    cost = [[inf] * (m + 1) for _ in range(n + 1)]
    back: list[list[tuple[int, int] | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    cost[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            here = cost[i][j]
            if here == inf:
                continue
            for a in range(1, _MAX_RUN + 1):
                for b in range(1, _MAX_RUN + 1):
                    if (a > 1 and b > 1) or i + a > n or j + b > m:
                        continue
                    share = (prefix_n[i + a] - prefix_n[i]) - (prefix_m[j + b] - prefix_m[j])
                    step = here + share * share + _RUN_COST * (a + b - 2)
                    if step < cost[i + a][j + b]:
                        cost[i + a][j + b] = step
                        back[i + a][j + b] = (a, b)
    if cost[n][m] == inf:
        return None
    blocks = []
    i, j = n, m
    while i or j:
        a, b = back[i][j]  # type: ignore[misc]
        blocks.append(((i - a, i), (j - b, j)))
        i, j = i - a, j - b
    return blocks[::-1]


def _key(word: str) -> str:
    return "".join(char for char in word.casefold() if char.isalnum())


def _onto_source(source_text: str, spoken_text: str, spoken: list[WordTiming]) -> list[WordTiming]:
    """Spoken-word timings moved onto the source words.

    Words the two share keep their own times; a run of source words that
    was respelled ("e.g." read as "for example") spans the time of what
    replaced it, split by the estimate's weights. A source word that was
    not read gets no time, at the point it would have been.
    """
    spans = source_words(source_text)
    words = [source_text[a:b] for a, b in spans]
    said = [spoken_text[a:b] for a, b, _, _ in spoken]
    timings: list[WordTiming] = []
    previous_end = spoken[0][2] if spoken else 0.0
    matcher = difflib.SequenceMatcher(a=[_key(w) for w in words], b=[_key(w) for w in said], autojunk=False)
    for tag, i0, i1, j0, j1 in matcher.get_opcodes():
        if tag == "equal":
            for i, j in zip(range(i0, i1), range(j0, j1)):
                timings.append([*spans[i], spoken[j][2], spoken[j][3]])
            previous_end = spoken[j1 - 1][3]
            continue
        if i0 == i1:
            previous_end = spoken[j1 - 1][3]
            continue
        if j0 == j1:
            timings.extend([*spans[i], previous_end, previous_end] for i in range(i0, i1))
            continue
        t0, t1 = spoken[j0][2], spoken[j1 - 1][3]
        sounds = [_sound(word) for word in words[i0:i1]]
        pauses = [_pause(word) for word in words[i0:i1 - 1]] + [0.0]
        scale = (t1 - t0) / (sum(sounds) + sum(pauses))
        cursor = t0
        for i, sound, pause in zip(range(i0, i1), sounds, pauses):
            timings.append([*spans[i], round(cursor, 3), round(cursor + sound * scale, 3)])
            cursor += (sound + pause) * scale
        previous_end = t1
    return timings


def unit_timings(
    source_text: str,
    spoken_text: str,
    source_start: int,
    duration_seconds: float,
    engine_word_times: Sequence[Sequence[float]] | None = None,
) -> tuple[list[WordTiming], str]:
    """Timings in source-block offsets, and where they came from.

    ``spoken_text`` may differ from the source ("Dr." read as "Doctor");
    engine words are matched to the source words either way.
    """
    timings = None
    if engine_word_times:
        # Match the engine to what was said, then carry the times over to
        # the source words.
        spoken = from_engine(spoken_text, engine_word_times, duration_seconds)
        if spoken is not None:
            timings = _onto_source(source_text, spoken_text, spoken)
    kind = ENGINE
    if timings is None:
        timings, kind = estimate(source_text, duration_seconds), ESTIMATE
    for timing in timings:
        timing[0] += source_start
        timing[1] += source_start
    return timings, kind


# Phonemes Piper uses for sentence start and end, and between words.
_PIPER_BOUNDARIES = {"^", "$", "_"}
_PIPER_SPACE = " "


_PIPER_STRESS = {"ˈ", "ˌ"}


def piper_word_samples(alignments: Iterable[tuple[str, int]]) -> list[tuple[int, int, int]]:
    """Word (start, end, sounds) from Piper's phoneme alignments.

    Words are runs of phonemes between spaces; punctuation stays with the
    word it follows, as it does in the source text. ``sounds`` counts the
    phonemes that are not stress marks or punctuation.
    """
    words: list[tuple[int, int, int]] = []
    cursor = 0
    opened: int | None = None
    sounds = 0
    for phoneme, samples in alignments:
        if phoneme == _PIPER_SPACE or phoneme in _PIPER_BOUNDARIES:
            if opened is not None:
                words.append((opened, cursor, max(1, sounds)))
                opened = None
        else:
            if opened is None:
                opened, sounds = cursor, 0
            if phoneme not in _PIPER_STRESS and phoneme.isalpha():
                sounds += 1
        cursor += max(0, int(samples))
    if opened is not None:
        words.append((opened, cursor, max(1, sounds)))
    return words

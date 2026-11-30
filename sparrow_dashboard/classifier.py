"""Issue classification engine. Pure Python, no Streamlit: reusable from scripts.

Every issue gets EXACTLY ONE business category, chosen by scoring several
signals (strongest first):

1. **GitLab labels**   - exact mapping, scoped ``Type::X`` labels (HIGH),
                         fuzzy label keywords such as ``user-management`` (MEDIUM/HIGH)
2. **Title**           - regex patterns and *concept signatures* on the
                         normalised title (MEDIUM)
3. **Description**     - concept signatures, weaker (LOW)
4. **Similarity**      - an unclassified issue whose title looks like several
                         already-classified issues inherits their category (LOW)
5. **Fallback**        - ``default_category`` ("Others"), confidence "None"

Concept signatures are what make different titles with different entities
land in the same category: "Add user John to project X", "Grant Sarah access
to workspace Y" and "Ajouter Ahmed au projet Z" all contain the concepts
ADD + USER + PROJECT, so they share one category whatever the names are.

All rules (concepts, categories, weights) live in ``config/categories.toml``.
"""

from __future__ import annotations

import re
import tomllib
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from .theme import CATEGORY_COLORS, CATEGORY_PALETTE, OTHERS_COLOR, OVERFLOW_COLOR

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #
HIGH, MEDIUM, LOW, NONE = "High", "Medium", "Low", "None"
CONFIDENCE_ORDER = [HIGH, MEDIUM, LOW, NONE]

SOURCE_LABEL = "label"
SOURCE_LABEL_FUZZY = "label keyword"
SOURCE_TITLE = "title"
SOURCE_DESCRIPTION = "description"
SOURCE_SIMILARITY = "similar titles"
SOURCE_DEFAULT = "default"

# Signal weights. Labels always beat title signals; a title beats a description.
W_LABEL = 100.0
W_LABEL_FUZZY = 55.0
W_TITLE_PATTERN = 65.0
W_TITLE_SIGNATURE = 40.0      # + W_PER_CONCEPT per concept in the signature
W_PER_CONCEPT = 10.0
W_TITLE_KEYWORD = 22.0
W_DESCRIPTION = 15.0          # + 3 per concept

STOPWORDS = frozenset(
    """a an the to of for in on at by from with and or but is are be been was were it its this that these those
    i me my we our you your he she they them his her their please pls plz hi hello dear thanks thank regards
    can could would should will shall may might must do does did done have has had not no yes as so if then
    there here what which who whom when where why how about into onto over under again also just only
    le la les un une des du de d l au aux et ou en dans pour par sur avec sans est sont ce cet cette ces
    je tu il elle nous vous ils elles mon ma mes ton ta tes son sa ses notre votre leur leurs merci bonjour svp
    stp qui que quoi dont ne pas plus tres bien""".split()
)

# --------------------------------------------------------------------------- #
# Text normalisation
# --------------------------------------------------------------------------- #
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_DATE = re.compile(r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\b|\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b")
_REF = re.compile(r"(?<!\w)[#!]\d+\b")
_QUOTED = re.compile(r"\"[^\"]+\"|“[^”]+”|«[^»]+»|`[^`]+`|(?<!\w)'[^']+'(?!\w)")
_HAS_DIGIT = re.compile(r"\b(?=[\w-]*\d)[\w-]+\b")
_NON_WORD = re.compile(r"[^\w\s<>]+")
_SPACES = re.compile(r"\s+")
_PLACEHOLDER = re.compile(r"<\w+>")
_TOKEN = re.compile(r"<\w+>|[a-z][a-z0-9]*")


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def normalize_label(value: str) -> str:
    """Lower-case, strip accents, collapse spaces/underscores/hyphens."""
    return re.sub(r"[\s_\-]+", " ", strip_accents(str(value))).strip().lower()


def _mask_entities(text: str) -> str:
    """Replace identifiers that never carry the *type* of an issue by placeholders."""
    text = _URL.sub(" <url> ", text)
    text = _EMAIL.sub(" <email> ", text)
    text = _UUID.sub(" <id> ", text)
    text = _DATE.sub(" <date> ", text)
    text = _REF.sub(" <ref> ", text)
    text = _QUOTED.sub(" <name> ", text)
    text = _HAS_DIGIT.sub(" <id> ", text)
    return text


def normalize_text(text: str) -> str:
    """Text used for concept matching: lower-case, no accents, no entities, no punctuation."""
    text = _mask_entities(strip_accents(str(text or "")))
    text = _PLACEHOLDER.sub(" ", text).lower()
    text = _NON_WORD.sub(" ", text).replace("_", " ")
    return _SPACES.sub(" ", text).strip()


def _stem(token: str) -> str:
    """Very light stemming so 'users'/'user', 'projects'/'project' compare equal."""
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def content_tokens(text: str) -> list[str]:
    """Meaningful words of a text (stemmed, without stop words and entities)."""
    return [_stem(t) for t in _TOKEN.findall(normalize_text(text)) if len(t) > 1 and t not in STOPWORDS]


def title_template(title: str, vocabulary: frozenset[str] = frozenset()) -> str:
    """Generic shape of a title, used to spot recurring patterns.

    ``"Add user John Doe to Project ABC-12"`` -> ``"add user <name> to project <id>"``.
    Proper names are detected as Capitalised / UPPERCASE words that are not in
    ``vocabulary`` (the words used by the classification rules).
    """
    text = _mask_entities(strip_accents(str(title or "")))
    text = _NON_WORD.sub(" ", text).replace("_", " ")
    words = text.split()
    out: list[str] = []
    for i, word in enumerate(words):
        low = word.lower()
        if _PLACEHOLDER.fullmatch(word):
            tok = word
        elif low in STOPWORDS or low in vocabulary or _stem(low) in vocabulary:
            tok = low
        elif (word[:1].isupper() and i > 0) or (word.isupper() and len(word) > 1):
            tok = "<name>"
        else:
            tok = low
        if tok.startswith("<") and out and out[-1] == tok:
            continue  # "John Doe" -> one <name>
        out.append(tok)
    return " ".join(out)


# --------------------------------------------------------------------------- #
# Configuration objects
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Category:
    name: str
    labels: tuple[str, ...] = ()                       # exact label names (tolerant)
    label_keywords: tuple[tuple[str, ...], ...] = ()   # all words of a group inside one label
    signatures: tuple[tuple[str, ...], ...] = ()       # concept combinations in the title
    patterns: tuple[str, ...] = ()                     # regexes on the normalised title
    keywords: tuple[str, ...] = ()                     # weak single words / phrases
    priority: float = 0.0                              # added to title/description scores
    color: str | None = None


@dataclass(frozen=True)
class Classification:
    category: str
    confidence: str
    reason: str
    source: str
    score: float = 0.0


def _term_regex(terms: Iterable[str]) -> re.Pattern[str] | None:
    parts = sorted({normalize_label(t) for t in terms if str(t).strip()}, key=len, reverse=True)
    if not parts:
        return None
    alts = "|".join(r"\s+".join(re.escape(w) for w in p.split()) for p in parts)
    # tolerate plural / conjugated endings: user(s), import(ed|ing), export(s)
    return re.compile(rf"\b(?:{alts})(?:s|es|ed|d|ing)?\b")


@dataclass
class ClassifierConfig:
    categories: list[Category]
    concepts: dict[str, tuple[str, ...]] = field(default_factory=dict)
    default_category: str = "Others"
    scoped_label_prefix: str | None = None
    use_title: bool = True
    use_description: bool = True
    use_similarity: bool = True
    similarity_threshold: float = 0.5
    min_score: float = 20.0

    def __post_init__(self) -> None:
        self._label_index: dict[str, int] = {}
        for idx, cat in enumerate(self.categories):
            for lbl in (cat.name, *cat.labels):
                self._label_index.setdefault(normalize_label(lbl), idx)
        self._concept_re = {name: rx for name, terms in self.concepts.items() if (rx := _term_regex(terms))}
        self._pattern_re = [[re.compile(p, re.I) for p in cat.patterns] for cat in self.categories]
        self._keyword_re = [_term_regex(cat.keywords) for cat in self.categories]
        self._label_kw = [
            [frozenset(_stem(normalize_label(w)) for w in group) for group in cat.label_keywords]
            for cat in self.categories
        ]
        unknown = {c for cat in self.categories for sig in cat.signatures for c in sig} - set(self.concepts)
        if unknown:
            raise ValueError(f"Signatures use undefined concept(s): {', '.join(sorted(unknown))}")
        vocab: set[str] = set()
        for terms in self.concepts.values():
            for t in terms:
                vocab.update(normalize_label(t).split())
        for cat in self.categories:
            vocab.update(normalize_label(cat.name).split())
            for k in cat.keywords:
                vocab.update(normalize_label(k).split())
        self.vocabulary = frozenset(vocab)  # raw words of the rules (no stems)

    # -- loading ------------------------------------------------------------ #
    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ClassifierConfig":
        def groups(value: Any) -> tuple[tuple[str, ...], ...]:
            return tuple(tuple(str(x) for x in (g if isinstance(g, list) else [g])) for g in (value or []))

        cats = [
            Category(
                name=str(c["name"]),
                labels=tuple(str(x) for x in c.get("labels", [])),
                label_keywords=groups(c.get("label_keywords")),
                signatures=groups(c.get("signatures")),
                patterns=tuple(str(x) for x in c.get("patterns", [])),
                keywords=tuple(str(x) for x in c.get("keywords", [])),
                priority=float(c.get("priority", 0)),
                color=c.get("color"),
            )
            for c in raw.get("categories", [])
            if c.get("name")
        ]
        prefix = raw.get("scoped_label_prefix") or None
        return cls(
            categories=cats,
            concepts={str(k).upper(): tuple(str(x) for x in v) for k, v in (raw.get("concepts") or {}).items()},
            default_category=str(raw.get("default_category", "Others")),
            scoped_label_prefix=str(prefix) if prefix else None,
            use_title=bool(raw.get("use_title", True)),
            use_description=bool(raw.get("use_description", True)),
            use_similarity=bool(raw.get("use_similarity", True)),
            similarity_threshold=float(raw.get("similarity_threshold", 0.5)),
            min_score=float(raw.get("min_score", 20)),
        )

    @classmethod
    def from_file(cls, path: Path) -> "ClassifierConfig":
        if not path.exists():
            return cls(categories=[])
        with path.open("rb") as fh:
            return cls.from_dict(tomllib.load(fh))

    # -- signal detection --------------------------------------------------- #
    def detect_concepts(self, text: str) -> dict[str, str]:
        """``{CONCEPT: matched words}`` found in a text."""
        norm = normalize_text(text)
        found = {}
        for name, rx in self._concept_re.items():
            m = rx.search(norm)
            if m:
                found[name] = m.group(0)
        return found

    def _scoped_value(self, label: str) -> str | None:
        if not self.scoped_label_prefix:
            return None
        scope, sep, value = label.partition("::")
        if sep and normalize_label(scope) == normalize_label(self.scoped_label_prefix) and value.strip():
            return value.strip()
        return None

    def is_mapped_label(self, label: str) -> bool:
        if normalize_label(label) in self._label_index or self._scoped_value(label):
            return True
        tokens = {_stem(t) for t in normalize_label(label).split()}
        return any(g <= tokens for groups_ in self._label_kw for g in groups_)

    # -- classification ----------------------------------------------------- #
    def classify(self, labels: Iterable[str] | None = None, title: str = "", description: str = "") -> Classification:
        """Classify one issue (rule-based signals only; see :meth:`classify_many`)."""
        labels = [str(lbl) for lbl in (labels or []) if lbl]
        scores: dict[int, float] = defaultdict(float)
        reasons: dict[int, list[str]] = defaultdict(list)
        kinds: dict[int, set[str]] = defaultdict(set)

        # 1. labels ------------------------------------------------------------
        for lbl in labels:
            idx = self._label_index.get(normalize_label(lbl))
            scoped = self._scoped_value(lbl)
            if idx is None and scoped is not None:
                idx = self._label_index.get(normalize_label(scoped))
                if idx is None:  # a scoped label naming a category we don't know yet
                    return Classification(scoped, HIGH, f"Scoped label '{lbl}'", SOURCE_LABEL, W_LABEL)
            if idx is not None:
                if SOURCE_LABEL not in kinds[idx]:
                    scores[idx] += W_LABEL
                kinds[idx].add(SOURCE_LABEL)
                reasons[idx].append(f"label '{lbl}'")
                continue
            tokens = {_stem(t) for t in normalize_label(lbl).split()}
            for cidx, groups_ in enumerate(self._label_kw):
                if any(g <= tokens for g in groups_) and SOURCE_LABEL_FUZZY not in kinds[cidx]:
                    scores[cidx] += W_LABEL_FUZZY
                    kinds[cidx].add(SOURCE_LABEL_FUZZY)
                    reasons[cidx].append(f"label '{lbl}' looks like it")

        # 2. title ---------------------------------------------------------------
        if self.use_title and title:
            self._score_text(title, scores, reasons, kinds, description=False)

        # 3. description (only adds weak evidence) ------------------------------
        if self.use_description and description:
            self._score_text(description[:600], scores, reasons, kinds, description=True)

        if not scores:
            return Classification(self.default_category, NONE, "No label, title or description rule matched",
                                  SOURCE_DEFAULT, 0.0)
        # best score; ties resolved by order in the config file
        best = max(scores, key=lambda i: (scores[i], -i))
        if scores[best] < self.min_score:
            return Classification(self.default_category, NONE,
                                  f"Only weak evidence ({'; '.join(reasons[best])})", SOURCE_DEFAULT, scores[best])
        k = kinds[best]
        if SOURCE_LABEL in k or (SOURCE_LABEL_FUZZY in k and SOURCE_TITLE in k):
            confidence = HIGH
        elif SOURCE_LABEL_FUZZY in k or SOURCE_TITLE in k:
            confidence = MEDIUM
        else:
            confidence = LOW
        source = next(s for s in (SOURCE_LABEL, SOURCE_LABEL_FUZZY, SOURCE_TITLE, SOURCE_DESCRIPTION, "keyword")
                      if s in k)
        reason = " + ".join(dict.fromkeys(reasons[best]))
        return Classification(self.categories[best].name, confidence, reason[:1].upper() + reason[1:],
                              source, scores[best])

    def _score_text(self, text: str, scores, reasons, kinds, *, description: bool) -> None:
        found = self.detect_concepts(text)
        norm = normalize_text(text)
        raw = strip_accents(str(text)).lower().strip()
        shape = "" if description else title_template(text, self.vocabulary)  # "add <name> to <name>"
        where = "description" if description else "title"
        for idx, cat in enumerate(self.categories):
            best_sig: tuple[str, ...] | None = None
            for sig in cat.signatures:
                if all(c in found for c in sig) and (best_sig is None or len(sig) > len(best_sig)):
                    best_sig = sig
            if best_sig:
                if description:
                    gain = W_DESCRIPTION + 3 * len(best_sig) + cat.priority / 2
                    kind = SOURCE_DESCRIPTION
                else:
                    gain = W_TITLE_SIGNATURE + W_PER_CONCEPT * len(best_sig) + cat.priority
                    kind = SOURCE_TITLE
                words = " · ".join(found[c] for c in best_sig)
                scores[idx] += gain
                kinds[idx].add(kind)
                reasons[idx].append(f"{where} pattern ({words})")
                continue
            hit = None if description else next(
                (mm for rx in self._pattern_re[idx] for mm in (rx.search(raw), rx.search(shape)) if mm), None)
            if hit is not None:
                scores[idx] += W_TITLE_PATTERN + cat.priority
                kinds[idx].add(SOURCE_TITLE)
                reasons[idx].append(f"title pattern ('{hit.group(0).strip()}')")
                continue
            kw = self._keyword_re[idx]
            if not description and kw is not None and (m := kw.search(norm)):
                scores[idx] += W_TITLE_KEYWORD
                kinds[idx].add("keyword")
                reasons[idx].append(f"title keyword '{m.group(0)}'")

    def classify_many(self, issues: Sequence[dict[str, Any]]) -> list[Classification]:
        """Classify a batch: rules first, then title similarity for leftovers.

        ``issues`` items need ``labels``, ``title`` and optionally ``description``.
        """
        results = [
            self.classify(i.get("labels") or [], i.get("title") or "", i.get("description") or "")
            for i in issues
        ]
        if self.use_similarity:
            self._similarity_pass(issues, results)
        return results

    def _similarity_pass(self, issues: Sequence[dict[str, Any]], results: list[Classification]) -> None:
        # compare entity-free shapes, so shared project / person names don't count as similarity
        tokens = [frozenset(content_tokens(title_template(i.get("title") or "", self.vocabulary))) for i in issues]
        index: dict[str, list[int]] = defaultdict(list)
        for n, (res, toks) in enumerate(zip(results, tokens)):
            if res.source != SOURCE_DEFAULT and res.confidence in (HIGH, MEDIUM):
                for t in toks:
                    index[t].append(n)
        if not index:
            return
        for n, res in enumerate(results):
            if res.source != SOURCE_DEFAULT or len(tokens[n]) < 2:
                continue
            candidates = Counter(j for t in tokens[n] for j in index.get(t, ()))
            votes: Counter[str] = Counter()
            for j, shared in candidates.items():
                sim = shared / len(tokens[n] | tokens[j])
                if sim >= self.similarity_threshold:
                    votes[results[j].category] += 1
            if votes:
                cat, count = votes.most_common(1)[0]
                if count >= 2 or len(candidates) == 1:
                    results[n] = Classification(
                        cat, LOW, f"Title similar to {count} issue(s) classified as '{cat}'", SOURCE_SIMILARITY,
                        float(count),
                    )

    # -- presentation -------------------------------------------------------- #
    def ordered_names(self, present: Iterable[str]) -> list[str]:
        """Configured order first, then extra (scoped) categories, default last."""
        present_set = set(present)
        ordered = [c.name for c in self.categories if c.name in present_set]
        extras = sorted(present_set - set(ordered) - {self.default_category})
        tail = [self.default_category] if self.default_category in present_set else []
        return ordered + extras + tail

    def color_map(self, names: Iterable[str]) -> dict[str, str]:
        """Stable colours: a category keeps its colour whatever the filters.

        Order of precedence: ``color`` in the TOML file, then ``theme.CATEGORY_COLORS``,
        then the palette slot of the category's position in the file.
        """
        configured = {c.name: c.color for c in self.categories if c.color}
        slot_order = [c.name for c in self.categories]
        used = set(configured.values()) | set(CATEGORY_COLORS.values())
        free = [c for c in CATEGORY_PALETTE if c not in used] or [OVERFLOW_COLOR]
        colors: dict[str, str] = {}
        extra = 0
        for name in sorted(set(names), key=lambda n: (n not in slot_order, slot_order.index(n) if n in slot_order else 0, n)):
            if name == self.default_category:
                colors[name] = OTHERS_COLOR
            elif name in configured:
                colors[name] = configured[name]
            elif name in CATEGORY_COLORS:
                colors[name] = CATEGORY_COLORS[name]
            else:
                colors[name] = free[extra] if extra < len(free) else OVERFLOW_COLOR
                extra += 1
        return colors


# --------------------------------------------------------------------------- #
# Recurring pattern discovery (helps grow the rules from real data)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class TitlePattern:
    key: str                  # the recurring leading words, e.g. "add user project"
    count: int
    example_template: str     # one generic title shape
    examples: tuple[str, ...]
    categories: dict[str, int]


def discover_patterns(
    titles: Sequence[str], categories: Sequence[str] | None = None, *, min_size: int = 2,
    key_words: int = 3, vocabulary: frozenset[str] = frozenset(),
) -> list[TitlePattern]:
    """Group titles sharing the same leading meaningful words (entities removed).

    ``"Add user John to project ABC"`` and ``"Add user Sarah to project XYZ"``
    share the key ``"add user project"``. Groups smaller than ``min_size`` are dropped.
    """
    categories = list(categories) if categories is not None else [""] * len(titles)
    groups: dict[str, list[int]] = defaultdict(list)
    for n, title in enumerate(titles):
        template = title_template(title, vocabulary)
        words = [_stem(w) for w in template.split() if not w.startswith("<") and w not in STOPWORDS and len(w) > 1]
        if words:
            groups[" ".join(words[:key_words])].append(n)
    out = []
    for key, idxs in groups.items():
        if len(idxs) < min_size:
            continue
        out.append(TitlePattern(
            key=key, count=len(idxs),
            example_template=title_template(titles[idxs[0]], vocabulary),
            examples=tuple(titles[i] for i in idxs[:5]),
            categories=dict(Counter(categories[i] for i in idxs).most_common()),
        ))
    return sorted(out, key=lambda p: -p.count)


# Backwards-compatible name used by older code.
CategoryConfig = ClassifierConfig

"""Issue classification engine. Pure Python, no Streamlit: reusable from scripts.

Every issue gets EXACTLY ONE real business category. There is no "Others".

Order of decision:

1. **Manual override**  - ``config/overrides.toml`` (iid -> category), then a
                          GitLab label ``category::xxx``. Always win.
2. **Scoring**          - every category gets a score from
                          * GitLab labels                (field weight ``labels``)
                          * the title                    (field weight ``title``)
                          * issue-template sections      (field weight ``template``)
                            = headings, ``**bold:**`` fields and ticked ``[x]`` boxes
                          * the rest of the description  (field weight ``description``)
                          Inside a field, a category earns points for a concept
                          signature (e.g. ADD + USER + PROJECT), a regex pattern,
                          strong keywords (tool names...) and weak keywords. The
                          category's own ``weight`` multiplies the total.
                          The best score wins when it reaches ``min_score``.
3. **Nearest neighbours** - an issue with no (or too weak) rule evidence takes the
                          category of the most similar issues already classified
                          (TF-IDF + cosine similarity, scikit-learn, computed locally).
4. **Fallback**          - only for an issue with no usable text at all and no
                          neighbour: the most frequent category (low confidence).

Each result carries a confidence level, a 0-100 confidence score and a
human-readable reason such as ``title: 'acces' + 'minio' · label: 'storage'``.

All rules live in ``config/categories.toml``; nothing is sent to any external service.
"""

from __future__ import annotations

import math
import re
import tomllib
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from .theme import CATEGORY_PALETTE

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #
MANUAL, HIGH, MEDIUM, LOW = "Manual", "High", "Medium", "Low"
CONFIDENCE_ORDER = [MANUAL, HIGH, MEDIUM, LOW]

SOURCE_OVERRIDE = "manual override"
SOURCE_RULES = "rules"
SOURCE_SIMILARITY = "similar issues"
SOURCE_FALLBACK = "fallback"

# points earned inside ONE field (then multiplied by the field weight)
P_SIGNATURE_BASE = 2.0      # + 1 per concept of the longest matching signature
P_PATTERN = 4.0
P_STRONG = 3.5              # first strong keyword (a tool name beats one generic concept)
P_STRONG_EXTRA = 0.5        # per extra distinct strong keyword
P_KEYWORD = 1.0             # per distinct weak keyword
MAX_KEYWORD_POINTS = 3.0
MAX_FIELD_POINTS = 10.0
P_LABEL_EXACT = 5.0
P_LABEL_KEYWORDS = 3.0
MAX_LABEL_TEXT_POINTS = 3.0  # label text scored like a title, capped

DESCRIPTION_CHARS = 3000
MIN_SIMILARITY = 0.05       # below this, "similar" is noise: use the fallback instead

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
_DIGIT_TOKEN = re.compile(r"\b[\w-]*\d[\w-]*\b")
_NON_WORD = re.compile(r"[^\w\s<>]+")
_SPACES = re.compile(r"\s+")
_PLACEHOLDER = re.compile(r"<\w+>")
_TOKEN = re.compile(r"<\w+>|[a-z][a-z0-9]*")

# Markdown structure of GitLab issue templates
_CODE_BLOCK = re.compile(r"```.*?(?:```|$)|~~~.*?(?:~~~|$)", re.S)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", re.M)
_BOLD_FIELD = re.compile(r"^\s*[-*]?\s*\*\*([^*\n]{2,60}?)\s*:?\s*\*\*\s*:?\s*(.{0,120})$", re.M)
_CHECKED = re.compile(r"^\s*[-*+]\s*\[[xX]\]\s*(.+)$", re.M)
_UNCHECKED = re.compile(r"^\s*[-*+]\s*\[\s\]\s*.*$", re.M)
_QUOTE_LINE = re.compile(r"^\s*>.*$", re.M)
_QUICK_ACTION = re.compile(r"^\s*/\w+.*$", re.M)


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def normalize_label(value: str) -> str:
    """Lower-case, strip accents, collapse spaces/underscores/hyphens."""
    return re.sub(r"[\s_\-]+", " ", strip_accents(str(value))).strip().lower()


def _mask_digit_token(m: re.Match[str]) -> str:
    """``PX-204``, ``12345``, ``ABC12`` are identifiers; ``k8s``, ``s3``, ``2fa`` are words."""
    tok = m.group(0)
    if tok.isdigit() or "-" in tok or sum(c.isdigit() for c in tok) >= 2:
        return " <id> "
    return tok


def _mask_entities(text: str) -> str:
    """Replace identifiers that never carry the *type* of an issue by placeholders."""
    text = _URL.sub(" <url> ", text)
    text = _EMAIL.sub(" <email> ", text)
    text = _UUID.sub(" <id> ", text)
    text = _DATE.sub(" <date> ", text)
    text = _REF.sub(" <ref> ", text)
    text = _QUOTED.sub(" <name> ", text)
    text = _DIGIT_TOKEN.sub(_mask_digit_token, text)
    return text


def normalize_text(text: str) -> str:
    """Lower-case, no accents, no entities, no punctuation: the text the rules are matched on."""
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


def split_description(description: str) -> tuple[str, str]:
    """Split a Markdown description into (template sections, free text).

    Template sections = headings, ``**Field:** value`` lines and ticked ``[x]``
    boxes: in GitLab issue templates they say what kind of request it is.
    Code blocks, HTML comments, quoted lines, quick actions and *unticked*
    boxes are dropped (logs and unticked options would add noise).
    """
    text = str(description or "")
    text = _CODE_BLOCK.sub(" ", text)
    text = _HTML_COMMENT.sub(" ", text)
    text = _QUOTE_LINE.sub(" ", text)
    text = _QUICK_ACTION.sub(" ", text)
    text = _UNCHECKED.sub(" ", text)
    sections: list[str] = []
    sections += [m.group(1) for m in _HEADING.finditer(text)]
    sections += [f"{m.group(1)} {m.group(2)}" for m in _BOLD_FIELD.finditer(text)]
    sections += [m.group(1) for m in _CHECKED.finditer(text)]
    free = _HEADING.sub(" ", text)
    free = _BOLD_FIELD.sub(lambda m: " " + m.group(2) + " ", free)
    free = _CHECKED.sub(" ", free)
    return " . ".join(s.strip() for s in sections if s.strip()), free[:DESCRIPTION_CHARS]


def template_headings(description: str) -> list[str]:
    """Headings / bold field names of a description (for the analysis report)."""
    text = _HTML_COMMENT.sub(" ", _CODE_BLOCK.sub(" ", str(description or "")))
    out = [m.group(1).strip() for m in _HEADING.finditer(text)]
    out += [m.group(1).strip() for m in _BOLD_FIELD.finditer(text)]
    return [h for h in out if h]


# --------------------------------------------------------------------------- #
# Configuration objects
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Category:
    name: str
    labels: tuple[str, ...] = ()                       # exact label names (tolerant)
    label_keywords: tuple[tuple[str, ...], ...] = ()   # all words of a group inside one label
    signatures: tuple[tuple[str, ...], ...] = ()       # concept combinations
    patterns: tuple[str, ...] = ()                     # regexes on the normalised text / title shape
    strong_keywords: tuple[str, ...] = ()              # decisive words (tool names, ...)
    keywords: tuple[str, ...] = ()                     # supporting words, synonyms, typos
    weight: float = 1.0                                # multiplies the category's score
    color: str | None = None
    description: str = ""


@dataclass(frozen=True)
class Classification:
    category: str
    confidence: str          # Manual / High / Medium / Low
    reason: str
    source: str
    score: float = 0.0       # raw rule score (or similarity x 100)
    confidence_pct: int = 0  # 0-100


@dataclass(frozen=True)
class _Field:
    key: str
    label: str
    weight: float


def _term_regex(terms: Iterable[str]) -> re.Pattern[str] | None:
    parts = sorted({normalize_label(t) for t in terms if str(t).strip()}, key=len, reverse=True)
    parts = [p for p in parts if p]
    if not parts:
        return None
    alts = "|".join(r"\s+".join(re.escape(w) for w in p.split()) for p in parts)
    # tolerate EN/FR plural and verb endings: user(s), import(ed|ing), ajout(er|e|ee|es), reseau(x)
    return re.compile(rf"\b(?:{alts})(?:s|es|e|ee|ees|ed|d|ing|er|ez|ent|x)?\b")


def _distinct(matches: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(m.strip() for m in matches if m.strip()))


@dataclass
class ClassifierConfig:
    categories: list[Category]
    concepts: dict[str, tuple[str, ...]] = field(default_factory=dict)
    scoped_label_prefix: str | None = "Type"
    override_label_prefix: str = "category"
    overrides: dict[int, str] = field(default_factory=dict)
    fallback_category: str | None = None
    field_weights: dict[str, float] = field(default_factory=lambda: {
        "labels": 3.0, "title": 3.0, "template": 2.0, "description": 1.0})
    min_score: float = 3.0
    use_similarity: bool = True
    similarity_neighbours: int = 5
    high_threshold: int = 70
    medium_threshold: int = 40

    def __post_init__(self) -> None:
        if not self.categories:
            raise ValueError("At least one category is required.")
        self._names = [c.name for c in self.categories]
        self._label_index: dict[str, int] = {}
        for idx, cat in enumerate(self.categories):
            for lbl in (cat.name, *cat.labels):
                self._label_index.setdefault(normalize_label(lbl), idx)
        unknown = {c for cat in self.categories for sig in cat.signatures for c in sig} - set(self.concepts)
        if unknown:
            raise ValueError(f"Signatures use undefined concept(s): {', '.join(sorted(unknown))}")
        self._concept_re = {name: rx for name, terms in self.concepts.items() if (rx := _term_regex(terms))}
        self._pattern_re = [[re.compile(p, re.I) for p in cat.patterns] for cat in self.categories]
        self._strong_re = [_term_regex(cat.strong_keywords) for cat in self.categories]
        self._keyword_re = [_term_regex(cat.keywords) for cat in self.categories]
        self._label_kw = [
            [frozenset(_stem(normalize_label(w)) for w in group) for group in cat.label_keywords]
            for cat in self.categories
        ]
        if self.fallback_category and self.fallback_category not in self._names:
            raise ValueError(f"fallback_category '{self.fallback_category}' is not a defined category")
        bad = {iid: c for iid, c in self.overrides.items() if self._resolve_name(c) is None}
        if bad:
            raise ValueError("overrides.toml uses unknown categories: "
                             + ", ".join(f"#{k} -> '{v}'" for k, v in bad.items()))
        fw = self.field_weights
        self._fields = {
            "title": _Field("title", "title", float(fw.get("title", 3.0))),
            "template": _Field("template", "template", float(fw.get("template", 2.0))),
            "description": _Field("description", "description", float(fw.get("description", 1.0))),
        }
        self._label_weight = float(fw.get("labels", 3.0))
        vocab: set[str] = set()
        for terms in self.concepts.values():
            for t in terms:
                vocab.update(normalize_label(t).split())
        for cat in self.categories:
            vocab.update(normalize_label(cat.name).split())
            for k in (*cat.keywords, *cat.strong_keywords):
                vocab.update(normalize_label(k).split())
        self.vocabulary = frozenset(vocab)  # raw words of the rules (no stems)

    # -- loading ------------------------------------------------------------ #
    @classmethod
    def from_dict(cls, raw: dict[str, Any], overrides: dict[int, str] | None = None) -> "ClassifierConfig":
        def groups(value: Any) -> tuple[tuple[str, ...], ...]:
            return tuple(tuple(str(x) for x in (g if isinstance(g, list) else [g])) for g in (value or []))

        def strs(value: Any) -> tuple[str, ...]:
            return tuple(str(x) for x in (value or []))

        cats = [
            Category(
                name=str(c["name"]),
                labels=strs(c.get("labels")),
                label_keywords=groups(c.get("label_keywords")),
                signatures=groups(c.get("signatures")),
                patterns=strs(c.get("patterns")),
                strong_keywords=strs(c.get("strong_keywords")),
                keywords=strs(c.get("keywords")),
                weight=float(c.get("weight", 1.0)),
                color=c.get("color"),
                description=str(c.get("description", "")),
            )
            for c in raw.get("categories", [])
            if c.get("name")
        ]
        sim = raw.get("similarity") or {}
        conf = raw.get("confidence") or {}
        prefix = raw.get("scoped_label_prefix") or None
        return cls(
            categories=cats,
            concepts={str(k).upper(): strs(v) for k, v in (raw.get("concepts") or {}).items()},
            scoped_label_prefix=str(prefix) if prefix else None,
            override_label_prefix=str(raw.get("override_label_prefix", "category")),
            overrides=dict(overrides or {}),
            fallback_category=raw.get("fallback_category") or None,
            field_weights={**{"labels": 3.0, "title": 3.0, "template": 2.0, "description": 1.0},
                           **{k: float(v) for k, v in (raw.get("weights") or {}).items()}},
            min_score=float(raw.get("min_score", 3.0)),
            use_similarity=bool(sim.get("enabled", True)),
            similarity_neighbours=int(sim.get("neighbours", 5)),
            high_threshold=int(conf.get("high", 70)),
            medium_threshold=int(conf.get("medium", 40)),
        )

    @classmethod
    def from_file(cls, path: Path, overrides_path: Path | None = None) -> "ClassifierConfig":
        with Path(path).open("rb") as fh:
            raw = tomllib.load(fh)
        if overrides_path is None:
            overrides_path = Path(path).with_name("overrides.toml")
        return cls.from_dict(raw, load_overrides(overrides_path))

    # -- helpers ------------------------------------------------------------ #
    @property
    def names(self) -> list[str]:
        return list(self._names)

    def _resolve_name(self, value: str) -> str | None:
        """Category name from a name, an alias label or a loose spelling ('minio' -> 'Storage / MinIO')."""
        key = normalize_label(value)
        if key in self._label_index:
            return self._names[self._label_index[key]]
        for idx, name in enumerate(self._names):
            if key and (key in normalize_label(name).replace("/", " ").split() or key == normalize_label(name)):
                return name
        return None

    def _scoped_value(self, label: str, prefix: str | None) -> str | None:
        if not prefix:
            return None
        scope, sep, value = label.partition("::")
        if sep and normalize_label(scope) == normalize_label(prefix) and value.strip():
            return value.strip()
        return None

    def is_mapped_label(self, label: str) -> bool:
        if normalize_label(label) in self._label_index:
            return True
        if self._scoped_value(label, self.override_label_prefix) or self._scoped_value(label, self.scoped_label_prefix):
            return True
        tokens = {_stem(t) for t in normalize_label(label).split()}
        return any(g <= tokens for groups_ in self._label_kw for g in groups_)

    def detect_concepts(self, text: str) -> dict[str, str]:
        """``{CONCEPT: matched words}`` found in a text."""
        norm = normalize_text(text)
        return {name: m.group(0) for name, rx in self._concept_re.items() if (m := rx.search(norm))}

    # -- rule scoring ------------------------------------------------------- #
    def _score_field(self, text: str, fld: _Field, scores: dict[int, float],
                     hits: dict[int, list[str]], *, cap: float = MAX_FIELD_POINTS) -> None:
        if not text or not text.strip() or fld.weight <= 0:
            return
        norm = normalize_text(text)
        if not norm:
            return
        found = {name: m.group(0) for name, rx in self._concept_re.items() if (m := rx.search(norm))}
        raw = strip_accents(str(text)).lower()
        shape = title_template(text, self.vocabulary) if fld.key == "title" else ""
        for idx, cat in enumerate(self.categories):
            points = 0.0
            words: list[str] = []
            best_sig: tuple[str, ...] | None = None
            for sig in cat.signatures:
                if all(c in found for c in sig) and (best_sig is None or len(sig) > len(best_sig)):
                    best_sig = sig
            if best_sig:
                points += P_SIGNATURE_BASE + len(best_sig)
                words += [found[c] for c in best_sig]
            for rx in (self._pattern_re[idx] if fld.key != "description" else ()):
                m = rx.search(norm) or rx.search(raw) or (rx.search(shape) if shape else None)
                if m:
                    points += P_PATTERN
                    words.append(m.group(0).strip())
                    break
            if (srx := self._strong_re[idx]) is not None:
                strong = _distinct(srx.findall(norm))
                if strong:
                    points += P_STRONG + P_STRONG_EXTRA * (len(strong) - 1)
                    words += strong
            if (krx := self._keyword_re[idx]) is not None:
                weak = [w for w in _distinct(krx.findall(norm)) if w not in words]
                if weak:
                    points += min(MAX_KEYWORD_POINTS, P_KEYWORD * len(weak))
                    words += weak
            if points:
                points = min(points, cap)
                scores[idx] += points * fld.weight
                shown = " + ".join(f"'{w}'" for w in _distinct(words)[:4])
                hits[idx].append(f"{fld.label}: {shown}")

    def _score_labels(self, labels: list[str], scores: dict[int, float], hits: dict[int, list[str]]) -> None:
        w = self._label_weight
        for lbl in labels:
            if self._scoped_value(lbl, self.override_label_prefix):
                continue
            value = self._scoped_value(lbl, self.scoped_label_prefix)
            idx = self._label_index.get(normalize_label(lbl))
            if idx is None and value is not None:
                idx = self._label_index.get(normalize_label(value))
            if idx is not None:
                scores[idx] += P_LABEL_EXACT * w
                hits[idx].append(f"label: '{lbl}'")
                continue
            tokens = {_stem(t) for t in normalize_label(lbl).split()}
            matched = False
            for cidx, groups_ in enumerate(self._label_kw):
                if any(g <= tokens for g in groups_):
                    scores[cidx] += P_LABEL_KEYWORDS * w
                    hits[cidx].append(f"label: '{lbl}'")
                    matched = True
            if not matched:  # e.g. "tool::minio": read the label text like a short title
                self._score_field(lbl.replace("::", " "), _Field("label", "label", w), scores, hits,
                                  cap=MAX_LABEL_TEXT_POINTS)

    def _forced(self, iid: Any, labels: list[str]) -> Classification | None:
        try:
            key = int(iid) if iid is not None else None
        except (TypeError, ValueError):
            key = None
        if key is not None and key in self.overrides:
            name = self._resolve_name(self.overrides[key]) or self.overrides[key]
            return Classification(name, MANUAL, f"Forced in overrides.toml (#{key})", SOURCE_OVERRIDE, 100.0, 100)
        for lbl in labels:
            value = self._scoped_value(lbl, self.override_label_prefix)
            if value:
                name = self._resolve_name(value) or value  # unknown -> becomes its own category
                return Classification(name, MANUAL, f"Forced by GitLab label '{lbl}'", SOURCE_OVERRIDE, 100.0, 100)
        return None

    def _level(self, pct: int) -> str:
        return HIGH if pct >= self.high_threshold else MEDIUM if pct >= self.medium_threshold else LOW

    def rule_scores(self, labels: Iterable[str] | None = None, title: str = "",
                    description: str = "") -> tuple[dict[int, float], dict[int, list[str]]]:
        """Raw weighted score and evidence of every category (no override, no similarity)."""
        labels = [str(lbl) for lbl in (labels or []) if lbl]
        scores: dict[int, float] = defaultdict(float)
        hits: dict[int, list[str]] = defaultdict(list)
        self._score_labels(labels, scores, hits)
        self._score_field(title, self._fields["title"], scores, hits)
        template, free = split_description(description)
        self._score_field(template, self._fields["template"], scores, hits)
        self._score_field(free, self._fields["description"], scores, hits)
        for idx in list(scores):
            scores[idx] *= self.categories[idx].weight
        return scores, hits

    def classify(self, labels: Iterable[str] | None = None, title: str = "", description: str = "",
                 iid: Any = None) -> Classification | None:
        """Override + rules for one issue. ``None`` when the rules are not conclusive
        (``classify_many`` then uses similar issues)."""
        labels = [str(lbl) for lbl in (labels or []) if lbl]
        forced = self._forced(iid, labels)
        if forced:
            return forced
        scores, hits = self.rule_scores(labels, title, description)
        if not scores:
            return None
        ranked = sorted(scores, key=lambda i: (-scores[i], i))  # ties: order in the config file
        best = ranked[0]
        top = scores[best]
        if top < self.min_score:
            return None
        second = scores[ranked[1]] if len(ranked) > 1 else 0.0
        strength = 1 - math.exp(-top / 10)
        margin = (top - second) / top
        pct = int(round(100 * strength * (0.4 + 0.6 * margin)))
        reason = " · ".join(_distinct(hits[best]))
        if second and second >= 0.6 * top:
            reason += f"  (runner-up: {self.categories[ranked[1]].name})"
        return Classification(self.categories[best].name, self._level(pct), reason, SOURCE_RULES, round(top, 1), pct)

    def classify_one(self, labels: Iterable[str] | None = None, title: str = "", description: str = "",
                     iid: Any = None) -> Classification:
        """Single issue, always returns a category (similarity against category keywords only)."""
        return self.classify_many([{"labels": list(labels or []), "title": title,
                                    "description": description, "iid": iid}])[0]

    # -- batch with similarity ---------------------------------------------- #
    def classify_many(self, issues: Sequence[dict[str, Any]]) -> list[Classification]:
        """Classify a batch: overrides, rules, then nearest neighbours for the rest.

        ``issues`` items need ``title`` and optionally ``labels``, ``description``, ``iid``.
        Every issue gets a category: there is no "unknown" result.
        """
        weak: dict[int, Classification] = {}
        results: list[Classification | None] = []
        for n, issue in enumerate(issues):
            labels = issue.get("labels") or []
            res = self.classify(labels, issue.get("title") or "", issue.get("description") or "", issue.get("iid"))
            if res is None:
                scores, hits = self.rule_scores(labels, issue.get("title") or "", issue.get("description") or "")
                if scores:
                    b = max(scores, key=lambda i: (scores[i], -i))
                    weak[n] = Classification(self.categories[b].name, LOW,
                                             "weak evidence only: " + " · ".join(_distinct(hits[b])),
                                             SOURCE_RULES, round(scores[b], 1), 15)
            results.append(res)

        todo = [n for n, r in enumerate(results) if r is None]
        if todo and self.use_similarity:
            for n, res in _nearest_neighbours(self, issues, results, todo).items():
                results[n] = res
        fallback = self._fallback_name(results)
        final: list[Classification] = []
        for n, res in enumerate(results):
            if res is None:
                res = weak.get(n) or Classification(
                    fallback, LOW, "too little text and no similar issue: most frequent category", SOURCE_FALLBACK,
                    0.0, 0)
            final.append(res)
        return final

    def _fallback_name(self, results: Sequence[Classification | None]) -> str:
        if self.fallback_category:
            return self.fallback_category
        counts = Counter(r.category for r in results if r is not None and r.source == SOURCE_RULES)
        return counts.most_common(1)[0][0] if counts else self._names[0]

    # -- presentation -------------------------------------------------------- #
    def ordered_names(self, present: Iterable[str]) -> list[str]:
        """Configured order first, then extra categories (from scoped / category:: labels)."""
        present_set = set(present)
        ordered = [n for n in self._names if n in present_set]
        return ordered + sorted(present_set - set(ordered))

    def color_map(self, names: Iterable[str]) -> dict[str, str]:
        """Stable colours: a category keeps its colour whatever the filters.

        ``color`` in the TOML file; categories without one (e.g. created by a
        ``Type::X`` label) take the next free palette colour, in name order.
        """
        configured = {c.name: c.color for c in self.categories if c.color}
        used = set(configured.values())
        free = [c for c in CATEGORY_PALETTE if c not in used] or list(CATEGORY_PALETTE)
        colors: dict[str, str] = {}
        extra = 0
        for name in sorted(set(names), key=lambda n: (n not in self._names,
                                                     self._names.index(n) if n in self._names else 0, n)):
            if name in configured:
                colors[name] = configured[name]
            else:
                colors[name] = free[extra % len(free)]
                extra += 1
        return colors


def load_overrides(path: Path) -> dict[int, str]:
    """``config/overrides.toml``: ``[overrides]`` table of ``iid = "Category"``."""
    path = Path(path)
    if not path.exists():
        return {}
    with path.open("rb") as fh:
        raw = tomllib.load(fh)
    table = raw.get("overrides", raw)
    out: dict[int, str] = {}
    for key, value in table.items():
        try:
            out[int(str(key).lstrip("#"))] = str(value)
        except ValueError:
            raise ValueError(f"overrides.toml: '{key}' is not an issue number (iid)") from None
    return out


# --------------------------------------------------------------------------- #
# Nearest neighbours (TF-IDF + cosine), local only
# --------------------------------------------------------------------------- #
def issue_document(issue: dict[str, Any], vocabulary: frozenset[str] = frozenset()) -> str:
    """Text used for similarity: title shape twice (it matters most), labels, template, description start.

    The title *shape* drops proper names, so two issues about the same project
    are not "similar" just because they share the project's name.
    """
    title = title_template(str(issue.get("title") or ""), vocabulary)
    template, free = split_description(issue.get("description") or "")
    labels = " ".join(str(lbl).replace("::", " ") for lbl in (issue.get("labels") or []))
    return normalize_text(f"{title} . {title} . {labels} . {template} . {free[:500]}")


def _category_document(cat: Category, concepts: dict[str, tuple[str, ...]]) -> str:
    sig_terms = [t for sig in cat.signatures for c in sig for t in concepts.get(c, ())[:6]]
    return normalize_text(" ".join([cat.name, *cat.labels, *cat.strong_keywords, *cat.strong_keywords,
                                    *cat.keywords, *sig_terms]))


def _nearest_neighbours(config: ClassifierConfig, issues: Sequence[dict[str, Any]],
                        results: Sequence[Classification | None], todo: list[int]) -> dict[int, Classification]:
    seeds = [n for n, r in enumerate(results) if r is not None and r.confidence in (MANUAL, HIGH, MEDIUM)]
    if len(seeds) < 3:
        seeds = [n for n, r in enumerate(results) if r is not None]
    docs = [issue_document(i, config.vocabulary) for i in issues]
    protos = [_category_document(c, config.concepts) for c in config.categories]
    query = [docs[n] for n in todo]
    if not any(q.strip() for q in query):
        return {}
    seed_docs = [docs[n] for n in seeds] + protos
    seed_cats = [results[n].category for n in seeds] + config.names  # type: ignore[union-attr]
    seed_names = [f"#{issues[n].get('iid', '?')} '{str(issues[n].get('title') or '')[:40]}'" for n in seeds] + [
        f"category '{c}' keywords" for c in config.names]
    seed_weight = [1.0] * len(seeds) + [0.6] * len(protos)  # real issues count more than keyword lists

    sims = _similarity_matrix(query, seed_docs)
    out: dict[int, Classification] = {}
    k = max(1, config.similarity_neighbours)
    for qi, n in enumerate(todo):
        row = sims[qi]
        order = sorted(range(len(row)), key=lambda j: -row[j])[:k]
        votes: dict[str, float] = defaultdict(float)
        for j in order:
            if row[j] >= MIN_SIMILARITY:
                votes[seed_cats[j]] += row[j] * seed_weight[j]
        if not votes:
            continue
        cat = max(votes, key=lambda c: (votes[c], -config.names.index(c) if c in config.names else 0))
        best_j = next(j for j in order if seed_cats[j] == cat and row[j] >= MIN_SIMILARITY)
        sim = float(row[best_j])
        share = votes[cat] / sum(votes.values())
        pct = int(round(min(60.0, 100 * sim * (0.5 + 0.5 * share))))
        level = MEDIUM if pct >= config.medium_threshold else LOW
        out[n] = Classification(
            cat, level, f"no rule matched; most similar to {seed_names[best_j]} (similarity {sim:.2f})",
            SOURCE_SIMILARITY, round(100 * sim, 1), pct,
        )
    return out


def _similarity_matrix(query: list[str], seeds: list[str]) -> list[list[float]]:
    """Cosine similarity of TF-IDF vectors (words 1-2 + character 3-5 grams, robust to typos)."""
    try:
        from scipy.sparse import hstack
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity
    except ImportError:  # scikit-learn missing: plain word overlap (Jaccard)
        q_tok = [set(content_tokens(q)) for q in query]
        s_tok = [set(content_tokens(s)) for s in seeds]
        return [[len(a & b) / len(a | b) if a and b else 0.0 for b in s_tok] for a in q_tok]

    corpus = seeds + query
    word = TfidfVectorizer(analyzer="word", ngram_range=(1, 2), sublinear_tf=True,
                           token_pattern=r"(?u)\b[a-z][a-z0-9]+\b", stop_words=sorted(STOPWORDS))
    char = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)
    try:
        w = word.fit_transform(corpus)
    except ValueError:  # empty vocabulary
        w = None
    c = char.fit_transform(corpus)
    matrix = hstack([w * 0.65, c * 0.35]).tocsr() if w is not None else c
    s, q = matrix[: len(seeds)], matrix[len(seeds):]
    return cosine_similarity(q, s).tolist()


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

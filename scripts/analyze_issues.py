"""Analyse the real content of the GitLab issues and check the classification.

Runs 100 % locally: issues are read from GitLab with your token (or the demo
data) and nothing is sent to any other service.

    python scripts/analyze_issues.py                 # report in reports/
    python scripts/analyze_issues.py --clusters 20   # force the number of topic groups
    python scripts/analyze_issues.py --seed 3        # another random sample of 30 issues

Produces, in ``reports/`` (git-ignored, it contains issue titles):

* ``analyse_issues_<date>.md``        the report (open it in VS Code: Ctrl+Shift+V)
* ``issues_classees_<date>.csv``      every issue with its category, confidence and reason (Excel)

Report sections:
 1. overview          2. GitLab labels (incl. scoped type:: / team:: ...)
 3. issue-template sections          4. frequent words and expressions (FR / EN, 1-3 words)
 5. acronyms / tool names            6. topics found by the rules (tools, actions, request types)
 7. automatic topic clusters (TF-IDF + KMeans) with 10 real titles each
 8. taxonomy applied: issues per category, confidence, 10 examples
 9. before / after        10. 30 random issues        11. low-confidence issues to check
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from sparrow_dashboard.classifier import (  # noqa: E402
    LOW, STOPWORDS, ClassifierConfig, discover_patterns, normalize_text, split_description, strip_accents,
    template_headings, title_template,
)
from sparrow_dashboard.comparison import before_after, legacy_categories, random_sample  # noqa: E402
from sparrow_dashboard.config import PROJECT_ROOT, ConfigError, load_settings  # noqa: E402
from sparrow_dashboard.gitlab_client import GitLabClient, GitLabError  # noqa: E402
from sparrow_dashboard.processing import build_issues_frame  # noqa: E402

REPORTS = PROJECT_ROOT / "reports"

# Extra stop words for the frequency analysis (on top of the classifier's list).
EXTRA_STOPWORDS = set("""
    also any all each other some such than too very same own few more most both just now get got need needs
    needed want would like using use used via new ok okay hi team request requests issue issues ticket demo
    un une des les la le du de au aux ce ces cette se sa son ses lui leur on y a est ete etre avoir fait faire
    peut peux pouvez doit dois devons il elle ils elles nous vous je tu me moi te toi notre nos votre vos
    afin ainsi alors apres avant aussi car comme donc encore entre lors meme sans sous tous tout toute toutes
    deja depuis pendant puis quand si sur vers chez ici bonjour merci cordialement svp stp urgent
    demande besoin faut veuillez pourriez pourrais possible
""".split())
STOP = STOPWORDS | EXTRA_STOPWORDS
FR_MARKERS = set("""le la les des du une est pour dans sur avec pas que qui ne merci bonjour sont au aux ce
    erreur acces donnees demande creation ajouter ajout nouvel nouvelle comment impossible probleme fichier
    projet utilisateur droits mot passe besoin suivi plus lors depuis""".split())
EN_MARKERS = set("""the to of and is for on with not please can could this that are be from error access data
    request new create add how cannot failed user users file project issue when does unable missing""".split())
_FR_ACCENTS = re.compile(r"[éèêàùçôî]")
_WORD = re.compile(r"[a-z][a-z0-9]+")
_ACRONYM = re.compile(r"\b[A-Z][A-Z0-9]{1,7}\b")


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def md_escape(text: object) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def md_table(rows: list[list[object]], headers: list[str]) -> str:
    if not rows:
        return "_(aucun)_\n"
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(md_escape(c) for c in r) + " |" for r in rows]
    return "\n".join(out) + "\n"


def language(text: str) -> str:
    words = set(_WORD.findall(strip_accents(text.lower())))
    fr = len(words & FR_MARKERS) + (1 if _FR_ACCENTS.search(text.lower()) else 0)
    en = len(words & EN_MARKERS)
    return "FR" if fr > en else "EN" if en > fr else "?"


def words_of(text: str) -> list[str]:
    return [w for w in _WORD.findall(normalize_text(text)) if w not in STOP and len(w) > 1]


def ngrams(tokens: list[str], n: int) -> list[str]:
    return [" ".join(tokens[i:i + n]) for i in range(len(tokens) - n + 1)]


def top_ngrams(texts: list[str], n: int, limit: int) -> list[tuple[str, int]]:
    """Expressions counted once per issue (document frequency)."""
    counts: Counter[str] = Counter()
    for text in texts:
        counts.update(set(ngrams(words_of(text), n)))
    return [(g, c) for g, c in counts.most_common(limit) if c >= 2]


def examples(df: pd.DataFrame, n: int = 10) -> str:
    return "<br>".join(f"#{r.iid} {md_escape(r.title)[:90]}" for r in df.head(n).itertuples())


# --------------------------------------------------------------------------- #
# sections
# --------------------------------------------------------------------------- #
def section_overview(df: pd.DataFrame, project: str) -> str:
    n = len(df)
    has_desc = (df["description"].str.strip() != "").sum()
    has_tpl = df["description"].map(lambda d: bool(template_headings(d))).sum()
    has_lbl = (df["labels"].str.len() > 0).sum()
    langs = df["lang"].value_counts()
    return (
        f"## 1. Vue d'ensemble\n\n"
        f"- Projet : **{md_escape(project)}**\n"
        f"- Issues analysées : **{n}** (ouvertes : {(df['state'] == 'opened').sum()}, "
        f"fermées : {(df['state'] == 'closed').sum()})\n"
        f"- Période : {df['created_at'].min():%d/%m/%Y} → {df['created_at'].max():%d/%m/%Y}\n"
        f"- Avec au moins un label : {has_lbl} ({has_lbl / n:.0%})\n"
        f"- Avec une description : {has_desc} ({has_desc / n:.0%}) · "
        f"avec des sections de modèle (titres `##`, `**Champ :**`) : {has_tpl} ({has_tpl / n:.0%})\n"
        f"- Langue détectée : français {langs.get('FR', 0)}, anglais {langs.get('EN', 0)}, "
        f"indéterminée {langs.get('?', 0)}\n\n"
    )


def section_labels(df: pd.DataFrame, config: ClassifierConfig) -> str:
    counts = Counter(lbl for lbls in df["labels"] for lbl in lbls)
    out = ["## 2. Labels GitLab\n"]
    if not counts:
        return "## 2. Labels GitLab\n\nAucune issue n'a de label : la classification repose sur le texte.\n\n"
    rows = [[lbl, c, "oui" if config.is_mapped_label(lbl) else "**non**"] for lbl, c in counts.most_common()]
    out.append(md_table(rows, ["Label", "Issues", "Relié à une catégorie ?"]))
    scoped: dict[str, Counter[str]] = defaultdict(Counter)
    for lbl, c in counts.items():
        if "::" in lbl:
            prefix, _, value = lbl.partition("::")
            scoped[prefix][value] += c
    if scoped:
        out.append("\n**Labels à portée (`prefixe::valeur`)** — si un préfixe décrit le type de demande, "
                   "il peut servir directement de catégorie :\n")
        out.append(md_table([[p, ", ".join(f"{v} ({c})" for v, c in vals.most_common())]
                             for p, vals in scoped.items()], ["Préfixe", "Valeurs (issues)"]))
    return "\n".join(out) + "\n"


def section_templates(df: pd.DataFrame) -> str:
    counts: Counter[str] = Counter()
    for d in df["description"]:
        counts.update({h.strip(" :").lower() for h in template_headings(d)})
    rows = [[h, c] for h, c in counts.most_common(40) if c >= 2]
    return ("## 3. Sections des modèles d'issue (dans les descriptions)\n\n"
            "Titres `##`, champs `**Champ :**` et cases cochées reviennent quand un modèle d'issue est utilisé ; "
            "ils sont lus par le classifieur (poids 2).\n\n" + md_table(rows, ["Section", "Issues"]) + "\n")


def section_keywords(df: pd.DataFrame) -> str:
    out = ["## 4. Mots-clés et expressions les plus fréquents\n",
           "Comptés une fois par issue, après suppression des mots vides, des noms propres, e-mails, numéros et "
           "dates. Titres et descriptions séparés.\n"]
    for lang, label in (("FR", "français"), ("EN", "anglais")):
        sub = df[df["lang"] == lang]
        if lang == "FR":  # undetermined (very short) titles are shown with the French ones
            sub = pd.concat([sub, df[df["lang"] == "?"]])
        extra = " (+ titres trop courts pour détecter la langue)" if lang == "FR" else ""
        out.append(f"\n### Issues en {label} : {len(sub)}{extra}\n")
        if sub.empty:
            out.append("_(aucune)_\n")
            continue
        for field_, name in (("title_shape", "titres"), ("free_text", "descriptions")):
            rows = []
            tops = [top_ngrams(sub[field_].tolist(), n, 30) for n in (1, 2, 3)]
            for i in range(30):
                rows.append([f"{g} ({c})" if i < len(t) else "" for t in tops for g, c in ([t[i]] if i < len(t) else [("", 0)])])
            rows = [r for r in rows if any(r)]
            out.append(f"\n**Dans les {name}**\n\n" + md_table(rows, ["1 mot", "2 mots", "3 mots"]))
    return "\n".join(out) + "\n"


def section_acronyms(df: pd.DataFrame, config: ClassifierConfig) -> str:
    counts: Counter[str] = Counter()
    ex: dict[str, str] = {}
    for r in df.itertuples():
        found = set(_ACRONYM.findall(f"{r.title} {r.description[:1500]}"))
        for a in found:
            if any(ch.isdigit() for ch in a) and sum(ch.isdigit() for ch in a) > 1:
                continue
            counts[a] += 1
            ex.setdefault(a, r.title)
    rows = [[a, c, "oui" if a.lower() in config.vocabulary else "**non**", ex[a][:80]]
            for a, c in counts.most_common(50) if c >= 2]
    return ("## 5. Acronymes et noms d'outils\n\nMots en MAJUSCULES : souvent des outils ou des équipes. "
            "« Connu = non » : le mot n'apparaît dans aucune règle — à ajouter si c'est un outil.\n\n"
            + md_table(rows, ["Mot", "Issues", "Connu des règles ?", "Exemple de titre"]) + "\n")


def section_topics(df: pd.DataFrame, config: ClassifierConfig) -> str:
    out = ["## 6. Regroupements par sujet (vocabulaire des règles)\n",
           "Combien d'issues mentionnent chaque outil / action / type de demande, quelle que soit la catégorie "
           "finale (une issue peut apparaître dans plusieurs lignes).\n"]
    rows = []
    texts = (df["title"] + " " + df["template_text"] + " " + df["labels_text"]).map(normalize_text)
    for concept, rx in config._concept_re.items():  # noqa: SLF001 - reporting only
        hit = texts.map(lambda t: bool(rx.search(t)))
        if hit.any():
            rows.append(["action / type", concept, int(hit.sum()), examples(df[hit], 3)])
    for cat, rx in zip(config.categories, config._strong_re):  # noqa: SLF001
        if rx is None:
            continue
        hit = texts.map(lambda t: bool(rx.search(t)))
        rows.append(["outil / composant", cat.name, int(hit.sum()), examples(df[hit], 3) if hit.any() else "—"])
    rows.sort(key=lambda r: (r[0], -r[2]))
    out.append(md_table(rows, ["Groupe", "Sujet", "Issues", "Exemples"]))
    return "\n".join(out) + "\n"


def section_clusters(df: pd.DataFrame, k: int | None) -> str:
    try:
        from sklearn.cluster import KMeans
        from sklearn.feature_extraction.text import TfidfVectorizer
    except ImportError:
        return "## 7. Groupes automatiques\n\n_scikit-learn n'est pas installé : `pip install scikit-learn`._\n\n"
    docs = (df["title_shape"] + " " + df["title_shape"] + " " + df["template_text"]).map(normalize_text)
    mask = docs.str.split().str.len() > 0
    if mask.sum() < 6:
        return "## 7. Groupes automatiques\n\n_Trop peu d'issues avec du texte._\n\n"
    vec = TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True, stop_words=sorted(STOP),
                          token_pattern=r"(?u)\b[a-z][a-z0-9]+\b")
    try:
        X = vec.fit_transform(docs[mask])
    except ValueError:
        return "## 7. Groupes automatiques\n\n_Vocabulaire trop pauvre pour grouper._\n\n"
    n = X.shape[0]
    k = k or max(4, min(30, round((n / 2) ** 0.5)))
    k = min(k, n)
    km = KMeans(n_clusters=k, n_init=10, random_state=0).fit(X)
    terms = vec.get_feature_names_out()
    sub = df[mask].assign(cluster=km.labels_)
    out = [f"## 7. Groupes automatiques de sujets (TF-IDF + KMeans, {k} groupes)\n",
           "Regroupe les issues dont les titres se ressemblent, sans utiliser les règles : c'est ce qui permet de "
           "repérer des sujets qui n'ont pas encore de catégorie. Pour chaque groupe : les mots qui le "
           "caractérisent, la catégorie actuellement attribuée et 10 titres réels.\n"]
    for c in sorted(range(k), key=lambda c: -(sub["cluster"] == c).sum()):
        grp = sub[sub["cluster"] == c]
        if grp.empty:
            continue
        top = [terms[i] for i in km.cluster_centers_[c].argsort()[::-1][:6]]
        cats = ", ".join(f"{name} ({cnt})" for name, cnt in grp["category"].value_counts().head(4).items())
        out.append(f"\n### Groupe {c + 1} — {len(grp)} issues — mots : *{', '.join(top)}*\n\n"
                   f"Catégories actuelles : {cats}\n\n"
                   + "\n".join(f"- #{r.iid} {md_escape(r.title)[:110]}" for r in grp.head(10).itertuples()) + "\n")
    return "\n".join(out) + "\n"


def section_taxonomy(df: pd.DataFrame, config: ClassifierConfig) -> str:
    n = len(df)
    out = ["## 8. Taxonomie appliquée (`config/categories.toml`)\n",
           "Chaque issue a exactement une catégorie. Une catégorie à 0 issue peut être supprimée ; un groupe de "
           "la section 7 sans catégorie adaptée mérite une nouvelle catégorie.\n"]
    rows = []
    for name in config.ordered_names(set(df["category"]) | set(config.names)):
        grp = df[df["category"] == name]
        conf = grp["category_confidence"].value_counts()
        desc = next((c.description for c in config.categories if c.name == name), "(créée par un label)")
        rows.append([name, len(grp), f"{len(grp) / n:.1%}",
                     " · ".join(f"{lvl} {conf.get(lvl, 0)}" for lvl in ("Manual", "High", "Medium", "Low")
                                if conf.get(lvl, 0)) or "—", desc])
    out.append(md_table(rows, ["Catégorie", "Issues", "Part", "Confiance", "Définition"]))
    for name in config.ordered_names(set(df["category"])):
        grp = df[df["category"] == name].sort_values("category_confidence_pct", ascending=False)
        out.append(f"\n### {name} — {len(grp)} issues\n\n"
                   + "\n".join(f"- #{r.iid} {md_escape(r.title)[:100]}  ·  _{md_escape(r.category_reason)[:110]}_"
                               for r in grp.head(10).itertuples()) + "\n")
    return "\n".join(out) + "\n"


def section_before_after(before: list[str] | None, df: pd.DataFrame, config: ClassifierConfig) -> str:
    table = before_after(before, df["category"], config.ordered_names(set(df["category"])))
    rows = [[r.Category, r._2, r.After, f"{r.Change:+d}", f"{r._5:.1%}"] for r in table.itertuples()]
    note = "" if before is not None else "\n_Moteur v1 supprimé : colonne AVANT vide._\n"
    return ("## 9. Répartition AVANT / APRÈS\n\nAVANT = moteur v1 (labels + quelques motifs de titre, avec "
            "« Others »). APRÈS = moteur actuel.\n" + note + "\n"
            + md_table(rows, ["Catégorie", "Avant", "Après", "Écart", "Part après"]) + "\n")


def section_sample(df: pd.DataFrame, seed: int) -> str:
    smp = random_sample(df, 30, seed)
    rows = [[f"#{r.iid}", r.title[:90], r.category, f"{r.category_confidence} {r.category_confidence_pct}%",
             r.category_reason[:140]] for r in smp.itertuples()]
    return (f"## 10. 30 issues tirées au hasard (graine {seed})\n\nPour contrôler la qualité à l'œil. Autre tirage : "
            f"`--seed {seed + 1}`.\n\n" + md_table(rows, ["Issue", "Titre", "Catégorie", "Confiance", "Raison"]) + "\n")


def section_low(df: pd.DataFrame, config: ClassifierConfig) -> str:
    low = df[df["category_confidence"] == LOW].sort_values("category_confidence_pct")
    rows = [[f"#{r.iid}", r.title[:90], r.category, f"{r.category_confidence_pct}%", r.category_reason[:140]]
            for r in low.head(80).itertuples()]
    pats = discover_patterns(low["title"].tolist(), low["category"].tolist(), min_size=2,
                             vocabulary=config.vocabulary)
    prow = [[p.key, p.count, ", ".join(f"{k} ({v})" for k, v in p.categories.items()), " / ".join(p.examples[:3])]
            for p in pats[:25]]
    return (f"## 11. Issues à confiance faible ({len(low)}, soit {len(low) / max(len(df), 1):.0%})\n\n"
            "À vérifier. Pour corriger une issue : `config/overrides.toml` (`<iid> = \"Catégorie\"`) ou le label "
            "GitLab `category::<nom>`. Pour corriger un groupe : ajouter un mot-clé dans `categories.toml`.\n\n"
            + md_table(rows, ["Issue", "Titre", "Catégorie", "Score", "Raison"])
            + "\n**Motifs de titre récurrents parmi elles**\n\n"
            + md_table(prow, ["Mots-clés", "Issues", "Catégories actuelles", "Exemples"]) + "\n")


# --------------------------------------------------------------------------- #
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--clusters", type=int, default=None, help="number of automatic topic groups")
    parser.add_argument("--seed", type=int, default=0, help="random sample seed")
    parser.add_argument("--out", type=Path, default=REPORTS, help="output folder (default: reports/)")
    args = parser.parse_args()

    try:
        settings = load_settings()
        if settings.demo_mode:
            from sparrow_dashboard.demo import demo_snapshot

            print("Demo mode (SPARROW_DEMO_MODE=true): analysing synthetic issues.")
            snapshot = demo_snapshot()
        else:
            print(f"Fetching issues from {settings.gitlab_url} / {settings.project_ref} ...")
            snapshot = GitLabClient(settings).fetch_snapshot(
                on_page=lambda page, total: print(f"  page {page}/{total or '?'}", end="\r"))
            print()
        config = ClassifierConfig.from_file(settings.categories_file)
    except (ConfigError, GitLabError) as exc:
        print(f"ERROR: {getattr(exc, 'user_message', exc)}")
        return 1
    except ValueError as exc:
        print(f"ERROR in the rules files: {exc}")
        return 1

    df = build_issues_frame(snapshot.issues, config, settings.timezone)
    if df.empty:
        print("No issue to analyse.")
        return 0
    parts = df["description"].map(split_description)
    df["template_text"] = parts.str[0]
    df["free_text"] = parts.str[1].str[:1500]
    df["title_shape"] = df["title"].map(lambda t: title_template(t, config.vocabulary))
    df["lang"] = (df["title"] + " " + df["free_text"]).map(language)
    before = legacy_categories(snapshot.issues)
    project = snapshot.project.get("name_with_namespace") or snapshot.project.get("name") or settings.project_ref

    report = "".join([
        f"# Analyse des issues GitLab — {md_escape(project)}\n\n"
        f"_Généré le {datetime.now():%d/%m/%Y %H:%M} par `scripts/analyze_issues.py`, entièrement en local._\n\n",
        section_overview(df, project), section_labels(df, config), section_templates(df),
        section_keywords(df), section_acronyms(df, config), section_topics(df, config),
        section_clusters(df, args.clusters), section_taxonomy(df, config),
        section_before_after(before, df, config), section_sample(df, args.seed), section_low(df, config),
    ])

    args.out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    md_path = args.out / f"analyse_issues_{stamp}.md"
    csv_path = args.out / f"issues_classees_{stamp}.csv"
    md_path.write_text(report, encoding="utf-8")
    df[["iid", "title", "labels_text", "state", "category", "category_confidence", "category_confidence_pct",
        "category_reason", "category_source", "web_url"]].to_csv(csv_path, index=False, encoding="utf-8-sig", sep=";")

    print(f"\n{len(df)} issues · {df['category'].nunique()} categories in use · "
          f"low confidence: {(df['category_confidence'] == LOW).sum()}")
    print(df["category"].value_counts().to_string())
    print(f"\nReport: {md_path}\nCSV:    {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

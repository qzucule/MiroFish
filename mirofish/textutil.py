"""Utilitários de texto: normalização, tokenização, BM25, segmentação e JSON."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

STOPWORDS = set(
    """
    a à às ao aos as o os um uma uns umas de do da dos das dum duma em no na nos nas num numa
    por pelo pela pelos pelas para pra com sem sob sobre entre até após ante desde contra
    e ou mas nem que se como quando onde porque pois porém contudo todavia logo assim também
    já ainda não sim muito muita muitos muitas pouco pouca mais menos tão tanto tanta
    é são foi foram ser estar está estão estava estavam era eram será serão seja sejam tem têm
    ter tinha tinham há houve haver isso isto aquilo esse essa esses essas este esta estes estas
    aquele aquela aqueles aquelas ele ela eles elas eu tu nós vós você vocês lhe lhes me te nos
    seu sua seus suas meu minha meus minhas nosso nossa nossos nossas qual quais quem cujo cuja
    the a an of to in on for with by from at as is are was were be been being it its this that
    these those and or but not no yes if then than so such can could would should will may might
    do does did have has had they them their there here what which who whom whose how why when
    where all any each other some more most our we you your he she his her him i me my
    del la las los el en y un una por para con
    """.split()
)

_WORD_RE = re.compile(r"[a-z0-9]+")


def strip_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)
    )


def normalize(text: str) -> str:
    text = strip_accents(str(text or "")).casefold()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def norm_name(name: str) -> str:
    """Chave canónica para fundir entidades (sem acentos, artigos, pontuação)."""
    n = normalize(name)
    n = re.sub(r"^(o|a|os|as|the|el|la|le|les)\s+", "", n)
    return n


def tokenize(text: str, keep_stopwords: bool = False) -> List[str]:
    toks = _WORD_RE.findall(normalize(text))
    if keep_stopwords:
        return toks
    return [t for t in toks if len(t) > 1 and t not in STOPWORDS]


_SURFACE_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def keywords(texts: Iterable[str], top: int = 10, min_len: int = 4) -> List[str]:
    """Palavras mais frequentes (sem palavras vazias), devolvidas na forma original
    mais comum — com acentos (ex.: 'preço', não 'preco')."""
    counter: Counter = Counter()
    surfaces: Dict[str, Counter] = {}
    for t in texts:
        for raw in _SURFACE_RE.findall(str(t or "")):
            low = raw.lower()
            key = normalize(low)
            if len(key) < min_len or key in STOPWORDS:
                continue
            counter[key] += 1
            surfaces.setdefault(key, Counter())[raw] += 1
    out = []
    for k, n in counter.most_common(top):
        forms = surfaces[k]
        capitalised = sum(c for f, c in forms.items() if f[:1].isupper())
        best = forms.most_common(1)[0][0]
        out.append(best if capitalised >= 0.6 * n else best.lower())
    return out


def clamp(value: Any, lo: float, hi: float, default: float = 0.0) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(v):
        return default
    return max(lo, min(hi, v))


def truncate(text: str, limit: int) -> str:
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",.;:") + "…"


def slugify(text: str, max_len: int = 20) -> str:
    s = normalize(text).replace(" ", "_")
    s = re.sub(r"_+", "_", s).strip("_")
    return (s or "agente")[:max_len]


def pascal_case(name: str) -> str:
    parts = re.split(r"[^A-Za-z0-9]+", strip_accents(str(name or "")))
    words: List[str] = []
    for part in parts:
        words.extend(re.sub(r"([a-z])([A-Z])", r"\1_\2", part).split("_"))
    out = "".join(w[:1].upper() + w[1:] for w in words if w)
    return out or "Entity"


def upper_snake(name: str) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", strip_accents(str(name or "")).strip())
    s = re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_").upper()
    if not s:
        return "RELATED_TO"
    if s[0].isdigit():
        s = "REL_" + s
    return s


# ---------------------------------------------------------------------------
# Segmentação
# ---------------------------------------------------------------------------

_SENT_SPLIT = re.compile(r"(?<=[\.\!\?…;])\s+(?=[A-ZÀ-Ý0-9\"“«(])")


def split_sentences(text: str) -> List[str]:
    parts = []
    for para in re.split(r"\n\s*\n|\n", text or ""):
        para = para.strip()
        if not para:
            continue
        parts.extend(s.strip() for s in _SENT_SPLIT.split(para) if s.strip())
    return parts


def chunk_text(text: str, size: int = 1800, overlap: int = 150) -> List[str]:
    """Agrupa parágrafos/frases em blocos de ~``size`` caracteres com sobreposição."""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]
    units: List[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if len(para) <= size:
            units.append(para)
        else:
            sentences = split_sentences(para)
            for s in sentences:
                while len(s) > size:
                    units.append(s[:size])
                    s = s[size:]
                if s:
                    units.append(s)
    chunks: List[str] = []
    current = ""
    for unit in units:
        candidate = (current + "\n\n" + unit) if current else unit
        if len(candidate) <= size:
            current = candidate
            continue
        if current:
            chunks.append(current)
            tail = current[-overlap:] if overlap else ""
            if tail and " " in tail:
                tail = tail.split(" ", 1)[1]
            current = (tail + "\n\n" + unit) if tail else unit
            if len(current) > size:
                current = unit
        else:
            current = unit
    if current:
        chunks.append(current)
    return chunks


# ---------------------------------------------------------------------------
# BM25
# ---------------------------------------------------------------------------


class BM25:
    def __init__(self, docs: Sequence[Tuple[Any, str]], k1: float = 1.4, b: float = 0.75):
        self.ids = [d[0] for d in docs]
        self.texts = [d[1] for d in docs]
        self.tokens = [tokenize(t) for t in self.texts]
        self.k1, self.b = k1, b
        self.N = len(docs)
        self.avgdl = (sum(len(t) for t in self.tokens) / self.N) if self.N else 0.0
        df: Counter = Counter()
        for toks in self.tokens:
            df.update(set(toks))
        self.idf = {
            term: math.log(1 + (self.N - n + 0.5) / (n + 0.5)) for term, n in df.items()
        }
        self.tf = [Counter(t) for t in self.tokens]

    def scores(self, query: str) -> List[float]:
        q = tokenize(query)
        out = []
        for i, tf in enumerate(self.tf):
            dl = len(self.tokens[i]) or 1
            s = 0.0
            for term in q:
                f = tf.get(term)
                if not f:
                    continue
                idf = self.idf.get(term, 0.0)
                s += idf * (f * (self.k1 + 1)) / (f + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1)))
            out.append(s)
        return out

    def search(self, query: str, k: int = 10, min_score: float = 0.0) -> List[Tuple[Any, float, str]]:
        if not self.N:
            return []
        scored = sorted(
            ((s, i) for i, s in enumerate(self.scores(query)) if s > min_score),
            key=lambda x: -x[0],
        )
        return [(self.ids[i], s, self.texts[i]) for s, i in scored[:k]]


def overlap_score(a: Iterable[str], b: Iterable[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / math.sqrt(len(sa) * len(sb))


# ---------------------------------------------------------------------------
# JSON robusto
# ---------------------------------------------------------------------------

_THINK_RE = re.compile(r"<think>.*?</think>", re.S | re.I)


def strip_thinking(text: str) -> str:
    text = _THINK_RE.sub("", text or "")
    if "<think>" in text and "</think>" not in text:
        text = text.split("<think>", 1)[0]
    return text.strip()


def _balanced_slice(text: str, start: int) -> Optional[str]:
    opener = text[start]
    closer = "}" if opener == "{" else "]"
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def _repair(candidate: str) -> str:
    s = candidate
    s = s.replace("“", '"').replace("”", '"').replace("„", '"')
    s = re.sub(r",\s*([}\]])", r"\1", s)
    # fecha estruturas truncadas
    stack: List[str] = []
    in_str = False
    esc = False
    for ch in s:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack:
            stack.pop()
    if in_str:
        s += '"'
    s = re.sub(r",\s*$", "", s.rstrip())
    s += "".join(reversed(stack))
    s = re.sub(r",\s*([}\]])", r"\1", s)
    return s


def extract_json(text: str) -> Any:
    """Extrai o primeiro objecto/array JSON de uma resposta de LLM (com reparação)."""
    raw = strip_thinking(text)
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, re.S | re.I)
    candidates = []
    if fence:
        candidates.append(fence.group(1).strip())
    candidates.append(raw)
    for cand in candidates:
        try:
            return json.loads(cand)
        except (json.JSONDecodeError, TypeError):
            pass
        firsts = sorted((p, o) for o in ("{", "[") if (p := cand.find(o)) != -1)
        for _, opener in firsts:
            pos = cand.find(opener)
            while pos != -1:
                piece = _balanced_slice(cand, pos)
                if piece is None:
                    try:
                        return json.loads(_repair(cand[pos:]))
                    except json.JSONDecodeError:
                        break
                try:
                    return json.loads(piece)
                except json.JSONDecodeError:
                    try:
                        return json.loads(_repair(piece))
                    except json.JSONDecodeError:
                        pos = cand.find(opener, pos + 1)
                        continue
    raise ValueError("Resposta sem JSON válido")


def as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, (tuple, set)):
        return list(value)
    if isinstance(value, str):
        parts = [p.strip() for p in re.split(r"[,;\n]", value) if p.strip()]
        return parts
    return [value]


def as_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        return ", ".join(as_str(v) for v in value if v is not None)
    if isinstance(value, dict):
        return "; ".join(f"{k}: {as_str(v)}" for k, v in value.items())
    return str(value)


def first_key(data: Dict[str, Any], *keys: str, default: Any = None) -> Any:
    for k in keys:
        if isinstance(data, dict) and k in data and data[k] not in (None, ""):
            return data[k]
    return default

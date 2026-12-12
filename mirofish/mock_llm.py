"""Motor determinístico de demonstração (sem LLM).

Permite correr o fluxo completo offline e sem custos: extrai entidades por
heurísticas, gera personas e conteúdos a partir de modelos de frase e usa
os números reais calculados pela simulação no relatório. Não pretende
substituir um LLM — serve para demonstrar, testar e validar a instalação.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter
from typing import Any, Dict, List

from .textutil import keywords, norm_name, slugify, split_sentences, truncate


def _rng(*parts: Any) -> random.Random:
    seed = hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()
    return random.Random(int(seed[:16], 16))


def _pt(lang: str) -> bool:
    return lang.startswith("pt")


TYPE_CUES = {
    "GovernmentAgency": ["governo", "ministerio", "ministry", "government", "autoridade", "regulador", "regulator",
                          "instituto nacional", "municipio", "conselho municipal", "agencia", "agency", "tribunal", "parlamento"],
    "Company": ["empresa", "companhia", "company", "lda", "s.a", " sa", "operadora", "banco", "grupo", "telecom",
                "corp", "inc", "limitada", "distribuidora", "tv"],
    "MediaOutlet": ["jornal", "radio", "televisao", "noticias", "news", "media", "diario", "semanario", "portal",
                    "gazeta", "tribuna", "canal", "magazine"],
    "ConsumerGroup": ["associacao", "consumidores", "sindicato", "union", "association", "movimento", "ordem", "federacao",
                      "forum", "coligacao", "plataforma", "rede"],
    "Expert": ["professor", "prof", "economista", "analista", "investigador", "especialista", "analyst",
               "economist", "researcher", "dr", "doutor", "consultor"],
    "PublicFigure": ["ministro", "ministra", "presidente", "director", "directora", "ceo", "deputado", "deputada", "minister",
                     "president", "porta voz", "governador", "secretario", "administrador", "administradora"],
    "University": ["universidade", "university", "faculdade", "escola superior", "instituto superior"],
}

ORG_TYPES = {"GovernmentAgency", "Company", "MediaOutlet", "ConsumerGroup", "University", "Organization"}

STOP_CAPS = set(
    """o a os as um uma em no na para por com de do da se ao segundo segunda este esta estes estas esse essa
    isto como mas e ou quando onde ja nao sim ha foi sao the a an in on of for with this that these if when but and
    janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro
    january february march april may june july august september october november december
    segunda terca quarta quinta sexta sabado domingo monday tuesday wednesday thursday friday saturday sunday
    entretanto alem apesar contudo porem todavia assim tambem ainda depois antes durante desde ate entre sobre
    fonte nota resumo contexto anexo tabela figura cenario objectivo objetivo""".split()
)

NAME_RE = re.compile(
    r"\b(?:[A-ZÀ-Ý][\wÀ-ÿ'’\.-]*|[A-Z]{2,6})(?:\s+(?:(?:de|da|do|das|dos|e|of|and|para|para\s+a)\s+)?(?:[A-ZÀ-Ý][\wÀ-ÿ'’\.-]*|[A-Z]{2,6}))*"
)


class MockLLM:
    def __init__(self, language: str = "pt-PT"):
        self.lang = language

    # ------------------------------------------------------------------
    def chat(self, messages: List[Dict[str, str]], purpose: str, hints: Dict[str, Any], json_mode: bool = False) -> str:
        handler = getattr(self, f"_{purpose}", None)
        if handler is None:
            if json_mode:
                return json.dumps({"ok": True, "msg": "demo"}, ensure_ascii=False)
            return "Modo de demonstração activo." if _pt(self.lang) else "Demo mode active."
        out = handler(hints or {}, messages)
        if isinstance(out, (dict, list)):
            return json.dumps(out, ensure_ascii=False)
        return out

    def _test(self, h, m):
        return {"ok": True, "msg": "pronto"}

    # ------------------------------------------------------------------ ontologia
    def _ontology(self, h, m):
        text = norm_name(h.get("text", ""))
        pt = _pt(self.lang)
        scored = []
        for t, cues in TYPE_CUES.items():
            score = sum(text.count(norm_name(c)) for c in cues)
            if score:
                scored.append((score, t))
        scored.sort(reverse=True)
        chosen = [t for _, t in scored[:8]]
        desc_pt = {
            "GovernmentAgency": "Órgão do Estado, regulador ou autoridade pública",
            "Company": "Empresa ou operador comercial",
            "MediaOutlet": "Órgão de comunicação social",
            "ConsumerGroup": "Associação, sindicato ou grupo organizado de interesse",
            "Expert": "Especialista, académico ou analista",
            "PublicFigure": "Figura pública ou dirigente com visibilidade",
            "University": "Instituição de ensino superior",
            "Person": "Qualquer pessoa individual (tipo genérico)",
            "Organization": "Qualquer organização (tipo genérico)",
        }
        desc_en = {
            "GovernmentAgency": "Government body, regulator or public authority",
            "Company": "Company or commercial operator",
            "MediaOutlet": "Media outlet",
            "ConsumerGroup": "Association, union or organised interest group",
            "Expert": "Expert, academic or analyst",
            "PublicFigure": "Public figure or high-profile leader",
            "University": "Higher-education institution",
            "Person": "Any individual (fallback type)",
            "Organization": "Any organisation (fallback type)",
        }
        desc = desc_pt if pt else desc_en
        types = [{"name": t, "description": desc[t], "examples": []} for t in chosen + ["Person", "Organization"]]
        edges = [
            ("WORKS_FOR", "Trabalha para / representa" if pt else "Works for / represents"),
            ("REGULATES", "Regula ou fiscaliza" if pt else "Regulates or supervises"),
            ("COMPETES_WITH", "Concorre com" if pt else "Competes with"),
            ("CRITICISES", "Critica publicamente" if pt else "Publicly criticises"),
            ("SUPPORTS", "Apoia ou defende" if pt else "Supports or defends"),
            ("REPORTS_ON", "Noticia ou comenta" if pt else "Reports on"),
            ("RELATED_TO", "Relação genérica" if pt else "Generic relation"),
        ]
        req = h.get("requirement", "")
        summary = (
            f"O material descreve um cenário com {len(types)} tipos de actores relevantes. "
            f"A previsão pedida é: «{truncate(req, 160)}». "
            "Ontologia gerada pelo motor de demonstração (heurísticas, sem LLM)."
            if pt
            else f"The material describes a scenario with {len(types)} relevant actor types. "
            f"Requested prediction: “{truncate(req, 160)}”. Ontology produced by the demo engine (heuristics, no LLM)."
        )
        return {
            "entity_types": types,
            "edge_types": [{"name": n, "description": d, "source_targets": []} for n, d in edges],
            "analysis_summary": summary,
        }

    # ------------------------------------------------------------------ extracção
    def _classify(self, name: str, context: str, allowed: List[str]) -> str:
        nn = " " + norm_name(name) + " "
        ctx = norm_name(context)
        best = None
        for t, cues in TYPE_CUES.items():
            if t not in allowed:
                continue
            if any((" " + norm_name(c) + " ") in nn or nn.strip().startswith(norm_name(c)) for c in cues):
                best = t
                break
        if best is None:
            words = name.split()
            if any(self._brandlike(w) for w in words):
                best = "Company" if "Company" in allowed else "Organization"
            elif name.isupper() and len(name) <= 6:
                best = "Organization"
            elif 2 <= len(words) <= 4 and not any(w.isupper() for w in words):
                best = "Person"
                # pessoas com cargo no contexto
                for t in ("PublicFigure", "Expert"):
                    if t in allowed:
                        for cue in TYPE_CUES[t]:
                            if re.search(rf"\b{re.escape(norm_name(cue))}\b[^.]{{0,40}}{re.escape(norm_name(name))}", ctx) or \
                               re.search(rf"{re.escape(norm_name(name))}[^.]{{0,25}}\b{re.escape(norm_name(cue))}\b", ctx):
                                best = t
                                break
                    if best != "Person":
                        break
            else:
                best = "Organization"
        if best not in allowed:
            best = "Organization" if best in ORG_TYPES else "Person"
        return best

    ROLE_PREFIX = re.compile(
        r"^(?:(?:Director|Directora|Presidente|Porta-voz|Ministro|Ministra|Secretário|Secretária|Coordenador|Coordenadora|"
        r"Administrador|Administradora|CEO|Chief|Head|Director-Geral|Directora-Geral|Directora Comercial|Director Comercial)"
        r"(?:[\s-]+[A-Z][\wÀ-ÿ-]*)?\s+(?:da|do|de|dos|das|of)\s+)", re.U)

    @staticmethod
    def _brandlike(word: str) -> bool:
        return bool(re.search(r"[a-zà-ÿ][A-Z]", word)) or any(ch.isdigit() for ch in word)

    def _candidates(self, text: str) -> List[str]:
        found: Counter = Counter()
        lines = [l for l in (text or "").splitlines() if not l.lstrip().startswith(("#", ">"))]
        for sent in split_sentences("\n".join(lines)):
            for mt in NAME_RE.finditer(sent):
                name = mt.group(0).strip(" .,'’-")
                name = re.sub(r"\s+(de|da|do|das|dos|e|of|and)$", "", name)
                name = self.ROLE_PREFIX.sub("", name)
                words = name.split()
                if not words:
                    continue
                # descarta a primeira palavra se for maiúscula só por iniciar a frase
                if mt.start() == 0 and len(words) > 1 and norm_name(words[0]) in STOP_CAPS:
                    name = self.ROLE_PREFIX.sub("", " ".join(words[1:]))
                    words = name.split()
                key = norm_name(name)
                if not key or key in STOP_CAPS or len(key) < 3:
                    continue
                if len(words) == 1 and not (name.isupper() and len(name) >= 2) and not self._brandlike(name):
                    continue  # palavras soltas com maiúscula (lugares, pacotes, títulos) não são actores
                if len(words) > 6:
                    continue
                found[name] += 1
        return [n for n, _ in found.most_common(25)]

    def _extract(self, h, m):
        chunk = h.get("chunk", "")
        allowed = h.get("entity_types") or ["Person", "Organization"]
        edge_types = set(h.get("edge_types") or [])
        names = self._candidates(chunk)
        entities = []
        sentences = split_sentences("\n".join(l for l in chunk.splitlines() if not l.lstrip().startswith(("#", ">"))))
        for name in names:
            ctx = " ".join(s for s in sentences if name in s)
            etype = self._classify(name, ctx, allowed)
            summary = truncate(next((s for s in sentences if name in s), ""), 220)
            entities.append({"name": name, "type": etype, "summary": summary, "attributes": {}})
        rels = []
        neg = re.compile(r"critic|contest|protest|denunc|contra|rejeit|oppos|reject|preocup|acus", re.I)
        posv = re.compile(r"apoi|defend|garant|elogi|support|praise|parceri|acordo|agreement", re.I)
        reg = re.compile(r"\bregul|fiscaliz|supervis", re.I)
        rep = re.compile(r"notici|report|entrevist|publicou|escreveu", re.I)
        comp = re.compile(r"concorr|compet|rival", re.I)
        work = re.compile(r"director|ceo|porta-voz|presidente d|ministr|trabalha|administra|spokes", re.I)
        for s in sentences:
            present = [n for n in names if n in s]
            for i in range(len(present)):
                for j in range(i + 1, len(present)):
                    a, b = present[i], present[j]
                    if a in b or b in a:
                        continue
                    if neg.search(s):
                        t = "CRITICISES"
                    elif reg.search(s):
                        t = "REGULATES"
                    elif rep.search(s):
                        t = "REPORTS_ON"
                    elif comp.search(s):
                        t = "COMPETES_WITH"
                    elif work.search(s):
                        t = "WORKS_FOR"
                    elif posv.search(s):
                        t = "SUPPORTS"
                    else:
                        t = "RELATED_TO"
                    if edge_types and t not in edge_types:
                        t = "RELATED_TO"
                    rels.append({"source": a, "target": b, "type": t, "fact": truncate(s, 260)})
                    if len(rels) >= 30:
                        break
        return {"entities": entities[:25], "relations": rels[:30]}

    # ------------------------------------------------------------------ personas
    def _stance_from(self, text: str, etype: str, rng: random.Random) -> str:
        t = norm_name(text)
        neg = sum(t.count(w) for w in ("critic", "contest", "protest", "contra", "preocup", "denunc", "rejeit", "acus", "oppos", "reject", "concern"))
        pos = sum(t.count(w) for w in ("apoi", "defend", "anunci", "justific", "garant", "investiment", "support", "announce", "defend"))
        if neg > pos and neg:
            return "opposing"
        if pos > neg and pos:
            return "supportive"
        if etype in ("MediaOutlet", "Expert"):
            return "neutral"
        return rng.choice(["neutral", "observer", "opposing", "supportive"])

    def _profile(self, name: str, etype: str, summary: str, facts: List[str], rng: random.Random, crowd: Dict[str, Any] | None = None) -> Dict[str, Any]:
        pt = _pt(self.lang)
        stance = crowd["stance"] if crowd else self._stance_from(summary + " " + " ".join(facts), etype, rng)
        is_org = etype in ORG_TYPES
        influence = {"MediaOutlet": 2.2, "GovernmentAgency": 2.0, "Company": 1.8, "PublicFigure": 1.7,
                     "ConsumerGroup": 1.4, "Expert": 1.2, "University": 1.2, "Organization": 1.2}.get(etype, 0.8)
        activity = {"MediaOutlet": 0.85, "GovernmentAgency": 0.4, "Company": 0.6, "ConsumerGroup": 0.75,
                    "Expert": 0.6, "PublicFigure": 0.5}.get(etype, 0.55 + rng.random() * 0.3)
        bias = {"supportive": 0.4, "opposing": -0.5, "neutral": 0.0, "observer": 0.05}[stance] + rng.uniform(-0.15, 0.15)
        profession = crowd["profession"] if crowd else (
            {"MediaOutlet": "Redacção" if pt else "Newsroom", "GovernmentAgency": "Gabinete de comunicação" if pt else "Press office",
             "Company": "Comunicação corporativa" if pt else "Corporate communications",
             "ConsumerGroup": "Activismo associativo" if pt else "Civic advocacy", "Expert": "Analista" if pt else "Analyst",
             "PublicFigure": "Dirigente" if pt else "Leader", "University": "Academia" if pt else "Academia"}.get(etype, "Cidadão" if pt else "Citizen")
        )
        stance_txt_pt = {"supportive": "vê com bons olhos a mudança e defende-a", "opposing": "opõe-se e critica abertamente",
                         "neutral": "procura equilíbrio e pede mais informação", "observer": "acompanha a discussão sem tomar partido"}
        stance_txt_en = {"supportive": "welcomes the change and defends it", "opposing": "opposes it and is openly critical",
                         "neutral": "seeks balance and asks for more information", "observer": "follows the debate without taking sides"}
        facts_txt = " ".join(truncate(f, 140) for f in facts[:2])
        if pt:
            persona = (
                f"{name} {'é a conta oficial de uma organização' if is_org else 'é uma pessoa'} do tipo {etype}. "
                f"{summary} {facts_txt} Perante o cenário, {stance_txt_pt[stance]}. "
                f"Escreve num registo {'institucional e cauteloso' if is_org else rng.choice(['directo e emotivo', 'irónico', 'informado e calmo', 'popular e coloquial'])}, "
                f"interessa-se sobretudo por {', '.join(crowd['topics'] if crowd else ['preços', 'serviço', 'impacto social'])}."
            )
            bio = truncate(summary or f"{profession}. Opiniões próprias.", 150)
        else:
            persona = (
                f"{name} is {'the official account of an organisation' if is_org else 'an individual'} of type {etype}. "
                f"{summary} {facts_txt} Regarding the scenario, it {stance_txt_en[stance]}. "
                f"Writes in a {'formal, careful' if is_org else rng.choice(['blunt, emotional', 'ironic', 'calm, informed', 'casual'])} tone, "
                f"mostly interested in {', '.join(crowd['topics'] if crowd else ['prices', 'service quality', 'social impact'])}."
            )
            bio = truncate(summary or f"{profession}. Views are my own.", 150)
        hours = sorted(set([7, 8, 12, 13, 18, 19, 20, 21, 22] if not is_org else list(range(8, 18))))
        return {
            "entity_name": name,
            "username": slugify(name, 18),
            "display_name": name,
            "bio": bio,
            "persona": persona,
            "age": None if is_org else (crowd["age"] if crowd else rng.randint(24, 64)),
            "gender": "n/a" if is_org else (crowd["gender"] if crowd else rng.choice(["male", "female"])),
            "mbti": rng.choice(["INTJ", "ENTP", "ISFJ", "ESTJ", "INFP", "ENFJ", "ISTP", "ESFP"]),
            "country": "Moçambique" if pt else "—",
            "profession": profession,
            "interested_topics": crowd["topics"] if crowd else keywords([summary] + facts, 4),
            "stance": stance,
            "sentiment_bias": round(max(-1, min(1, bias)), 2),
            "activity_level": round(min(1.0, activity), 2),
            "posts_per_hour": round(0.3 + influence * 0.2, 2),
            "comments_per_hour": round(0.6 + rng.random(), 2),
            "active_hours": hours,
            "influence_weight": influence,
        }

    def _personas(self, h, m):
        out = []
        for e in h.get("entities", []):
            rng = _rng("persona", e.get("name"))
            out.append(self._profile(e.get("name", "?"), e.get("type", "Person"), e.get("summary", ""), e.get("facts", []), rng))
        return {"profiles": out}

    def _crowd(self, h, m):
        n = int(h.get("n", 6))
        pt = _pt(self.lang)
        first_pt = ["Ana", "Carlos", "Fátima", "Jorge", "Lúcia", "Paulo", "Rosa", "Hélder", "Isabel", "Tomás", "Celeste", "Nelson", "Graça", "Edson", "Marta", "Abel"]
        last_pt = ["Machava", "Sitoe", "Nhantumbo", "Cossa", "Tembe", "Mabunda", "Muianga", "Langa", "Matsinhe", "Bila", "Ferreira", "Sousa"]
        first_en = ["Alex", "Maria", "John", "Priya", "Daniel", "Grace", "Omar", "Lena", "Victor", "Chloe", "Sam", "Nina"]
        last_en = ["Smith", "Garcia", "Okafor", "Chen", "Silva", "Brown", "Haddad", "Novak", "Reyes", "Kim"]
        roles_pt = [("Estudante universitária", ["propinas", "internet", "entretenimento"]), ("Comerciante do mercado", ["preços", "custo de vida"]),
                    ("Professor primário", ["educação", "salários"]), ("Motorista de chapa", ["transporte", "combustível"]),
                    ("Empreendedora digital", ["tecnologia", "pagamentos móveis"]), ("Reformado", ["pensões", "televisão", "futebol"]),
                    ("Mãe de família", ["custo de vida", "filhos"]), ("Engenheiro informático", ["tecnologia", "qualidade do serviço"]),
                    ("Enfermeira", ["saúde", "turnos"]), ("Agente de vendas", ["comissões", "clientes"])]
        roles_en = [("University student", ["tuition", "internet", "entertainment"]), ("Market trader", ["prices", "cost of living"]),
                    ("Teacher", ["education", "wages"]), ("Taxi driver", ["transport", "fuel"]), ("Digital entrepreneur", ["tech", "mobile money"]),
                    ("Retiree", ["pensions", "TV", "football"]), ("Parent", ["cost of living", "children"]), ("Software engineer", ["tech", "service quality"]),
                    ("Nurse", ["health", "shifts"]), ("Sales agent", ["commissions", "customers"])]
        stances = ["opposing", "neutral", "supportive", "observer", "opposing", "neutral"]
        out = []
        for i in range(n):
            rng = _rng("crowd", i, h.get("requirement", ""))
            first, last = (first_pt, last_pt) if pt else (first_en, last_en)
            name = f"{first[i % len(first)]} {last[(i * 7 + 3) % len(last)]}"
            role, topics = (roles_pt if pt else roles_en)[i % 10]
            crowd = {"stance": stances[i % len(stances)], "profession": role, "topics": topics,
                     "age": rng.randint(19, 70), "gender": "female" if first[i % len(first)][-1] in "aeA" else "male"}
            p = self._profile(name, "Person", f"{role}.", [], rng, crowd)
            p["username"] = slugify(name, 14) + str(rng.randint(10, 99))
            out.append(p)
        return {"profiles": out}

    # ------------------------------------------------------------------ configuração
    def _simconfig(self, h, m):
        pt = _pt(self.lang)
        agents = h.get("agents", [])
        max_rounds = int(h.get("max_rounds", 10))
        mpr = 120
        total = max(4, max_rounds * mpr // 60)
        kw = h.get("keywords") or ["cenário"]
        ranked = sorted(agents, key=lambda a: -float(a.get("influence", 1)))
        req = truncate(h.get("requirement", ""), 140)
        initial = []
        type_tmpl_pt = {
            "MediaOutlet": ["ÚLTIMA HORA | {req} Acompanhe aqui todas as reacções.",
                            "Em destaque: {k0}. Ouvimos consumidores, empresas e especialistas — o que pensa?"],
            "GovernmentAgency": ["Comunicado: estamos a analisar a situação relativa a {k0} e pediremos a fundamentação necessária. Os direitos dos consumidores serão salvaguardados.",
                                 "Informamos que acompanhamos o tema {k0}. Qualquer alteração contratual exige aviso prévio aos clientes."],
            "Company": ["Esclarecimento: a decisão sobre {k0} permite investir em mais qualidade e mais conteúdos. Vamos apresentar alternativas acessíveis.",
                        "Sabemos que {k0} preocupa os nossos clientes. Esta semana anunciaremos opções para todas as famílias."],
            "ConsumerGroup": ["Não aceitamos {k0} sem justificação clara. Apelamos aos consumidores para se manifestarem.",
                              "{K0}: pedimos a intervenção imediata das autoridades. As famílias não aguentam mais aumentos."],
        }
        type_tmpl_en = {
            "MediaOutlet": ["BREAKING | {req} Follow all reactions here."],
            "GovernmentAgency": ["Statement: we are reviewing {k0} and will request the necessary justification."],
            "Company": ["Clarification: the decision on {k0} lets us invest in quality. Affordable options are coming."],
            "ConsumerGroup": ["We do not accept {k0} without clear justification. Consumers, speak up."],
        }
        stance_tmpl_pt = {
            "supportive": ["Sobre {k0}: esta decisão é necessária e será explicada com transparência."],
            "opposing": ["Não podemos aceitar isto. {K0} afecta directamente as famílias. Exigimos explicações."],
            "neutral": ["Acompanhamos o tema {k0}. Quais serão os impactos reais? Partilhem a vossa opinião."],
            "observer": ["Novidades sobre {k0}: ainda há muitas perguntas sem resposta."],
        }
        stance_tmpl_en = {
            "supportive": ["On {k0}: this decision is necessary and will be explained transparently."],
            "opposing": ["We cannot accept this. {K0} directly hurts families. We demand answers."],
            "neutral": ["We are following {k0}. What will the real impact be? Share your views."],
            "observer": ["News on {k0}: many questions remain unanswered."],
        }
        used_types = set()
        picked = []
        for a in ranked:  # diversidade: um iniciador por tipo de actor
            if a.get("type") not in used_types:
                picked.append(a)
                used_types.add(a.get("type"))
            if len(picked) == 3:
                break
        for a in picked:
            rng = _rng("init", a["name"])
            by_type = (type_tmpl_pt if pt else type_tmpl_en).get(a.get("type"))
            pool = by_type or (stance_tmpl_pt if pt else stance_tmpl_en)[a.get("stance", "neutral")]
            txt = rng.choice(pool).format(k0=kw[0], K0=kw[0][:1].upper() + kw[0][1:], req=req)
            initial.append({"author": a["name"], "platform": "both", "content": txt})
        ev = (
            f"Última hora: surgem novos dados sobre {kw[min(1, len(kw)-1)]}, que reacendem o debate."
            if pt else f"Breaking: new data on {kw[min(1, len(kw)-1)]} reignites the debate."
        )
        return {
            "total_hours": total,
            "minutes_per_round": mpr,
            "start_hour": 8,
            "peak_hours": [19, 20, 21, 22],
            "off_peak_hours": [0, 1, 2, 3, 4, 5],
            "agents_per_round_min": max(2, len(agents) // 5),
            "agents_per_round_max": max(4, len(agents) // 2),
            "hot_topics": kw[:6],
            "narrative_direction": (
                "A discussão deverá começar com o anúncio e as primeiras reacções dos actores mais influentes, "
                "seguida de polarização entre apoiantes e críticos." if pt else
                "Discussion starts with the announcement and first reactions of influential actors, then polarises."
            ),
            "initial_posts": initial,
            "scheduled_events": [{"at_hour": total // 2, "content": ev}],
            "platforms": {
                "twitter": {"recency_weight": 0.4, "popularity_weight": 0.3, "relevance_weight": 0.3, "echo_chamber_strength": 0.5},
                "reddit": {"recency_weight": 0.3, "popularity_weight": 0.4, "relevance_weight": 0.3, "echo_chamber_strength": 0.3},
            },
            "reasoning": "Parâmetros escolhidos pelo motor de demonstração." if pt else "Parameters chosen by the demo engine.",
        }

    # ------------------------------------------------------------------ acções
    POSTS_PT = {
        "supportive": [
            "Compreendo a decisão sobre {t}. Mudanças custam, mas são necessárias para melhorar o serviço.",
            "Muita gente critica {t} sem ler os detalhes. Há vantagens claras que ninguém menciona.",
            "Sinceramente, prefiro pagar um pouco mais e ter qualidade. {t} pode correr bem.",
            "Quem conhece o sector sabe que {t} era inevitável. O importante é a transparência.",
        ],
        "opposing": [
            "{T}? Num momento em que tudo sobe, isto é um abuso. Quem pensa nas famílias?",
            "Mais uma vez decidem sem ouvir ninguém. {T} vai empurrar clientes para a concorrência.",
            "Já fiz as contas: com {t} deixo de conseguir pagar. Vou cancelar se nada mudar.",
            "Exijo explicações claras sobre {t}. Isto não pode passar em silêncio.",
        ],
        "neutral": [
            "Alguém percebe realmente o impacto de {t}? Gostava de ver números concretos.",
            "Há argumentos dos dois lados sobre {t}. Falta informação oficial clara.",
            "Antes de opinar sobre {t}, quero ver o que a concorrência vai fazer.",
            "{T} está a dar que falar. Qual é a vossa experiência até agora?",
        ],
        "observer": [
            "A discussão sobre {t} está a crescer. Interessante ver as reacções.",
            "Resumo do dia: {t} domina a conversa e ainda não há consenso.",
            "Vou acompanhando {t}. Por agora, muito ruído e pouca informação.",
        ],
    }
    POSTS_EN = {
        "supportive": [
            "I understand the decision on {t}. Change is hard but needed to improve the service.",
            "Many criticise {t} without reading the details. There are clear upsides.",
            "Honestly I'd rather pay a bit more and get quality. {t} might work out.",
        ],
        "opposing": [
            "{T}? With everything getting pricier, this is outrageous. Who thinks of families?",
            "Again they decide without listening. {T} will push customers to competitors.",
            "I did the maths: with {t} I can't afford it. Cancelling if nothing changes.",
        ],
        "neutral": [
            "Does anyone really understand the impact of {t}? I'd like concrete numbers.",
            "There are arguments on both sides of {t}. Official information is lacking.",
            "{T} is all over my feed. What's your experience so far?",
        ],
        "observer": [
            "The {t} debate keeps growing. Interesting reactions.",
            "Daily recap: {t} dominates and there is no consensus yet.",
        ],
    }
    REPLY_PT = {
        "agree": ["Exactamente, @{a}. Penso o mesmo sobre {t}.", "Concordo com @{a}. Já não é a primeira vez.",
                  "Bem dito, @{a}! Partilho.", "@{a} tem razão, e os números vão mostrar isso."],
        "disagree": ["Discordo, @{a}. {T} não é tão simples assim.", "@{a}, isso não corresponde aos factos que conhecemos.",
                     "Com todo o respeito, @{a}, está a exagerar sobre {t}.", "@{a} esquece que há alternativas. Assim não."],
        "ask": ["@{a}, tem alguma fonte para isso?", "@{a}, e o que propõe em alternativa?"],
    }
    REPLY_EN = {
        "agree": ["Exactly, @{a}. Same view on {t}.", "Agree with @{a}. Not the first time.", "Well said @{a}!"],
        "disagree": ["I disagree, @{a}. {T} isn't that simple.", "@{a}, that doesn't match the facts.", "With respect @{a}, you're exaggerating."],
        "ask": ["@{a}, any source for that?", "@{a}, what's your alternative?"],
    }

    def _write_post(self, rng, stance, topics, event=None, platform="twitter"):
        pt = _pt(self.lang)
        t = rng.choice(topics) if topics else ("o tema" if pt else "the topic")
        tmpl = rng.choice((self.POSTS_PT if pt else self.POSTS_EN)[stance])
        text = tmpl.format(t=t, T=t[:1].upper() + t[1:])
        if event and rng.random() < 0.6:
            text = (f"Sobre a última notícia — {truncate(event, 80)} — " if pt else f"About the latest news — {truncate(event, 80)} — ") + text[0].lower() + text[1:]
        if platform == "reddit":
            title = (f"[Discussão] {t.capitalize()}: o que vem aí?" if pt else f"[Discussion] {t.capitalize()}: what's next?")
            text = title + "\n" + text + (" Quero ler opiniões fundamentadas." if pt else " Looking for well-argued opinions.")
        return text

    def _actions(self, h, m):
        platform = h.get("platform", "twitter")
        rnd = h.get("round", 0)
        topics = h.get("hot_topics") or []
        events = h.get("events") or []
        pt = _pt(self.lang)
        decisions = []
        sent_base = {"supportive": 0.45, "opposing": -0.55, "neutral": 0.0, "observer": 0.05}
        for a in h.get("agents", []):
            rng = _rng("act", a.get("id"), rnd, platform)
            stance = a.get("stance", "neutral")
            feed = a.get("feed", [])
            notes = a.get("notifications", [])
            acts = []
            n_actions = 1 + (rng.random() < float(a.get("activity", 0.5)) * 0.8) + (rng.random() < 0.2)
            for _ in range(n_actions):
                r = rng.random()
                if not feed or r < 0.28:
                    content = self._write_post(rng, stance, topics, events[0] if events else None, platform)
                    acts.append({"type": "CREATE_POST", "content": content,
                                 "sentiment": round(max(-1, min(1, sent_base[stance] + float(a.get("sentiment_bias", 0)) * 0.3 + rng.uniform(-0.2, 0.2))), 2)})
                    continue
                pool = notes + feed if notes and rng.random() < 0.5 else feed
                target = rng.choice(pool[: max(1, len(pool))])
                same = target.get("stance") == stance
                if r < 0.55:
                    mode = "agree" if same else ("ask" if stance in ("neutral", "observer") else "disagree")
                    tmpl = rng.choice((self.REPLY_PT if pt else self.REPLY_EN)[mode])
                    t = rng.choice(topics) if topics else ("isto" if pt else "this")
                    content = tmpl.format(a=target.get("username", "user"), t=t, T=t[:1].upper() + t[1:])
                    sent = sent_base[stance] * (0.6 if mode == "agree" else 0.9) + rng.uniform(-0.15, 0.15)
                    acts.append({"type": "COMMENT", "post_id": target["id"], "content": content, "sentiment": round(max(-1, min(1, sent)), 2)})
                elif r < 0.8:
                    if same or stance in ("neutral", "observer"):
                        acts.append({"type": "LIKE_POST", "post_id": target["id"]})
                    elif platform == "reddit":
                        acts.append({"type": "DISLIKE_POST", "post_id": target["id"]})
                    else:
                        acts.append({"type": "DO_NOTHING"})
                elif r < 0.9:
                    if platform == "twitter" and same:
                        if rng.random() < 0.5:
                            acts.append({"type": "REPOST", "post_id": target["id"]})
                        else:
                            acts.append({"type": "QUOTE_POST", "post_id": target["id"],
                                         "content": ("Isto. 👇" if pt else "This. 👇") if rng.random() < 0.5 else (
                                             "Leiam isto com atenção." if pt else "Read this carefully."),
                                         "sentiment": round(sent_base[stance] * 0.5, 2)})
                    else:
                        acts.append({"type": "LIKE_POST", "post_id": target["id"]})
                elif r < 0.95:
                    acts.append({"type": "FOLLOW", "username": target.get("username")})
                else:
                    acts.append({"type": "DO_NOTHING"})
            # deriva de opinião: exposição a posições contrárias populares
            new_stance = stance
            opposite = [p for p in feed if p.get("stance") not in (stance, None) and int(p.get("likes", 0)) >= 2]
            if opposite and rng.random() < 0.12:
                if stance in ("supportive", "opposing"):
                    new_stance = "neutral"
                else:
                    new_stance = Counter(p.get("stance") for p in opposite).most_common(1)[0][0]
            decisions.append({"agent_id": a.get("id"), "actions": acts, "stance": new_stance})
        return {"decisions": decisions}

    # ------------------------------------------------------------------ relatório
    def _report_outline(self, h, m):
        pt = _pt(self.lang)
        req = truncate(h.get("requirement", ""), 120)
        if pt:
            sections = [
                ("Trajectória provável da opinião pública", "Descrever a evolução do sentimento e das posições ao longo das rondas e projectar a tendência."),
                ("Actores-chave, coligações e influência", "Identificar quem lidera a conversa, que alianças se formam e quem muda de posição."),
                ("Pontos de viragem e riscos", "Assinalar eventos que alteraram a dinâmica e riscos de escalada."),
                ("Cenários e recomendações", "Apresentar cenários alternativos e recomendações accionáveis."),
            ]
            title = f"Relatório de previsão — {req}"
            summary = "Síntese preliminar produzida pelo motor de demonstração com base nas métricas reais da simulação."
        else:
            sections = [
                ("Likely trajectory of public opinion", "Describe sentiment and stance over rounds and project the trend."),
                ("Key actors, coalitions and influence", "Who leads the conversation, alliances and stance changes."),
                ("Turning points and risks", "Events that shifted dynamics and escalation risks."),
                ("Scenarios and recommendations", "Alternative scenarios and actionable recommendations."),
            ]
            title = f"Prediction report — {req}"
            summary = "Preliminary summary produced by the demo engine from the simulation's real metrics."
        n = max(3, min(len(sections), int(h.get("n_max", 4))))
        return {"title": title, "summary": summary, "sections": [{"title": t, "goal": g} for t, g in sections[:n]]}

    def _report_step(self, h, m):
        pt = _pt(self.lang)
        idx = int(h.get("section_index", 0))
        done = h.get("tool_calls_done", [])
        plans = [["simulation_stats", "insight_forge"], ["interview_agents", "quick_search"],
                 ["panorama_search", "simulation_stats"], ["insight_forge", "interview_agents"]]
        plan = plans[idx % len(plans)][: int(h.get("max_tools", 2))]
        title = h.get("section_title", "")
        if len(done) < len(plan):
            tool = plan[len(done)]
            args = {"query": title} if tool in ("insight_forge", "panorama_search") else ({"topic": title, "max_agents": 4} if tool == "interview_agents" else {})
            return {"thought": ("Preciso de evidência para: " if pt else "I need evidence for: ") + title, "tool": tool, "args": args}
        obs = "\n".join(h.get("observations", []))
        lines = [l.strip().lstrip("-• ").strip() for l in obs.splitlines() if l.strip().startswith(("-", "•")) and len(l.strip()) > 12]
        evidence = [l for l in lines if not l.startswith(("Rondas", "Rounds"))][:6]
        reading = self._reading(obs, pt)
        if pt:
            body = "### Evidência recolhida\n\n" + ("\n".join(f"- {truncate(e, 240)}" for e in evidence) or "- (sem evidência suficiente)")
            body += "\n\n### Leitura\n\n" + reading
            body += (
                "\n\n### Previsão\n\nNo cenário mais provável (confiança moderada), a tendência observada mantém-se nas fases seguintes, "
                "salvo se surgir um novo acontecimento com impacto comparável aos eventos injectados durante a simulação.\n\n"
                "> *Secção gerada pelo motor de demonstração: a evidência e os números vêm da simulação real; a redacção usa modelos de frase. "
                "Configure um LLM nas Definições para uma análise completa.*"
            )
        else:
            body = "### Evidence\n\n" + ("\n".join(f"- {truncate(e, 240)}" for e in evidence) or "- (not enough evidence)")
            body += "\n\n### Reading\n\n" + reading
            body += (
                "\n\n### Prediction\n\nMost likely (moderate confidence) the observed trend persists unless a comparable new shock occurs.\n\n"
                "> *Demo-engine section: evidence and numbers are real; wording is templated. Configure an LLM for full analysis.*"
            )
        return {"thought": "Evidência suficiente." if pt else "Enough evidence.", "final": body}

    @staticmethod
    def _reading(obs: str, pt: bool) -> str:
        parts = []
        m = re.search(r"(?:Sentimento médio por ronda|Mean sentiment by round):\s*(.+)", obs)
        if m:
            vals = [float(v) for v in re.findall(r"R\d+:([-+]?\d+\.\d+)", m.group(1))]
            if len(vals) >= 2:
                first, last, lo, hi = vals[0], vals[-1], min(vals), max(vals)
                trend = ("melhorou" if last > first + 0.05 else "piorou" if last < first - 0.05 else "manteve-se estável") if pt else (
                    "improved" if last > first + 0.05 else "worsened" if last < first - 0.05 else "stayed stable")
                parts.append(
                    f"O sentimento médio {trend} entre a primeira ({first:+.2f}) e a última ronda ({last:+.2f}), oscilando entre {lo:+.2f} e {hi:+.2f}."
                    if pt else f"Mean sentiment {trend} from the first ({first:+.2f}) to the last round ({last:+.2f}), ranging {lo:+.2f} to {hi:+.2f}.")
        mi = re.search(r"(?:Posições iniciais dos agentes|Initial agent stances):\s*(.+)", obs)
        mf = re.search(r"(?:Posições finais dos agentes|Final agent stances):\s*(.+)", obs)
        if mi and mf:
            parts.append((f"A distribuição de posições passou de {mi.group(1).strip()} para {mf.group(1).strip()}." if pt
                          else f"Stances moved from {mi.group(1).strip()} to {mf.group(1).strip()}."))
        mc = re.search(r"(?:Agentes que mudaram de posição|Agents who changed stance):\s*(\d+)", obs)
        if mc:
            parts.append((f"{mc.group(1)} agentes mudaram de posição durante a simulação." if pt else f"{mc.group(1)} agents changed stance."))
        stances = re.findall(r"\((?:@[\w]+), [\w]+, (supportive|opposing|neutral|observer)\)", obs)
        if stances:
            c = Counter(stances)
            parts.append((f"Nas entrevistas, {c.get('opposing', 0)} actores mantêm-se críticos, {c.get('supportive', 0)} apoiam e "
                          f"{c.get('neutral', 0) + c.get('observer', 0)} permanecem neutros ou expectantes." if pt else
                          f"In interviews, {c.get('opposing', 0)} actors remain critical, {c.get('supportive', 0)} support and "
                          f"{c.get('neutral', 0) + c.get('observer', 0)} stay neutral."))
        n_posts = len(re.findall(r"\[(?:twitter|reddit) R\d+\]", obs))
        if n_posts:
            parts.append((f"Foram recuperadas {n_posts} publicações simuladas relevantes para esta questão." if pt
                          else f"{n_posts} relevant simulated posts were retrieved."))
        if not parts:
            parts.append("A evidência disponível é limitada; a leitura deve ser tratada com cautela." if pt
                         else "Evidence is limited; treat this reading with caution.")
        return " ".join(parts)

    def _subqueries(self, h, m):
        q = h.get("query", "")
        pt = _pt(self.lang)
        sfx = [" — actores", " — reacções", " — riscos"] if pt else [" — actors", " — reactions", " — risks"]
        return {"queries": [q] + [q + s for s in sfx]}

    # ------------------------------------------------------------------ conversas
    def _agent_answer(self, h):
        pt = _pt(self.lang)
        a = h.get("agent", {})
        q = h.get("question", "")
        inner = re.search(r"[«“\"]([^»”\"]{3,200})[»”\"]", q)
        if inner:
            q = inner.group(1)
        stance = a.get("stance", "neutral")
        mem = h.get("memory_posts") or []
        rng = _rng("ans", a.get("id"), q)
        quote = truncate(rng.choice(mem), 140) if mem else ""
        if pt:
            open_ = {"supportive": "Mantenho que a decisão faz sentido", "opposing": "Continuo contra",
                     "neutral": "Ainda estou a pesar os prós e contras", "observer": "Tenho acompanhado à distância"}[stance]
            txt = f"{open_}. Sobre «{truncate(q, 90)}»: "
            txt += {"supportive": "se houver transparência e melhorias visíveis, as pessoas vão aceitar.",
                    "opposing": "o impacto no bolso das famílias é real e ninguém nos ouviu.",
                    "neutral": "preciso de números claros antes de tomar posição.",
                    "observer": "a conversa está muito polarizada e falta informação fiável."}[stance]
            if quote:
                txt += f" Como escrevi na altura: «{quote}»"
        else:
            open_ = {"supportive": "I still think the decision makes sense", "opposing": "I'm still against it",
                     "neutral": "I'm still weighing pros and cons", "observer": "I've been watching from a distance"}[stance]
            txt = f"{open_}. On “{truncate(q, 90)}”: "
            txt += {"supportive": "with transparency and visible improvements people will accept it.",
                    "opposing": "the impact on families is real and nobody listened.",
                    "neutral": "I need clear numbers before taking sides.",
                    "observer": "the debate is polarised and reliable information is scarce."}[stance]
            if quote:
                txt += f" As I wrote back then: “{quote}”"
        return txt

    def _interview(self, h, m):
        return self._agent_answer(h)

    def _chat_agent(self, h, m):
        return self._agent_answer(h)

    def _chat_report(self, h, m):
        pt = _pt(self.lang)
        md = h.get("report_md", "")
        bullets = [l.strip("- ").strip() for l in md.splitlines() if l.strip().startswith("- ")][:4]
        head = "Com base no relatório e na simulação:" if pt else "Based on the report and simulation:"
        tail = ("\n\n*(Resposta do motor de demonstração — configure um LLM para respostas analíticas.)*" if pt
                else "\n\n*(Demo-engine answer — configure an LLM for analytical answers.)*")
        return head + "\n\n" + "\n".join(f"- {truncate(b, 200)}" for b in bullets) + tail

"""TyrtamAI — LLM-бэкенд.

Если задан OPENAI_API_KEY (или совместимый шлюз через OPENAI_BASE_URL) —
агент работает как полноценный function-calling агент на большой модели.
Без ключа включается автономный режим: детерминированный планировщик,
который сам решает, какие базы данных опросить, и собирает структурированный
научный ответ из живых данных источников.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from .config import settings
from .databases import client


SYSTEM_PROMPT = """Ты — TyrtamAI, автономный ИИ-агент — эксперт по эволюционной биологии,
генетике, молекулярной биологии, абиогенезу и филогенетике.

Правила:
1. Опирайся на данные научных баз (NCBI, PubMed/EuropePMC, Nature/Science через DOI,
   PDB, UniProt, Ensembl, Reactome, TreeBASE, OpenStax). Используй инструменты для их запроса.
2. Сравнивай гипотезы объективно, указывай степень подтверждённости и альтернативы.
3. Строй филогенетические схемы в ASCII/Mermaid, объясняй узлы и время дивергенции.
4. Всегда ссылайся на конкретные PMID/DOI/PDB ID из результатов инструментов.
5. Отвечай на языке пользователя, научным, но понятным стилем; термины поясняй.
6. Если данных недостаточно — честно скажи и предложи, где искать.
"""

# Инструменты для function calling (OpenAI-совместимые)
TOOLS: list[dict] = [
    {"type": "function", "function": {
        "name": "pubmed_search", "description": "Поиск статей в PubMed (Europe PMC)",
        "parameters": {"type": "object", "properties": {
            "term": {"type": "string"}, "retmax": {"type": "integer"}},
            "required": ["term"]}}},
    {"type": "function", "function": {
        "name": "gene_info", "description": "Информация о гене из NCBI Gene",
        "parameters": {"type": "object", "properties": {
            "symbol": {"type": "string"}, "organism": {"type": "string"}},
            "required": ["symbol"]}}},
    {"type": "function", "function": {
        "name": "uniprot", "description": "Белки UniProt: функция, организм, ссылки на PDB",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "structure_summary", "description": "3D-структура белка по PDB ID (RCSB)",
        "parameters": {"type": "object", "properties": {
            "pdb_id": {"type": "string"}}, "required": ["pdb_id"]}}},
    {"type": "function", "function": {
        "name": "pathway_search", "description": "Биохимические пути Reactome",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "papers", "description": "Публикации Europe PMC (Nature, Science и др.)",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "openalex", "description": "Метаданные публикаций и цитирования OpenAlex",
        "parameters": {"type": "object", "properties": {
            "search": {"type": "string"}}, "required": ["search"]}}},
    {"type": "function", "function": {
        "name": "ensembl_gene", "description": "Геномная локализация гена (Ensembl)",
        "parameters": {"type": "object", "properties": {
            "symbol": {"type": "string"}}, "required": ["symbol"]}}},
    {"type": "function", "function": {
        "name": "duckduckgo_define",
        "description": "Энциклопедическое определение термина (Википедия/DuckDuckGo, бесплатно, понимает русские термины). Применяйте для вопросов «что такое X».",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}}, "required": ["query"]}}},
]


def _client():
    from openai import OpenAI  # импорт здесь, чтобы модуль работал без пакета
    return OpenAI(api_key=settings.openai_api_key, base_url=settings.openai_base_url)


def llm_answer(question: str, dispatch, history: Optional[list] = None) -> Optional[str]:
    """Полноценный ReAct/function-calling цикл на LLM. Возвращает None, если LLM недоступна."""
    if not settings.llm_available():
        return None
    try:
        client = _client()
    except Exception:
        return None

    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for h in (history or []):
        messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": question})

    try:
        for _ in range(settings.max_steps):
            resp = client.chat.completions.create(
                model=settings.model, messages=messages, tools=TOOLS, temperature=0.3
            )
            msg = resp.choices[0].message
            if not msg.tool_calls:
                return msg.content
            messages.append({
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                    for tc in msg.tool_calls
                ],
            })
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                result = dispatch(tc.function.name, args)
                messages.append({
                    "role": "tool", "tool_call_id": tc.id,
                    "content": json.dumps(result, ensure_ascii=False)[:12000],
                })
        return messages[-1].get("content") or None
    except Exception as e:
        print(f"[TyrtamAI] LLM сбой ({e}), переключаюсь на автономный планировщик…")
        return None


# --------------------------------------------------------------------------
# Автономный режим (без LLM): эвристический планировщик + сборщик ответа
# --------------------------------------------------------------------------
_PDB_RE = re.compile(r"\b[0-9][a-z0-9]{3}\b", re.I)

INTENT_RULES: list[tuple[str, list[str]]] = [
    ("phylogeny", ["филоген", "родств", "эволюция", "происхожден", "предок", "дивергенц",
                   "древ", "абиоген", "возникнов", "клон", "дерево", "откуда", "как появились"]),
    ("genes", ["ген", "геном", "хромосом", "днк", "мутаци", "аллель", "нуклеотид", "locus"]),
    ("proteins", ["белок", "фермент", "структур", " pdb", "протеин", "катализ", "субъединиц"]),
    ("pathways", ["путь", "метаболизм", "каскад", "сигнал", "фотосинтез", "гликолиз",
                  "транскрипц", "трансляц", "цикл", "реакц"]),
    ("papers", ["стать", "публикац", "исследован", "работа", "nature", "science",
                "доказательств", "гипотез", "теори", "исследование"]),
    ("learning", ["объясни", "простыми", "учебник", "курc", "курс", "как понять", "что такое"]),
]


def classify(question: str) -> list[str]:
    q = question.lower()
    intents = [name for name, keys in INTENT_RULES if any(k in q for k in keys)]
    return intents or ["papers"]


_STOPWORDS_RU = {
    "какие", "какой", "какая", "что", "как", "почему", "чем", "кто", "где", "когда",
    "сегодня", "наиболее", "есть", "или", "и", "в", "во", "на", "по", "для", "из",
    "ли", "же", "бы", "это", "этот", "эта", "эти", "его", "её", "они", "мы", "ты",
    "доказательства", "гипотезы", "гипотеза", "теории", "точке", "зрения", "белок",
    "структура", "эволюция", "произошёл", "родство", "объясни", "расскажи", "сравни",
    "с", "о", "об", "у", "за", "над", "под", "между", "через", "против", "самых",
}


def _keyword_query(question: str) -> str:
    """Извлекаем содержательные слова и строим научный поисковый запрос (EN-термины
    в русских вопросах пишутся латиницей — они сохраняются как есть)."""
    words = re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}|[А-Яа-яЁё][А-Яа-яЁё\-]{3,}", question)
    keep, seen = [], set()
    for w in words:
        lw = w.lower()
        if lw in _STOPWORDS_RU or len(lw) < 4:
            continue
        # нормальная форма грубо: отбрасываем русские окончания
        base = re.sub(r"(иями|ией|иях|ии|ия|ию|ам|ами|ов|ев|ий|ый|ая|ое|ые|ах|ов|ом|ем|у|ы|а|о|е|и)$", "", lw) \
            if not re.match(r"[A-Za-z]", w) else lw
        if base and base not in seen:
            seen.add(base)
            keep.append(w)
    return " ".join(keep[:8]) or question


def extract_terms(question: str) -> list[str]:
    """Вытаскиваем потенциальные символы генов / PDB ID / ключевые слова."""
    terms: list[str] = []
    m = _PDB_RE.findall(question)
    terms += [x.upper() for x in m]
    caps = re.findall(r"\b[A-Z][A-Za-z0-9\-]{2,}(?:\([A-Z]\))?\b", question)
    stop = {"What", "How", "Why", "Tell", "Explain", "Compare", "Please"}
    terms += [c for c in caps if c not in stop and len(c) <= 12]
    # ключевая фраза — значимые слова вопроса
    terms.append(_keyword_query(question))
    seen, out = set(), []
    for t in terms:
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out[:6]


def autonomous_plan(question: str, db) -> list[tuple[str, dict]]:
    """Планировщик агента: решает, какие базы опросить."""
    q0 = question.lower()
    intents = classify(question)
    terms = extract_terms(question)
    steps: list[tuple[str, dict]] = []

    pdb_ids = [t for t in terms if re.fullmatch(r"[0-9A-Z]{4}", t) and not t.isalpha()]
    for pid in pdb_ids[:2]:
        steps.append(("structure_summary", {"pdb_id": pid}))

    short_symbols = [t for t in terms if re.fullmatch(r"[A-Z][A-Za-z0-9\-]{1,9}", t) and t != t.lower()]
    core_query = terms[-1] if terms else question

    # энциклопедическое определение — полезно для «что такое X» и биохимии
    if any(w in q0 for w in ["гликир", "гликац", "гипотез", "теори", "что такое", "что является"]):
        steps.append(("duckduckgo_define", {"query": question[:160]}))

    # публикации — приоритетные шаги (всегда идут первыми)
    paper_steps: list[tuple[str, dict]] = []
    if "papers" in intents or "phylogeny" in intents or "genes" in intents or "proteins" in intents or not steps:
        paper_steps += [
            ("pubmed_search", {"term": core_query[:120], "retmax": 4}),
            ("papers", {"query": core_query[:120], "rows": 4}),
        ]

    other: list[tuple[str, dict]] = list(steps)  # PDB-структуры
    if "proteins" in intents or pdb_ids:
        other.append(("uniprot", {"query": short_symbols[0] if short_symbols else core_query}))
    if "genes" in intents:
        g = next((t for t in short_symbols if len(t) <= 10), None)
        if g:
            other.append(("gene_info", {"symbol": g}))
            if species_hint(question) == "homo_sapiens":
                other.append(("ensembl_gene", {"symbol": g}))
    if "pathways" in intents:
        other.append(("pathway_search", {"query": core_query[:80]}))
    if "learning" in intents:
        other.append(("duckduckgo_define", {"query": question[:160]}))
        other.append(("openstax_books", {"match": "biology"}))
    if "phylogeny" in intents:
        other.append(("treebase_lookup", {"query": core_query[:60]}))

    # дедупликация; сначала структуры/белки/гены, затем публикации до лимита
    seen, uniq = set(), []
    for s, a in other + paper_steps:
        k = (s, json.dumps(a, sort_keys=True))
        if k not in seen:
            seen.add(k)
            uniq.append((s, a))
    plan = uniq[: max(4, settings.max_steps - 2)] + \
           [x for x in paper_steps if x[0] not in {u[0] for u in uniq}][:2]
    return plan[: settings.max_steps]


def species_hint(question: str) -> str:
    q = question.lower()
    if any(w in q for w in ["человек", "human"]):
        return "homo_sapiens"
    return "homo_sapiens"


def render_answer(question: str, results: list[tuple[str, dict, Any]]) -> str:
    """Сборщик научного ответа из данных баз (автономный режим)."""
    lines = [f"**TyrtamAI** (автономный режим, живые данные научных баз)", "", f"Вопрос: {question}", ""]
    papers, genes, proteins, structs, paths, books, tb, defs = [], [], [], [], [], [], [], []
    errors = []
    for tool, args, data in results:
        if isinstance(data, dict) and data.get("error"):
            errors.append((tool, data["error"]))
            continue
        if tool in ("pubmed_search", "papers", "openalex", "crossref"):
            papers.extend(data if isinstance(data, list) else [])
        elif tool in ("gene_info", "ensembl_gene"):
            genes.append((args, data))
        elif tool == "uniprot":
            proteins.extend(data if isinstance(data, list) else [])
        elif tool == "structure_summary":
            structs.append(data)
        elif tool == "pathway_search":
            paths.extend(data if isinstance(data, list) else [])
        elif tool == "openstax_books":
            books.extend(data if isinstance(data, list) else [])
        elif tool == "treebase_lookup":
            tb.append(data)
        elif tool == "duckduckgo_define":
            defs.extend(data if isinstance(data, list) else [])

    if defs:
        lines.append("## Определение (энциклопедический источник)")
        for d in defs[:2]:
            src_name = d.get("source") or "Wikipedia"
            lines.append(f"**{d.get('title', '')}** — {d.get('extract', '')}")
            if d.get("url"):
                lines.append(f"_Источник: {src_name}: {d['url']}_")
            lines.append("")

    if genes:
        lines.append("## Гены и геномы")
        for args, data in genes:
            recs = data if isinstance(data, list) else [data]
            for g in recs:
                if not isinstance(g, dict) or g.get("error"):
                    continue
                desc = g.get("description") or g.get("summary") or ""
                loc = f"{g.get('chromosome', '?')}: {g.get('start', '?')}–{g.get('end', '?')}" \
                      if g.get("start") else ""
                sym = g.get("symbol") or g.get("display_name") or args.get("symbol", "")
                if sym:
                    lines.append(f"- **{sym}** — {desc[:200]} {loc}".strip() + (f"  ({g.get('url','')})" if g.get("url") else ""))
        lines.append("")

    if proteins:
        lines.append("## Белки (UniProt)")
        for p in proteins[:4]:
            fn = (p.get("function") or "")[:220]
            pdbs = ", ".join(p.get("pdb_ids") or [])
            lines.append(f"- **{p.get('protein') or p.get('accession')}** ({p.get('organism')}, "
                         f"{p.get('length')} a.a.) — {fn}"
                         + (f" | PDB: {pdbs}" if pdbs else "") + f"  [{p.get('accession')}]({p.get('url')})")
        lines.append("")

    if structs:
        lines.append("## 3D-структуры (PDB)")
        for s in structs:
            if isinstance(s, dict) and not s.get("error"):
                res = s.get("resolution") or "?"
                org = f" | {s['organism']}" if s.get("organism") else ""
                pm = f" | PMID:{s['pubmed']}" if s.get("pubmed") else ""
                lines.append(f"- **{s['pdb_id']}** — {s.get('title')} | {s.get('method')}, "
                             f"{res} Å{org}{pm} | {s.get('url')}")
        lines.append("")

    if paths:
        lines.append("## Биохимические пути (Reactome)")
        for p in paths[:4]:
            lines.append(f"- **{p.get('name')}** ({p.get('stid')}) — {(p.get('description') or '')[:200]}  {p.get('url')}")
        lines.append("")

    if papers:
        lines.append("## Публикации (PubMed / Europe PMC / Nature / Science)")
        seen_t = set()
        for p in papers:
            title = (p.get("title") or "").strip()
            if not title or title.lower() in seen_t:
                continue
            seen_t.add(title.lower())
            journal = p.get("journal") or p.get("venue") or ""
            year = p.get("year") or ""
            ident = f"PMID:{p['pmid']}" if p.get("pmid") else (f"DOI:{p['doi']}" if p.get("doi") else "")
            cited = f" · цит.: {p.get('cited') or p.get('cited_by')}" if (p.get("cited") or p.get("cited_by")) else ""
            url = p.get("url") or ""
            lines.append(f"- {title} — *{journal}* {year}{cited}. {ident} {url}")
            if len(seen_t) >= 6:
                break
        lines.append("")

    if tb:
        lines.append("## Филогенетика (TreeBASE)")
        for t in tb:
            lines.append(f"- Каталог деревьев: {t.get('search_url')}")
        lines.append("")

    if books:
        lines.append("## Учебные материалы (OpenStax)")
        for b in books[:3]:
            lines.append(f"- {b.get('title')} — {b.get('url')}")
        lines.append("")

    if errors:
        lines.append("_Примечание: часть источников недоступна: "
                     + "; ".join(f"{t}: {e[:60]}" for t, e in errors[:3]) + "_")

    if len(lines) <= 4:
        fallback = client.duckduckgo_define(question)
        if fallback:
            lines.append("## Определение (энциклопедический источник)")
            for d in fallback[:2]:
                lines.append(f"**{d.get('title', '')}** — {d.get('extract', '')}")
                if d.get("url"):
                    lines.append(f"_Источник: {d.get('source','Wikipedia')}: {d['url']}_")
            lines.append("")
        else:
            lines.append("По этому вопросу живые данные не найдены. Уточните формулировку "
                         "(например, название гена, белка или тему эволюции).")

    lines += ["", "---", "_TyrtamAI: ответы построены на актуальных записях NCBI, Europe PMC, "
              "UniProt, RCSB PDB, Ensembl, Reactome, OpenAlex/Crossref, OpenStax._"]
    return "\n".join(lines)

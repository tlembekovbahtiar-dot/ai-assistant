"""TyrtamAI — клиент научных баз данных.

Обёртки над открытыми API:
  * NCBI Entrez (PubMed, nuccore/gene/protein) — генетика, геномы, белки
  * Europe PMC / OpenAlex / Crossref — биомедицинские и фундаментальные публикации
    (включая статьи Nature и Science — они индексируются через DOI)
  * UniProt + RCSB PDB / PDBe — последовательности и 3D-структуры белков
  * Ensembl — геномные аннотации
  * Reactome — биохимические пути
  * TreeBASE — филогенетические деревья (публичный интерфейс ограничен,
    используется как справочный каталог)
  * OpenStax — учебные материалы (эволюция, молекулярная биология)

Все ответы кешируются в SQLite, чтобы агент со временем накапливал базу знаний.
"""
from __future__ import annotations

import json
import re
import sqlite3
import ssl
import time
import urllib.parse
import urllib.request
from typing import Any, Optional

try:  # используем актуальный набор корневых сертификатов
    import certifi
    _SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except Exception:  # pragma: no cover
    _SSL_CTX = ssl.create_default_context()

from .config import settings


# --------------------------------------------------------------------------
# Мини-глоссарий RU → EN (термины предметной области агента)
# --------------------------------------------------------------------------
GLOSSARY_RU_EN: dict[str, str] = {
    "абиогенез": "abiogenesis origin of life",
    "гидротермальные": "hydrothermal vents",
    "бульон": "primordial soup prebiotic chemistry",
    "первичный": "primordial",
    "опарин": "Oparin-Haldane hypothesis",
    "холдейн": "Oparin-Haldane hypothesis",
    "рассел": "Russell alkaline vent hypothesis",
    "люцифераза": "luciferase bioluminescence",
    "люциферин": "luciferin",
    "светлячк": "firefly Photinus luciferase",
    "фотосинтез": "photosynthesis",
    "гликолиз": "glycolysis",
    "митохондри": "mitochondria endosymbiosis",
    "эндосимбиоз": "endosymbiotic theory",
    "хлоропласт": "chloroplast endosymbiosis",
    "геном": "genome",
    "гены": "genes",
    "ген": "gene",
    "днк": "DNA",
    "рднк": "rRNA phylogeny",
    "белок": "protein",
    "белки": "proteins",
    "фермент": "enzyme",
    "мутаци": "mutation",
    "хромосом": "chromosome",
    "филоген": "phylogeny molecular phylogenetics",
    "родств": "phylogenetic relatedness",
    "предок": "common ancestor LUCA",
    "дивергенц": "divergence time",
    "кембрийск": "Cambrian explosion",
    "хокс": "Hox genes",
    "цитохром": "cytochrome c molecular clock",
    "опсин": "opsin eye evolution",
    "гормон": "hormone",
    "рибосом": "ribosome",
    "транскрипц": "transcription",
    "трансляц": "translation",
    "эпигенетик": "epigenetics evolution",
    "горизонтальн": "horizontal gene transfer",
    "конвергентн": "convergent evolution",
    "крылья": "wing evolution",
    "перья": "feather evolution dinosaurs",
    "динозавр": "dinosaurs phylogeny birds",
    "птиц": "birds evolution theropods",
    "крокодил": "crocodilians archosaur phylogeny",
    "лактоз": "lactase persistence evolution",
    "резус": "Rh factor genetics",
    "гемоглобин": "hemoglobin evolution",
    "кератин": "keratin",
    "коллаген": "collagen",
    "нейрон": "neuron evolution",
    "старени": "aging evolution",
    "отбор": "natural selection",
    "дрейф": "genetic drift",
    # биохимия и молекулярная биология (расширено v0.4)
    "гликирован": "glycation Maillard reaction",
    "гликацион": "glycation Maillard reaction",
    "пептид": "peptide",
    "аминокислот": "amino acids",
    "карбоксиметил": "carboxymethyl-lysine CML",
    "пентозидин": "pentosidine glycation crosslink",
    "кросслинк": "protein cross-linking AGEs",
    "поперечн связ": "protein cross-linking",
    "окислител": "oxidative stress",
    "воспалени": "inflammation",
    "диабет": "diabetes mellitus",
    "инсулин": "insulin signaling evolution",
    "липид": "lipids",
    "мембран": "cell membrane",
    "рецептор": "receptor",
    "сигнальн каскад": "signal transduction",
    "киназ": "kinase",
    "фосфорилирован": "phosphorylation",
    "убиквитин": "ubiquitin proteasome",
    "протеасом": "proteasome",
    "апоптоз": "apoptosis",
    "автофаг": "autophagy",
    "иммун": "immune system evolution",
    "антител": "antibodies immunoglobulins",
    "антиген": "antigen",
    "микробиом": "microbiome evolution",
    "вирус": "virus evolution",
    "бактери": "bacteria evolution",
    "архея": "archaea phylogeny",
    "эукариот": "eukaryotes evolution",
    "прокариот": "prokaryotes evolution",
    "анаэробн": "anaerobic metabolism",
    "аэробн": "aerobic respiration mitochondria",
    "кребс": "citric acid cycle Krebs cycle",
    "атф": "ATP synthase",
    "электроно транспортн": "electron transport chain",
    "гемоцианин": "hemocyanin",
    "миоглобин": "myoglobin",
    "меланин": "melanin evolution",
    "серотонин": "serotonin evolution",
    "дофамин": "dopamine",
    "гистамин": "histamine",
    "нейромедиатор": "neurotransmitter evolution",
}

# Точные многословные соответствия — проверяются раньше корневых
PHRASE_GLOSSAR: dict[str, str] = {
    "конечные продукты гликирования": "advanced glycation end products AGEs",
    "конечные продукты гликации": "advanced glycation end products AGEs",
    "продукты гликирования": "glycation end products",
    "продукты гликации": "glycation end products",
    "реакция майяра": "Maillard reaction nonenzymatic glycation",
    "окислительный стресс": "oxidative stress",
    "активные формы кислорода": "reactive oxygen species ROS",
    "свободные радикалы": "free radicals oxidative damage",
    "клеточное дыхание": "cellular respiration mitochondria",
    "цикл трикарбоновых кислот": "citric acid cycle Krebs cycle",
    "электрон-транспортная цепь": "electron transport chain",
    "электрон транспортная цепь": "electron transport chain",
    "синтез белка": "protein translation ribosome",
    "программируемая гибель клеток": "programmed cell death apoptosis",
    "горизонтальный перенос генов": "horizontal gene transfer",
    "молекулярные часы": "molecular clock evolution",
    "общий предок": "last universal common ancestor LUCA",
}

_MT_CACHE: dict[str, str] = {}


def _http_json(url: str, params: Optional[dict] = None) -> Any:
    """Простой GET без кеша (для служебных запросов типа машинного перевода)."""
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": settings.user_agent})
    with urllib.request.urlopen(req, timeout=settings.request_timeout, context=_SSL_CTX) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _machine_translate_ru_en(text: str) -> str:
    """Бесплатный машинный перевод RU→EN (MyMemory API, без ключа).
    Используется как запасной вариант, когда глоссарий ничего не распознал."""
    key = text.strip().lower()
    if key in _MT_CACHE:
        return _MT_CACHE[key]
    result = ""
    try:
        data = _http_json(
            "https://api.mymemory.translated.net/get",
            {"q": text[:480], "langpair": "ru|en", "de": settings.contact_email},
        )
        cand = (data.get("responseData") or {}).get("translatedText") or ""
        if cand and cand.lower() != key and "MYMEMORY WARNING" not in cand.upper():
            result = cand
    except Exception:
        result = ""
    _MT_CACHE[key] = result
    return result


def translate_query(text: str) -> str:
    """RU→EN перевод запроса: точные фразы → корни глоссария → латиница
    из самого вопроса → (если пусто) машинный перевод бесплатным API."""
    low = text.lower()
    hits: list[str] = []
    remainder = low
    for phrase, en in PHRASE_GLOSSAR.items():
        if phrase in remainder and en not in hits:
            hits.append(en)
            remainder = remainder.replace(phrase, " ")
    for ru, en in GLOSSARY_RU_EN.items():
        if ru in remainder and en not in hits:
            hits.append(en)
    latin = re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", text)
    for w in latin:
        if w not in hits:
            hits.append(w)
    joined = " ".join(hits[:10]).strip()
    if joined:
        return joined
    if re.search(r"[А-Яа-яЁё]", text):  # чисто русский нераспознанный запрос
        mt = _machine_translate_ru_en(text)
        if mt:
            return mt
    return text


# --------------------------------------------------------------------------
# HTTP + кеш
# --------------------------------------------------------------------------
class SciClient:
    def __init__(self, db_path: str = ":memory:"):
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, ts REAL, body TEXT)"
        )
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS findings ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, source TEXT, kind TEXT,"
            " query TEXT, payload TEXT)"
        )
        self.conn.commit()

    # -- низкоуровневый GET ------------------------------------------------
    def get(self, url: str, params: Optional[dict] = None, ttl: int = 6 * 3600) -> Any:
        if params:
            url = url + "?" + urllib.parse.urlencode(params)
        row = self.conn.execute("SELECT ts, body FROM cache WHERE key=?", (url,)).fetchone()
        if row and time.time() - row[0] < ttl:
            try:
                return json.loads(row[1])
            except json.JSONDecodeError:
                return row[1]
        req = urllib.request.Request(url, headers={"User-Agent": settings.user_agent})
        try:
            with urllib.request.urlopen(req, timeout=settings.request_timeout, context=_SSL_CTX) as r:
                raw = r.read().decode("utf-8", "replace")
        except Exception as e:  # сеть/403 — возвращаем устаревший кеш, если есть
            if row:
                return json.loads(row[1]) if row[1].startswith("{") else row[1]
            return {"error": f"{type(e).__name__}: {e}", "url": url}
        self.conn.execute(
            "INSERT OR REPLACE INTO cache (key, ts, body) VALUES (?,?,?)", (url, time.time(), raw)
        )
        self.conn.commit()
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw

    def remember(self, source: str, kind: str, query: str, payload: Any) -> None:
        """Клаёт найденное в долговременную базу знаний агента."""
        self.conn.execute(
            "INSERT INTO findings (ts, source, kind, query, payload) VALUES (?,?,?,?,?)",
            (time.time(), source, kind, query, json.dumps(payload, ensure_ascii=False)[:20000]),
        )
        self.conn.commit()

    def stats(self) -> dict:
        n_cache = self.conn.execute("SELECT COUNT(*) FROM cache").fetchone()[0]
        n_find = self.conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0]
        by_src = dict(
            self.conn.execute("SELECT source, COUNT(*) FROM findings GROUP BY source").fetchall()
        )
        return {"cached_requests": n_cache, "knowledge_items": n_find, "by_source": by_src}

    # ---------------------------------------------------------------- NCBI
    def pubmed_search(self, term: str, retmax: int = 5) -> list[dict]:
        term = translate_query(term)
        p = {"db": "pubmed", "term": term, "retmax": retmax, "retmode": "json", "sort": "relevance"}
        if settings.ncbi_api_key:
            p["api_key"] = settings.ncbi_api_key
        data = self.get(f"{settings.ncbi_base}/esearch.fcgi", p)
        ids = data.get("esearchresult", {}).get("idlist", []) if isinstance(data, dict) else []
        out = []
        for pid in ids:
            s = self.get(
                f"{settings.europepmc_base}/search",
                {"query": f"EXT_ID:{pid}", "resultType": "core", "format": "json"},
            )
            res = s.get("resultList", {}).get("result", []) if isinstance(s, dict) else []
            if res:
                r = res[0]
                out.append(
                    {
                        "pmid": pid,
                        "title": r.get("title"),
                        "authors": r.get("authorString"),
                        "journal": r.get("journalInfo", {}).get("journal", {}).get("title")
                        or r.get("journalTitle"),
                        "year": (r.get("pubYear") or "")[:4],
                        "doi": r.get("doi"),
                        "abstract": (r.get("abstractText") or "")[:900],
                        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pid}/",
                    }
                )
            else:
                out.append({"pmid": pid, "url": f"https://pubmed.ncbi.nlm.nih.gov/{pid}/"})
        if out:
            self.remember("NCBI/PubMed", "paper", term, out)
        return out

    def gene_info(self, symbol: str, organism: str = "human") -> list[dict]:
        p = {
            "db": "gene",
            "term": f"{symbol}[sym] AND {organism}[orgn]",
            "retmax": 3,
            "retmode": "json",
        }
        data = self.get(f"{settings.ncbi_base}/esearch.fcgi", p)
        ids = data.get("esearchresult", {}).get("idlist", []) if isinstance(data, dict) else []
        out = []
        for gid in ids:
            d = self.get(f"{settings.ncbi_base}/esummary.fcgi", {"db": "gene", "id": gid, "retmode": "json"})
            rec = d.get("result", {}).get(gid, {}) if isinstance(d, dict) else {}
            if rec:
                out.append(
                    {
                        "gene_id": gid,
                        "symbol": rec.get("name"),
                        "description": rec.get("description"),
                        "organism": rec.get("organism"),
                        "chromosome": rec.get("chromosome"),
                        "summary": (rec.get("summary") or "")[:700],
                        "url": f"https://www.ncbi.nlm.nih.gov/gene/{gid}",
                    }
                )
        if out:
            self.remember("NCBI/Gene", "gene", symbol, out)
        return out

    def protein_search(self, term: str, retmax: int = 5) -> list[dict]:
        p = {"db": "protein", "term": term, "retmax": retmax, "retmode": "json"}
        data = self.get(f"{settings.ncbi_base}/esearch.fcgi", p)
        ids = data.get("esearchresult", {}).get("idlist", []) if isinstance(data, dict) else []
        out = [
            {"accession": i, "url": f"https://www.ncbi.nlm.nih.gov/protein/{i}"} for i in ids
        ]
        if out:
            self.remember("NCBI/Protein", "protein", term, out)
        return out

    # ------------------------------------------------------------- EuropePMC
    def papers(self, query: str, rows: int = 5) -> list[dict]:
        """Поиск публикаций; включает Nature/Science (индекс по DOI/журналу)."""
        query = translate_query(query)
        data = self.get(
            f"{settings.europepmc_base}/search",
            {"query": query, "format": "json", "pageSize": rows, "resultType": "lite"},
        )
        res = data.get("resultList", {}).get("result", []) if isinstance(data, dict) else []
        out = [
            {
                "title": r.get("title"),
                "journal": r.get("journalTitle"),
                "year": r.get("pubYear"),
                "doi": r.get("doi"),
                "cited": r.get("citedByCount"),
                "open_access": r.get("isOpenAccess"),
                "url": r.get("pmcidUrl")
                or (f"https://doi.org/{r['doi']}" if r.get("doi") else None),
            }
            for r in res
            if r.get("title")
        ]
        if out:
            self.remember("EuropePMC", "paper", query, out)
        return out

    # --------------------------------------------------------------- OpenAlex
    def openalex(self, search: str, per_page: int = 5) -> list[dict]:
        search = translate_query(search)
        data = self.get(
            f"{settings.openalex_base}/works",
            {"search": search, "per-page": per_page},
        )
        out = []
        for w in (data.get("results", []) if isinstance(data, dict) else []):
            src = (w.get("primary_location") or {}).get("source") or {}
            out.append(
                {
                    "title": w.get("display_name"),
                    "year": w.get("publication_year"),
                    "venue": src.get("display_name"),
                    "cited_by": w.get("cited_by_count"),
                    "doi": (w.get("doi") or "").replace("https://doi.org/", ""),
                    "url": w.get("landing_page_url") or w.get("id"),
                }
            )
        if out:
            self.remember("OpenAlex", "paper", search, out)
        return out

    def crossref(self, query: str, rows: int = 5) -> list[dict]:
        query = translate_query(query)
        data = self.get(
            f"{settings.crossref_base}/works",
            {"query.bibliographic": query, "rows": rows, "select": "title,container-title,DOI,published,is-referenced-by-count"},
        )
        items = data.get("message", {}).get("items", []) if isinstance(data, dict) else []
        out = [
            {
                "title": (i.get("title") or [""])[0],
                "journal": (i.get("container-title") or [""])[0],
                "doi": i.get("DOI"),
                "year": ((i.get("published") or {}).get("date-parts") or [[None]])[0][0],
                "cited": i.get("is-referenced-by-count"),
                "url": f"https://doi.org/{i.get('DOI')}",
            }
            for i in items
        ]
        if out:
            self.remember("Crossref/Nature-Science-index", "paper", query, out)
        return out

    # ---------------------------------------------------------------- UniProt
    def uniprot(self, query: str, size: int = 5) -> list[dict]:
        query = translate_query(query)
        data = self.get(
            f"{settings.uniprot_base}/uniprotkb/search",
            {"query": query, "size": size, "format": "json",
             "fields": "accession,id,protein_name,gene_names,organism_name,length,cc_function,xref_pdb"},
        )
        out = []
        for r in (data.get("results", []) if isinstance(data, dict) else []):
            pdbx = [x for x in r.get("uniProtKBCrossReferences", []) if x.get("database") == "PDB"]
            out.append(
                {
                    "accession": r.get("primaryAccession"),
                    "protein": (r.get("proteinDescription", {}).get("recommendedName", {})
                                .get("fullName", {}).get("value")),
                    "genes": [g.get("geneName", {}).get("value") for g in r.get("genes", [])],
                    "organism": r.get("organism", {}).get("scientificName"),
                    "length": r.get("sequence", {}).get("length"),
                    "function": "; ".join(
                        t.get("value", "")[:300]
                        for c in r.get("comments", []) if c.get("commentType") == "FUNCTION"
                        for t in c.get("texts", [])
                    )[:600],
                    "pdb_ids": [x["id"] for x in pdbx][:5],
                    "url": f"https://www.uniprot.org/uniprotkb/{r.get('primaryAccession')}",
                }
            )
        if out:
            self.remember("UniProt", "protein", query, out)
        return out

    # -------------------------------------------------------------- PDB (RCSB)
    def structure_summary(self, pdb_id: str) -> dict:
        data = self.get(f"{settings.rcsb_base}/entry/{pdb_id.upper()}")
        if not isinstance(data, dict) or "struct" not in data:
            return {"error": f"PDB entry {pdb_id} не найден", "pdb_id": pdb_id}
        st = data.get("struct", {})
        ids = data.get("rcsb_entry_container_identifiers", {}) or {}
        chains = [str(e) for e in (ids.get("polymer_entity_ids") or [])]
        pmid = ids.get("pubmed_id")
        res = (data.get("rcsb_entry_info") or {}).get("resolution_combined")
        orgs = ", ".join({c.get("scientific_name", "")
                          for c in (data.get("rcsb_entity_source_organism") or [])}) \
               if data.get("rcsb_entity_source_organism") else ""
        out = {
            "pdb_id": pdb_id.upper(),
            "title": st.get("title"),
            "method": ", ".join(sorted({d.get("method", "?") for d in data.get("exptl", [])})),
            "resolution": (res[0] if isinstance(res, list) and res else res),
            "chains": chains,
            "organism": orgs,
            "space_group": (data.get("symmetry") or {}).get("space_group_name_H-M"),
            "pubmed": pmid,
            "url": f"https://www.rcsb.org/structure/{pdb_id.upper()}",
        }
        self.remember("RCSB-PDB", "structure", pdb_id.upper(), [out])
        return out

    def pdbe_summary(self, pdb_id: str) -> dict:
        data = self.get(f"{settings.pdbe_base}/summary/{pdb_id.lower()}")
        if isinstance(data, dict) and data.get(pdb_id.lower()):
            e = data[pdb_id.lower()][0]
            return {
                "pdb_id": pdb_id.upper(),
                "title": e.get("title"),
                "release_date": e.get("release_date"),
                "experimental_method": e.get("experimental_method"),
                "url": f"https://www.ebi.ac.uk/pdbe/entry/pdb/{pdb_id.lower()}",
            }
        return {"error": f"PDBe entry {pdb_id} не найден"}

    # ---------------------------------------------------------------- Ensembl
    def ensembl_gene(self, symbol: str, species: str = "homo_sapiens") -> dict:
        q = urllib.parse.quote(symbol)
        data = self.get(f"{settings.ensembl_base}/lookup/symbol/{species}/{q}",
                        {"content-type": "application/json"})
        if isinstance(data, dict) and data.get("id"):
            out = {
                "gene_id": data.get("id"),
                "symbol": data.get("display_name"),
                "biotype": data.get("biotype"),
                "description": data.get("description"),
                "chromosome": data.get("seq_region_name"),
                "start": data.get("start"),
                "end": data.get("end"),
                "strand": data.get("strand"),
                "url": f"https://www.ensembl.org/{species}/Gene/Lookup/{q}",
            }
            self.remember("Ensembl", "gene", symbol, [out])
            return out
        return {"error": f"Gen {symbol} не найден в Ensembl ({species})"}

    # --------------------------------------------------------------- Reactome
    def pathway_search(self, query: str, species: str = "Homo sapiens", rows: int = 5) -> list[dict]:
        query = translate_query(query)
        data = self.get(
            f"{settings.reactome_base}/search/query",
            {"query": query, "types": "Pathway", "species": species,
             "rows": rows, "start": 0},
        )
        out = []
        for g in (data.get("results", []) if isinstance(data, dict) else []):
            for d in g.get("entries", []):
                out.append(
                    {
                        "stid": d.get("stId"),
                        "name": d.get("displayName"),
                        "description": (d.get("summaries") or [{}])[0].get("text", "")[:400],
                        "url": f"https://reactome.org/content/detail/{d.get('stId')}",
                    }
                )
        if out:
            self.remember("Reactome", "pathway", query, out)
        return out

    # --------------------------------------------------------------- TreeBASE
    def treebase_lookup(self, query: str) -> dict:
        query = translate_query(query)
        """TreeBASE не имеет полноценного открытого JSON API — возвращаем
        справочную ссылку на поиск и подсказку по использованию."""
        q = urllib.parse.quote_plus(query)
        return {
            "source": "TreeBASE",
            "search_url": f"https://treebase.org/treebase-web/search/search.html?searchfor={q}",
            "note": "Деревья доступны для скачивания в Newick/Nexus через интерфейс TreeBASE; "
                    "для автоматического построения схем агент использует собственные данные NCBI.",
        }

    # --------------------------------------------------------------- OpenStax
    def openstax_books(self, match: str = "biology") -> list[dict]:
        data = self.get(
            f"{settings.openstax_base}/api/v2/search/books/",
            {"match": match, "page_size": 5},
        )
        out = []
        for b in (data.get("items", []) if isinstance(data, dict) else []):
            out.append(
                {
                    "title": b.get("title"),
                    "authors": [a.get("name") for a in b.get("authors", [])][:3],
                    "published": b.get("published"),
                    "cnx_id": b.get("cnx_id"),
                    "url": f"https://openstax.org/details/books/{b.get('slug', '')}",
                }
            )
        if out:
            self.remember("OpenStax", "textbook", match, out)
        return out

    # ------------------------------------------------- энциклопедический поиск
    def _wiki_get(self, lang: str, params: dict) -> Any:
        url = f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"User-Agent": settings.api_user_agent})
        try:
            with urllib.request.urlopen(req, timeout=settings.request_timeout,
                                        context=_SSL_CTX) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception:
            return {}

    def duckduckgo_define(self, query: str) -> list[dict]:
        """Энциклопедические определения по любому термину (бесплатно, без ключей):
        1) DuckDuckGo Instant Answer API; 2) Википедия API (ru + en).
        Используется как «умный запасной вариант», когда научные базы молчат."""
        out: list[dict] = []
        candidates = {query.strip()}
        tr = translate_query(query)
        if tr and tr != query:
            candidates.add(tr)

        # 1) DuckDuckGo Instant Answers
        for q in candidates:
            url = ("https://api.duckduckgo.com/?q=" + urllib.parse.quote(q[:200])
                   + "&format=json&no_html=1")
            req = urllib.request.Request(url, headers={"User-Agent": settings.api_user_agent})
            data: Any = {}
            try:
                with urllib.request.urlopen(req, timeout=settings.request_timeout,
                                            context=_SSL_CTX) as r:
                    data = json.loads(r.read().decode("utf-8", "replace"))
            except Exception:
                data = {}
            if isinstance(data, dict):
                abstract = data.get("AbstractText") or ""
                if abstract:
                    out.append({"title": data.get("Heading") or q,
                                "extract": abstract,
                                "source": data.get("AbstractSource") or "Wikipedia",
                                "url": data.get("AbstractURL") or ""})
                    break
                for t in (data.get("Topics") or [])[:2]:
                    txt = t.get("Text") or ""
                    if txt:
                        out.append({"title": q, "extract": txt,
                                    "source": "DuckDuckGo", "url": t.get("FirstURL", "")})
                if out:
                    break

        # 2) Википедия напрямую (ru и en) — поиск + первый абзац статьи
        if not out:
            for lang, q in (("ru", query), ("en", tr or query)):
                found = self._wiki_get(lang, {"action": "query", "format": "json",
                                              "list": "search", "srsearch": q[:200],
                                              "srlimit": 1, "srprop": ""})
                hits = found.get("query", {}).get("search", []) if isinstance(found, dict) else []
                if not hits:
                    continue
                title = hits[0].get("title", "")
                page = self._wiki_get(lang, {"action": "query", "format": "json",
                                             "prop": "extracts", "explaintext": 1,
                                             "exintro": 1, "redirects": 1, "titles": title})
                extract = ""
                for p in (page.get("query", {}).get("pages", {}) or {}).values():
                    extract = p.get("extract", "")
                if extract:
                    out.append({"title": title, "extract": extract[:1500],
                                "source": f"Wikipedia ({lang})",
                                "url": f"https://{lang}.wikipedia.org/wiki/"
                                       + urllib.parse.quote(title.replace(" ", "_"))})
                    break

        if out:
            self.remember("Encyclopedia", "definition", query, out[:1])
        return out


client = SciClient()

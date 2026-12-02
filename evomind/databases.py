"""EvoMind — клиент научных баз данных.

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
}


def translate_query(text: str) -> str:
    """Грубый RU→EN перевод через глоссарий: подставляем англоязычные термины."""
    low = text.lower()
    hits: list[str] = []
    for ru, en in GLOSSARY_RU_EN.items():
        if ru in low and en not in hits:
            hits.append(en)
    latin = re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", text)
    for w in latin:
        if w not in hits:
            hits.append(w)
    return " ".join(hits[:10]) or text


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


client = SciClient()

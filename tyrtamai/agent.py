"""TyrtamAI — ядро автономного агента.

Цикл: восприятие вопроса → план (LLM function-calling или эвристический
планировщик) → действие (запросы к научным БД) → память (SQLite + Markdown)
→ ответ. Агент также умеет автономно «гулять» по темам (explore), накапливая
базу знаний, и выгружать её в Markdown для зеркала в GitHub.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import random
from typing import Any, Optional

from .config import settings
from .databases import client
from . import llm

TOPICS = [
    "abiogenesis origin of life hydrothermal vent",
    "LUCA last universal common ancestor genome",
    "evolution of bioluminescence luciferase",
    "endosymbiotic theory mitochondria origin",
    "horizontal gene transfer prokaryotes evolution",
    "evolution of eye opsin genes",
    "molecular evidence for evolution cytochrome c",
    "Cambrian explosion Hox genes",
    "feather evolution dinosaurs keratin",
    "convergent evolution echolocation bat dolphin",
    "epigenetics inheritance evolution",
    "phylogenomics birds reptiles dinosaurs",
]


class TyrtamAIAgent:
    def __init__(self, db_path: Optional[str] = None):
        path = db_path or settings.db_path
        if path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = client if (db_path in (None, "")) else type(client)(path)
        self.history: list[dict] = []
        self.memory_dir = os.path.join(os.path.dirname(path) or "data", "memory")
        os.makedirs(self.memory_dir, exist_ok=True)

    # ------------------------------------------------------------- инструменты
    def dispatch(self, tool: str, args: dict) -> Any:
        fn = getattr(self.db, tool, None)
        if fn is None:
            return {"error": f"неизвестный инструмент {tool}"}
        try:
            return fn(**args)
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

    # ------------------------------------------------------------------ ответ
    def ask(self, question: str) -> str:
        plan = llm.autonomous_plan(question, self.db)

        # 1) сначала пробуем LLM-режим (если есть ключ)
        answer = llm.llm_answer(question, self.dispatch, history=self.history[-6:])
        mode = "LLM"
        if answer is None:
            # 2) автономный режим: планировщик + сборщик
            results = [(tool, args, self.dispatch(tool, args)) for tool, args in plan]
            answer = llm.render_answer(question, results)
            mode = "autonomous"

        self.history.append({"role": "user", "content": question})
        self.history.append({"role": "assistant", "content": answer})
        self._save_memory(question, answer, plan, mode)
        return answer

    # ------------------------------------------------------- авто-исследование
    def explore(self, n: int = 3) -> list[str]:
        """Автономная накопительная сессия: случайные темы из области компетенции."""
        log = []
        for topic in random.sample(TOPICS, min(n, len(TOPICS))):
            q = f"Research: {topic}"
            steps = [
                ("papers", {"query": topic, "rows": 4}),
                ("pubmed_search", {"term": topic, "retmax": 3}),
                ("uniprot", {"query": topic.split()[0] + " " + topic.split()[1] if len(topic.split()) > 1 else topic}),
            ]
            results = [(t, a, self.dispatch(t, a)) for t, a in steps]
            summary = llm.render_answer(q, results)
            self._save_memory(q, summary, steps, "explore")
            log.append(f"[explore] {topic}: +{len(results)} запросов")
        return log

    # ------------------------------------------------------------------ память
    def _save_memory(self, question: str, answer: str, plan, mode: str) -> None:
        ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        fname = os.path.join(self.memory_dir, f"{ts}.md")
        with open(fname, "w", encoding="utf-8") as f:
            f.write(f"# TyrtamAI session\n\n- time: {ts}\n- mode: {mode}\n"
                    f"- plan: {json.dumps([p[0] for p in plan], ensure_ascii=False)}\n\n"
                    f"## Question\n\n{question}\n\n## Answer\n\n{answer}\n")

    def export_knowledge(self) -> str:
        """Выгрузка накопленной базы знаний в Markdown (для git-зеркала)."""
        rows = self.db.conn.execute(
            "SELECT ts, source, kind, query, payload FROM findings ORDER BY id DESC LIMIT 500"
        ).fetchall()
        out = ["# TyrtamAI knowledge base", "",
               f"_Обновлено: {dt.datetime.now().isoformat(timespec='seconds')}. "
               f"Записей: {len(rows)}._", ""]
        cur = None
        for ts, source, kind, query, payload in rows:
            if source != cur:
                out += [f"## {source}", ""]
                cur = source
            day = dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
            try:
                items = json.loads(payload)
            except json.JSONDecodeError:
                items = []
            briefs = []
            for it in (items if isinstance(items, list) else [items])[:5]:
                if not isinstance(it, dict):
                    continue
                title = it.get("title") or it.get("protein") or it.get("symbol") or it.get("name") or query
                link = it.get("url") or ""
                pid = it.get("pmid") or it.get("pdb_id") or it.get("accession") or it.get("stid") or ""
                briefs.append(f"- `{pid}` [{str(title)[:140]}]({link})".replace("](None)", "]"))
            out += [f"### {day} — «{query[:70]}»"] + briefs + [""]
        return "\n".join(out)

    def snapshot(self) -> dict:
        return {"stats": self.db.stats(), "history_turns": len(self.history)}

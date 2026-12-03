"""TyrtamAI — веб-интерфейс (Flask).

Запуск:  python -m app.server   (порт 8000)
Эндпоинты:
  GET  /                 — чат-интерфейс
  POST /api/ask          — вопрос агенту {question}
  POST /api/explore      — автономная исследовательская сессия {n}
  GET  /api/stats        — состояние базы знаний
  GET  /api/knowledge    — выгрузка БЗ в Markdown
"""
from __future__ import annotations

try:
    import markdown as md_lib  # опционально
except ImportError:
    md_lib = None
from flask import Flask, jsonify, render_template, request

from tyrtamai.agent import TyrtamAIAgent

app = Flask(__name__)
agent = TyrtamAIAgent()


def to_html(text: str) -> str:
    try:
        return md_lib.markdown(text, extensions=["tables", "fenced_code", "nl2br"])
    except Exception:
        return "<pre>" + text.replace("<", "&lt;") + "</pre>"


@app.route("/")
def index():
    return render_template("index.html", snapshot=agent.snapshot())


@app.route("/api/ask", methods=["POST"])
def ask():
    data = request.get_json(force=True)
    q = (data.get("question") or "").strip()
    if not q:
        return jsonify({"error": "пустой вопрос"}), 400
    answer = agent.ask(q)
    return jsonify({"answer": answer, "html": to_html(answer), "stats": agent.snapshot()})


@app.route("/api/explore", methods=["POST"])
def explore():
    data = request.get_json(silent=True) or {}
    n = int(data.get("n", 3))
    log = agent.explore(n)
    return jsonify({"log": log, "stats": agent.snapshot()})


@app.route("/api/stats")
def stats():
    return jsonify(agent.snapshot())


@app.route("/api/knowledge")
def knowledge():
    return agent.export_knowledge(), 200, {"Content-Type": "text/markdown; charset=utf-8"}


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)

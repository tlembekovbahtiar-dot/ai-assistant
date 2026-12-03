"""TyrtamAI — CLI автономного агента.

Использование:
  python -m tyrtamai.cli ask "Как эволюционировал глаз?"
  python -m tyrtamai.cli explore --n 3
  python -m tyrtamai.cli knowledge > KNOWLEDGE.md
  python -m tyrtamai.cli chat          # интерактивный режим
"""
from __future__ import annotations

import argparse
import sys

from tyrtamai.agent import TyrtamAIAgent


def main() -> int:
    ap = argparse.ArgumentParser(prog="tyrtamai", description="TyrtamAI — автономный ИИ-агент по эволюционной биологии")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ask = sub.add_parser("ask", help="задать вопрос агенту")
    p_ask.add_argument("question", nargs="+")

    p_exp = sub.add_parser("explore", help="автономная исследовательская сессия")
    p_exp.add_argument("--n", type=int, default=3)

    sub.add_parser("knowledge", help="выгрузить базу знаний в Markdown")
    sub.add_parser("stats", help="состояние базы знаний")
    sub.add_parser("chat", help="интерактивный режим")

    a = ap.parse_args()
    agent = TyrtamAIAgent()

    if a.cmd == "ask":
        print(agent.ask(" ".join(a.question)))
    elif a.cmd == "explore":
        for line in agent.explore(a.n):
            print(line)
        print("stats:", agent.snapshot()["stats"])
    elif a.cmd == "knowledge":
        print(agent.export_knowledge())
    elif a.cmd == "stats":
        print(agent.snapshot())
    elif a.cmd == "chat":
        print("TyrtamAI online. 'exit' — выход.")
        while True:
            try:
                q = input("\nВы: ").strip()
            except EOFError:
                break
            if q.lower() in ("exit", "quit", "выход"):
                break
            if q:
                print(agent.ask(q))
    return 0


if __name__ == "__main__":
    sys.exit(main())

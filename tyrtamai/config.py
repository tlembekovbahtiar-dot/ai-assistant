"""TyrtamAI — конфигурация агента.

Все настройки читаются из переменных окружения (см. .env.example).
Агент работает без внешних ключей: LLM-бэкенд определяется автоматически,
научные базы данных доступны через открытые API.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


@dataclass
class Settings:
    # --- LLM-бэкенд -----------------------------------------------------
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY"))
    openai_base_url: str = field(default_factory=lambda: _env("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    model: str = field(default_factory=lambda: _env("TYRTAMAI_MODEL", "gpt-4o-mini"))

    # --- GitHub (для пуша и зеркала БД) ----------------------------------
    github_token: str = field(default_factory=lambda: _env("GITHUB_TOKEN"))
    github_repo: str = field(default_factory=lambda: _env("GITHUB_REPO", "tlembekovbahtiar-dot/ai-assistant"))

    # --- Научные источники (публичные API, ключи не нужны) ---------------
    ncbi_api_key: str = field(default_factory=lambda: _env("NCBI_API_KEY"))
    ncbi_base: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    europepmc_base: str = "https://www.ebi.ac.uk/europepmc/webservices/rest"
    uniprot_base: str = "https://rest.uniprot.org"
    rcsb_base: str = "https://data.rcsb.org/rest/v1/core"
    pdbe_base: str = "https://www.ebi.ac.uk/pdbe/api/pdb/entry"
    ensembl_base: str = "https://rest.ensembl.org"
    reactome_base: str = "https://reactome.org/ContentService"
    ebi_search_base: str = "https://www.ebi.ac.uk/ebisearch/ws/rest"
    treebase_base: str = "https://treebase.org/treebase-web"
    openalex_base: str = "https://api.openalex.org"
    crossref_base: str = "https://api.crossref.org"
    openstax_base: str = "https://openstax.org"
    nature_mirror_base: str = "https://www.nature.com/articles"  # ссылки на статьи Nature/Science идут через DOI/CrossRef/OpenAlex

    # --- Хранилище -------------------------------------------------------
    db_path: str = field(default_factory=lambda: _env("TYRTAMAI_DB", "data/tyrtamai.db"))
    log_path: str = field(default_factory=lambda: _env("TYRTAMAI_LOG", "data/agent.log"))

    # --- Поведение агента -------------------------------------------------
    max_steps: int = field(default_factory=lambda: int(_env("TYRTAMAI_MAX_STEPS", "8")))
    request_timeout: int = 25
    user_agent: str = "TyrtamAI/1.0 (autonomous research assistant; contact: tlembekovbahtiar-dot)"
    api_user_agent: str = _env("TYRTAMAI_UA",
        "TyrtamAIBot/1.0 (https://github.com/tlembekovbahtiar-dot/ai-assistant; research agent)")
    contact_email: str = _env("TYRTAMAI_CONTACT", "tyrtamai.agent@gmail.com")

    def llm_available(self) -> bool:
        return bool(self.openai_api_key)


settings = Settings()

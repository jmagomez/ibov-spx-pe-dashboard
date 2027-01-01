"""Ultima carteira do Ibovespa coletada de verdade, para quando a B3 recusa.

Ver o porque em src/config.py, bloco COMPOSICAO_CACHE. O cache nao mascara a
falha: quem o usa marca o estagio como degradado.
"""
from __future__ import annotations

import datetime as dt
import json
import logging

import pandas as pd

from ..config import COMPOSICAO_CACHE, COMPOSICAO_CACHE_META, MAX_STALE_DAYS_COMPOSICAO
from .b3 import idade_do_cache

log = logging.getLogger(__name__)


def inicio_da_vigencia(dia: dt.date) -> dt.date:
    """Primeira segunda-feira de janeiro, maio ou setembro que ja passou em `dia`."""
    inicios = []
    for ano in (dia.year - 1, dia.year):
        for mes in (1, 5, 9):
            primeiro = dt.date(ano, mes, 1)
            inicios.append(primeiro + dt.timedelta(days=-primeiro.weekday() % 7))
    return max(i for i in inicios if i <= dia)


def salvar(comp: pd.DataFrame) -> None:
    """Grava a coleta boa, com o redutor e a data que vieram no cabecalho."""
    if comp is None or comp.empty:
        return
    COMPOSICAO_CACHE.parent.mkdir(parents=True, exist_ok=True)
    comp.to_csv(COMPOSICAO_CACHE, index=False)
    meta = {
        "coletado_em_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        **{k: comp.attrs[k] for k in ("redutor", "qtd_teorica_total", "data_carteira")
           if k in comp.attrs},
    }
    COMPOSICAO_CACHE_META.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8")


def carregar(hoje: dt.date | None = None) -> tuple[pd.DataFrame, dict]:
    """(carteira, metadados) da ultima coleta real, ou (vazio, {}).

    Carteira de vigencia anterior e tratada como AUSENTE: os papeis e os pesos
    seriam os do quadrimestre passado, com aparencia de atuais.
    """
    hoje = hoje or dt.datetime.now(dt.timezone.utc).date()
    try:
        meta = json.loads(COMPOSICAO_CACHE_META.read_text(encoding="utf-8"))
        data_carteira = dt.date.fromisoformat(meta["data_carteira"])
        comp = pd.read_csv(COMPOSICAO_CACHE, dtype={"codigo": str})
    except (OSError, ValueError, KeyError) as exc:
        log.warning("cache da carteira indisponível: %s", exc)
        return pd.DataFrame(), {}
    agora = dt.datetime.combine(hoje, dt.time(23, 59), tzinfo=dt.timezone.utc)
    idade = idade_do_cache(meta, agora)
    if (comp.empty or idade is None or idade > MAX_STALE_DAYS_COMPOSICAO
            or data_carteira < inicio_da_vigencia(hoje)):
        log.warning("cache da carteira descartado (carteira de %s, idade=%s dias)",
                    data_carteira, idade)
        return pd.DataFrame(), {}
    comp.attrs.update({k: meta[k] for k in ("redutor", "qtd_teorica_total", "data_carteira")
                       if k in meta})
    meta["idade_dias"] = idade
    return comp, meta

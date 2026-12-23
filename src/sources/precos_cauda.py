"""Ultima barra ausente no provedor: busca so a ponta, em outra consulta REAL.

O Yahoo as vezes deixa de entregar o fechamento do ultimo pregao na serie longa
(`period="max"`), mesmo horas depois de a bolsa fechar. Medido no historico do
status.json:

  16/12/2026 05:32 UTC -- serie parada em 14/12 (faltou 15/12), nos dois indices;
  23/12/2026 00:12 UTC -- S&P 500 perdeu 22/12 e o Ibovespa, na mesma execucao, nao;
  23/12/2026 12:44 UTC -- os dois parados em 21/12.

A ausencia e intermitente e anterior as atualizacoes de dependencia de 22/12.
A causa do lado do Yahoo nao foi determinada; por isso a consulta curta registra
se a barra veio com fechamento NULO ou se nem veio.

O que este modulo NAO faz: estimar, repetir o ultimo preco ou aceitar barra de
pregao em curso. So acrescenta fechamento que alguma fonte publicou, e so quando
ela concorda com a serie principal nas datas em comum.
"""
from __future__ import annotations

import logging

import pandas as pd
from zoneinfo import ZoneInfo

from . import prices

log = logging.getLogger(__name__)

# Fechamento do mesmo indice, no mesmo dia, tem de ser o mesmo numero; a folga
# cobre so arredondamento (o FRED publica 2 casas, o Yahoo 6).
TOLERANCIA_RELATIVA = 1e-5
# Datas em comum exigidas antes de confiar na emenda.
MIN_DATAS_EM_COMUM = 3


def ultimo_dia_util(indice: str, agora: pd.Timestamp | None = None) -> pd.Timestamp:
    """Ultimo dia de semana ja encerrado na praca. Nao conhece feriado, de proposito."""
    agora = pd.Timestamp.now(tz="UTC") if agora is None else agora
    fuso = ZoneInfo(prices.FUSO_DA_PRACA[indice])
    hoje = agora.tz_convert(fuso).tz_localize(None).normalize()
    return hoje - pd.offsets.BDay(1)


def _yfinance_curto(indice: str) -> tuple[pd.Series, list[str]]:
    """Ultimo mes no yfinance, com a lista de datas que vieram com fechamento nulo."""
    import yfinance as yf

    df = yf.Ticker(prices.SYMBOLS[indice]["yahoo"]).history(
        period="1mo", interval="1d", auto_adjust=False, actions=False,
        timeout=45, raise_errors=True)
    s = df["Close"]
    # A data da barra e a data LOCAL da bolsa: tira o fuso sem converter.
    s.index = pd.DatetimeIndex(s.index.tz_localize(None)).normalize()
    nulas = [str(d.date()) for d in s.index[s.isna()]]
    return prices._limpar(s), nulas


def emendar(principal: pd.Series, outra: pd.Series) -> pd.Series:
    """Datas de `outra` posteriores ao fim de `principal`; vazia se as duas discordam."""
    comuns = principal.index.intersection(outra.index)[-10:]
    if len(comuns) < MIN_DATAS_EM_COMUM:
        return outra.iloc[0:0]
    desvio = (outra.loc[comuns] / principal.loc[comuns] - 1).abs().max()
    if not desvio <= TOLERANCIA_RELATIVA:
        log.warning("emenda recusada: desvio de %.6f nas datas em comum", desvio)
        return outra.iloc[0:0]
    return outra[outra.index > principal.index.max()]


def fetch_index_close(indice: str, agora: pd.Timestamp | None = None):
    """(serie, detalhe, aviso, degradado): prices.fetch_index_close + ponta que faltar."""
    s, desc = prices.fetch_index_close(indice)
    esperado = ultimo_dia_util(indice, agora)
    if s.index.max() >= esperado:
        return s, desc, "", False

    notas = []
    fontes = ["yfinance_curto"] + [p for p in prices.ORDEM if p != "yfinance"]
    for fonte in fontes:
        try:
            if fonte == "yfinance_curto":
                outra, nulas = _yfinance_curto(indice)
                if nulas:
                    notas.append(f"{fonte}: fechamento NULO em {', '.join(nulas[-3:])}")
            else:
                outra = prices._limpar(prices.PROVEDORES[fonte](indice))
            novas = emendar(s, prices.somente_consolidado(outra, indice, agora))
        except Exception as exc:  # noqa: BLE001
            notas.append(f"{fonte}: {str(exc)[:80]}")
            continue
        if novas.empty:
            notas.append(f"{fonte}: ultima barra {outra.index.max().date() if len(outra) else '-'}")
            continue
        datas = ", ".join(str(d.date()) for d in novas.index)
        completa = pd.concat([s, novas]).sort_index()
        completa.name = indice
        desc = f"{desc}; {datas} veio de {fonte} (ausente na serie longa)"
        outra_fonte = fonte != "yfinance_curto"
        aviso = (f"{indice}: o fechamento de {datas} nao veio na serie principal do Yahoo e foi "
                 f"obtido de {fonte}, que coincide com ela nas datas em comum."
                 if outra_fonte else "")
        return completa, desc, aviso, outra_fonte

    aviso = (f"{indice}: nenhuma fonte trouxe o fechamento de {esperado.date()}; a serie termina em "
             f"{s.index.max().date()}. Pode ser feriado na praca ou ausencia na fonte -- "
             + " | ".join(notas))
    return s, f"{desc}; sem barra de {esperado.date()}", aviso, False

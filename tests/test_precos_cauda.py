"""Ultimo pregao ausente na serie longa do Yahoo (casos de 16/12 e 23/12/2026)."""
from __future__ import annotations

import pandas as pd
import pytest

from src.sources import precos_cauda, prices
from src.sources.http import SourceUnavailable

AGORA = pd.Timestamp("2026-12-23 12:44", tz="UTC")  # quarta, 07h44 em Nova York


def _serie(**dias):
    return pd.Series(list(dias.values()), dtype="float64",
                     index=pd.to_datetime([f"2026-12-{d[1:]}" for d in dias]))


LONGA = _serie(d16=100.0, d17=101.0, d18=102.0, d21=103.0)


def _falha(_):
    raise SourceUnavailable("fora do ar")


@pytest.fixture
def rede(monkeypatch):
    monkeypatch.setattr(prices, "fetch_index_close", lambda i: (LONGA.copy(), "provedor: yfinance"))
    monkeypatch.setattr(prices, "PROVEDORES", {p: _falha for p in prices.ORDEM})
    monkeypatch.setattr(precos_cauda, "_yfinance_curto", lambda i: (LONGA.copy(), []))
    return monkeypatch


def test_serie_em_dia_nao_consulta_mais_ninguem(rede):
    rede.setattr(precos_cauda, "_yfinance_curto", lambda i: pytest.fail("consulta desnecessaria"))
    s, desc, aviso, degradado = precos_cauda.fetch_index_close(
        "spx", pd.Timestamp("2026-12-22 18:00", tz="UTC"))
    assert s.equals(LONGA) and not aviso and not degradado


def test_segunda_feira_espera_a_sexta():
    assert precos_cauda.ultimo_dia_util("spx", pd.Timestamp("2026-12-21 15:00", tz="UTC")) \
        == pd.Timestamp("2026-12-18")


def test_janela_curta_completa_e_ignora_o_pregao_em_curso(rede):
    curta = pd.concat([LONGA, _serie(d22=104.0, d23=999.0)])
    rede.setattr(precos_cauda, "_yfinance_curto", lambda i: (curta, []))
    s, desc, aviso, degradado = precos_cauda.fetch_index_close("spx", AGORA)
    assert s.index.max() == pd.Timestamp("2026-12-22") and s.iloc[-1] == 104.0
    assert "2026-12-22 veio de yfinance_curto" in desc and not degradado


def test_outro_provedor_completa_e_fica_degradado(rede):
    rede.setitem(prices.PROVEDORES, "fred", lambda i: pd.concat([LONGA, _serie(d22=104.0)]))
    s, desc, aviso, degradado = precos_cauda.fetch_index_close("spx", AGORA)
    assert s.iloc[-1] == 104.0 and degradado and "fred" in aviso


def test_fonte_que_discorda_nao_emenda(rede):
    rede.setitem(prices.PROVEDORES, "fred", lambda i: pd.concat([LONGA * 1.001, _serie(d22=104.0)]))
    s, _, aviso, _ = precos_cauda.fetch_index_close("spx", AGORA)
    assert s.equals(LONGA) and "2026-12-22" in aviso


def test_sem_fonte_nao_inventa_e_diz_que_o_fechamento_veio_nulo(rede):
    rede.setattr(precos_cauda, "_yfinance_curto", lambda i: (LONGA.copy(), ["2026-12-22"]))
    s, desc, aviso, degradado = precos_cauda.fetch_index_close("spx", AGORA)
    assert s.equals(LONGA) and not degradado
    assert "NULO em 2026-12-22" in aviso and "feriado" in aviso

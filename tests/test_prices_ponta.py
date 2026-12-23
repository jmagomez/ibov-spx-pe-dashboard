"""Provedor que atrasa nao falha: a serie tem de ser completada, ou dizer o que falta.

Caso real (23/12/2026, 12h UTC): o Yahoo nao mandou o fechamento de 22/12.
"""
from __future__ import annotations

import pandas as pd
import pytest

from src.sources import prices

AGORA = pd.Timestamp("2026-12-23 12:44", tz="UTC")


def _s(**dias):
    return pd.Series([float(v) for v in dias.values()],
                     index=pd.to_datetime([f"2026-12-{d[1:]}" for d in dias]))


BASE = _s(d17=100, d18=101, d21=102)


def _fontes(monkeypatch, cinco_dias, stooq):
    def fonte(valor):
        def f(*_a, **_k):
            if isinstance(valor, Exception):
                raise valor
            return valor
        return f
    monkeypatch.setattr(prices, "_via_yfinance", fonte(cinco_dias))
    monkeypatch.setitem(prices.PROVEDORES, "stooq", fonte(stooq))


def test_completa_com_a_janela_curta_e_diz_quem(monkeypatch):
    _fontes(monkeypatch, _s(d18=101, d21=102, d22=103), AssertionError("nao devia chamar"))
    s, nota = prices.completar_ponta(BASE, "spx", AGORA)
    assert s.index.max() == pd.Timestamp("2026-12-22") and s.iloc[-1] == 103
    assert len(s) == 4 and "2026-12-22 completado por yfinance 5d" in nota


def test_cai_para_o_stooq(monkeypatch):
    _fontes(monkeypatch, _s(d18=101, d21=102), _s(d18=101, d21=102, d22=103))
    s, nota = prices.completar_ponta(BASE, "ibov", AGORA)
    assert s.iloc[-1] == 103 and "stooq" in nota


@pytest.mark.parametrize("extra", [
    _s(d18=101, d21=110, d22=103),   # diverge num dia em comum
    _s(d21=102, d22=103),            # so um dia em comum: nao da para conferir
    RuntimeError("fora do ar"),
])
def test_sem_conferencia_nao_aceita_e_avisa(monkeypatch, extra):
    _fontes(monkeypatch, extra, extra)
    s, nota = prices.completar_ponta(BASE, "spx", AGORA)
    assert s.equals(BASE) and "SEM barra de 2026-12-22" in nota


def test_barra_do_pregao_em_curso_nao_entra(monkeypatch):
    _fontes(monkeypatch, _s(d18=101, d21=102, d22=103, d23=999), RuntimeError())
    s, _ = prices.completar_ponta(BASE, "spx", AGORA)
    assert s.index.max() == pd.Timestamp("2026-12-22")


@pytest.mark.parametrize("serie", [_s(d21=102, d22=103), _s(d01=90, d02=91)])
def test_em_dia_ou_muito_velha_nao_busca(monkeypatch, serie):
    _fontes(monkeypatch, AssertionError(), AssertionError())
    s, nota = prices.completar_ponta(serie, "spx", AGORA)
    assert s is serie and nota == ""


def test_segunda_feira_espera_a_sexta(monkeypatch):
    _fontes(monkeypatch, AssertionError(), AssertionError())
    s, nota = prices.completar_ponta(_s(d17=100, d18=101), "spx",
                                     pd.Timestamp("2026-12-21 12:00", tz="UTC"))
    assert nota == ""

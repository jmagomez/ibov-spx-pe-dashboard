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


def _fontes(monkeypatch, cinco_dias, stooq, oficial=RuntimeError("oficial fora"),
            negocio=RuntimeError("sem negocio")):
    def fonte(valor):
        def f(*_a, **_k):
            if isinstance(valor, Exception):
                raise valor
            return valor
        return f
    monkeypatch.setattr(prices, "_via_yfinance", fonte(cinco_dias))
    monkeypatch.setitem(prices.PROVEDORES, "stooq", fonte(stooq))
    monkeypatch.setattr(prices, "_via_b3", fonte(oficial))
    monkeypatch.setattr(prices, "_via_ultimo_negocio", fonte(negocio))
    monkeypatch.setattr(prices, "_via_fred_curto", fonte(oficial))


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


@pytest.mark.parametrize("indice,nome", [("ibov", "B3"), ("spx", "FRED")])
def test_a_fonte_oficial_vem_primeiro(monkeypatch, indice, nome):
    _fontes(monkeypatch, AssertionError(), AssertionError(), _s(d18=101, d21=102, d22=103))
    s, nota = prices.completar_ponta(BASE, indice, AGORA)
    assert s.iloc[-1] == 103 and f"completado por {nome}" in nota


def test_a_nota_diz_por_que_cada_fonte_nao_completou(monkeypatch):
    _fontes(monkeypatch, _s(d18=101, d21=102), _s(d18=101, d21=110, d22=103))
    _, nota = prices.completar_ponta(BASE, "ibov", AGORA)
    assert "B3 falhou" in nota and "yfinance 5d vai so ate 2026-12-21" in nota
    assert "stooq diverge" in nota


def test_grade_da_b3():
    grade = {"results": [{"day": 21, "rateValue11": "160.000,10", "rateValue12": "167.388,25"},
                         {"day": 22, "rateValue11": None, "rateValue12": "165.900,00"},
                         {"day": 31, "rateValue11": None, "rateValue12": None}]}
    s = prices.b3._parse_fechamento_indice(grade, 2026)
    assert s[pd.Timestamp("2026-12-21")] == 167388.25 and len(s) == 3
    with pytest.raises(prices.SourceUnavailable):
        prices.b3._parse_fechamento_indice({"results": None}, 2026)


def test_janeiro_sobrevive_a_grade_nova_vazia(monkeypatch):
    def anual(ano):
        if ano == 2027:
            raise prices.SourceUnavailable("vazia")
        return _s(d21=102, d22=103)
    monkeypatch.setattr(prices.b3, "fetch_ibov_fechamento", anual)
    s = prices._via_b3("ibov", pd.Timestamp("2027-01-04 12:00", tz="UTC"))
    assert len(s) == 2


def test_ultimo_negocio_antes_do_stooq(monkeypatch):
    _fontes(monkeypatch, _s(d18=101, d21=102), AssertionError(),
            negocio=_s(d18=101, d21=102, d22=103))
    s, nota = prices.completar_ponta(BASE, "spx", AGORA)
    assert s.iloc[-1] == 103 and "completado por ultimo negocio do Yahoo" in nota


class _Papel:
    """yfinance.Ticker com a barra de 22/12 nula, como veio em 23/12/2026."""

    quando = pd.Timestamp("2026-12-22 16:50", tz="America/New_York")

    def __init__(self, _simbolo):
        self.history_metadata = {"regularMarketPrice": 103.0, "regularMarketTime": self.quando}

    def history(self, **_k):
        idx = pd.DatetimeIndex(["2026-12-18", "2026-12-21", "2026-12-22"],
                               tz="America/New_York")
        return pd.DataFrame({"Close": [101.0, 102.0, None]}, index=idx)


@pytest.mark.parametrize("quando,ultimo", [
    (pd.Timestamp("2026-12-22 16:50", tz="America/New_York"), "2026-12-22"),
    (int(pd.Timestamp("2026-12-22 16:50", tz="America/New_York").timestamp()), "2026-12-22"),
    # Bolsa aberta: o negocio e de hoje, nao e fechamento, e nao pode entrar.
    (pd.Timestamp("2026-12-23 09:31", tz="America/New_York"), "2026-12-21"),
])
def test_negocio_so_vale_de_pregao_encerrado(monkeypatch, quando, ultimo):
    import yfinance
    monkeypatch.setattr(_Papel, "quando", quando)
    monkeypatch.setattr(yfinance, "Ticker", _Papel)
    fora = RuntimeError("fora")
    monkeypatch.setattr(prices, "_via_fred_curto", lambda *_: (_ for _ in ()).throw(fora))
    monkeypatch.setitem(prices.PROVEDORES, "stooq", lambda *_: (_ for _ in ()).throw(fora))
    s, _ = prices.completar_ponta(BASE, "spx", pd.Timestamp("2026-12-23 14:32", tz="UTC"))
    assert s.index.max() == pd.Timestamp(ultimo)


def test_barra_faltando_vira_aviso(monkeypatch):
    from src import build
    _fontes(monkeypatch, _s(d18=101, d21=102), RuntimeError("html"))
    _, nota = prices.completar_ponta(BASE, "spx", AGORA)
    status = build.Status()
    build._avisar_barra_faltando(status, "precos_spx", "provedor: yfinance" + nota)
    build._avisar_barra_faltando(status, "precos_ibov", "provedor: yfinance; 4208 pregoes")
    (aviso,) = status.avisos
    assert aviso.startswith("precos_spx: SEM barra de 2026-12-22 (feriado")

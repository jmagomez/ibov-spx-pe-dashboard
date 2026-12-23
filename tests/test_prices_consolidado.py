"""Barra do dia em curso nao e fechamento.

Caso real (22/12/2026): execucoes entre 15h e 19h UTC gravaram o preco intradiario
do S&P 500 como o fechamento do dia (7.302, 7.309, 7.310, 7.306, 7.312) -- o valor
mudava a cada execucao porque o pregao ainda estava aberto.
"""
from __future__ import annotations

import pandas as pd

from src.sources.prices import somente_consolidado

_S = pd.Series([1.0, 2.0, 3.0], index=pd.to_datetime(["2026-12-18", "2026-12-21", "2026-12-22"]))


def _utc(txt):
    return pd.Timestamp(txt, tz="UTC")


def test_durante_o_pregao_a_barra_do_dia_sai():
    # 18h UTC = 13h em Nova York, 22/12: bolsa aberta
    assert list(somente_consolidado(_S, "spx", _utc("2026-12-22 18:00")).index.strftime("%Y-%m-%d")) \
        == ["2026-12-18", "2026-12-21"]


def test_depois_da_meia_noite_local_o_fechamento_entra():
    # 05:00 UTC de 23/12 = 00h em Nova York
    assert somente_consolidado(_S, "spx", _utc("2026-12-23 05:00")).index.max() == pd.Timestamp("2026-12-22")


def test_as_23h_utc_ainda_e_22_em_nova_york():
    # 23:44 UTC = 18h44 em Nova York: o pregao fechou, mas o criterio e a data, nao o horario
    assert somente_consolidado(_S, "spx", _utc("2026-12-22 23:44")).index.max() == pd.Timestamp("2026-12-21")


def test_fuso_do_ibov_e_o_de_sao_paulo():
    # 02:30 UTC de 23/12 = 23h30 de 22/12 em Sao Paulo: 22/12 ainda e "hoje"
    assert somente_consolidado(_S, "ibov", _utc("2026-12-23 02:30")).index.max() == pd.Timestamp("2026-12-21")
    assert somente_consolidado(_S, "ibov", _utc("2026-12-23 03:30")).index.max() == pd.Timestamp("2026-12-22")

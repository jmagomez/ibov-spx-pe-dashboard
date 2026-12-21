"""Aviso ANTES de a serie esvaziar, nao depois.

O aviso que ja existia explicava um grafico que tinha acabado de ficar vazio.
Este existe para dar tempo de agir -- e passou a importar de verdade quando a
Shiller virou a fonte definitiva do LPA do S&P 500: com teto de 210 dias e o
dado parado em 01/06/2026, a serie fica a sete dias de sumir sem que nada no
painel diga isso. Ver CLAUDE.md, armadilha do bloqueio da S&P DJI.
"""
from __future__ import annotations

import pandas as pd

from src.build import (AVISO_VENCIMENTO_DIAS, Status, _antecedencia_do_aviso,
                       _registrar_vigencia)


def _mensal(ate: str, n: int = 6) -> pd.Series:
    idx = pd.date_range(end=pd.Timestamp(ate), periods=n, freq="MS")
    return pd.Series(range(n), index=idx, dtype=float)


def _pregoes(ate: str, n: int = 40) -> pd.DatetimeIndex:
    return pd.bdate_range(end=pd.Timestamp(ate), periods=n)


class TestAvisoAntesDeVencer:
    def test_avisa_quando_falta_pouco(self):
        """Dado vence em 10 dias: o aviso sai, com o prazo escrito."""
        status = Status()
        serie = _mensal("2026-06-01")
        # teto tal que o vencimento caia 10 dias depois do ultimo pregao
        ultimo = pd.Timestamp("2026-12-18")
        teto = (ultimo - pd.Timestamp("2026-06-01")).days + 10
        _registrar_vigencia(status, "eps_spx", serie, 0, teto, _pregoes("2026-12-18"))
        assert len(status.avisos) == 1
        texto = status.avisos[0]
        assert "vence em" in texto
        assert "10 dia(s)" in texto
        assert "VAZIO" in texto
        # Nao pode se confundir com o aviso de ja vencido.
        assert "venceu ha" not in texto
        assert status.vigencias[0]["vencida"] is False

    def test_nao_avisa_quando_ainda_ha_folga(self):
        """Folga maior que a antecedencia: silencio e a resposta certa."""
        status = Status()
        serie = _mensal("2026-06-01")
        ultimo = pd.Timestamp("2026-12-18")
        teto = (ultimo - pd.Timestamp("2026-06-01")).days + AVISO_VENCIMENTO_DIAS + 5
        _registrar_vigencia(status, "eps_spx", serie, 0, teto, _pregoes("2026-12-18"))
        assert status.avisos == []
        assert status.vigencias[0]["vencida"] is False

    def test_ja_vencido_continua_dizendo_que_venceu(self):
        """O aviso novo nao pode substituir o antigo: sao fatos diferentes."""
        status = Status()
        serie = _mensal("2026-06-01")
        ultimo = pd.Timestamp("2026-12-18")
        teto = (ultimo - pd.Timestamp("2026-06-01")).days - 5
        _registrar_vigencia(status, "eps_spx", serie, 0, teto, _pregoes("2026-12-18"))
        assert len(status.avisos) == 1
        assert "venceu ha 5 dias" in status.avisos[0]
        assert status.vigencias[0]["vencida"] is True

    def test_na_fronteira_exata_avisa(self):
        """Exatamente na antecedencia: avisa. Fronteira fechada, de proposito --
        um dia a menos de aviso custa mais do que um aviso a mais."""
        status = Status()
        serie = _mensal("2026-06-01")
        ultimo = pd.Timestamp("2026-12-18")
        teto = (ultimo - pd.Timestamp("2026-06-01")).days + AVISO_VENCIMENTO_DIAS
        _registrar_vigencia(status, "eps_spx", serie, 0, teto, _pregoes("2026-12-18"))
        assert len(status.avisos) == 1
        assert f"{AVISO_VENCIMENTO_DIAS} dia(s)" in status.avisos[0]


class TestAntecedenciaRelativaAoTeto:
    """O defeito que a producao pegou: aviso que nasce ligado.

    Em 21/12/2026, a primeira execucao com o aviso novo saiu com quatro avisos,
    e dois nao informavam nada -- ust10 e tips10, fontes DIARIAS com teto de 10
    dias. Com antecedencia fixa de 21 dias, 10 <= 21 vale sempre, entao o aviso
    sairia em toda execucao com a fonte em dia.
    """

    def test_fonte_diaria_nao_avisa_estando_em_dia(self):
        """Juros de ontem, teto de 10: silencio e a resposta certa."""
        status = Status()
        ultimo = pd.Timestamp("2026-12-18")
        serie = pd.Series([1.0, 2.0], index=pd.to_datetime(["2026-12-17", "2026-12-18"]))
        _registrar_vigencia(status, "ust10", serie, 0, 10, _pregoes("2026-12-18"))
        assert status.avisos == [], status.avisos
        assert status.vigencias[0]["defasagem_dias"] == 0

    def test_fonte_diaria_avisa_quando_de_fato_parou(self):
        """Parada ha 7 dias: faltam 3 para vencer, e ai o aviso vale."""
        status = Status()
        serie = pd.Series([1.0], index=pd.to_datetime(["2026-12-11"]))
        _registrar_vigencia(status, "ust10", serie, 0, 10, _pregoes("2026-12-18"))
        assert len(status.avisos) == 1
        assert "vence em 2026-12-21" in status.avisos[0]
        assert "3 dia(s)" in status.avisos[0]

    def test_antecedencia_nunca_passa_de_um_terco_do_teto(self):
        assert _antecedencia_do_aviso(10) == 3
        assert _antecedencia_do_aviso(120) == AVISO_VENCIMENTO_DIAS
        assert _antecedencia_do_aviso(210) == AVISO_VENCIMENTO_DIAS
        # Teto minusculo nao pode zerar a antecedencia: sem aviso nenhum, o
        # unico sinal voltaria a ser o grafico vazio.
        assert _antecedencia_do_aviso(1) == 1
        assert _antecedencia_do_aviso(2) == 1

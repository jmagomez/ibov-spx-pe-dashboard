"""Safra do insumo: a idade do denominador nao pode ficar implicita.

O caso que originou o modulo esta em test_caso_18_12_2026: P/E publicado com
data do pregao anterior e idade zero, construido sobre LPA de 01/06/2026.
"""
from __future__ import annotations

import pandas as pd
import pytest

from src.safra import (INSUMOS_DO_CARTAO, insumo_do_cartao, motivo_da_ausencia,
                       safras)

ULTIMO = pd.Timestamp("2026-12-18")


def _status(**kw):
    base = {
        "vigencias": [
            {"fonte": "eps_spx", "ultima_observacao": "2026-06-01", "defasagem_dias": 200,
             "vencida": False},
            {"fonte": "cape_shiller", "ultima_observacao": "2026-09-01", "defasagem_dias": 108,
             "vencida": False},
            {"fonte": "tips10", "ultima_observacao": "2026-12-17", "defasagem_dias": 1,
             "vencida": False},
        ],
        "estagios": [
            {"nome": "eps_spx", "ok": True, "degradado": False},
            {"nome": "cape_shiller", "ok": True, "degradado": False},
            {"nome": "juros_fred", "ok": True, "degradado": False},
            {"nome": "lucros_cvm", "ok": True, "degradado": False,
             "inicio": "2010-12-31", "fim": "2026-09-30"},
        ],
    }
    base.update(kw)
    return base


class TestSafras:
    def test_le_vigencias_e_estagio_do_lucro(self):
        s = safras(_status(), ULTIMO)
        assert s["eps_spx"]["data"] == "2026-06-01"
        assert s["eps_spx"]["idade_dias"] == 200
        # O lucro da CVM nao tem vigencia: vem do campo fim do estagio.
        assert s["lucro_cvm"]["data"] == "2026-09-30"
        assert s["lucro_cvm"]["idade_dias"] == 79

    def test_estagio_degradado_marca_a_fonte(self):
        st = _status()
        st["estagios"][0]["degradado"] = True
        s = safras(st, ULTIMO)
        assert s["eps_spx"]["degradada"] is True
        assert s["cape_shiller"]["degradada"] is False

    def test_fim_do_estagio_que_nao_e_data_nao_vira_safra(self):
        """O campo `fim` ja veio vazio em producao; frase de detalhe tambem nao serve."""
        st = _status()
        st["estagios"][3]["fim"] = ""
        assert "lucro_cvm" not in safras(st, ULTIMO)

    def test_status_vazio_nao_quebra(self):
        assert safras({}, ULTIMO) == {}
        assert safras({"vigencias": [{"fonte": "x"}]}, ULTIMO) == {}


class TestInsumoDoCartao:
    def test_caso_18_12_2026(self):
        """O defeito, em uma asercao: P/E de ontem, lucro de junho."""
        ins = insumo_do_cartao("spx_pe", safras(_status(), ULTIMO))
        assert ins["fonte"] == "eps_spx"
        assert ins["data"] == "01/06/2026"
        assert ins["idade_dias"] == 200
        assert ins["rotulo"] == "LPA 12m"

    def test_cartao_com_dois_insumos_declara_o_mais_velho(self):
        """1/CAPE menos juro real: o juro e de ontem, o lucro nao. Vale o pior."""
        ins = insumo_do_cartao("cape_yield_menos_real", safras(_status(), ULTIMO))
        assert ins["fonte"] == "cape_shiller"
        assert ins["idade_dias"] == 108

    def test_os_dois_nomes_da_mesma_metrica_apontam_para_o_mesmo_insumo(self):
        """O painel diz ey_menos_real; o e-mail diz spx_ey_real."""
        s = safras(_status(), ULTIMO)
        assert insumo_do_cartao("ey_menos_real", s) == insumo_do_cartao("spx_ey_real", s)
        assert insumo_do_cartao("eps_yoy", s) == insumo_do_cartao("spx_eps_yoy", s)

    def test_cartao_sem_insumo_mapeado_devolve_nada(self):
        assert insumo_do_cartao("spx_preco", safras(_status(), ULTIMO)) is None

    def test_fonte_sem_safra_nao_inventa_idade(self):
        st = _status(vigencias=[])
        ins = insumo_do_cartao("spx_pe", safras(st, ULTIMO))
        assert ins is None

    def test_fonte_substituta_chega_ao_cartao(self):
        st = _status()
        st["estagios"][0]["degradado"] = True
        assert insumo_do_cartao("spx_pe", safras(st, ULTIMO))["degradada"] is True

    @pytest.mark.parametrize("chave", sorted(INSUMOS_DO_CARTAO))
    def test_todo_cartao_mapeado_tem_rotulo_conhecido(self, chave):
        """Mapear um cartao para uma fonte inexistente o deixaria mudo em silencio."""
        s = safras(_status(), ULTIMO)
        fontes = INSUMOS_DO_CARTAO[chave]
        assert fontes, chave
        assert any(f in s or f == "lucro_cvm" for f in fontes), chave


class TestMotivoDaAusencia:
    """Cartao vazio tambem precisa dizer a verdade sobre o proprio vazio."""

    def test_insumo_vencido_e_nomeado(self):
        st = _status()
        st["vigencias"][0].update({"vencida": True, "vigente_ate": "2026-12-28"})
        motivo = motivo_da_ausencia("spx_pe", safras(st, ULTIMO))
        assert "insumo vencido" in motivo
        assert "LPA 12m" in motivo
        assert "28/12/2026" in motivo
        # A frase precisa desfazer a leitura errada, nao so informar a data.
        assert "A fonte respondeu" in motivo

    def test_sem_vencimento_nao_inventa_motivo(self):
        """Sem vigencia vencida, quem explica e a mensagem antiga -- e ela esta
        certa: nesse caso a fonte realmente nao trouxe nada."""
        assert motivo_da_ausencia("spx_pe", safras(_status(), ULTIMO)) is None

    def test_cartao_de_outro_insumo_nao_herda_o_vencimento(self):
        """EPS vencido nao explica um CAPE vazio: insumos diferentes."""
        st = _status()
        st["vigencias"][0].update({"vencida": True, "vigente_ate": "2026-12-28"})
        s = safras(st, ULTIMO)
        assert motivo_da_ausencia("spx_cape", s) is None
        assert motivo_da_ausencia("spx_ey", s) is not None

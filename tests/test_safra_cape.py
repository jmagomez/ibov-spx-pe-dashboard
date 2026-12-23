"""O CAPE do cartao e mensal e o rotulo precisa dizer isso.

Caso real (22/12/2026): CAPE de 38,33 constante nos 16 pregoes de dezembro,
com o S&P 500 entre 6.893 e 7.406, e o e-mail mostrando "em 22/12/2026" e
variacao 0,00 -- lido como CAPE do dia. O ponto e mensal (Shiller calcula sobre
o preco medio do mes) e e repetido por step_to_daily.
"""
from __future__ import annotations

import pandas as pd

from src.safra import insumo_do_cartao, safras


def _status():
    return {
        "vigencias": [{"fonte": "cape_shiller", "ultima_observacao": "2026-12-01",
                       "defasagem_dias": 21, "vencida": False}],
        "estagios": [{"nome": "cape_shiller", "ok": True, "degradado": False}],
    }


def test_rotulo_do_cape_diz_que_e_mensal_e_de_preco_medio():
    s = safras(_status(), pd.Timestamp("2026-12-22"))
    ins = insumo_do_cartao("spx_cape", s)
    assert "mensal" in ins["rotulo"]
    assert "preço médio do mês" in ins["rotulo"]
    assert ins["data"] == "01/12/2026"


def test_premio_do_cape_tambem_herda_o_rotulo():
    st = _status()
    st["vigencias"].append({"fonte": "tips10", "ultima_observacao": "2026-12-21",
                            "defasagem_dias": 1, "vencida": False})
    s = safras(st, pd.Timestamp("2026-12-22"))
    # o mais velho define o cartao: o CAPE (21 dias), nao o juro (1 dia)
    assert "mensal" in insumo_do_cartao("spx_cape_real", s)["rotulo"]

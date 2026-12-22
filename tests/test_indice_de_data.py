"""O indice que precisa ser de DATA, e o aviso que anunciava a perda dele.

A suite passava com dois FutureWarning em `src/metrics.py`, nos dois pontos em
que `serie_12m_empresa` junta a serie trimestral com a anual:

    The behavior of array concatenation with empty entries is deprecated. In a
    future version, this will no longer exclude empty items when determining
    the result dtype.

Nao era ruido. A serie trimestral nasce vazia (`pd.Series(dtype="float64")`) e
so e preenchida quando a companhia tem trimestre; para uma companhia que so tem
DFP -- caso real no dado da CVM --, ela continua vazia e o `append` junta um
indice VAZIO com um DatetimeIndex. Enquanto a parte vazia for ignorada na
decisao do dtype, o resultado e DatetimeIndex. Quando deixar de ser, o indice
pode virar indice de objeto, e nada estoura: `reindex` por pregao, comparacao
com `Timestamp` e `step_to_daily` passam a operar sobre objeto, em silencio.

Falha silenciosa em serie de lucro e exatamente o que este projeto ja pagou
caro para aprender a detectar. Dai estes testes afirmarem o TIPO do indice, e
nao so os valores: valor errado aparece no grafico; indice de tipo errado nao.
"""
from __future__ import annotations

import pandas as pd
import pytest

from src import metrics


def _lucros(datas, freq):
    return pd.DataFrame({
        "data_fim": pd.to_datetime(datas),
        "lucro": [10.0] * len(datas),
        "freq": list(freq),
    })


@pytest.mark.parametrize("nome,datas,freq", [
    ("so DFP", ["2023-12-31", "2024-12-31", "2025-12-31"], "AAA"),
    ("so ITR", ["2024-03-31", "2024-06-30", "2024-09-30", "2024-12-31",
                "2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31"], "TTTTTTTT"),
    ("vazio", [], ""),
])
def test_indice_e_sempre_de_data(nome, datas, freq):
    """O caso 'so DFP' e o que disparava o aviso: serie trimestral vazia."""
    valores, eh_tri = metrics.serie_12m_empresa(_lucros(datas, freq))
    for rotulo, s in (("valores", valores), ("eh_tri", eh_tri)):
        assert isinstance(s.index, pd.DatetimeIndex), (
            f"{nome}: indice de {rotulo} veio {type(s.index).__name__}, "
            "nao DatetimeIndex"
        )
        # Tipo, nao resolucao: o pandas 3 passou a inferir datetime64[us]/[s] em
        # vez de [ns] (visto no CI do PR do pandas 3.1.2, 22/12/2026). O que o
        # teste protege e indice de DATA contra indice de OBJETO.
        assert pd.api.types.is_datetime64_any_dtype(s.index.dtype), s.index.dtype


def test_so_dfp_nao_perde_observacao_nem_marca_como_trimestral():
    """Alem do tipo, o conteudo: tres exercicios anuais, nenhum marcado T."""
    valores, eh_tri = metrics.serie_12m_empresa(
        _lucros(["2023-12-31", "2024-12-31", "2025-12-31"], "AAA"))
    assert len(valores) == 3
    assert eh_tri.sum() == 0


def test_a_juncao_nao_depende_mais_do_descarte_automatico_de_parte_vazia():
    """Afirma a correcao em si, e nao o sintoma.

    A mensagem de depreciacao instrui: "to retain the old behavior, exclude the
    empty entries before the concat operation". Feito isso, a chamada deixa de
    emitir o aviso -- e, mais importante, deixa de depender do comportamento
    que o aviso deprecia. Silenciar com filterwarnings teria apagado o aviso
    sem remover a dependencia.
    """
    with pd.option_context("mode.chained_assignment", "raise"):
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("error", FutureWarning)
            metrics.serie_12m_empresa(
                _lucros(["2023-12-31", "2024-12-31"], "AA"))

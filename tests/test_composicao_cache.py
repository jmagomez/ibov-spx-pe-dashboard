"""Carteira do Ibovespa: cache dentro da mesma vigencia, e estagio degradado.

Em 01/01/2027 a B3 respondeu 403 ao endpoint da carteira, e o painel perdeu o
P/L e o indice de valuation inteiros. Nenhum teste toca a rede.
"""
from __future__ import annotations

import datetime as dt
import json

import pandas as pd
import pytest

from src import build, config
from src.sources import b3, composicao_cache


@pytest.fixture
def cache(tmp_path, monkeypatch):
    csv, meta = tmp_path / "carteira.csv", tmp_path / "carteira_meta.json"
    monkeypatch.setattr(composicao_cache, "COMPOSICAO_CACHE", csv)
    monkeypatch.setattr(composicao_cache, "COMPOSICAO_CACHE_META", meta)

    def gravar(coletado: str, data_carteira: str) -> None:
        carteira().to_csv(csv, index=False)
        meta.write_text(json.dumps({"coletado_em_utc": coletado, "redutor": 13806325.298,
                                    "data_carteira": data_carteira}), encoding="utf-8")

    return gravar


def carteira() -> pd.DataFrame:
    df = pd.DataFrame({"codigo": ["PETR4", "VALE3"], "participacao_pct": [7.944, 8.589],
                       "qtd_teorica": [4410957710, 3687404862]})
    df.attrs.update(redutor=13806325.298, data_carteira="2027-01-04")
    return df


@pytest.mark.parametrize("dia, inicio", [
    ("2027-01-01", "2026-09-07"),
    ("2027-01-03", "2026-09-07"),
    ("2027-01-04", "2027-01-04"),
    ("2027-05-02", "2027-01-04"),
    ("2027-05-03", "2027-05-03"),
    ("2027-12-31", "2027-09-06"),
])
def test_a_vigencia_comeca_na_primeira_segunda(dia, inicio):
    assert composicao_cache.inicio_da_vigencia(dt.date.fromisoformat(dia)) == dt.date.fromisoformat(inicio)


def test_grava_a_coleta_com_o_redutor_e_ignora_tabela_vazia(cache):
    composicao_cache.salvar(carteira())
    composicao_cache.salvar(pd.DataFrame())
    meta = json.loads(composicao_cache.COMPOSICAO_CACHE_META.read_text(encoding="utf-8"))
    assert meta["redutor"] == 13806325.298 and meta["data_carteira"] == "2027-01-04"
    assert list(pd.read_csv(composicao_cache.COMPOSICAO_CACHE)["codigo"]) == ["PETR4", "VALE3"]


def test_mesma_vigencia_e_servida(cache):
    cache("2026-12-31T20:04:24+00:00", "2027-01-04")
    lida, meta = composicao_cache.carregar(dt.date(2027, 1, 5))
    assert lida.attrs["redutor"] == 13806325.298
    assert lida["qtd_teorica"].tolist() == [4410957710, 3687404862]
    assert meta["idade_dias"] == 5


def test_carteira_do_quadrimestre_passado_e_descartada(cache):
    """Um dia de idade, mas a carteira ja trocou: seriam papeis e pesos velhos."""
    cache("2027-01-03T12:00:00+00:00", "2026-12-30")
    assert composicao_cache.carregar(dt.date(2027, 1, 4))[0].empty


def test_cache_velho_ou_ausente_e_descartado(cache):
    assert composicao_cache.carregar(dt.date(2027, 1, 5))[0].empty
    cache("2027-01-05T12:00:00+00:00", "2027-01-05")
    tarde = dt.date(2027, 1, 5) + dt.timedelta(days=config.MAX_STALE_DAYS_COMPOSICAO + 1)
    assert composicao_cache.carregar(tarde)[0].empty


def test_estagio_sai_degradado_com_aviso(cache, monkeypatch):
    def recusa():
        raise b3.SourceUnavailable("HTTPError: 403 Client Error: Forbidden")

    meta = {"coletado_em_utc": "2026-12-31T20:04:24+00:00", "idade_dias": 1,
            "data_carteira": "2027-01-04"}
    monkeypatch.setattr(b3, "fetch_ibov_composition", recusa)
    monkeypatch.setattr(composicao_cache, "carregar", lambda: (carteira(), meta))
    status = build.Status()
    comp = build._composicao_ibov(status)
    assert len(comp) == 2
    (estagio,) = status.estagios
    assert estagio["ok"] and estagio["degradado"] and "403" in estagio["detalhe"]
    assert "2026-12-31" in status.avisos[0]

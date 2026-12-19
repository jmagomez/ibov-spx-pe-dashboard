"""Cadastro de listadas da B3: cache, teto de validade e estagio degradado.

Caso real que motivou cada teste: em 18/12/2026 o endpoint de listadas deu
ReadTimeout nas tres tentativas. A conciliacao caiu de 76/76 para 31/76 -- 43,3%
do peso do indice --, abaixo do minimo de 80%, e a trava suprimiu a serie
inteira do Ibovespa naquele dia. Nos vinte pregoes anteriores a cobertura tinha
sido 100%.

Uma queda de um dia em UM endpoint nao pode apagar o lado do painel que da nome
ao projeto. Nenhum teste toca a rede.
"""
from __future__ import annotations

import datetime as dt
import json

import pandas as pd
import pytest

from src import config
from src.sources import b3


@pytest.fixture
def cache_tmp(tmp_path, monkeypatch):
    """Redireciona o cache para um diretorio temporario."""
    csv = tmp_path / "cadastro_b3_cache.csv"
    meta = tmp_path / "cadastro_b3_cache_meta.json"
    monkeypatch.setattr(config, "CADASTRO_B3_CACHE", csv)
    monkeypatch.setattr(config, "CADASTRO_B3_CACHE_META", meta)
    monkeypatch.setattr(b3, "CADASTRO_B3_CACHE", csv)
    monkeypatch.setattr(b3, "CADASTRO_B3_CACHE_META", meta)
    return csv, meta


def cadastro(n=3):
    return pd.DataFrame({
        "raiz": [f"ABC{i}" for i in range(n)],
        "cnpj": [f"0000000000000{i}" for i in range(n)],
        "cd_cvm": [str(1000 + i) for i in range(n)],
    })


class TestIdade:
    def test_le_o_carimbo_com_fuso(self):
        meta = {"coletado_em_utc": "2026-12-15T10:00:00+00:00"}
        agora = dt.datetime(2026, 12, 18, 10, 0, tzinfo=dt.timezone.utc)
        assert b3.idade_do_cache(meta, agora) == 3

    def test_carimbo_ingenuo_e_lido_como_utc(self):
        meta = {"coletado_em_utc": "2026-12-15T10:00:00"}
        agora = dt.datetime(2026, 12, 18, 10, 0, tzinfo=dt.timezone.utc)
        assert b3.idade_do_cache(meta, agora) == 3

    def test_sem_carimbo_a_idade_e_desconhecida(self):
        """None, e nao zero: zero afirmaria 'coletado hoje'."""
        assert b3.idade_do_cache({}) is None
        assert b3.idade_do_cache({"coletado_em_utc": "ontem"}) is None


class TestCache:
    def test_grava_e_le_a_ultima_coleta_real(self, cache_tmp):
        b3.salvar_cadastro_cache(cadastro())
        lido, meta = b3.carregar_cadastro_cache()
        assert list(lido["raiz"]) == ["ABC0", "ABC1", "ABC2"]
        assert meta["registros"] == 3
        assert meta["idade_dias"] == 0

    def test_tabela_vazia_nao_vira_cache(self, cache_tmp):
        """Gravar vazio apagaria uma coleta boa anterior."""
        b3.salvar_cadastro_cache(cadastro())
        b3.salvar_cadastro_cache(pd.DataFrame())
        lido, _ = b3.carregar_cadastro_cache()
        assert len(lido) == 3

    def test_sem_cache_devolve_vazio(self, cache_tmp):
        lido, meta = b3.carregar_cadastro_cache()
        assert lido.empty and meta == {}

    def test_cache_ilegivel_e_tratado_como_ausente(self, cache_tmp):
        csv, _ = cache_tmp
        csv.write_text("isto nao e csv\x00\x01", encoding="utf-8")
        lido, _ = b3.carregar_cadastro_cache()
        assert lido.empty

    def test_cache_velho_demais_e_descartado(self, cache_tmp):
        """Acima do teto, cair para razao social -- que o painel sabe reportar --
        e melhor do que casar por uma ponte cuja idade ninguem afirma."""
        csv, meta = cache_tmp
        cadastro().to_csv(csv, index=False)
        antigo = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=config.MAX_STALE_DAYS_CADASTRO + 1)
        meta.write_text(json.dumps({"coletado_em_utc": antigo.isoformat(timespec="seconds"),
                                    "registros": 3}), encoding="utf-8")
        lido, _ = b3.carregar_cadastro_cache()
        assert lido.empty

    def test_cache_dentro_do_teto_e_servido(self, cache_tmp):
        csv, meta = cache_tmp
        cadastro().to_csv(csv, index=False)
        recente = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=config.MAX_STALE_DAYS_CADASTRO - 1)
        meta.write_text(json.dumps({"coletado_em_utc": recente.isoformat(timespec="seconds"),
                                    "registros": 3}), encoding="utf-8")
        lido, info = b3.carregar_cadastro_cache()
        assert len(lido) == 3
        assert info["idade_dias"] == config.MAX_STALE_DAYS_CADASTRO - 1

    def test_cache_sem_meta_e_descartado(self, cache_tmp):
        """Sem data de coleta nao da para saber se o cache ainda vale."""
        csv, _ = cache_tmp
        cadastro().to_csv(csv, index=False)
        lido, _ = b3.carregar_cadastro_cache()
        assert lido.empty

    def test_o_teto_cobre_uma_indisponibilidade_longa(self):
        """O endpoint caiu um dia. O teto existe para o caso raro, nao para o
        comum -- e a tabela e quase estatica."""
        assert config.MAX_STALE_DAYS_CADASTRO >= 30

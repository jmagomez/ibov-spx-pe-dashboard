"""Juros de 10 anos: cache, coleta incremental e estagio degradado.

Caso real que motivou cada teste: em 02 e 03/12/2026 o FRED deu ReadTimeout (como
em toda execucao desde novembro) e o Tesouro respondeu HTTP 404 para os 17 anos
pedidos. O estagio `juros_fred` caiu inteiro e o e-mail registrou que
`spx_ey_real` e `spx_cape_real` ficaram SEM valor publicavel. Em 04/12 o mesmo
endereco do Tesouro voltou a responder. Nenhum teste toca a rede.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest import mock

import numpy as np
import pandas as pd
import pytest
import requests

from src import build
from src.sources import http, juros
from src.sources.http import SourceUnavailable


def _serie(inicio, fim, valor=2.9, nome=""):
    idx = pd.bdate_range(inicio, fim)
    s = pd.Series(np.linspace(valor - 0.1, valor, len(idx)), index=idx)
    s.attrs["fonte"] = nome
    return s


@pytest.fixture()
def cache_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(juros, "JUROS_CACHE", tmp_path / "juros_cache.csv")
    monkeypatch.setattr(juros, "JUROS_CACHE_META", tmp_path / "juros_cache_meta.json")
    return tmp_path


# ---------------------------------------------------------------------------
# Erro legivel
# ---------------------------------------------------------------------------

def test_get_diz_a_causa_e_o_status_http():
    r = requests.Response()
    r.status_code, r.url = 404, "https://home.treasury.gov/x.csv"
    with mock.patch.object(http.requests, "get", return_value=r), \
         mock.patch.object(http.time, "sleep"):
        with pytest.raises(SourceUnavailable) as e:
            http.get(r.url, retries=2)
    assert e.value.resumo() == "HTTPError 404"


def test_resumo_dos_anos_agrupa_por_causa_e_nao_repete_a_url():
    erros = {a: SourceUnavailable("https://home.treasury.gov/...", causa="HTTPError",
                                  http_status=404) for a in range(2010, 2027)}
    txt = juros.resumir_erros(erros)
    assert txt == "17 ano(s): HTTPError 404 (2010-2026)"
    assert "treasury.gov" not in txt


def test_tesouro_sem_o_ano_corrente_falha_mesmo_com_anos_velhos_ok():
    """`partes[-1]` era o ultimo ano que DEU CERTO, nao o ano corrente."""
    csv_velho = b'Date,"10 YR"\n12/31/2024,1.80\n'
    ano = pd.Timestamp.now(tz="UTC").year

    def falso_get(url, **kw):
        if f"/{ano}/" in url:
            raise SourceUnavailable("x", causa="HTTPError", http_status=404)
        return csv_velho

    with mock.patch.object(juros, "get", side_effect=falso_get):
        with pytest.raises(SourceUnavailable, match="sem o ano corrente"):
            juros._via_treasury("tips10", pd.Timestamp(f"{ano - 1}-11-01"))


@pytest.mark.parametrize(("dia", "ultima", "aceita"), [
    (2, "12/31/2026", True),    # ainda nao houve curva em 2027
    (2, "12/15/2026", False),   # dezembro incompleto: e atraso
    (8, "12/31/2026", False),   # 2027 ja teve pregao
])
def test_primeiros_dias_de_janeiro_sem_o_csv_do_ano_novo(dia, ultima, aceita):
    def falso_get(url, **kw):
        if "/2027/" in url:
            raise SourceUnavailable("x", causa="HTTPError", http_status=404)
        return f'Date,"10 YR"\n{ultima},2.90\n'.encode()

    hoje = datetime(2027, 1, dia, 12, tzinfo=timezone.utc)
    with mock.patch.object(juros, "get", side_effect=falso_get):
        if aceita:
            s = juros._via_treasury("tips10", pd.Timestamp("2026-11-16"), hoje)
            assert s.index.max() == pd.Timestamp("2026-12-31")
            assert "anos_faltando" not in s.attrs
        else:
            with pytest.raises(SourceUnavailable, match="sem o ano corrente"):
                juros._via_treasury("tips10", pd.Timestamp("2026-11-16"), hoje)


def test_tesouro_incremental_pede_so_os_anos_da_janela():
    ano = pd.Timestamp.now(tz="UTC").year
    pedidos = []

    def falso_get(url, **kw):
        pedidos.append(url)
        return f'Date,"10 YR"\n06/30/{ano},2.20\n'.encode()

    with mock.patch.object(juros, "get", side_effect=falso_get):
        juros._via_treasury("tips10", pd.Timestamp(f"{ano}-10-20"))
    assert len(pedidos) == 1, "com cache, 1 CSV -- nao os 17 de 2010 em diante"


def test_fred_incremental_pede_a_janela_e_nao_2010():
    with mock.patch.object(juros, "get", return_value=b"observation_date,DFII10\n2026-12-03,2.95\n") as g:
        juros._via_fred("tips10", pd.Timestamp("2026-10-20"))
    assert "cosd=2026-10-20" in g.call_args.args[0]


# ---------------------------------------------------------------------------
# coletar: fonte, cache, nenhum dos dois
# ---------------------------------------------------------------------------

def test_janela_incremental():
    assert juros.janela_incremental(pd.Series(dtype=float)) is None
    s = _serie("2026-10-01", "2026-12-03")
    assert juros.janela_incremental(s) == pd.Timestamp("2026-12-03") - pd.Timedelta(
        days=juros.JUROS_JANELA_INCREMENTAL_DIAS)


def test_mesclar_preserva_o_historico_e_a_fonte_nova_vence_na_sobreposicao():
    base = pd.Series([1.0, 2.0, 3.0], index=pd.to_datetime(["2026-12-01", "2026-12-02", "2026-12-03"]))
    novo = pd.Series([2.5, 4.0], index=pd.to_datetime(["2026-12-02", "2026-12-04"]))
    m = juros.mesclar(base, novo)
    assert list(m.values) == [1.0, 2.5, 3.0, 4.0]


def test_fonte_ok_estende_o_cache_pela_janela():
    cache = pd.DataFrame({"tips10": _serie("2026-01-02", "2026-11-27")})
    vistos = {}

    def buscar(nome, desde):
        vistos["desde"] = desde
        return _serie("2026-11-20", "2026-12-03", 2.95, "FRED DFII10")

    s, info = juros.coletar("tips10", cache, {}, buscar=buscar)
    assert info["origem"] == "fonte" and s.index.max() == pd.Timestamp("2026-12-03")
    assert s.index.min() == pd.Timestamp("2026-01-02"), "historico do cache preservado"
    assert vistos["desde"] == pd.Timestamp("2026-11-27") - pd.Timedelta(days=45)


def test_fonte_fora_serve_o_cache_e_diz_de_quando_ele_e():
    cache = pd.DataFrame({"tips10": _serie("2026-01-02", "2026-12-01")})
    meta = {"tips10": {"fonte": "Tesouro dos EUA (home.treasury.gov)",
                       "coletado_em_utc": "2026-12-01T12:00:00+00:00"}}

    def buscar(nome, desde):
        raise SourceUnavailable("DFII10: FRED ReadTimeout; Tesouro: 17 ano(s): HTTPError 404")

    s, info = juros.coletar("tips10", cache, meta, buscar=buscar)
    assert info["origem"] == "cache"
    assert info["coletado_em_utc"] == "2026-12-01T12:00:00+00:00"
    assert "HTTPError 404" in info["erro"]
    pd.testing.assert_series_equal(s, cache["tips10"].dropna(), check_names=False)


def test_sem_fonte_e_sem_cache_continua_falhando():
    def buscar(nome, desde):
        raise SourceUnavailable("fora")

    with pytest.raises(SourceUnavailable):
        juros.coletar("tips10", pd.DataFrame(), {}, buscar=buscar)


def test_cache_grava_so_observacao_e_relê_igual(cache_tmp):
    s = pd.Series([2.9, np.nan, 2.95], index=pd.to_datetime(["2026-12-01", "2026-12-02", "2026-12-03"]))
    juros.salvar_cache({"tips10": s.dropna()}, {"tips10": {"fonte": "FRED DFII10"}})
    df, meta = juros.carregar_cache()
    assert list(df.index.strftime("%Y-%m-%d")) == ["2026-12-01", "2026-12-03"], "sem ffill"
    assert meta["tips10"]["fonte"] == "FRED DFII10"


def test_cache_corrompido_e_tratado_como_ausente(cache_tmp):
    (cache_tmp / "juros_cache.csv").write_text("lixo sem cabecalho\x00", encoding="utf-8")
    df, _ = juros.carregar_cache()
    assert df.empty


# ---------------------------------------------------------------------------
# Estagio no build
# ---------------------------------------------------------------------------

def _out(fim="2026-12-03"):
    idx = pd.bdate_range("2026-10-01", fim)
    return pd.DataFrame({"earnings_yield": 4.0, "cape": 40.0}, index=idx)


def test_queda_das_duas_fontes_com_cache_mantem_os_premios_reais(cache_tmp):
    """O cenario exato de 02-03/12/2026, agora com cache."""
    juros.salvar_cache({"tips10": _serie("2026-10-01", "2026-12-01", 2.9),
                        "ust10": _serie("2026-10-01", "2026-12-01", 5.0)},
                       {"tips10": {"fonte": "Tesouro", "coletado_em_utc": "2026-12-01T12:00"},
                        "ust10": {"fonte": "Tesouro", "coletado_em_utc": "2026-12-01T12:00"}})
    status, out = build.Status(), _out()
    with mock.patch.object(juros, "fetch_serie", side_effect=SourceUnavailable("fora")):
        build._juros(status, out)
    st = status.estagios[-1]
    assert st["ok"] is True and st["degradado"] is True
    assert out["ey_menos_real"].dropna().index.max() == pd.Timestamp("2026-12-03")
    assert out["cape_yield_menos_real"].notna().iloc[-1]
    assert any("CACHE" in a for a in status.avisos)


def test_ust10_caindo_nao_derruba_o_tips10(cache_tmp):
    """Antes, um dict comprehension: a primeira excecao levava as duas series."""
    def falso(nome, desde=None):
        if nome == "ust10":
            raise SourceUnavailable("fora")
        return _serie("2026-10-01", "2026-12-03", 2.95, "FRED DFII10")

    status, out = build.Status(), _out()
    with mock.patch.object(juros, "fetch_serie", side_effect=falso):
        build._juros(status, out)
    st = status.estagios[-1]
    assert st["ok"] is True and st["degradado"] is True  # serie faltando = degradado
    assert "ey_menos_real" in out and "ey_menos_nominal" not in out
    assert "ust10 INDISPONÍVEL" in st["detalhe"]


def test_cape_yield_existe_mesmo_sem_juro_nenhum(cache_tmp):
    status, out = build.Status(), _out()
    with mock.patch.object(juros, "fetch_serie", side_effect=SourceUnavailable("fora")):
        build._juros(status, out)
    assert status.estagios[-1]["ok"] is False
    assert out["cape_yield"].iloc[-1] == pytest.approx(2.5)
    assert "cape_yield_menos_real" not in out


def test_cache_nao_estende_a_validade_alem_do_teto(cache_tmp):
    """Fonte fora por mais de MAX_STALE_DAYS_JUROS: o fim da serie fica vazio, como antes."""
    juros.salvar_cache({"tips10": _serie("2026-09-01", "2026-11-13", 2.9)},
                       {"tips10": {"fonte": "Tesouro", "coletado_em_utc": "2026-11-13T12:00"}})
    status, out = build.Status(), _out()
    with mock.patch.object(juros, "fetch_serie", side_effect=SourceUnavailable("fora")):
        build._juros(status, out)
    assert pd.isna(out["ey_menos_real"].iloc[-1])
    assert any(v["fonte"] == "tips10" and v["vencida"] for v in status.vigencias)


def test_coleta_bem_sucedida_atualiza_o_cache_em_disco(cache_tmp):
    status, out = build.Status(), _out()
    with mock.patch.object(juros, "fetch_serie",
                           side_effect=lambda n, d=None: _serie("2026-10-01", "2026-12-03", 2.95, "FRED")):
        build._juros(status, out)
    df, meta = juros.carregar_cache()
    assert df.index.max() == pd.Timestamp("2026-12-03")
    assert set(meta) == {"tips10", "ust10"} and "erro" not in meta["tips10"]
    assert status.estagios[-1]["degradado"] is False
    json.dumps(status.estagios[-1])  # status.json continua serializavel


# ---------------------------------------------------------------------------
# Ordem das fontes e disjuntor do FRED (medido no runner em 06/12/2026)
# ---------------------------------------------------------------------------

CSV_TESOURO = b'Date,"10 YR"\n12/03/2026,2.95\n12/02/2026,2.91\n'


def test_tesouro_e_a_primeira_fonte_e_o_fred_nem_e_chamado():
    """FRED: ReadTimeout de 63 s por serie no runner. Com o Tesouro respondendo,
    nao ha por que esperar por ele."""
    urls = []

    def falso_get(url, **kw):
        urls.append(url)
        return CSV_TESOURO

    with mock.patch.object(juros, "get", side_effect=falso_get):
        s = juros.fetch_serie("tips10", pd.Timestamp("2026-11-01"))
    assert "Tesouro" in s.attrs["fonte"]
    assert not any("fred" in u for u in urls)


def test_disjuntor_a_segunda_serie_nao_repete_a_espera_do_fred():
    chamadas_fred = []

    def falso_get(url, **kw):
        if "fred" in url:
            chamadas_fred.append(url)
            raise SourceUnavailable("timeout", causa="ReadTimeout")
        raise SourceUnavailable("fora", causa="HTTPError", http_status=404)

    with mock.patch.object(juros, "get", side_effect=falso_get):
        for nome in ("ust10", "tips10"):
            with pytest.raises(SourceUnavailable):
                juros.fetch_serie(nome, pd.Timestamp("2026-11-01"))
    assert len(chamadas_fred) == 1, "a segunda serie nao tenta o FRED de novo"

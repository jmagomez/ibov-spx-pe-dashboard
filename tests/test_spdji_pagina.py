"""Planilha de LPA fora do ar: a mensagem precisa dizer se ela sumiu da pagina.

Caso real (22/12/2026): `sp-500-eps-est.xlsx` responde 403, a planilha vizinha
`sp-500-buyback.xlsx` (mesma pasta, mesmo cliente) baixa normalmente e a pagina
publica do S&P 500 nao lista mais arquivo de LPA. O CLAUDE.md dizia "bloqueio de
borda"; os dados apontam para arquivo retirado. O aviso gravado no status.json
corta em 150 caracteres, entao a causa tem que vir primeiro.
"""
from __future__ import annotations

import pytest

from src.config import SPDJI_EPS_XLSX
from src.sources import spdji
from src.sources.http import SourceUnavailable

_BASE = "https://www.spglobal.com/spdji/en/documents/additional-material/"
_PAGINA_SEM_LPA = (
    '<a href="https://www.spglobal.com/spdji/en/documents/additional-material/sp-500-brochure.pdf">b</a>'
    '<a href="https://www.spglobal.com/spdji/en/documents/additional-material/sp-500-buyback.xlsx">'
    "S&P 500 Stock Buybacks</a>"
    '<a href="/spdji/en/documents/premium/additional-material/gics-500-scorecard.pdf">g</a>'
)
_ERRO_403 = SourceUnavailable("403", causa="HTTPError", http_status=403)


def test_planilhas_da_pagina_so_xlsx_e_absolutas():
    html = _PAGINA_SEM_LPA + '<a href="/spdji/en/documents/x/sp-500-eps-est.xlsx">e</a>'
    assert spdji.planilhas_da_pagina(html) == [
        _BASE + "sp-500-buyback.xlsx",
        "https://www.spglobal.com/spdji/en/documents/x/sp-500-eps-est.xlsx",
    ]


def _get_falso(paginas: dict):
    def get(url, **kw):
        r = paginas[url]
        if isinstance(r, Exception):
            raise r
        return r
    return get


def test_pagina_sem_lpa_diz_ausente_e_poe_a_causa_no_inicio(monkeypatch):
    monkeypatch.setattr(spdji, "get", _get_falso({
        SPDJI_EPS_XLSX: _ERRO_403,
        spdji.SPDJI_PAGINA_INDICE: _PAGINA_SEM_LPA.encode()}))
    with pytest.raises(SourceUnavailable) as exc:
        spdji.fetch_sp500_quarterly_eps()
    msg = str(exc.value)
    assert msg.startswith("planilha de LPA AUSENTE da página pública")
    assert "sp-500-buyback.xlsx" in msg and "retirada" in msg
    assert "AUSENTE" in msg[:150]  # o build corta o aviso em 150 caracteres
    assert exc.value.http_status == 403


def test_pagina_que_lista_o_arquivo_recusado_e_bloqueio(monkeypatch):
    html = (_PAGINA_SEM_LPA + f'<a href="{SPDJI_EPS_XLSX}">eps</a>').encode()
    monkeypatch.setattr(spdji, "get", _get_falso({
        SPDJI_EPS_XLSX: _ERRO_403, spdji.SPDJI_PAGINA_INDICE: html}))
    with pytest.raises(SourceUnavailable) as exc:
        spdji.fetch_sp500_quarterly_eps()
    assert "listada na página" in str(exc.value) and "bloqueio" in str(exc.value)


def test_pagina_que_lista_endereco_novo_e_usada(monkeypatch):
    novo = _BASE + "sp-500-earnings.xlsx"
    html = (_PAGINA_SEM_LPA + f'<a href="{novo}">e</a>').encode()
    visitadas = []

    def get(url, **kw):
        visitadas.append(url)
        if url == SPDJI_EPS_XLSX:
            raise _ERRO_403
        if url == spdji.SPDJI_PAGINA_INDICE:
            return html
        return b"PK\x03\x04lixo"  # chega ao leitor: falha la, nao na busca

    monkeypatch.setattr(spdji, "get", get)
    with pytest.raises(Exception) as exc:
        spdji.fetch_sp500_quarterly_eps()
    assert novo in visitadas
    assert "AUSENTE" not in str(exc.value)


def test_pagina_tambem_fora_do_ar_nao_afirma_causa(monkeypatch):
    monkeypatch.setattr(spdji, "get", _get_falso({
        SPDJI_EPS_XLSX: _ERRO_403,
        spdji.SPDJI_PAGINA_INDICE: SourceUnavailable("403", causa="HTTPError", http_status=403)}))
    with pytest.raises(SourceUnavailable) as exc:
        spdji.fetch_sp500_quarterly_eps()
    msg = str(exc.value)
    assert "causa não determinada" in msg
    assert "HTTPError 403" in msg  # o status da pagina vai no aviso, nao so a classe

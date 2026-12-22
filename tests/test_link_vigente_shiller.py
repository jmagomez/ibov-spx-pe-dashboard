"""O defeito de 2024, repetido um nivel acima -- e o teste que o trava.

Sintoma em producao, medido em 2026-12-21: `status.json` com todos os estagios
`ok`, a coluna E da planilha Shiller parada em 2026-06-01 durante **106
execucoes diarias consecutivas**, e o aviso de vencimento de vigencia (PR #15)
anunciando que em 2026-12-28 o P/E do S&P 500, o earnings yield, o percentil e
o premio sobre o juro real sairiam todos do painel de uma vez.

Causa: nao era a fonte. O endereco fixado em config.py,

    .../downloads/70fec4f5-727f-4e53-b5f1-179af109c5fa/ie_data.xls

e o blob do upload de **02/09/2026**. Em 21/12/2026 a pagina shillerdata.com ja
publicava

    .../downloads/0d0587e6-7cac-4f90-aca1-314aab25f4ae/ie_data.xls

o upload de **04/12/2026** -- outro UUID. O CDN do construtor de site guarda uma
copia por upload: o endereco antigo nao quebra, nao redireciona e nao envelhece
visivelmente. Ele serve, para sempre, HTTP 200 com um XLS integro do dia em que
foi fixado.

A ironia esta registrada no proprio repositorio: tests/test_espelho_shiller.py
descreve esse defeito em 2024, quando a URL apontava para
`.../downloads/ie_data.xls`. A correcao de entao -- fixar o endereco "vigente",
com o UUID -- reproduziu o defeito com dois anos de atraso, porque o que estava
errado nao era o endereco, era a ideia de fixar um endereco.

A licao, agora executavel: para arquivo servido por CDN de construtor de site,
nenhum ENDERECO e estavel. O que e estavel e a PAGINA. Resolver o link nela e a
primeira opcao; a lista fixa e ultimo recurso e, quando usada, vira aviso.
"""
from __future__ import annotations

from unittest import mock

import pandas as pd
import pytest

from src.sources import shiller
from src.sources.http import SourceUnavailable

# Os dois UUID reais do caso. Ficam aqui como evidencia: quem reler este teste
# daqui a um ano precisa ver que eram enderecos diferentes do mesmo arquivo.
PIN_SETEMBRO = ("https://img1.wsimg.com/blobby/go/e5e77e0b-59d1-44d9-ab25-4763ac982e53/"
                "downloads/70fec4f5-727f-4e53-b5f1-179af109c5fa/ie_data.xls")
SITE_DEZEMBRO = ("https://img1.wsimg.com/blobby/go/e5e77e0b-59d1-44d9-ab25-4763ac982e53/"
                 "downloads/0d0587e6-7cac-4f90-aca1-314aab25f4ae/ie_data.xls")

# Markup como a pagina publica de fato serve: href sem esquema (protocolo
# relativo) e com cache-buster ?ver=. Copiado da pagina real em 21/12/2026.
PAGINA_REAL = b"""
<div><span>(xls)</span><span>Fig3-1 (1)</span></div>
<a href="//img1.wsimg.com/blobby/go/e5e77e0b-59d1-44d9-ab25-4763ac982e53/downloads/542667ff-7ccf-4063-9b81-710da366c3a7/Fig3-1%20(1).xls?ver=1796408277969">Download</a>
<div><span>(xls)</span><span>ie_data</span></div>
<a href="//img1.wsimg.com/blobby/go/e5e77e0b-59d1-44d9-ab25-4763ac982e53/downloads/0d0587e6-7cac-4f90-aca1-314aab25f4ae/ie_data.xls?ver=1796408277969">Download</a>
"""


def _planilha(ate: str) -> pd.DataFrame:
    """Aba Data minima, no layout real: col 0 = AAAA.MM, col 1 = P, col 3 = E."""
    meses = pd.date_range("2010-01-01", ate, freq="MS")
    datas = [round(d.year + d.month / 100, 2) for d in meses]
    n = len(meses)
    return pd.DataFrame({
        0: ["Date"] + datas,
        1: ["P"] + list(range(1000, 1000 + n)),
        2: ["D"] + [20.0] * n,
        3: ["E"] + [50.0 + i * 0.1 for i in range(n)],
        4: ["CAPE"] + [25.0] * n,
    })


# ---------------------------------------------------------------------------
# resolver_no_site
# ---------------------------------------------------------------------------

def test_acha_o_link_vigente_na_pagina_real():
    assert shiller.resolver_no_site(PAGINA_REAL) == SITE_DEZEMBRO + "?ver=1796408277969"


def test_nao_confunde_a_ie_data_com_o_outro_xls_da_mesma_pagina():
    """A pagina serve dois arquivos pelo mesmo CDN, com o mesmo ?ver=.

    Fig3-1.xls e a serie de precos de imoveis (Case-Shiller). Casar pelo
    primeiro href de /downloads/ pegaria o arquivo errado -- e ele abre no
    pandas, tem coluna numerica e passaria pelos testes de sanidade de layout
    por tempo suficiente para publicar um P/E construido sobre preco de casa.
    """
    url = shiller.resolver_no_site(PAGINA_REAL)
    assert "ie_data.xls" in url
    assert "Fig3-1" not in url


def test_o_link_resolvido_nao_e_o_uuid_que_estava_fixado():
    """A regressao, no seu enunciado mais curto."""
    assert "70fec4f5" not in shiller.resolver_no_site(PAGINA_REAL)
    assert "0d0587e6" in shiller.resolver_no_site(PAGINA_REAL)


@pytest.mark.parametrize("href,esperado", [
    ('href="//cdn/downloads/abc/ie_data.xls"', "https://cdn/downloads/abc/ie_data.xls"),
    ('href="/downloads/abc/ie_data.xls"', "https://shillerdata.com/downloads/abc/ie_data.xls"),
    ('href="https://cdn/downloads/abc/ie_data.xls"', "https://cdn/downloads/abc/ie_data.xls"),
    ("href='//cdn/downloads/abc/ie_data.xls'", "https://cdn/downloads/abc/ie_data.xls"),
])
def test_normaliza_as_formas_de_href_que_a_pagina_pode_usar(href, esperado):
    assert shiller.resolver_no_site(f"<a {href}>Download</a>".encode()) == esperado


def test_pagina_sem_o_link_levanta_em_vez_de_adivinhar():
    """Se o layout mudar, o certo e cair para a lista fixa COM aviso, e nao
    inventar um endereco plausivel."""
    with pytest.raises(SourceUnavailable, match="nao achei o link"):
        shiller.resolver_no_site(b"<html><body>Shiller Data</body></html>")


def test_html_quebrado_nao_derruba_por_decodificacao():
    """Byte invalido em UTF-8 nao pode virar UnicodeDecodeError: a pagina e de
    terceiro e o pipeline nao pode parar por acento mal servido."""
    sujeira = bytes([0xFF, 0xFE])          # BOM de UTF-16 no meio de um HTML
    assert shiller.resolver_no_site(
        sujeira + b"<a href='//cdn/downloads/x/ie_data.xls'>d</a>"
    ) == "https://cdn/downloads/x/ie_data.xls"


# ---------------------------------------------------------------------------
# _enderecos: ordem de preferencia e origem declarada
# ---------------------------------------------------------------------------

def test_o_site_vem_antes_dos_fixos_e_a_origem_fica_registrada():
    with mock.patch.object(shiller, "get", return_value=PAGINA_REAL), \
         mock.patch.object(shiller, "SHILLER_XLS_URLS", (PIN_SETEMBRO,)):
        pares = shiller._enderecos()
    assert pares[0][1] == "site"
    assert "0d0587e6" in pares[0][0]
    assert pares[1] == (PIN_SETEMBRO, "pin")


def test_nao_baixa_o_mesmo_endereco_duas_vezes():
    """Quando a pagina publica exatamente o que ja esta fixado, a lista nao
    pode ter o endereco repetido -- seriam dois downloads do mesmo arquivo."""
    pagina = f'<a href="{PIN_SETEMBRO}">Download</a>'.encode()
    with mock.patch.object(shiller, "get", return_value=pagina), \
         mock.patch.object(shiller, "SHILLER_XLS_URLS", (PIN_SETEMBRO,)):
        pares = shiller._enderecos()
    assert [u for u, _ in pares] == [PIN_SETEMBRO]
    assert pares[0][1] == "site"


def test_pagina_fora_do_ar_cai_para_os_fixos_marcados_como_pin():
    with mock.patch.object(shiller, "get", side_effect=SourceUnavailable("503")), \
         mock.patch.object(shiller, "SHILLER_XLS_URLS", (PIN_SETEMBRO, "https://outro")):
        pares = shiller._enderecos()
    assert pares == [(PIN_SETEMBRO, "pin"), ("https://outro", "pin")]


# ---------------------------------------------------------------------------
# _abrir_tabela: o caso de producao, ponta a ponta
# ---------------------------------------------------------------------------

def _mock_parse(mapa: dict):
    def _baixar(url):
        if url not in mapa:
            raise SourceUnavailable("404")
        return url.encode()

    def _parse(raw: bytes):
        df = _planilha(mapa[raw.decode()])
        df.attrs["header_row"] = 0
        return df
    return _baixar, _parse


def test_o_pin_congelado_perde_para_o_link_vigente_da_pagina():
    """O defeito de producao, do inicio ao fim.

    O pin entrega lucro ate 2026-06-01 (a copia de setembro); a pagina aponta
    para o arquivo de dezembro, com lucro ate 2026-09-01. Antes desta correcao
    o pipeline lia o primeiro e ficava com ele.
    """
    pin_com_ver = PIN_SETEMBRO + "?ver=1788371540009"
    baixar, parse = _mock_parse({
        PIN_SETEMBRO: "2026-06-01",
        pin_com_ver: "2026-06-01",
        SITE_DEZEMBRO + "?ver=1796408277969": "2026-09-01",
    })
    with mock.patch.object(shiller, "get", return_value=PAGINA_REAL), \
         mock.patch.object(shiller, "SHILLER_XLS_URLS", (PIN_SETEMBRO, pin_com_ver)), \
         mock.patch.object(shiller, "_baixar", side_effect=baixar), \
         mock.patch.object(shiller, "_parse_bruto", side_effect=parse):
        df = shiller._abrir_tabela()
    assert "0d0587e6" in df.attrs["espelho"]
    assert df.attrs["origem"] == "site"
    assert df.attrs["ultima_observacao"] == pd.Timestamp("2026-09-01")


def test_se_a_pagina_cair_le_o_pin_mas_declara_a_origem():
    """Ler o pin continua valendo -- o painel precisa publicar. O que nao vale
    e publicar sem dizer de onde veio."""
    baixar, parse = _mock_parse({PIN_SETEMBRO: "2026-06-01"})
    with mock.patch.object(shiller, "get", side_effect=SourceUnavailable("503")), \
         mock.patch.object(shiller, "SHILLER_XLS_URLS", (PIN_SETEMBRO,)), \
         mock.patch.object(shiller, "_baixar", side_effect=baixar), \
         mock.patch.object(shiller, "_parse_bruto", side_effect=parse):
        df = shiller._abrir_tabela()
    assert df.attrs["espelho"] == PIN_SETEMBRO
    assert df.attrs["origem"] == "pin"


def test_pagina_que_aponta_para_arquivo_pior_nao_rebaixa_a_serie():
    """A pagina tem preferencia de ORDEM, nao de VALOR.

    Se o link publicado trouxer dado mais velho que um dos fixos -- upload
    revertido, arquivo truncado -- quem decide continua sendo a data da ultima
    observacao. Preferencia de endereco nunca pode virar rebaixamento de serie.
    """
    pagina = f'<a href="{SITE_DEZEMBRO}">Download</a>'.encode()
    baixar, parse = _mock_parse({SITE_DEZEMBRO: "2024-06-01", PIN_SETEMBRO: "2026-06-01"})
    with mock.patch.object(shiller, "get", return_value=pagina), \
         mock.patch.object(shiller, "SHILLER_XLS_URLS", (PIN_SETEMBRO,)), \
         mock.patch.object(shiller, "_baixar", side_effect=baixar), \
         mock.patch.object(shiller, "_parse_bruto", side_effect=parse):
        df = shiller._abrir_tabela()
    assert df.attrs["espelho"] == PIN_SETEMBRO
    assert df.attrs["origem"] == "pin"
    assert df.attrs["ultima_observacao"] == pd.Timestamp("2026-06-01")


# ---------------------------------------------------------------------------
# build: o pin tem de virar aviso no painel, nao silencio
# ---------------------------------------------------------------------------

def test_origem_pin_vira_aviso_no_painel():
    """O que faltava em producao.

    Nao havia nada de errado com o arquivo lido -- exceto a data. Um estagio
    `ok` com dado congelado e o pior estado possivel, porque nao chama ninguem.
    """
    from src import build
    status = build.Status()
    build._avisar_se_veio_do_pin(status, {"origem": "pin"})
    assert len(status.avisos) == 1
    assert "ENDERECO FIXO" in status.avisos[0]
    assert "shillerdata.com" in status.avisos[0]


def test_um_aviso_por_execucao_ainda_que_cape_e_lpa_leiam_o_mesmo_arquivo():
    from src import build
    status = build.Status()
    build._avisar_se_veio_do_pin(status, {"origem": "pin"})   # ramo do LPA
    build._avisar_se_veio_do_pin(status, {"origem": "pin"})   # ramo do CAPE
    assert len(status.avisos) == 1


def test_origem_site_nao_avisa_nada():
    from src import build
    status = build.Status()
    build._avisar_se_veio_do_pin(status, {"origem": "site"})
    build._avisar_se_veio_do_pin(status, {})
    assert status.avisos == []

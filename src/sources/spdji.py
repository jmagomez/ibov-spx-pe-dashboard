"""S&P 500: lucro por acao do indice, direto da S&P Dow Jones Indices.

Fonte: "S&P 500 Earnings and Estimate Report" (sp-500-eps-est.xlsx), publicado
pela propria administradora do indice. E a fonte primaria: o mesmo numero que
alimenta o P/E divulgado pela S&P DJI. Nao usamos agregacao propria de
componentes para o S&P 500 porque a fonte oficial existe e e gratuita.

A planilha traz, por trimestre, o EPS "as reported" (GAAP) e o "operating".
O dashboard usa as-reported como serie principal, por ser a menos sujeita a
exclusao discricionaria de despesas, e mostra operating como alternativa.
"""
from __future__ import annotations

import io
import logging
import re
from urllib.parse import urljoin

import pandas as pd

from ..config import SPDJI_EPS_XLSX
from .http import SourceUnavailable, get

log = logging.getLogger(__name__)

# Pagina publica do indice, que lista os documentos "Additional Info". Segue a
# regra do repositorio para fonte servida por CMS (ver Shiller): endereco de
# arquivo nao e estavel, a PAGINA que o publica e. Em 22/12/2026 a planilha de
# LPA responde 403 enquanto outra planilha da MESMA pasta (sp-500-buyback.xlsx)
# baixa normalmente e a pagina do indice nao lista mais nenhum arquivo de LPA --
# o que aponta para arquivo retirado, e nao para bloqueio da faixa de IP.
SPDJI_PAGINA_INDICE = "https://www.spglobal.com/spdji/en/indices/equity/sp-500/"

_HREF_PLANILHA = re.compile(r"""href=["']?([^"'\s>]+\.xlsx?)""", re.IGNORECASE)
_PISTA_DE_LPA = re.compile(r"eps|earning", re.IGNORECASE)

# Rotulos procurados no cabecalho das colunas de EPS. A planilha muda de layout
# ocasionalmente, entao a busca e por conteudo, nao por posicao fixa.
_AS_REPORTED_HINTS = ("as reported", "as-reported")
_OPERATING_HINTS = ("operating",)


def _scan_for_quarterly_eps(df: pd.DataFrame) -> pd.DataFrame:
    """Varre a aba em busca das colunas de data e de EPS trimestral.

    Estrategia: localizar a coluna cujos valores sejam majoritariamente datas de
    fim de trimestre e, a partir da linha de cabecalho, identificar as colunas
    de EPS pelo texto. Se nada for encontrado, levanta excecao.
    """
    date_col = None
    for col in df.columns:
        parsed = pd.to_datetime(df[col], errors="coerce")
        if parsed.notna().sum() >= 40:
            date_col = col
            break
    if date_col is None:
        raise SourceUnavailable("não foi possível localizar coluna de datas na planilha S&P DJI")

    header_row = None
    for i in range(min(20, len(df))):
        row = " ".join(str(v).lower() for v in df.iloc[i].tolist())
        if any(h in row for h in _AS_REPORTED_HINTS) or any(h in row for h in _OPERATING_HINTS):
            header_row = i
            break
    if header_row is None:
        raise SourceUnavailable("não foi possível localizar cabeçalho de EPS na planilha S&P DJI")

    labels = {c: str(df.iloc[header_row][c]).lower() for c in df.columns}
    as_rep = [c for c, t in labels.items() if any(h in t for h in _AS_REPORTED_HINTS)]
    oper = [c for c, t in labels.items() if any(h in t for h in _OPERATING_HINTS)]
    if not as_rep and not oper:
        raise SourceUnavailable("colunas de EPS não identificadas na planilha S&P DJI")

    out = pd.DataFrame({"date": pd.to_datetime(df[date_col], errors="coerce")})
    if as_rep:
        out["eps_as_reported"] = pd.to_numeric(df[as_rep[0]], errors="coerce")
    if oper:
        out["eps_operating"] = pd.to_numeric(df[oper[0]], errors="coerce")
    out = out.dropna(subset=["date"]).set_index("date").sort_index()
    out = out.dropna(how="all")
    if out.empty:
        raise SourceUnavailable("planilha S&P DJI lida, mas sem linhas de EPS válidas")
    return out


def planilhas_da_pagina(html: str, base: str = SPDJI_PAGINA_INDICE) -> list[str]:
    """URLs absolutas de planilhas (.xlsx/.xls) linkadas na pagina, sem repeticao."""
    vistas: list[str] = []
    for href in _HREF_PLANILHA.findall(html):
        url = urljoin(base, href)
        if url not in vistas:
            vistas.append(url)
    return vistas


def _resumo(exc: Exception) -> str:
    """\"HTTPError 403\" quando a excecao carrega isso; senao, o nome da classe."""
    f = getattr(exc, "resumo", None)
    return f() if callable(f) else type(exc).__name__


def _baixar_com_diagnostico(exc_original: SourceUnavailable) -> bytes:
    """A planilha de producao falhou: consulta a pagina publica antes de desistir.

    Se a pagina lista OUTRO arquivo de LPA, ele e usado (a S&P pode ter movido o
    arquivo). Se nao lista nenhum, o erro passa a dizer isso -- causa diferente
    de "bloqueio de borda", e que pede reacao diferente. A causa vai no INICIO
    da mensagem: o build corta o aviso em 150 caracteres.
    """
    try:
        html = get(SPDJI_PAGINA_INDICE, retries=2).decode("utf-8", "replace")
    except Exception as exc_pagina:  # noqa: BLE001
        raise SourceUnavailable(
            f"planilha de LPA indisponível ({exc_original.resumo()}) e a página pública do "
            f"índice também falhou ({_resumo(exc_pagina)}): o runner não enxerga o domínio, "
            f"causa não determinada",
            causa=exc_original.causa, http_status=exc_original.http_status) from exc_original
    links = planilhas_da_pagina(html)
    de_lpa = [u for u in links if _PISTA_DE_LPA.search(u)]
    outros = [u for u in de_lpa if u != SPDJI_EPS_XLSX]
    if outros:
        log.warning("S&P DJI: arquivo de LPA no endereço antigo falhou; a página pública "
                    "lista %s", outros[0])
        return get(outros[0])
    nomes = ", ".join(u.rsplit("/", 1)[-1] for u in links) or "nenhuma planilha"
    if SPDJI_EPS_XLSX in de_lpa:
        raise SourceUnavailable(
            f"planilha de LPA listada na página do índice mas recusada "
            f"({exc_original.resumo()}): bloqueio de acesso",
            causa=exc_original.causa, http_status=exc_original.http_status) from exc_original
    raise SourceUnavailable(
        f"planilha de LPA AUSENTE da página pública do índice ({exc_original.resumo()} no "
        f"arquivo; a página lista: {nomes}): provável retirada, não bloqueio",
        causa=exc_original.causa, http_status=exc_original.http_status) from exc_original


def fetch_sp500_quarterly_eps() -> pd.DataFrame:
    """DataFrame indexado por fim de trimestre com eps_as_reported e/ou eps_operating.

    Observacao importante: a planilha inclui trimestres FUTUROS com estimativas
    de consenso. Estes sao removidos aqui. O dashboard e sobre P/E realizado
    (trailing); misturar estimativa em uma serie rotulada como historica seria
    exatamente o tipo de contaminacao que o projeto se propoe a evitar.
    """
    try:
        raw = get(SPDJI_EPS_XLSX)
    except SourceUnavailable as exc:
        raw = _baixar_com_diagnostico(exc)
    # Planilha e um zip (xlsx) ou um OLE2 (xls). Corpo que comeca com '<' e
    # PAGINA -- e nesse caso a mensagem precisa dizer isso, nao
    # "Excel file format cannot be determined", que manda procurar engine.
    #
    # O caso nao e hipotetico e nao e so o 403: o WAF da S&P responde com HTML
    # e, se um dia responder com HTTP 200, `get()` nao levanta nada e o erro
    # chega aqui disfarcado de problema de leitura. Ver o diagnostico de
    # 21/12/2026 (tools/diagnostico_spdji.py, run #119): 2.011 bytes de HTML
    # com `<title>Error | S&amp</title>`.
    if not raw[:4] in (b"PK\x03\x04", b"\xd0\xcf\x11\xe0"):
        amostra = raw[:160].decode("utf-8", "replace").replace("\n", " ")
        raise SourceUnavailable(
            f"a S&P DJI respondeu {len(raw)} bytes que NÃO são planilha "
            f"(assinatura {raw[:4]!r}); provável bloqueio de borda devolvendo "
            f"página de erro. Início do corpo: {amostra!r}")
    xls = pd.ExcelFile(io.BytesIO(raw))
    errors = []
    for sheet in xls.sheet_names:
        try:
            df = xls.parse(sheet, header=None)
            parsed = _scan_for_quarterly_eps(df)
            today = pd.Timestamp.utcnow().tz_localize(None).normalize()
            parsed = parsed.loc[:today]
            if len(parsed) >= 40:
                log.info("S&P DJI: aba '%s', %d trimestres até %s",
                         sheet, len(parsed), parsed.index.max().date())
                return parsed
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{sheet}: {exc}")
    raise SourceUnavailable(
        "nenhuma aba da planilha S&P DJI produziu série trimestral utilizável. "
        + " | ".join(errors[:5])
    )

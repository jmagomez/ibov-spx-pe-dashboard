"""Planilha ie_data de Robert Shiller (Yale).

Duas coisas saem daqui:

  CAPE     - contraponto ao P/E trailing; usa lucro real medio de 10 anos.
  Earnings - a coluna E e o lucro por acao do S&P 500 acumulado em 12 meses,
             mensal. E a mesma linhagem de dado da S&P DJI, e serve de fonte
             alternativa quando o arquivo oficial da S&P nao esta acessivel --
             o que ocorreu na execucao #4, com 403 vindo de spglobal.com.

Ponto metodologico importante: a coluna E JA e acumulada em 12 meses. Aplicar
sobre ela a soma movel de quatro trimestres usada na serie da S&P DJI
quadruplicaria o denominador. Por isso ela entra direto como LPA 12m.
"""
from __future__ import annotations

import io
import logging
import math
import re

import pandas as pd

from ..config import (CAPE_MAX_PLAUSIVEL, CAPE_MIN_PLAUSIVEL, SHILLER_PAGINA,
                      SHILLER_XLS_URLS, START_DATE)
from .http import SourceUnavailable, get

log = logging.getLogger(__name__)

# Se o primeiro espelho ja traz observacao com no maximo esta idade, os demais
# nem chegam a ser baixados. Serie mensal com defasagem de publicacao: 150 dias
# e folgado para o caso normal e apertado o bastante para flagrar um arquivo
# parado ha anos.
FRESCOR_ACEITAVEL_DIAS = 150


def _shiller_date_to_ts(v):
    """A planilha codifica data como AAAA.MM com mes fracionario (2010.01 = jan/2010)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return pd.NaT
    if math.isnan(f) or math.isinf(f):
        return pd.NaT
    year = int(f)
    if year < 1800 or year > 2200:
        return pd.NaT
    month = int(round((f - year) * 100))
    if month < 1 or month > 12:
        return pd.NaT
    return pd.Timestamp(year=year, month=month, day=1)


_BYTES: dict[str, bytes] = {}


def _baixar(url: str) -> bytes:
    """GET memoizado por URL, valido dentro de uma execucao do processo.

    A planilha nao muda no meio de um job, e ela e lida duas vezes (CAPE e LPA).
    Sem isto, cada leitura repete o download de cada espelho.
    """
    if url not in _BYTES:
        _BYTES[url] = get(url)
    return _BYTES[url]


def _parse_bruto(raw: bytes) -> pd.DataFrame:
    """Devolve a aba Data crua, com o bloco de cabecalho ja delimitado."""
    xls = pd.ExcelFile(io.BytesIO(raw))
    sheet = next((s for s in xls.sheet_names if s.strip().lower() == "data"),
                 xls.sheet_names[0])
    df = xls.parse(sheet, header=None)

    # O cabecalho da ie_data ocupa OITO linhas, com o rotulo de cada coluna
    # empilhado verticalmente: a coluna do CAPE, por exemplo, se le de cima para
    # baixo como "Cyclically / Adjusted / Price / Earnings / Ratio / P/E10 or /
    # CAPE". Procurar "a primeira linha que contem 'cape'" achava a linha 6, em
    # que a palavra CAPE pertence a OUTRA coluna -- a do "Excess CAPE Yield",
    # cujo rotulo se completa uma linha abaixo. Dai a serie ter saido ausente.
    #
    # O corpo comeca na primeira linha cuja coluna 0 e uma data no formato
    # AAAA.MM da planilha. Tudo acima disso e cabecalho.
    primeira_dado = None
    for i in range(min(40, len(df))):
        if not pd.isna(_shiller_date_to_ts(df.iloc[i][df.columns[0]])):
            primeira_dado = i
            break
    if primeira_dado is None or primeira_dado == 0:
        raise SourceUnavailable(
            "não encontrei a primeira linha de dados da planilha Shiller "
            "(coluna 0 deveria trazer a data no formato AAAA.MM)")
    df.attrs["header_row"] = primeira_dado - 1
    df.attrs["header_inicio"] = 0
    return df


def _ultima_observacao(df: pd.DataFrame) -> pd.Timestamp:
    """Data da ultima linha com lucro (coluna E) preenchido.

    E este numero, e nao o status HTTP, que diz se o arquivo esta vivo. Um
    espelho congelado devolve 200 e um XLS integro; o que o denuncia e a
    ultima observacao parada anos atras.
    """
    h = df.attrs["header_row"]
    cols = list(df.columns)
    corpo = df.iloc[h + 1:]
    datas = pd.DatetimeIndex(corpo[cols[0]].map(_shiller_date_to_ts))
    lucro = pd.to_numeric(corpo[cols[3]], errors="coerce")
    validas = datas[~datas.isna() & lucro.notna().values]
    if len(validas) == 0:
        raise SourceUnavailable("planilha Shiller sem nenhuma linha de lucro valida")
    return validas.max()


def escolher_espelho(candidatos: dict[str, pd.Timestamp]) -> str:
    """Entre os espelhos que responderam, o que traz o dado mais recente.

    Regra deliberada: nao e "o primeiro que responder". O endereco legado da
    ie_data continua servindo 200 com um arquivo de 2024, e por dois anos foi
    ele quem alimentou o dashboard -- silenciosamente, porque HTTP 200 e uma
    planilha bem-formada nao disparam nenhum alarme. Empate resolve pela ordem
    de preferencia declarada em config, que e a ordem de entrada do dict.
    """
    if not candidatos:
        raise SourceUnavailable("nenhum espelho da planilha Shiller respondeu")
    return max(candidatos.items(), key=lambda kv: (kv[1], -list(candidatos).index(kv[0])))[0]


# O href da ie_data na pagina do Shiller. O arquivo e servido pelo CDN do
# construtor de sites (img1.wsimg.com) sob um caminho que inclui um UUID de
# UPLOAD -- quer dizer: cada publicacao nova ganha um UUID novo, e o endereco
# anterior continua servindo, para sempre, a copia antiga.
_RE_IE_DATA = re.compile(
    r'href=["\']([^"\']*?/downloads/[^"\']*?ie_data\.xls[^"\']*)["\']', re.IGNORECASE)


def resolver_no_site(html: bytes) -> str:
    """Endereco vigente da ie_data, lido do HTML da propria pagina do Shiller.

    Por que isto existe, e por que e a PRIMEIRA opcao e nao um plano B:

    em 2024 o dashboard passou dois anos lendo `.../downloads/ie_data.xls`,
    congelado, e a correcao foi fixar o endereco "vigente", que tinha um
    segmento de pasta a mais -- o UUID do upload. Em 2026-12-21 descobriu-se
    que essa correcao reproduziu o mesmo defeito um nivel acima: o UUID fixado
    (70fec4f5...) e o do upload de 02/09/2026, e a pagina ja servia o de
    04/12/2026 (0d0587e6...). Resultado medido: 106 execucoes diarias
    consecutivas, todas com os estagios "ok", lendo a MESMA copia de setembro,
    com a coluna E parada em 2026-06-01 -- a dez dias de vencer o teto de
    validade e apagar P/E, earnings yield, percentil e premio de juro real do
    painel, por um congelamento nosso, nao da fonte.

    A licao, agora na forma executavel: para arquivo servido por CDN de
    construtor de site, NENHUM endereco e estavel. O que e estavel e a pagina.
    """
    m = _RE_IE_DATA.search(html.decode("utf-8", errors="replace"))
    if not m:
        raise SourceUnavailable(
            f"não achei o link da ie_data.xls em {SHILLER_PAGINA} "
            "(a página respondeu, mas sem href para o arquivo)")
    url = m.group(1).strip()
    if url.startswith("//"):          # protocolo relativo, como a pagina publica
        url = "https:" + url
    elif url.startswith("/"):
        url = "https://shillerdata.com" + url
    return url


def _enderecos() -> list[tuple[str, str]]:
    """Pares (url, origem), na ordem de preferencia: o site antes dos fixos.

    Os fixos nao sao removidos: se a pagina mudar de layout ou sair do ar, o
    pipeline ainda roda, com dado possivelmente velho -- e a origem "pin" vai
    para o status e vira aviso no painel, em vez de passar calado.
    """
    try:
        url = resolver_no_site(get(SHILLER_PAGINA, timeout=30))
        log.info("Shiller: link resolvido na página -> %s", url[-70:])
        return [(url, "site")] + [(u, "pin") for u in SHILLER_XLS_URLS if u != url]
    except Exception as exc:  # noqa: BLE001
        log.warning("Shiller: não foi possível resolver o link na página (%s: %s); "
                    "caindo para os endereços fixos",
                    type(exc).__name__, str(exc)[:160])
        return [(u, "pin") for u in SHILLER_XLS_URLS]


def _abrir_tabela() -> pd.DataFrame:
    """Baixa a ie_data do espelho com o dado mais recente e devolve a aba crua.

    Custo: no caso normal, um unico download. Os espelhos seguintes so sao
    consultados se o primeiro vier velho ou quebrado.
    """
    hoje = pd.Timestamp.now(tz="UTC").tz_convert(None).normalize()
    tabelas: dict[str, pd.DataFrame] = {}
    idades: dict[str, pd.Timestamp] = {}
    origens: dict[str, str] = {}
    erros = []
    for url, origem in _enderecos():
        origens[url] = origem
        try:
            df = _parse_bruto(_baixar(url))
            ultima = _ultima_observacao(df)
        except Exception as exc:  # noqa: BLE001
            erros.append(f"{url[-60:]} -> {type(exc).__name__}: {str(exc)[:120]}")
            log.warning("espelho Shiller indisponível (%s): %s", url[-60:], str(exc)[:160])
            continue
        tabelas[url], idades[url] = df, ultima
        idade = int((hoje - ultima).days)
        log.info("espelho Shiller %s: última observação %s (%d dias)",
                 url[-60:], ultima.date(), idade)
        if idade <= FRESCOR_ACEITAVEL_DIAS:
            break

    if not tabelas:
        raise SourceUnavailable(
            "nenhum espelho da planilha Shiller respondeu: " + " || ".join(erros))

    escolhido = escolher_espelho(idades)
    df = tabelas[escolhido]
    df.attrs["espelho"] = escolhido
    df.attrs["origem"] = origens.get(escolhido, "pin")
    df.attrs["ultima_observacao"] = idades[escolhido]
    df.attrs["espelhos_recusados"] = [
        f"{u[-60:]} (até {d.date()})" for u, d in idades.items() if u != escolhido
    ] + erros
    log.info("Shiller: espelho escolhido %s (origem: %s), dado até %s",
             escolhido[-60:], df.attrs["origem"], idades[escolhido].date())
    return df


def cape_plausivel(serie: pd.Series) -> bool:
    """Uma coluna so e aceita como CAPE se a mediana couber na faixa historica."""
    v = pd.to_numeric(serie, errors="coerce").dropna()
    if v.size < 24:
        return False
    return bool(CAPE_MIN_PLAUSIVEL <= float(v.median()) <= CAPE_MAX_PLAUSIVEL)


def _escolher_cape(df: pd.DataFrame, body: pd.DataFrame, cols: list, h: int):
    """Escolhe a coluna de CAPE por rotulo E por plausibilidade do valor.

    Medido na planilha real em 10/08/2026:

      col 12 -> "Cyclically Adjusted Price Earnings Ratio  P/E10 or  CAPE"
                mediana 16,52  min 4,78  max 44,20   <- o CAPE
      col 14 -> "Cyclically Adjusted Total Return ...  TR P/E10 or  TR CAPE"
                mediana 20,54  min 6,58  max 48,11   <- CAPE de retorno total
      col 16 -> "Excess  CAPE  Yield"
                mediana 0,0336                        <- rendimento, nao multiplo

    As tres contem a palavra CAPE. A escolha passa por dois crivos: o rotulo
    completo da coluna no bloco de cabecalho, e a plausibilidade do valor. Um
    rotulo certo com valor absurdo continua sendo valor absurdo.
    """
    # Rotulo = a coluna inteira do bloco de cabecalho, lida de cima para baixo.
    # Na ie_data real, a coluna 12 se le "cyclically adjusted price earnings
    # ratio p/e10 or cape" e a 14, "... total return ... tr p/e10 or tr cape".
    # Ler so as ultimas linhas nao distingue as duas nem exclui a terceira.
    rotulos = {}
    for c in cols:
        partes = []
        for r in range(0, h + 1):
            v = str(df.iloc[r][c]).strip().lower()
            if v and v != "nan":
                partes.append(v)
        rotulos[c] = " ".join(partes)

    def _pontuar(rotulo: str) -> int:
        if "yield" in rotulo or "excess" in rotulo:
            return -1          # rendimento, nao multiplo
        if "cape" not in rotulo and "p/e10" not in rotulo:
            return -1
        # "TR CAPE" e o CAPE de retorno total: indicador legitimo, mas nao e o
        # CAPE que o dashboard anuncia. Fica como segunda opcao, nao como igual.
        if "total return" in rotulo or " tr " in f" {rotulo} " or "tr cape" in rotulo:
            return 1
        return 3

    candidatos = sorted(((_pontuar(r), c) for c, r in rotulos.items() if _pontuar(r) > 0),
                        key=lambda t: -t[0])
    recusadas = []
    for _, c in candidatos:
        serie = pd.to_numeric(body[c], errors="coerce")
        if cape_plausivel(serie):
            return serie, rotulos[c]
        v = serie.dropna()
        recusadas.append(f"'{rotulos[c][:40]}' (mediana={float(v.median()):.4g})"
                         if v.size else f"'{rotulos[c][:40]}' (vazia)")
    if candidatos:
        raise SourceUnavailable(
            "nenhuma coluna de CAPE da planilha Shiller ficou na faixa plausível "
            f"[{CAPE_MIN_PLAUSIVEL:g}, {CAPE_MAX_PLAUSIVEL:g}]; recusadas: "
            + ", ".join(recusadas))
    return pd.Series(index=body.index, dtype="float64"), "ausente"


def fetch_tabela() -> pd.DataFrame:
    """Tabela mensal desde START_DATE (2010): preco, lucro_ttm, cape.

    Recorte da tabela completa; ver fetch_historico() para a serie desde 1871.
    """
    t = fetch_historico()
    out = t.loc[START_DATE:].copy()
    out.attrs.update(t.attrs)
    if out.empty:
        raise SourceUnavailable("tabela Shiller vazia após filtro de data")
    if out["lucro_ttm"].notna().sum() < 12:
        raise SourceUnavailable(
            "coluna de lucro da planilha Shiller não parece numérica; layout mudou")
    return out


def fetch_historico() -> pd.DataFrame:
    """DataFrame mensal COMPLETO (desde 1871): preco, lucro_ttm, cape.

    Existe para que o dashboard possa dizer onde o multiplo de hoje cai na
    historia inteira, e nao so na ultima decada. Ate aqui a planilha era lida
    desde 1871 e cortada em 2010 antes de qualquer uso -- 140 anos de
    referencia jogados fora, e o percentil de 10 anos ficava sozinho para
    responder "isto e caro?".

    Layout historico da aba Data: coluna 0 = Date, 1 = P, 2 = D, 3 = E.
    A posicao e usada apenas para P/D/E; o CAPE e localizado pelo rotulo.
    Um teste de sanidade rejeita a leitura se as colunas nao forem numericas.

    O download e memoizado (ver _baixar): fetch_cape() e fetch_eps_ttm() leem a
    MESMA planilha, e ate aqui cada uma baixava a sua copia. Com tres espelhos
    na lista isso viraria ate seis downloads por execucao do mesmo arquivo.
    """
    df = _abrir_tabela()
    h = df.attrs["header_row"]
    cols = list(df.columns)
    body = df.iloc[h + 1:]

    datas = pd.DatetimeIndex(body[cols[0]].map(_shiller_date_to_ts))
    preco = pd.to_numeric(body[cols[1]], errors="coerce")
    lucro = pd.to_numeric(body[cols[3]], errors="coerce")

    # REGRESSAO CORRIGIDA: ate a execucao #6, uma falha aqui abortava fetch_tabela
    # e, com ela, fetch_eps_ttm -- que le a MESMA tabela. O resultado foi o pior
    # possivel: um problema no CAPE apagou tambem o P/E do S&P, que estava
    # correto e disponivel. Uma serie ruim deve derrubar a si mesma, nao as
    # vizinhas. O motivo fica registrado e sai no diagnostico.
    try:
        cape, cape_rotulo = _escolher_cape(df, body, cols, h)
        cape_erro = ""
    except SourceUnavailable as exc:
        cape = pd.Series(index=body.index, dtype="float64")
        cape_rotulo, cape_erro = "recusada", str(exc)
        log.warning("CAPE indisponível (%s); o lucro da mesma planilha segue válido", exc)

    out = pd.DataFrame({"preco": preco.values, "lucro_ttm": lucro.values,
                        "cape": cape.values}, index=datas)
    out = out[~out.index.isna()].sort_index()
    if out.empty:
        raise SourceUnavailable("tabela Shiller vazia")
    if out["lucro_ttm"].notna().sum() < 12:
        raise SourceUnavailable(
            "coluna de lucro da planilha Shiller não parece numérica; layout mudou")
    out.attrs["cape_rotulo"] = cape_rotulo
    out.attrs["cape_erro"] = cape_erro
    out.attrs["espelho"] = df.attrs.get("espelho", "")
    out.attrs["origem"] = df.attrs.get("origem", "pin")
    out.attrs["espelhos_recusados"] = df.attrs.get("espelhos_recusados", [])
    log.info("Shiller: %d meses de %s a %s (lucro=%d, cape=%d via '%s')", len(out),
             out.index.min().date(), out.index.max().date(),
             int(out["lucro_ttm"].notna().sum()), int(out["cape"].notna().sum()),
             cape_rotulo[:40])
    return out


def fetch_cape() -> pd.Series:
    """Serie mensal do CAPE."""
    t = fetch_tabela()
    s = t["cape"].dropna()
    if s.empty:
        raise SourceUnavailable(t.attrs.get("cape_erro") or "série CAPE vazia")
    s.attrs["espelho"] = t.attrs.get("espelho", "")
    s.attrs["origem"] = t.attrs.get("origem", "pin")
    return s


def fetch_eps_ttm() -> pd.Series:
    """Serie mensal do LPA 12m do S&P 500 (coluna E). JA acumulada em 12 meses."""
    t = fetch_tabela()
    s = t["lucro_ttm"].dropna()
    if s.empty:
        raise SourceUnavailable("série de lucro da Shiller vazia")
    s.attrs["espelho"] = t.attrs.get("espelho", "")
    s.attrs["origem"] = t.attrs.get("origem", "pin")
    return s

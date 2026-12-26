"""Precos diarios de fechamento dos indices.

Cadeia de provedores, nao "fallback com valor default": tenta cada um em ordem
e registra QUAL respondeu e QUE horizonte trouxe. Se nenhum responder, levanta
excecao. Em nenhuma hipotese um preco e estimado, interpolado ou herdado de
execucao anterior.

Historico do problema, para quem for mexer aqui:

  Execucao #2 (08/08/2026) -- Stooq devolveu pagina de bloqueio em vez de CSV.
  Execucao #3 (08/08/2026) -- Yahoo chart v8 devolveu 429 nas tres tentativas.

Os dois casos tem a mesma raiz: a requisicao parte de um runner do GitHub
Actions e ambos limitam faixas de nuvem. As contramedidas implementadas:

  1. yfinance      - a biblioteca resolve cookie e crumb do Yahoo, mantem
                     sessao e usa curl_cffi para se apresentar como navegador
                     no handshake TLS. E essa combinacao, e nao o User-Agent
                     sozinho, que costuma derrubar o 429 em runner de CI.
  2. yahoo_crumb   - o mesmo fluxo cookie/crumb implementado a mao, para o caso
                     de a biblioteca falhar por outro motivo.
  3. stooq         - CSV direto, util em execucao local.
  4. fred          - So S&P 500. A serie SP500 do FRED cobre apenas os ultimos
                     ~10 anos por licenca. Entra como ultimo recurso: horizonte
                     menor com dado bom e melhor que serie nenhuma, desde que o
                     encurtamento seja declarado -- e ele e, no diagnostico.

O horizonte efetivo nunca e presumido: quem consome le `inicio` e `fim` no
painel de diagnostico e sabe exatamente o que a serie cobre.
"""
from __future__ import annotations

import io
import json
import logging
import time
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from ..config import START_DATE, STOOQ_TEMPLATE
from ..formato import br
from . import b3
from .http import UA, SourceUnavailable, get

log = logging.getLogger(__name__)

YAHOO_CHART = ("https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
               "?period1=0&period2=9999999999&interval=1d")
YAHOO_COOKIE_URL = "https://fc.yahoo.com"
YAHOO_CRUMB_URL = "https://query1.finance.yahoo.com/v1/test/getcrumb"
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"

SYMBOLS = {
    "spx":  {"yahoo": "^GSPC", "stooq": "^spx", "fred": "SP500"},
    "ibov": {"yahoo": "^BVSP", "stooq": "^bvp", "fred": None},
}

# Fuso da praca de cada indice. Uma barra diaria so e FECHAMENTO quando a data dela
# ja passou no fuso da bolsa: durante o pregao o Yahoo devolve a barra do dia com o
# ultimo preco negociado, e ela e indistinguivel de um fechamento na serie. Em
# 22/12/2026 execucoes disparadas por push entre 15h e 19h UTC gravaram 7.302 a 7.312
# como "fechamento" do S&P 500 (o pregao ainda estava aberto). Regra do repositorio:
# so fechamento consolidado. Criterio deliberadamente simples e sem horario de
# fechamento: data da barra < data de hoje na praca. Custo: o fechamento de D so
# aparece a partir da meia-noite local de D+1, o que ja e o contrato do projeto
# ("cada execucao fecha o pregao anterior").
FUSO_DA_PRACA = {"spx": "America/New_York", "ibov": "America/Sao_Paulo"}

_BROWSER_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Connection": "keep-alive",
}

# O FRED recebe a identificacao da propria biblioteca, e nao a de navegador. De
# 11/2026 a 23/12/2026 ele deu ReadTimeout em toda execucao, e o registro dizia que
# bloqueava a faixa de IP dos runners. Em 23/12, do mesmo tipo de runner, o
# b3-derivatives-dashboard leu SP500 e NASDAQCOM com o cabecalho padrao do requests.
# tools/diagnostico_juros.py mede as duas formas.
FRED_HEADERS = {"User-Agent": requests.utils.default_user_agent(), "Accept": "*/*"}


# ---------------------------------------------------------------------------
# Parsers (puros, testaveis offline)
# ---------------------------------------------------------------------------

def _parse_yahoo_payload(payload: dict, symbol: str) -> pd.Series:
    """Extrai a serie de fechamento do payload do endpoint chart."""
    chart = payload.get("chart") or {}
    if chart.get("error"):
        raise SourceUnavailable(f"Yahoo retornou erro para {symbol}: {chart['error']}")
    results = chart.get("result") or []
    if not results:
        raise SourceUnavailable(f"Yahoo sem 'result' para {symbol}")
    res = results[0]
    ts = res.get("timestamp")
    quotes = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    closes = quotes.get("close")
    if not ts or not closes:
        raise SourceUnavailable(f"Yahoo sem timestamp/close para {symbol}")
    s = pd.Series(closes, index=pd.to_datetime(ts, unit="s", utc=True))
    s.index = s.index.tz_convert(None).normalize()
    return _limpar(s)


def _parse_fred_csv(texto: str, series_id: str) -> pd.Series:
    """FRED usa '.' para observacao ausente; nunca preencher, sempre descartar."""
    df = pd.read_csv(io.StringIO(texto))
    if df.shape[1] < 2:
        raise SourceUnavailable(f"CSV do FRED inesperado para {series_id}: {list(df.columns)}")
    col_data, col_val = df.columns[0], df.columns[1]
    idx = pd.to_datetime(df[col_data], errors="coerce")
    val = pd.to_numeric(df[col_val].astype(str).str.strip().replace(".", pd.NA),
                        errors="coerce")
    return _limpar(pd.Series(val.values, index=pd.DatetimeIndex(idx)))


def _limpar(s: pd.Series) -> pd.Series:
    s = s[~s.index.isna()].dropna().astype("float64")
    return s[~s.index.duplicated(keep="last")].sort_index()


# ---------------------------------------------------------------------------
# Provedores
# ---------------------------------------------------------------------------

def _via_yfinance(indice: str, periodo: str = "max") -> pd.Series:
    """Biblioteca yfinance: cuida de cookie, crumb, sessao e impersonacao TLS."""
    try:
        import yfinance as yf
    except ImportError as exc:  # pragma: no cover
        raise SourceUnavailable(f"yfinance não instalado: {exc}") from exc
    simbolo = SYMBOLS[indice]["yahoo"]
    df = yf.Ticker(simbolo).history(period=periodo, interval="1d", auto_adjust=False,
                                    actions=False, timeout=45, raise_errors=True)
    if df is None or df.empty or "Close" not in df.columns:
        raise SourceUnavailable(f"yfinance devolveu vazio para {simbolo}")
    s = df["Close"]
    if getattr(s.index, "tz", None) is not None:
        s.index = s.index.tz_convert(None)
    s.index = pd.DatetimeIndex(s.index).normalize()
    return _limpar(s)


def _via_yahoo_crumb(indice: str) -> pd.Series:
    """Fluxo cookie -> crumb -> chart, feito a mao com sessao propria."""
    simbolo = SYMBOLS[indice]["yahoo"]
    ses = requests.Session()
    ses.headers.update(_BROWSER_HEADERS)
    try:
        ses.get(YAHOO_COOKIE_URL, timeout=20)  # 404 e esperado; o que importa e o cookie
    except Exception as exc:  # noqa: BLE001
        log.warning("cookie do Yahoo não obtido: %s", exc)
    crumb = ""
    try:
        r = ses.get(YAHOO_CRUMB_URL, timeout=20)
        if r.ok and r.text and "<" not in r.text:
            crumb = r.text.strip()
    except Exception as exc:  # noqa: BLE001
        log.warning("crumb do Yahoo não obtido: %s", exc)

    url = YAHOO_CHART.format(symbol=requests.utils.quote(simbolo, safe=""))
    if crumb:
        url += "&crumb=" + requests.utils.quote(crumb, safe="")
    ultimo = None
    for tentativa in range(1, 4):
        try:
            r = ses.get(url, timeout=45)
            if r.status_code == 429:
                raise SourceUnavailable("429 (limite de requisições)")
            r.raise_for_status()
            return _parse_yahoo_payload(json.loads(r.text), simbolo)
        except Exception as exc:  # noqa: BLE001
            ultimo = exc
            log.warning("yahoo_crumb tentativa %d para %s: %s", tentativa, simbolo, exc)
            time.sleep(6 * tentativa)
    raise SourceUnavailable(f"yahoo_crumb falhou para {simbolo}: {ultimo}")


def _via_stooq(indice: str) -> pd.Series:
    simbolo = SYMBOLS[indice]["stooq"]
    raw = get(STOOQ_TEMPLATE.format(symbol=simbolo), headers=_BROWSER_HEADERS)
    # O Stooq passou a responder uma pagina HTML com HTTP 200. Lida como CSV, ela
    # virava "colunas=['<!DOCTYPE html>..." -- e essa marcacao ia parar no painel.
    if raw.lstrip()[:1] == b"<":
        raise SourceUnavailable("Stooq respondeu página HTML, não CSV")
    df = pd.read_csv(io.BytesIO(raw))
    if "Date" not in df.columns or "Close" not in df.columns:
        raise SourceUnavailable(
            f"layout inesperado do Stooq para {simbolo}: colunas={list(df.columns)[:3]}")
    idx = pd.to_datetime(df["Date"], errors="coerce")
    return _limpar(pd.Series(pd.to_numeric(df["Close"], errors="coerce").values,
                             index=pd.DatetimeIndex(idx)))


def _via_fred(indice: str) -> pd.Series:
    """Somente S&P 500, e com horizonte reduzido (~10 anos, por licenca do FRED)."""
    series_id = SYMBOLS[indice].get("fred")
    if not series_id:
        raise SourceUnavailable(f"FRED não publica série diária para {indice}")
    raw = get(FRED_CSV.format(series=series_id), headers=FRED_HEADERS)
    return _parse_fred_csv(raw.decode("utf-8", errors="replace"), series_id)


PROVEDORES = {
    "yfinance": _via_yfinance,
    "yahoo_crumb": _via_yahoo_crumb,
    "stooq": _via_stooq,
    "fred": _via_fred,
}
ORDEM = ("yfinance", "yahoo_crumb", "stooq", "fred")


def somente_consolidado(s: pd.Series, indice: str, agora: pd.Timestamp | None = None) -> pd.Series:
    """Descarta barras cuja data ainda nao passou no fuso da bolsa (pregao em curso)."""
    agora = pd.Timestamp.now(tz="UTC") if agora is None else agora
    hoje_local = agora.tz_convert(ZoneInfo(FUSO_DA_PRACA[indice])).tz_localize(None).normalize()
    return s[s.index < hoje_local]


# Completa a ponta so em atraso curto: a janela de reforco e de cinco pregoes.
ATRASO_MAX_COMPLETAVEL = 4
# Diferenca relativa tolerada nos dias em comum (arredondamento entre fontes).
TOLERANCIA_SOBREPOSICAO = 1e-4


def _dia_util_esperado(indice: str, agora: pd.Timestamp) -> pd.Timestamp:
    """Ultimo dia de semana ja encerrado na praca. Nao conhece feriado."""
    hoje = agora.tz_convert(ZoneInfo(FUSO_DA_PRACA[indice])).tz_localize(None).normalize()
    return hoje - pd.offsets.BDay(1)


def _via_b3(indice: str, agora: pd.Timestamp) -> pd.Series:
    """Fechamento oficial do Ibovespa. Em janeiro traz tambem o ano anterior."""
    if indice != "ibov":
        raise SourceUnavailable("a B3 só publica os próprios índices")
    hoje = agora.tz_convert(ZoneInfo(FUSO_DA_PRACA[indice]))
    anos = [hoje.year - 1, hoje.year] if hoje.month == 1 else [hoje.year]
    partes = []
    for ano in anos:
        try:
            partes.append(b3.fetch_ibov_fechamento(ano))
        except SourceUnavailable as exc:
            # No primeiro pregao do ano a grade nova ainda esta vazia.
            log.warning("%s", exc)
    if not partes:
        raise SourceUnavailable("B3 sem fechamento do índice")
    return _limpar(pd.concat(partes))


def _via_fred_curto(indice: str) -> pd.Series:
    """FRED com uma tentativa curta: e reforco, nao vale segurar a execucao."""
    series_id = SYMBOLS[indice].get("fred")
    if not series_id:
        raise SourceUnavailable("o FRED não tem este índice")
    raw = get(FRED_CSV.format(series=series_id), headers=FRED_HEADERS,
              timeout=20, retries=1)
    return _parse_fred_csv(raw.decode("utf-8", errors="replace"), series_id)


def _via_ultimo_negocio(indice: str) -> pd.Series:
    """Serie curta do Yahoo mais o ultimo negocio, que ele informa a parte.

    Quando a barra diaria vem nula, `regularMarketPrice` continua la, com data e
    hora. Quem chama descarta o dia em curso; sobrando, o negocio e o ultimo de um
    pregao encerrado, isto e, o fechamento. Conferido em 22/12/2026: o Yahoo dava
    165.944,875 para o Ibovespa e a B3 publicou 165.944,87.
    """
    import yfinance as yf

    papel = yf.Ticker(SYMBOLS[indice]["yahoo"])
    df = papel.history(period="5d", interval="1d", auto_adjust=False, actions=False,
                       timeout=45, raise_errors=True)
    meta = papel.history_metadata
    preco, quando = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if not preco or quando is None:
        raise SourceUnavailable("Yahoo sem último negócio")
    quando = (pd.Timestamp(quando) if isinstance(quando, pd.Timestamp)
              else pd.Timestamp(quando, unit="s", tz="UTC"))
    dia = quando.tz_convert(ZoneInfo(FUSO_DA_PRACA[indice])).tz_localize(None).normalize()
    s = df["Close"]
    if getattr(s.index, "tz", None) is not None:
        s.index = s.index.tz_localize(None)
    s.index = pd.DatetimeIndex(s.index).normalize()
    return _limpar(pd.concat([s, pd.Series([float(preco)], index=[dia])]))


def completar_ponta(s: pd.Series, indice: str,
                    agora: pd.Timestamp | None = None) -> tuple[pd.Series, str]:
    """Busca os pregoes que faltam no fim da serie. Devolve (serie, nota).

    Em 23/12/2026, as 12h UTC, o historico longo do Yahoo veio sem o fechamento de
    22/12 nos dois indices, e o painel ficou um pregao atras com o estagio `ok`: a
    ordem de reserva so troca de provedor quando ele FALHA, nao quando atrasa.

    Nada e estimado. A barra so entra se a fonte de reforco concordar com a serie
    em pelo menos dois pregoes em comum; senao a serie fica como estava, e a nota
    diz que falta o dia. Em feriado a nota tambem aparece: aqui nao ha calendario.
    """
    agora = pd.Timestamp.now(tz="UTC") if agora is None else agora
    esperado = _dia_util_esperado(indice, agora)
    ultima = s.index.max()
    atraso = len(pd.bdate_range(ultima, esperado)) - 1
    if ultima >= esperado or atraso > ATRASO_MAX_COMPLETAVEL:
        return s, ""
    oficial = (("B3", lambda: _via_b3(indice, agora)) if indice == "ibov"
               else ("FRED", lambda: _via_fred_curto(indice)))
    motivos = []
    for nome, buscar in (oficial,
                         ("yfinance 5d", lambda: _via_yfinance(indice, "5d")),
                         ("último negócio do Yahoo", lambda: _via_ultimo_negocio(indice)),
                         ("stooq", lambda: PROVEDORES["stooq"](indice))):
        try:
            extra = somente_consolidado(_limpar(buscar()), indice, agora)
        except Exception as exc:  # noqa: BLE001
            log.warning("reforco %s falhou em %s: %s", nome, indice, str(exc)[:160])
            motivos.append(f"{nome} falhou ({type(exc).__name__}: {str(exc)[:70]})")
            continue
        comuns = s.index.intersection(extra.index)[-5:]
        if len(comuns) < 2:
            motivos.append(f"{nome} sem dias em comum para conferir")
            continue
        if ((s[comuns] - extra[comuns]).abs() / s[comuns]).max() > TOLERANCIA_SOBREPOSICAO:
            log.warning("reforco %s diverge de %s nos dias em comum; ignorado", nome, indice)
            motivos.append(f"{nome} diverge nos dias em comum")
            continue
        novas = extra[extra.index > ultima]
        if len(novas):
            dias = ", ".join(str(d.date()) for d in novas.index)
            return pd.concat([s, novas]), f"; {dias} completado por {nome}"
        motivos.append(f"{nome} vai só até {extra.index.max().date()}")
    return s, (f"; SEM barra de {esperado.date()} (feriado na praça ou atraso): "
               + ", ".join(motivos))


def fetch_index_close(indice: str):
    """Devolve (serie, descricao_do_provedor).

    O filtro por START_DATE e aplicado, mas NAO se exige que a serie comece em
    2010: se o provedor so cobre um trecho, usa-se o trecho e o horizonte real
    aparece no diagnostico. Exigir 16 anos e descartar 10 seria trocar dado bom
    por dado nenhum.
    """
    if indice not in SYMBOLS:
        raise ValueError(f"índice desconhecido: {indice}")
    erros = []
    for nome in ORDEM:
        try:
            bruta = _limpar(PROVEDORES[nome](indice))
            s = somente_consolidado(bruta, indice).loc[START_DATE:]
            if s.empty:
                raise SourceUnavailable(f"série vazia após {START_DATE}")
            s, nota = completar_ponta(s, indice)
            s.name = indice
            anos = (s.index.max() - s.index.min()).days / 365.25
            desc = f"provedor: {nome}; horizonte: {br(anos)} anos ({len(s)} pregões)"
            # Sem isto, "o provedor nao mandou a barra" e "o filtro a cortou" saem iguais
            # no status.json (caso de 23/12/2026: serie parada em 21/12 as 12h UTC).
            if bruta.index.max() > s.index.max():
                desc += (f"; última barra do provedor {bruta.index.max().date()} "
                         f"(descartada por não consolidada)")
            else:
                desc += f"; última barra do provedor {bruta.index.max().date()}"
            desc += nota
            if s.index.min() > pd.Timestamp(START_DATE) + pd.Timedelta(days=200):
                desc += f"; ATENÇÃO: cobertura começa em {s.index.min().date()}, " \
                        f"não em {START_DATE}"
            log.info("%s -> %s", indice, desc)
            return s, desc
        except Exception as exc:  # noqa: BLE001
            erros.append(f"{nome}: {str(exc)[:160]}")
            log.warning("%s indisponível em %s: %s", indice, nome, exc)
    raise SourceUnavailable(f"{indice}: nenhum provedor respondeu. " + " | ".join(erros))

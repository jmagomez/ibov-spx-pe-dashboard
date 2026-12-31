"""Juros de 10 anos dos EUA, nominal e real: Tesouro dos EUA, com o FRED de reserva.

  ust10  - Treasury de 10 anos, taxa nominal, % a.a., diaria (FRED: DGS10).
  tips10 - TIPS de 10 anos, taxa REAL, % a.a., diaria desde 2003 (FRED: DFII10).

O estagio ainda se chama `juros_fred` no status.json: renomea-lo quebraria a
comparacao com a execucao anterior no digest. A fonte de fato esta no detalhe.

Por que isto entrou no dashboard. O painel dizia, na legenda do earnings
yield, que ele "e a forma comparavel a juros -- e a unica em que a pergunta
'caro em relacao a que?' tem resposta". E nao mostrava juro nenhum. A pergunta
ficava formulada e sem resposta, justamente no momento em que ela e a mais
informativa: em setembro de 2026 o Treasury de 10 anos fechou acima de 5% e o
TIPS de 10 anos leiloou a 2,65% real, a maior taxa desde 2008. Com o CAPE em
~40, o rendimento de lucro normalizado (1/CAPE ~ 2,5%) fica ABAIXO do juro
real sem risco. Isso nao aparecia em lugar nenhum do painel.

Mesma regra do resto do repositorio: o FRED marca observacao ausente com '.',
e ela e descartada, nunca preenchida.
"""
from __future__ import annotations

import io
import json
import logging
import re
from datetime import datetime, timezone
from typing import Optional

import pandas as pd

from ..config import (JUROS_CACHE, JUROS_CACHE_META, JUROS_JANELA_INCREMENTAL_DIAS,
                      START_DATE)
from .http import SourceUnavailable, get
from .prices import FRED_CSV, FRED_HEADERS, _BROWSER_HEADERS, _parse_fred_csv

log = logging.getLogger(__name__)

SERIES = {
    "ust10": "DGS10",
    "tips10": "DFII10",
}

# Faixa de plausibilidade, em % a.a. Fora dela nao e taxa de 10 anos: e coluna
# errada, unidade errada (fracao em vez de percentual) ou pagina de erro que
# passou pelo parser. O TIPS ja foi negativo (-1,2% em 2021), dai o piso.
FAIXA_PLAUSIVEL = (-3.0, 20.0)


# Reserva: o proprio Tesouro americano publica as curvas diarias, nominal e real,
# em CSV por ano. Na execucao de 26/09/2026 o FRED deu ReadTimeout tres vezes a
# partir do runner, e o estagio de juros inteiro ficou vazio.
TREASURY_CSV = ("https://home.treasury.gov/resource-center/data-chart-center/"
                "interest-rates/daily-treasury-rates.csv/{ano}/all?type={tipo}"
                "&field_tdr_date_value={ano}&page&_format=csv")
TREASURY_TIPO = {"ust10": "daily_treasury_yield_curve",
                 "tips10": "daily_treasury_real_yield_curve"}


def _parse_treasury_csv(texto: str) -> pd.Series:
    """Coluna de 10 anos ("10 Yr" na nominal, "10 YR" na real) do CSV do Tesouro."""
    df = pd.read_csv(io.StringIO(texto))
    col = next((c for c in df.columns if re.fullmatch(r"\s*10\s*yr?s?\s*", str(c), re.I)), None)
    if col is None or "Date" not in df.columns:
        raise SourceUnavailable(f"CSV do Tesouro sem coluna de 10 anos: {list(df.columns)[:8]}")
    idx = pd.to_datetime(df["Date"], format="%m/%d/%Y", errors="coerce")
    s = pd.Series(pd.to_numeric(df[col], errors="coerce").values, index=idx)
    s = s[~s.index.isna()].dropna()
    return s[~s.index.duplicated(keep="last")].sort_index()


def resumir_erros(erros: dict) -> str:
    """{ano: excecao} -> '17 ano(s): HTTPError 404 (2010-2026)'. Curto e sem URL.

    O formato antigo cortava cada erro em 80 caracteres, e a mensagem comecava
    pela URL: o status.json de 02/12/2026 trazia a mesma URL tres vezes e nenhuma
    palavra sobre o 404. Agrupado por causa, o diagnostico cabe numa linha.
    """
    if not erros:
        return ""
    por_causa: dict[str, list] = {}
    for ano, exc in erros.items():
        chave = exc.resumo() if isinstance(exc, SourceUnavailable) else type(exc).__name__
        por_causa.setdefault(chave, []).append(ano)
    partes = []
    for causa, anos in sorted(por_causa.items(), key=lambda kv: -len(kv[1])):
        faixa = f"{min(anos)}-{max(anos)}" if len(anos) > 1 else f"{anos[0]}"
        partes.append(f"{len(anos)} ano(s): {causa} ({faixa})")
    return "; ".join(partes)


def _ano_novo_sem_curva(ultima: pd.Timestamp, hoje: datetime) -> bool:
    """Primeiros dias de janeiro, antes da primeira curva do ano.

    A curva sai no fim do dia util em Nova York. Ate la o CSV do ano novo pode nao
    existir, e o fim de dezembro E o dado mais recente: nao ha atraso de fonte.
    """
    return (hoje.month == 1 and hoje.day <= 5
            and ultima >= pd.Timestamp(year=hoje.year - 1, month=12, day=28))


def _via_treasury(nome: str, desde: Optional[pd.Timestamp] = None,
                  hoje: Optional[datetime] = None) -> pd.Series:
    """CSV anual do Tesouro. Com `desde`, so os anos a partir dele (coleta incremental)."""
    hoje = hoje or datetime.now(timezone.utc)
    ano_fim = hoje.year
    ano_ini = int(START_DATE[:4]) if desde is None else int(desde.year)
    partes, erros = [], {}
    for ano in range(ano_ini, ano_fim + 1):
        try:
            raw = get(TREASURY_CSV.format(ano=ano, tipo=TREASURY_TIPO[nome]),
                      headers=_BROWSER_HEADERS, retries=2, timeout=40)
            parte = _parse_treasury_csv(raw.decode("utf-8", errors="replace"))
            if not parte.empty:
                partes.append(parte)
        except Exception as exc:  # noqa: BLE001
            erros[ano] = exc
    if partes and ano_fim in erros and _ano_novo_sem_curva(partes[-1].index.max(), hoje):
        del erros[ano_fim]
    # O ano corrente precisa ter vindo. `partes[-1]` nao basta: e o ultimo ano
    # que DEU CERTO, que pode ser um ano velho.
    if not partes or partes[-1].index.max().year < ano_fim and ano_fim in erros:
        raise SourceUnavailable(f"Tesouro {nome}: sem o ano corrente -- {resumir_erros(erros)}")
    s = pd.concat(partes).sort_index()
    s.attrs["fonte"] = "Tesouro dos EUA (home.treasury.gov)"
    if erros:
        s.attrs["anos_faltando"] = resumir_erros(erros)
    return s[~s.index.duplicated(keep="last")]


def _via_fred(nome: str, desde: Optional[pd.Timestamp] = None) -> pd.Series:
    series_id = SERIES[nome]
    inicio = START_DATE if desde is None else desde.strftime("%Y-%m-%d")
    url = FRED_CSV.format(series=series_id) + f"&cosd={inicio}"
    raw = get(url, headers=FRED_HEADERS, retries=2, timeout=30)
    s = _parse_fred_csv(raw.decode("utf-8", errors="replace"), series_id)
    s.attrs["fonte"] = f"FRED {series_id}"
    return s


# Disjuntor do FRED dentro de uma execucao. Medido no runner em 06/12/2026
# (tools/diagnostico_juros.py): DNS, TCP e TLS ok, e a resposta HTTP nao vem --
# ReadTimeout de 63 s por serie, com o pedido de 45 dias tanto quanto com o de 17
# anos. A conclusao de entao, bloqueio da faixa de IP dos runners, caiu em
# 23/12/2026: ver FRED_HEADERS em prices.py. O disjuntor fica para qualquer queda:
# depois da primeira falha, a segunda serie nao repete a espera.
_FRED_FORA_NESTA_EXECUCAO = False


def fetch_serie(nome: str, desde: Optional[pd.Timestamp] = None) -> pd.Series:
    """Serie diaria em % a.a. Levanta SourceUnavailable se nada utilizavel vier.

    TESOURO PRIMEIRO, FRED de reserva (ate 12/2026 era o contrario). O Tesouro e
    a fonte primaria que o FRED republica -- DGS10 e DFII10 sao copia das curvas
    diarias dele, e os valores conferem (DFII10 = 2,78 / 2,88 / 2,91 em 30/11,
    01/12 e 02/12/2026 nos dois). A ordem antiga custava ~2 minutos por execucao
    esperando o ReadTimeout do FRED (causa provavel em FRED_HEADERS, prices.py).
    O atributo `fonte` diz qual respondeu. Com `desde`, so a janela recente.
    """
    global _FRED_FORA_NESTA_EXECUCAO
    series_id = SERIES[nome]
    try:
        s = _via_treasury(nome, desde)
    except Exception as exc:  # noqa: BLE001
        motivo = exc.resumo() if isinstance(exc, SourceUnavailable) else type(exc).__name__
        if _FRED_FORA_NESTA_EXECUCAO:
            raise SourceUnavailable(
                f"{series_id}: Tesouro {motivo}; FRED não tentado (falhou antes nesta execução)"
            ) from exc
        log.warning("Tesouro %s indisponível (%s); tentando o FRED", series_id, motivo)
        try:
            s = _via_fred(nome, desde)
        except Exception as exc2:  # noqa: BLE001
            _FRED_FORA_NESTA_EXECUCAO = True
            motivo2 = exc2.resumo() if isinstance(exc2, SourceUnavailable) else type(exc2).__name__
            raise SourceUnavailable(f"{series_id}: Tesouro {exc}; FRED {motivo2}") from exc2
    if s.empty:
        raise SourceUnavailable(f"{series_id}: série vazia")
    lo, hi = FAIXA_PLAUSIVEL
    fora = s[(s < lo) | (s > hi)]
    if len(fora) > 0.01 * len(s):
        raise SourceUnavailable(
            f"{s.attrs.get('fonte', series_id)}: {len(fora)} observações fora de [{lo}, {hi}] -- "
            f"unidade ou coluna errada, recusado")
    fonte = s.attrs.get("fonte", "")
    s = s[(s >= lo) & (s <= hi)]
    s.attrs["fonte"] = fonte
    log.info("%s: %d observações, %s a %s", fonte, len(s),
             s.index.min().date(), s.index.max().date())
    return s


# ---------------------------------------------------------------------------
# Cache e coleta incremental
# ---------------------------------------------------------------------------

def carregar_cache() -> tuple[pd.DataFrame, dict]:
    """(observacoes, metadados). Colunas = nomes de SERIES; indice = data.

    Vazio se nao houver cache ou se ele estiver ilegivel -- cache corrompido e
    tratado como ausente, nunca como serie.
    """
    if not JUROS_CACHE.exists():
        return pd.DataFrame(), {}
    try:
        df = pd.read_csv(JUROS_CACHE, parse_dates=["data"], index_col="data")
    except Exception as exc:  # noqa: BLE001
        log.warning("cache de juros ilegível, ignorado: %s", exc)
        return pd.DataFrame(), {}
    df = df[[c for c in SERIES if c in df.columns]].sort_index()
    meta: dict = {}
    if JUROS_CACHE_META.exists():
        try:
            meta = json.loads(JUROS_CACHE_META.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            meta = {}
    return df, meta


def salvar_cache(series: dict[str, pd.Series], meta: dict) -> None:
    """Grava SO observacao vinda de fonte (nada de ffill: dia sem dado fica vazio)."""
    if not series:
        return
    df = pd.DataFrame({n: s for n, s in series.items() if s is not None and not s.empty})
    if df.empty:
        return
    JUROS_CACHE.parent.mkdir(parents=True, exist_ok=True)
    df.index.name = "data"
    df.sort_index().round(4).to_csv(JUROS_CACHE)
    JUROS_CACHE_META.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                                encoding="utf-8")


def mesclar(base: pd.Series, novo: pd.Series) -> pd.Series:
    """Cache + coleta nova. Na sobreposicao, vale a coleta nova (revisao da fonte)."""
    if base is None or base.empty:
        return novo.sort_index()
    if novo is None or novo.empty:
        return base.sort_index()
    s = pd.concat([base[~base.index.isin(novo.index)], novo]).sort_index()
    return s[~s.index.duplicated(keep="last")]


def janela_incremental(base: pd.Series) -> Optional[pd.Timestamp]:
    """Desde quando pedir. None = historico inteiro (sem cache)."""
    if base is None or base.dropna().empty:
        return None
    return base.dropna().index.max() - pd.Timedelta(days=JUROS_JANELA_INCREMENTAL_DIAS)


def coletar(nome: str, cache: pd.DataFrame, meta: dict, buscar=None) -> tuple[pd.Series, dict]:
    """Uma serie, da fonte quando ela responde, do cache quando nao.

    Devolve (serie, info). `info["origem"]` e "fonte" ou "cache"; com "cache",
    `info["erro"]` diz por que a fonte falhou e `info["coletado_em_utc"]`, de
    quando sao os numeros. Levanta SourceUnavailable so se nao houver NEM fonte
    NEM cache -- o mesmo contrato de antes para o caso sem historico.

    `buscar` existe para o teste injetar a fonte sem rede.
    """
    buscar = buscar or fetch_serie
    base = cache[nome].dropna() if (not cache.empty and nome in cache.columns) else pd.Series(dtype=float)
    desde = janela_incremental(base)
    try:
        novo = buscar(nome, desde)
    except Exception as exc:  # noqa: BLE001
        if base.empty:
            raise
        anterior = dict(meta.get(nome) or {})
        info = {"origem": "cache", "erro": str(exc)[:300],
                "fonte": anterior.get("fonte", "?"),
                "coletado_em_utc": anterior.get("coletado_em_utc", "?")}
        serie = base.copy()
        serie.attrs["fonte"] = f"CACHE ({info['fonte']}, coletado em {info['coletado_em_utc']})"
        log.warning("%s: fonte indisponível, servindo o cache até %s", nome, base.index.max().date())
        return serie, info
    serie = mesclar(base, novo)
    serie.attrs["fonte"] = novo.attrs.get("fonte", "")
    info = {"origem": "fonte", "fonte": serie.attrs["fonte"],
            "coletado_em_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "incremental_desde": None if desde is None else str(desde.date())}
    if novo.attrs.get("anos_faltando"):
        info["anos_faltando"] = novo.attrs["anos_faltando"]
    return serie, info


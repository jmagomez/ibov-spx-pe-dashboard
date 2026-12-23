"""Composicao vigente do Ibovespa, via portal de indices da B3.

Limitacao central e assumida: a B3 nao publica, em formato aberto, o historico
de composicao da carteira desde 2010. O que se obtem aqui e a carteira VIGENTE.
Aplicar a carteira de hoje ao passado introduz vies de sobrevivencia. Ver
LIMITACOES.md, secao 2. Nao ha contorno gratuito para isso; o projeto declara o
vies em vez de disfarca-lo.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import logging

import pandas as pd

from ..config import (B3_INDEX_CLOSE, B3_INDEX_PORTFOLIO, B3_LISTED_COMPANIES, CADASTRO_B3_CACHE,
                      CADASTRO_B3_CACHE_META, MAX_STALE_DAYS_CADASTRO)
from .http import SourceUnavailable, get

log = logging.getLogger(__name__)


def fetch_ibov_composition() -> pd.DataFrame:
    """DataFrame com codigo, empresa, tipo, quantidade teorica e participacao (%).

    O endpoint da B3 recebe os parametros como JSON codificado em base64 no path.
    E um endpoint interno do portal, sem contrato publico de estabilidade: se a
    B3 mudar a interface, este coletor quebra. Isso esta registrado como risco
    conhecido em LIMITACOES.md, secao 5.
    """
    params = {"language": "pt-br", "pageNumber": 1, "pageSize": 200, "index": "IBOV",
              "segment": "1"}
    token = base64.b64encode(json.dumps(params).encode()).decode()
    raw = get(B3_INDEX_PORTFOLIO + token,
              headers={"Accept": "application/json",
                       "Referer": "https://sistemaswebb3-listados.b3.com.br/"})
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise SourceUnavailable(f"resposta da B3 nao e JSON valido: {exc}") from exc

    results = payload.get("results")
    if not results:
        raise SourceUnavailable(f"payload da B3 sem 'results': chaves={list(payload)}")

    df = pd.DataFrame(results)
    rename = {"cod": "codigo", "asset": "empresa", "type": "tipo",
              "theoricalQty": "qtd_teorica", "part": "participacao_pct"}
    df = df.rename(columns={k: v for k, v in rename.items() if k in df.columns})
    for col in ("qtd_teorica", "participacao_pct"):
        if col in df.columns:
            df[col] = (df[col].astype(str)
                       .str.replace(".", "", regex=False)
                       .str.replace(",", ".", regex=False))
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "codigo" not in df.columns:
        raise SourceUnavailable(f"payload da B3 sem coluna de codigo: {list(df.columns)}")
    df.attrs.update(ler_cabecalho(payload.get("header") or {}))
    log.info("Ibovespa: %d ativos na carteira vigente; redutor %s em %s", len(df),
             df.attrs.get("redutor"), df.attrs.get("data_carteira"))
    return df


def _numero_br(v) -> float | None:
    try:
        return float(str(v).replace(".", "").replace(",", "."))
    except (TypeError, ValueError):
        return None


def ler_cabecalho(header: dict) -> dict:
    """Redutor e data da carteira, do cabecalho da carteira do dia.

    Pela metodologia da B3, valor do indice = soma(preco x quantidade teorica)
    / redutor. Com o redutor, o valor da carteira em reais sai do proprio
    indice: soma(preco x quantidade) = indice x redutor. E o numerador do P/L
    em nivel. Verificado em 26/09/2026: o cabecalho traz
    {"reductor": "14.013.018,53470505", "theoricalQty": "93.803.750.400",
    "date": "28/09/26"}.
    """
    out = {}
    red = _numero_br(header.get("reductor"))
    if red and red > 0:
        out["redutor"] = red
    qt = _numero_br(header.get("theoricalQty"))
    if qt and qt > 0:
        out["qtd_teorica_total"] = qt
    data = pd.to_datetime(str(header.get("date", "")), format="%d/%m/%y", errors="coerce")
    if pd.notna(data):
        out["data_carteira"] = str(data.date())
    return out


def _parse_fechamento_indice(payload: dict, ano: int) -> pd.Series:
    """Grade dia x mes (`day`, `rateValue1`..`rateValue12`) -> serie por data.

    Codigo de indice desconhecido devolve HTTP 200 com `results` nulo: e erro, e
    nao "sem pregao".
    """
    linhas = (payload or {}).get("results")
    if not linhas:
        raise SourceUnavailable("B3: grade de fechamento do indice veio vazia")
    valores = {}
    for linha in linhas:
        for mes in range(1, 13):
            v = _numero_br(linha.get(f"rateValue{mes}"))
            if v:
                valores[pd.Timestamp(year=ano, month=mes, day=int(linha["day"]))] = v
    if not valores:
        raise SourceUnavailable("B3: grade de fechamento sem nenhum valor")
    return pd.Series(valores, dtype="float64").sort_index()


def fetch_ibov_fechamento(ano: int) -> pd.Series:
    """Fechamento oficial do Ibovespa no ano, publicado pela propria B3."""
    ultimo: Exception | None = None
    for codigo in ("IBOV", "IBOVESPA"):
        params = {"index": codigo, "language": "pt-br", "year": str(ano)}
        token = base64.b64encode(json.dumps(params).encode()).decode()
        try:
            raw = get(B3_INDEX_CLOSE + token, headers={"Accept": "application/json"},
                      timeout=30, retries=2)
            return _parse_fechamento_indice(json.loads(raw), ano)
        except Exception as exc:  # noqa: BLE001
            ultimo = exc
    raise SourceUnavailable(f"B3 fechamento do indice {ano}: {str(ultimo)[:160]}")


def fetch_empresas_listadas() -> pd.DataFrame:
    """Cadastro de companhias listadas: raiz do codigo, CNPJ e codigo CVM.

    A carteira do indice traz o codigo (VALE3) e o nome de pregao (VALE); nao
    traz CNPJ nem codigo CVM. A CVM identifica companhia por CNPJ e codigo CVM;
    nao conhece codigo de negociacao. Este cadastro e o unico ponto em que os
    dois universos se tocam, e por isso a conciliacao depende dele.

    PAGINADO, e o tamanho da pagina importa duas vezes:

      - pageSize=500 devolveu `{"page": ..., "results": []}`: HTTP 200, resposta
        bem formada, e vazia. O endpoint tem teto de pagina e, acima dele, nao
        recusa o pedido -- devolve nada.
      - o teto de 20 paginas x 100 cortava a lista em 2000 registros. O cadastro
        tem mais que isso, e as companhias alem do corte simplesmente nao
        existiam para a conciliacao. Foi o que manteve ITUB, PETR e outras 20
        fora da serie do Ibovespa.

    Endpoint interno do portal, sem contrato publico -- mesmo risco ja registrado
    para a carteira. Se a resposta vier sem os campos esperados, a funcao levanta
    excecao com a lista de campos recebidos, para que a mudanca de layout apareca
    no diagnostico em vez de virar cobertura baixa sem explicacao.
    """
    # O teto de 20 paginas x 100 registros cortava a lista em 2000 -- e o
    # cadastro tem mais que isso. Foi essa truncagem, e nao o CNPJ da entidade
    # errada, que deixou ITUB, PETR, VIVT, RENT e outros 18 de fora: a raiz
    # deles simplesmente nao chegava a estar na tabela. O diagnostico mostrou
    # 1997 companhias e as 22 raizes ausentes, todas com "NAO ESTA".
    linhas, pagina, total_paginas, campos = [], 1, 1, []
    total_informado = None
    while pagina <= total_paginas and pagina <= 200:
        params = {"language": "pt-br", "pageNumber": pagina, "pageSize": 100}
        token = base64.b64encode(json.dumps(params).encode()).decode()
        raw = get(B3_LISTED_COMPANIES + token,
                  headers={"Accept": "application/json",
                           "Referer": "https://sistemaswebb3-listados.b3.com.br/"})
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise SourceUnavailable(f"cadastro da B3 nao e JSON valido: {exc}") from exc

        page_info = payload.get("page") or {}
        total_paginas = int(page_info.get("totalPages") or 1)
        if total_informado is None:
            total_informado = page_info.get("totalRecords")
        res = payload.get("results") or []
        if not res:
            if pagina == 1:
                raise SourceUnavailable(
                    f"cadastro da B3 devolveu lista vazia na pagina 1; "
                    f"page={page_info}, chaves={list(payload)}")
            break
        campos = list(res[0].keys())
        linhas.extend(res)
        pagina += 1

    if not linhas:
        raise SourceUnavailable("cadastro da B3 sem nenhum registro")

    df = pd.DataFrame(linhas)
    campos = list(df.columns)

    def _escolher(preferencia: tuple) -> str | None:
        """Escolhe por ORDEM DE PREFERENCIA, nao pela ordem das colunas.

        A versao anterior usava next(c for c in campos if c.lower() in {...}),
        que devolve a primeira COLUNA do payload cujo nome esteja no conjunto --
        a prioridade era a da B3, nao a minha. Como codeCVM vem antes de
        issuingCompany na resposta, a raiz foi extraida de um numero, sobrou
        string vazia em todas as linhas, o filtro apagou tudo e o estagio
        terminou "ok" com zero registros. Falha silenciosa: o pior desfecho.
        """
        for alvo in preferencia:
            for c in campos:
                if c.lower() == alvo:
                    return c
        return None

    col_cnpj = _escolher(("cnpj", "companycnpj"))
    col_raiz = _escolher(("issuingcompany", "tradingname", "code"))
    col_cd = _escolher(("codecvm", "cvmcode"))
    if col_cnpj is None or col_raiz is None:
        raise SourceUnavailable(
            f"cadastro da B3 sem campo de CNPJ ou de codigo; campos recebidos: {campos}")

    out = pd.DataFrame({
        "raiz": df[col_raiz].astype(str).str.upper().str.replace(r"[^A-Z]", "", regex=True).str[:4],
        "cnpj": df[col_cnpj].astype(str).map(lambda v: "" if v.lower() in ("none", "nan") else v),
        # codeCVM e a ligacao DIRETA com o registro na CVM -- mais forte que o
        # CNPJ, porque nao depende de qual entidade do grupo a B3 escolheu
        # cadastrar.
        "cd_cvm": (df[col_cd].astype(str).str.replace(r"\D", "", regex=True).str.lstrip("0")
                   if col_cd else ""),
        "nome": df.get("companyName", pd.Series([""] * len(df))).astype(str),
    })
    # Basta UM identificador utilizavel. Exigir CNPJ descartaria companhias que
    # so trazem codeCVM -- e o codeCVM e justamente a ligacao mais forte.
    out = out[(out["raiz"] != "") & ((out["cnpj"] != "") | (out["cd_cvm"] != ""))]
    out = out.drop_duplicates("raiz")

    # Estagio "ok" com zero linhas nao e sucesso: e uma falha que nao avisou.
    # Depois de ter recebido registros da B3, uma tabela vazia so pode vir de
    # leitura errada dos campos, e isso precisa aparecer como erro.
    if out.empty:
        amostra = {c: str(df[c].iloc[0])[:40] for c in campos[:10]}
        raise SourceUnavailable(
            f"cadastro da B3: {len(df)} registros recebidos mas nenhum par "
            f"(codigo, identificador) utilizavel. Campos={campos}; colunas "
            f"escolhidas={col_raiz}/{col_cnpj}/{col_cd}; primeira linha={amostra}")

    # Se a B3 informa quantos registros existem, comparar com o que veio. Uma
    # lista truncada nao se parece com erro: parece uma lista.
    if total_informado:
        try:
            esperado = int(total_informado)
            if len(df) < esperado:
                log.warning("cadastro da B3 incompleto: %d de %d registros "
                            "informados pela propria B3", len(df), esperado)
        except (TypeError, ValueError):
            pass

    log.info("B3: %d companhias listadas (%d registros brutos de %s informados) "
             "em %d pagina(s) de %d; campos %s / %s / %s",
             len(out), len(df), total_informado, pagina - 1, total_paginas,
             col_raiz, col_cnpj, col_cd)
    return out


# --- Cache do cadastro de listadas ------------------------------------------
#
# Mesmo padrao do cache dos juros: guarda a ULTIMA COLETA REAL e e servido
# quando a fonte nao responde. Ver o porque em src/config.py, bloco
# CADASTRO_B3_CACHE -- em resumo, um ReadTimeout de um dia em 18/12/2026
# derrubou a cobertura para 43% e suprimiu a serie inteira do Ibovespa.
#
# O cache nao mascara a falha: quem o usa marca o estagio como degradado.


def salvar_cadastro_cache(empresas: pd.DataFrame) -> None:
    """Grava a coleta boa. Tabela vazia nao vira cache."""
    if empresas is None or empresas.empty:
        return
    CADASTRO_B3_CACHE.parent.mkdir(parents=True, exist_ok=True)
    empresas.to_csv(CADASTRO_B3_CACHE, index=False)
    meta = {
        "coletado_em_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "registros": int(len(empresas)),
    }
    CADASTRO_B3_CACHE_META.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
                                      encoding="utf-8")


def carregar_cadastro_cache() -> tuple[pd.DataFrame, dict]:
    """(cadastro, metadados) da ultima coleta real, ou (vazio, {}).

    Cache ilegivel, sem data de coleta ou mais velho que
    MAX_STALE_DAYS_CADASTRO e tratado como AUSENTE: melhor cair para razao
    social, que o painel ja sabe reportar, do que casar por uma ponte cuja
    idade ninguem consegue afirmar.
    """
    if not CADASTRO_B3_CACHE.exists():
        return pd.DataFrame(), {}
    try:
        df = pd.read_csv(CADASTRO_B3_CACHE, dtype=str)
    except Exception as exc:  # noqa: BLE001
        log.warning("cache do cadastro ilegivel, ignorado: %s", exc)
        return pd.DataFrame(), {}
    if df.empty:
        return pd.DataFrame(), {}
    meta: dict = {}
    if CADASTRO_B3_CACHE_META.exists():
        try:
            meta = json.loads(CADASTRO_B3_CACHE_META.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            meta = {}
    idade = idade_do_cache(meta)
    if idade is None or idade > MAX_STALE_DAYS_CADASTRO:
        log.warning("cache do cadastro descartado (idade=%s dias, teto=%d)",
                    idade, MAX_STALE_DAYS_CADASTRO)
        return pd.DataFrame(), {}
    meta["idade_dias"] = idade
    return df, meta


def idade_do_cache(meta: dict, agora: dt.datetime | None = None) -> int | None:
    """Dias corridos desde a coleta gravada no meta, ou None se ilegivel."""
    bruto = (meta or {}).get("coletado_em_utc")
    if not bruto:
        return None
    try:
        quando = dt.datetime.fromisoformat(str(bruto))
    except ValueError:
        return None
    if quando.tzinfo is None:
        quando = quando.replace(tzinfo=dt.timezone.utc)
    agora = agora or dt.datetime.now(dt.timezone.utc)
    return max(0, (agora - quando).days)

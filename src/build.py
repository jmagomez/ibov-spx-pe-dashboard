"""Orquestrador do pipeline.

Principios que governam este arquivo:

1. Cada estagio e independente. A falha de um nao derruba os demais; ela e
   registrada em data/processed/status.json e exibida no dashboard.
2. Nenhum estagio produz numero que nao tenha vindo de uma fonte. Nao ha
   fallback com media, interpolacao de lucro, valor default ou ultimo valor
   conhecido travado. Alternar entre FONTES documentadas e outra coisa: a fonte
   efetivamente usada aparece no diagnostico.
3. Series com lastro insuficiente sao SUPRIMIDAS, nao publicadas com ressalva
   em letra miuda. O portao de cobertura do Ibovespa implementa isso, e desde
   a correcao da agregacao ele vale data a data, nao so uma vez.
"""
from __future__ import annotations

import json
import logging
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import ibov_nivel, metrics, reconcile
from .config import (MAX_STALE_DAYS_CAPE, MAX_STALE_DAYS_EPS_MENSAL,
                     MAX_STALE_DAYS_EPS_TRIMESTRAL, MAX_STALE_DAYS_JUROS,
                     MAX_STALE_DAYS_LUCRO_ANUAL,
                     MAX_STALE_DAYS_LUCRO_TRIMESTRAL, PROCESSED,
                     REPORTING_LAG_DAYS_INDEX, REPORTING_LAG_DAYS_PIT,
                     REPORTING_LAG_DAYS_PIT_DEZEMBRO, SHILLER_PAGINA,
                     STAT_WINDOW, ITR_INICIO)
from .formato import br, contar, encurtar, mes_br
from .sources import ativos, b3, composicao_cache, cvm, juros, prices, shiller, spdji

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)-7s %(name)s :: %(message)s")
log = logging.getLogger("build")

# Fracao minima do PESO do Ibovespa que precisa ter lucro conciliado para que a
# serie seja publicada. Abaixo disso o agregado nao representa o indice e a
# serie e suprimida. O mesmo numero, na mesma unidade, limita quanto do peso
# pode faltar na soma de uma data especifica.
COBERTURA_MINIMA_IBOV = 0.80


@dataclass
class Stage:
    nome: str
    ok: bool = False
    detalhe: str = ""
    obs: int = 0
    inicio: str = ""
    fim: str = ""
    # ok=True com degradado=True: a fonte NAO respondeu e o estagio publicou a
    # partir de cache de coleta real anterior, dentro do teto de validade. Nao e
    # "ok" (seria esconder a falha) nem "falhou" (o painel tem o numero). O
    # digest, o resumo e o painel mostram esse terceiro estado com o nome dele.
    degradado: bool = False


@dataclass
class Status:
    gerado_em_utc: str = ""
    estagios: list = field(default_factory=list)
    avisos: list = field(default_factory=list)
    vigencias: list = field(default_factory=list)
    conciliacao: dict = field(default_factory=dict)
    dfp_ausentes: list = field(default_factory=list)
    historico_longo: dict = field(default_factory=dict)
    pl_ibov: dict = field(default_factory=dict)

    def add(self, s: Stage) -> None:
        self.estagios.append(asdict(s))


# Antecedencia do aviso de vencimento. 21 dias cobrem tres semanas de
# publicacao mensal (a planilha da Shiller sai uma vez por mes) -- tempo de ver
# o aviso em pelo menos duas execucoes semanais antes de a serie esvaziar.
AVISO_VENCIMENTO_DIAS = 21


def _antecedencia_do_aviso(teto: int) -> int:
    """Antecedencia relativa ao teto da fonte, e nao absoluta.

    Erro corrigido em 21/12/2026, descoberto na primeira execucao com o aviso
    novo em producao: 21 dias de antecedencia aplicados a uma fonte com teto de
    10 dias produzem aviso PERMANENTE. Os juros do Tesouro sao diarios -- a
    ultima observacao e sempre de ontem, a vigencia termina sempre ~10 dias a
    frente, e 10 <= 21 vale todo santo dia. O run de 21/12 saiu com quatro
    avisos, e dois deles (ust10 e tips10) nao informavam nada: a fonte estava
    perfeitamente em dia.

    Aviso que nasce ligado ensina a ignorar avisos -- e esse e o oposto do que
    este projeto faz com silencio e com ruido. Por isso o teto a limita: a
    antecedencia nunca passa de um TERCO do prazo de validade da propria fonte.

      - EPS mensal (teto 210) -> 21 dias, a cadencia da publicacao;
      - CAPE (teto 120)       -> 21 dias;
      - juros (teto 10)       -> 3 dias, isto e, a fonte parada ha 7 dias --
        feriado prolongado nas duas pracas cabe em 4 ou 5, entao 3 dias de
        folga ainda e sinal, nao ruido.
    """
    return min(AVISO_VENCIMENTO_DIAS, max(1, teto // 3))


def _registrar_vigencia(status: Status, fonte: str, step: pd.Series, lag: int,
                        teto: int, daily_index: pd.DatetimeIndex) -> None:
    """Anota ate quando a fonte tem lastro e quanto do fim da serie ficou vazio.

    Sem isto, a unica pista de que uma fonte parou de ser atualizada e a serie
    parar de andar no grafico -- e nem isso, quando o ffill a estende. O aviso
    abaixo e o que transforma silencio em informacao.
    """
    venc = metrics.vencimento(step, lag, teto)
    if pd.isna(venc):
        return
    ultimo_pregao = daily_index.max()
    atraso = metrics.defasagem_dias(step, ultimo_pregao)
    status.vigencias.append({
        "fonte": fonte,
        "ultima_observacao": str(pd.Series(step).dropna().index.max().date()),
        "vigente_ate": str(pd.Timestamp(venc).date()),
        "defasagem_dias": atraso,
        "vencida": bool(venc < ultimo_pregao),
    })
    if venc < ultimo_pregao:
        dias = int((ultimo_pregao - venc).days)
        status.avisos.append(
            f"{fonte}: a fonte parou em {pd.Series(step).dropna().index.max().date()} e a "
            f"última observação venceu há {dias} dias. O trecho final da série fica VAZIO "
            f"em vez de repetir o último valor -- ver METODOLOGIA.md, seção de validade.")
    elif (venc - ultimo_pregao).days <= _antecedencia_do_aviso(teto):
        # Avisar ANTES, e nao depois. O aviso de cima e util para explicar um
        # grafico que ja esvaziou; este e o que da tempo de agir. Vale
        # especialmente desde que a Shiller virou a fonte definitiva do LPA do
        # S&P 500 (a primaria, S&P DJI, bloqueia o IP do runner): o teto de 210
        # dias passa a ser atingido na rotina, e nao em cenario hipotetico --
        # em 21/12/2026 o LPA de 01/06 tinha 203 dias, a sete dias de sumir.
        faltam = int((venc - ultimo_pregao).days)
        status.avisos.append(
            f"{fonte}: a última observação ({pd.Series(step).dropna().index.max().date()}) "
            f"vence em {pd.Timestamp(venc).date()}, daqui a {contar(faltam, 'dia')}. Se a fonte não "
            f"publicar até lá, o trecho final da série fica VAZIO -- e tudo que depende dela "
            f"sai do painel junto.")


# ---------------------------------------------------------------------------
# S&P 500
# ---------------------------------------------------------------------------

def build_spx(status: Status) -> pd.DataFrame:
    """Encadeia os estagios do S&P 500; sem preco, nao ha o que construir."""
    out = pd.DataFrame()
    _precos_spx(status, out)
    if out.empty:
        return out
    fonte_eps, teto_eps = _eps_spx(status, out)
    _valuation_spx(out, fonte_eps, teto_eps)
    _cape_spx(status, out)
    _juros(status, out)
    _historia_longa(status, out)
    return out


def _precos_spx(status: Status, out: pd.DataFrame) -> None:
    """Fechamento do indice, em out["preco"]. Sem fonte, `out` continua vazio."""
    st = Stage("precos_spx")
    try:
        px, provedor = prices.fetch_index_close("spx")
        out["preco"] = px
        st.ok, st.obs = True, len(px)
        st.detalhe = provedor
        _avisar_barra_faltando(status, st.nome, provedor)
        st.inicio, st.fim = str(px.index.min().date()), str(px.index.max().date())
    except Exception as exc:  # noqa: BLE001
        st.detalhe = str(exc)
        log.error("precos_spx falhou: %s", exc)
    status.add(st)


def _eps_spx(status: Status, out: pd.DataFrame) -> tuple[pd.Series | None, int | None]:
    """LPA de 12 meses em `out`; devolve a serie-fonte e o teto de validade dela.

    A fonte primaria e a S&P DJI; a planilha Shiller e a alternativa. Nao e
    "fallback com valor default" -- e outra fonte, com linhagem declarada, e o
    painel de diagnostico diz qual foi usada.
    """
    st = Stage("eps_spx")
    fonte, teto = None, None
    try:
        fonte = _eps_spdji(status, out, st)
        teto = MAX_STALE_DAYS_EPS_TRIMESTRAL
    except Exception as exc:  # noqa: BLE001
        erro = f"spdji: {encurtar(str(exc), 300)}"
        log.warning("EPS via S&P DJI indisponível: %s", str(exc)[:200])
        try:
            fonte = _eps_shiller(status, out, st, erro)
            teto = MAX_STALE_DAYS_EPS_MENSAL
        except Exception as exc2:  # noqa: BLE001
            st.detalhe = f"{erro} | shiller: {encurtar(str(exc2), 300)}"
            log.error("nenhuma fonte de EPS respondeu: %s", st.detalhe)
    status.add(st)
    return fonte, teto


def _eps_spdji(status: Status, out: pd.DataFrame, st: Stage) -> pd.Series:
    q = spdji.fetch_sp500_quarterly_eps()
    col = "eps_as_reported" if "eps_as_reported" in q.columns else "eps_operating"
    ttm = metrics.ttm_from_quarterly(q[col])
    out["eps_ttm"] = metrics.step_to_daily(
        ttm, out.index, REPORTING_LAG_DAYS_INDEX, MAX_STALE_DAYS_EPS_TRIMESTRAL)
    out["eps_ttm_pit"] = metrics.step_to_daily(
        ttm, out.index, REPORTING_LAG_DAYS_PIT, MAX_STALE_DAYS_EPS_TRIMESTRAL)
    _registrar_vigencia(status, "eps_spx", ttm, REPORTING_LAG_DAYS_INDEX,
                        MAX_STALE_DAYS_EPS_TRIMESTRAL, out.index)
    if "eps_operating" in q.columns and col != "eps_operating":
        ttm_op = metrics.ttm_from_quarterly(q["eps_operating"])
        out["eps_ttm_operating"] = metrics.step_to_daily(
            ttm_op, out.index, REPORTING_LAG_DAYS_INDEX,
            MAX_STALE_DAYS_EPS_TRIMESTRAL)
    st.ok, st.obs = True, int(out["eps_ttm"].notna().sum())
    st.detalhe = f"fonte: S&P Dow Jones Indices ({col}), trimestral"
    return ttm


def _eps_shiller(status: Status, out: pd.DataFrame, st: Stage, erro_primaria: str) -> pd.Series:
    # A coluna E da planilha Shiller JA e LPA acumulado em 12 meses:
    # entra direto, sem soma movel de quatro trimestres.
    eps_m = shiller.fetch_eps_ttm()
    out["eps_ttm"] = metrics.step_to_daily(
        eps_m, out.index, 0, MAX_STALE_DAYS_EPS_MENSAL)
    out["eps_ttm_pit"] = metrics.step_to_daily(
        eps_m, out.index, REPORTING_LAG_DAYS_PIT, MAX_STALE_DAYS_EPS_MENSAL)
    _registrar_vigencia(status, "eps_spx", eps_m, 0,
                        MAX_STALE_DAYS_EPS_MENSAL, out.index)
    st.ok, st.obs = True, int(out["eps_ttm"].notna().sum())
    # Fonte SUBSTITUTA, nao fonte equivalente: a coluna E da planilha
    # Shiller e LPA de 12 meses interpolado a partir do trimestral, com
    # defasagem maior que a da propria administradora do indice. O
    # estagio sai "ok" porque ha numero, mas nao sai limpo -- senao o
    # painel afirma, sem ressalva, um P/E construido sobre o substituto.
    # E o erro da fonte primaria sobrevive: ele era so log.warning, e
    # quem lia o diagnostico via "S&P DJI indisponivel" sem saber por
    # que -- timeout, 404 e mudanca de layout da planilha sao problemas
    # com vidas uteis muito diferentes.
    st.degradado = True
    espelho = str(eps_m.attrs.get("espelho", ""))[-60:]
    st.detalhe = ("fonte SUBSTITUTA: planilha Shiller (coluna E, LPA 12m mensal, "
                  "interpolado do trimestral) -- a primária, S&P DJI, não respondeu"
                  + (f"; espelho: ...{espelho}" if espelho else "")
                  + f"; dado até {eps_m.index.max().date()}"
                  + f" | {erro_primaria}")
    status.avisos.append(
        "LPA do S&P 500 veio da fonte SUBSTITUTA (planilha Shiller, coluna E, LPA "
        f"12m interpolado do trimestral, dado até {eps_m.index.max().date()}): a "
        f"fonte primária (S&P Dow Jones Indices) não respondeu -- {erro_primaria}. "
        "O P/E publicado é o P/E desse LPA, não o da administradora do índice.")
    _avisar_se_veio_do_pin(status, eps_m.attrs)
    return eps_m


def _valuation_spx(out: pd.DataFrame, fonte_eps: pd.Series | None, teto_eps: int | None) -> None:
    """P/E, earnings yield, posicao na janela e variacao anual do LPA."""
    if "eps_ttm" in out.columns:
        out["pe"] = metrics.pe_ratio(out["preco"], out["eps_ttm"])
        out["pe_pit"] = metrics.pe_ratio(out["preco"], out["eps_ttm_pit"])
        if "eps_ttm_operating" in out.columns:
            out["pe_operating"] = metrics.pe_ratio(out["preco"], out["eps_ttm_operating"])
        out["earnings_yield"] = metrics.earnings_yield(out["pe"])
        out["pe_z"] = metrics.rolling_zscore(out["pe"], STAT_WINDOW)
        out["pe_pct"] = metrics.rolling_percentile(out["pe"], STAT_WINDOW)

    # Variacao a/a do LPA 12m, sobre a serie-fonte. Existe para sinalizar o
    # que o P/E sozinho esconde: um LPA que sobe 30% em um ano derruba o P/E
    # sem que o preco tenha ficado mais barato -- e, em 2026, boa parte dessa
    # alta veio de ganho contabil nao recorrente (marcacao a mercado de
    # participacoes em empresas de IA). Ver LIMITACOES.md, secao 9.
    if fonte_eps is not None:
        yoy = metrics.variacao_anual(fonte_eps)
        out["eps_yoy_pct"] = metrics.step_to_daily(yoy, out.index, 0, teto_eps)


def _cape_spx(status: Status, out: pd.DataFrame) -> None:
    st = Stage("cape_shiller")
    try:
        cape = shiller.fetch_cape()
        out["cape"] = metrics.step_to_daily(cape, out.index, 0, MAX_STALE_DAYS_CAPE)
        _registrar_vigencia(status, "cape_shiller", cape, 0, MAX_STALE_DAYS_CAPE,
                            out.index)
        st.ok, st.obs = True, len(cape)
        st.inicio, st.fim = str(cape.index.min().date()), str(cape.index.max().date())
        espelho = str(cape.attrs.get("espelho", ""))[-60:]
        origem = str(cape.attrs.get("origem", "pin"))
        st.detalhe = (f"espelho: ...{espelho}" if espelho else "") + f" [origem: {origem}]"
        _avisar_se_veio_do_pin(status, cape.attrs)
    except Exception as exc:  # noqa: BLE001
        st.detalhe = str(exc)
        log.error("cape_shiller falhou: %s", exc)
    status.add(st)


_AVISO_PIN = (
    "A planilha Shiller foi lida de ENDEREÇO FIXO, não do link publicado na página "
    "({pagina}). Endereço fixo de CDN de construtor de site é imutável por upload: "
    "ele continua servindo, com HTTP 200 e arquivo íntegro, a cópia do dia em que "
    "foi fixado. Foi assim que o painel passou 106 execuções seguidas, todas \"ok\", "
    "sobre a cópia de 02/09/2026. Se este aviso persistir, o layout da página mudou "
    "e o resolvedor precisa de conserto -- o dado abaixo pode estar congelado."
)


def _avisar_barra_faltando(status: Status, estagio: str, detalhe: str) -> None:
    """Leva para os avisos o pregao que nenhuma fonte trouxe.

    So no detalhe, o painel fica um pregao atras com o estagio `ok` e ninguem ve.
    Em feriado o aviso tambem sai: aqui nao ha calendario de bolsa, e o texto diz.
    """
    marca = "SEM barra de"
    if marca in detalhe:
        status.avisos.append(f"{estagio}: {detalhe[detalhe.index(marca):]}")


def _avisar_se_veio_do_pin(status: Status, attrs: dict) -> None:
    """Um aviso por execucao, ainda que CAPE e LPA leiam o mesmo arquivo."""
    if str(attrs.get("origem", "")) != "pin":
        return
    texto = _AVISO_PIN.format(pagina=SHILLER_PAGINA)
    if texto not in status.avisos:
        status.avisos.append(texto)


def _juros(status: Status, out: pd.DataFrame) -> None:
    """Treasury e TIPS de 10 anos, e o premio do rendimento de lucro sobre eles.

    earnings_yield - TIPS : proxy do premio de risco de acoes (lucro e real;
                            o comparavel e o juro real).
    1/CAPE - TIPS         : a mesma leitura com lucro normalizado de 10 anos --
                            e o "excess CAPE yield" de Shiller, com juro de
                            mercado no lugar do juro real que ele estima.
    earnings_yield - UST  : a comparacao ingenua com o juro nominal. Fica para
                            quem quiser ver, com o aviso de que mistura um
                            rendimento real com um nominal.
    """
    st = Stage("juros_fred")
    cache, meta = juros.carregar_cache()
    series: dict[str, pd.Series] = {}
    infos: dict[str, dict] = {}
    erros: dict[str, str] = {}
    # Uma serie por vez: o TIPS (que alimenta os dois premios reais) nao pode
    # cair porque o Treasury nominal caiu. Antes era um dict comprehension -- a
    # primeira excecao derrubava as duas.
    for nome in juros.SERIES:
        try:
            series[nome], infos[nome] = juros.coletar(nome, cache, meta)
        except Exception as exc:  # noqa: BLE001
            erros[nome] = str(exc)[:300]
            log.error("juros %s sem fonte e sem cache: %s", nome, erros[nome])
    # Persiste so o que veio da FONTE nesta execucao (mesclado ao cache); serie
    # servida do cache e regravada igual, com o metadado antigo preservado.
    if series:
        meta_novo = {**meta, **{n: {k: v for k, v in i.items() if k != "erro"}
                               for n, i in infos.items() if i["origem"] == "fonte"}}
        juros.salvar_cache(series, meta_novo)
    for nome, serie in series.items():
        out[nome] = metrics.step_to_daily(serie, out.index, 0, MAX_STALE_DAYS_JUROS)
        _registrar_vigencia(status, nome, serie, 0, MAX_STALE_DAYS_JUROS, out.index)
    # 1/CAPE nao depende de juro. Ficava dentro do try do estagio de juros e, em
    # 02-03/12/2026, sumiu do grafico junto com o TIPS sem ter motivo para isso.
    if "cape" in out.columns:
        out["cape_yield"] = 100.0 / out["cape"].where(out["cape"] > 0)
    if "tips10" in out.columns:
        if "earnings_yield" in out.columns:
            out["ey_menos_real"] = metrics.premio_sobre_juro(out["earnings_yield"], out["tips10"])
        if "cape_yield" in out.columns:
            out["cape_yield_menos_real"] = metrics.premio_sobre_juro(out["cape_yield"], out["tips10"])
    if "ust10" in out.columns and "earnings_yield" in out.columns:
        out["ey_menos_nominal"] = metrics.premio_sobre_juro(out["earnings_yield"], out["ust10"])

    partes = []
    for nome in juros.SERIES:
        if nome in series:
            s_ = series[nome]
            i = infos[nome]
            origem = ("fonte: " + i["fonte"]) if i["origem"] == "fonte" else (
                f"CACHE de {i['coletado_em_utc']} ({i['fonte']}); fonte agora: {encurtar(i['erro'], 140)}")
            partes.append(f"{nome} {br(s_.iloc[-1], 2)}% em {s_.index[-1].date()} [{origem}]")
        else:
            partes.append(f"{nome} INDISPONÍVEL ({encurtar(erros[nome], 160)})")
    st.detalhe = encurtar(" | ".join(partes), 600)
    # O estagio vale pelo TIPS: e dele que dependem os dois premios reais.
    if "tips10" in series:
        s10 = series["tips10"]
        st.ok, st.obs = True, int(len(s10))
        st.inicio, st.fim = str(s10.index.min().date()), str(s10.index.max().date())
        st.degradado = any(i["origem"] == "cache" for i in infos.values()) or bool(erros)
    for nome, i in infos.items():
        if i["origem"] == "cache":
            status.avisos.append(
                f"Juros: {nome} vindo do CACHE local (última observação "
                f"{series[nome].index.max().date()}, coletada em {i['coletado_em_utc']} de "
                f"{i['fonte']}). A fonte não respondeu nesta execução: {encurtar(i['erro'], 160)}. "
                f"São números de coleta real anterior; o teto de validade de "
                f"{MAX_STALE_DAYS_JUROS} dias continua valendo.")
    if not st.ok:
        log.error("juros_fred falhou: %s", st.detalhe[:300])
    status.add(st)


def _historia_longa(status: Status, out: pd.DataFrame) -> None:
    """Onde o P/E e o CAPE de hoje caem na historia inteira da planilha Shiller.

    O percentil de 10 anos do dashboard responde "caro em relacao a esta
    decada". A decada de 2016-2026 e, ela propria, a segunda mais cara ja
    registrada, e contra ela um P/E de 26x marca percentil 68 -- leitura que
    induz a achar o nivel moderado. Aqui a comparacao e contra toda a serie
    mensal disponivel (P/E desde 1871, CAPE desde 1881).

    Ressalva que acompanha o numero, e nao fica em nota de rodape: 150 anos de
    lucro nao sao homogeneos. Mudancas de norma contabil (baixas de goodwill a
    partir de 2001, marcacao a mercado de participacoes a partir de 2018),
    queda do payout e a composicao setorial movem o nivel "normal" do
    multiplo. O percentil longo mede distancia da historia; nao prova que a
    historia vai se repetir.
    """
    st = Stage("historia_longa_shiller")
    try:
        h = shiller.fetch_historico()
        pe_hist = (h["preco"] / h["lucro_ttm"].where(h["lucro_ttm"] > 0)).dropna()
        cape_hist = h["cape"].dropna()
        res = {}
        if "pe" in out.columns and out["pe"].notna().any():
            res["pe"] = metrics.resumo_historico(pe_hist, float(out["pe"].dropna().iloc[-1]))
            res["pe"]["data_atual"] = str(out["pe"].dropna().index[-1].date())
        if "cape" in out.columns and out["cape"].notna().any():
            res["cape"] = metrics.resumo_historico(cape_hist, float(out["cape"].dropna().iloc[-1]))
            res["cape"]["data_atual"] = str(out["cape"].dropna().index[-1].date())
        if "cape_yield_menos_real" in out.columns and out["cape_yield_menos_real"].notna().any():
            s = out["cape_yield_menos_real"].dropna()
            res["premio_cape"] = metrics.resumo_historico(s, float(s.iloc[-1]))
            res["premio_cape"]["data_atual"] = str(s.index[-1].date())
        status.historico_longo = res
        st.ok, st.obs = True, int(len(pe_hist))
        st.inicio, st.fim = str(pe_hist.index.min().date()), str(pe_hist.index.max().date())
        partes = []
        if "pe" in res:
            partes.append(f"P/E {br(res['pe']['atual'])} no percentil {res['pe']['percentil']:.0f} "
                          f"desde {res['pe']['inicio'][:4]} (mediana {br(res['pe']['mediana'])})")
        if "cape" in res:
            partes.append(f"CAPE {br(res['cape']['atual'])} no percentil {res['cape']['percentil']:.0f} "
                          f"desde {res['cape']['inicio'][:4]} (máx. {br(res['cape']['maximo'])} "
                          f"em {mes_br(res['cape']['data_maximo'])})")
        st.detalhe = "; ".join(partes)
    except Exception as exc:  # noqa: BLE001
        st.detalhe = encurtar(str(exc), 400)
        log.error("historia_longa_shiller falhou: %s", str(exc)[:300])
    status.add(st)


# ---------------------------------------------------------------------------
# Ibovespa
# ---------------------------------------------------------------------------

def build_ibov(status: Status):
    """Encadeia os estagios do Ibovespa; para no primeiro que deixa a serie sem lastro."""
    out, comp = pd.DataFrame(), pd.DataFrame()

    _precos_ibov(status, out)
    if out.empty:
        return out, comp

    comp = _composicao_ibov(status)
    if comp.empty:
        status.avisos.append(
            "Sem composição do Ibovespa: a série de valuation do IBOV não foi construída.")
        return out, comp

    lucros, acoes = _lucros_cvm(status)
    if lucros.empty:
        status.avisos.append(
            "Sem lucros da CVM e sem cache: a série de valuation do IBOV não foi "
            "construída. Ver ESTADO.md para o estado do bloqueio.")
        return out, comp

    empresas = _cadastro_b3(status)
    casadas, cobertura = _conciliacao_ibov(status, comp, empresas, lucros)

    # --- Portao de cobertura ------------------------------------------------
    if cobertura < COBERTURA_MINIMA_IBOV:
        status.avisos.append(
            f"SÉRIE DO IBOV SUPRIMIDA: cobertura de {br(cobertura * 100)}% do peso do índice, "
            f"abaixo do mínimo de {COBERTURA_MINIMA_IBOV:.0%}. Publicar um agregado que "
            f"deixa de fora parte relevante do índice produziria um número que não é o do "
            f"Ibovespa. Ver LIMITACOES.md, seção 3.")
        log.warning("Cobertura do IBOV insuficiente (%.1f%%). Série suprimida.",
                    cobertura * 100)
        return out, comp

    _pe_ibov(status, out, comp, casadas, lucros, cobertura)
    _pl_nivel(status, out, comp, casadas, lucros, acoes)
    return out, comp


def _precos_ibov(status: Status, out: pd.DataFrame) -> None:
    """Fechamento do indice, em out["preco"]. Sem fonte, `out` continua vazio."""
    st = Stage("precos_ibov")
    try:
        px, provedor = prices.fetch_index_close("ibov")
        out["preco"] = px
        st.ok, st.obs = True, len(px)
        st.detalhe = provedor
        _avisar_barra_faltando(status, st.nome, provedor)
        st.inicio, st.fim = str(px.index.min().date()), str(px.index.max().date())
    except Exception as exc:  # noqa: BLE001
        st.detalhe = str(exc)
        log.error("precos_ibov falhou: %s", exc)
    status.add(st)


def _composicao_ibov(status: Status) -> pd.DataFrame:
    comp = pd.DataFrame()
    st = Stage("composicao_ibov_b3")
    try:
        comp = b3.fetch_ibov_composition()
        st.ok, st.obs = True, len(comp)
        st.detalhe = "carteira VIGENTE (B3 não publica histórico aberto de composição)"
        composicao_cache.salvar(comp)
    except Exception as exc:  # noqa: BLE001
        st.detalhe = encurtar(str(exc), 400)
        log.error("composicao_ibov_b3 falhou: %s", exc)
        comp, meta = composicao_cache.carregar()
        if not comp.empty:
            st.ok, st.obs, st.degradado = True, len(comp), True
            st.detalhe = (f"CACHE de {meta['coletado_em_utc']} ({meta['idade_dias']} dias), "
                          f"carteira de {meta['data_carteira']}; fonte indisponível: "
                          f"{encurtar(str(exc), 200)}")
            status.avisos.append(
                f"Carteira do Ibovespa indisponível na B3: o P/L usa a última coleta real, de "
                f"{meta['coletado_em_utc'][:10]} (carteira de {meta['data_carteira']}, na mesma "
                f"vigência). {encurtar(str(exc), 160)}")
    status.add(st)
    return comp


def _lucros_cvm(status: Status) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(lucros, acoes) da CVM; com a fonte fora, os da ultima coleta real."""
    ano = datetime.now(timezone.utc).year
    st = Stage("lucros_cvm")
    lucros = pd.DataFrame()
    acoes = pd.DataFrame()
    try:
        # Inclui o exercicio corrente: quem fecha fora de dezembro ja pode ter
        # arquivo no portal, e exclui-lo descartaria dado que existe.
        lista_acoes: list = []
        dfp = cvm.fetch_range(range(2010, ano + 1), "DFP", acoes_out=lista_acoes)
        try:
            itr = cvm.fetch_range(range(ITR_INICIO, ano + 1), "ITR", acoes_out=lista_acoes)
        except Exception as exc:  # noqa: BLE001
            itr = pd.DataFrame()
            status.avisos.append(f"ITR indisponível; série do IBOV fica só anual. {exc}")
        acoes = pd.concat(lista_acoes, ignore_index=True) if lista_acoes else pd.DataFrame()
        cvm.salvar_acoes(acoes)
        lucros = pd.concat([dfp, itr], ignore_index=True) if not itr.empty else dfp
        st.ok, st.obs = True, len(lucros)
        # inicio/fim em campo proprio, e nao so dentro do texto do detalhe: a
        # safra do lucro que entra no P/L do Ibovespa e lida daqui pelo painel
        # e pelo e-mail. Extrair data de uma frase seria combinar dois modulos
        # por uma string de diagnostico -- o tipo de acoplamento que quebra em
        # silencio no dia em que a frase muda.
        st.inicio = str(lucros["data_fim"].min().date())
        st.fim = str(lucros["data_fim"].max().date())
        # O exercicio corrente ainda nao fechou: nao ha DFP dele para faltar. Sem
        # este filtro, o painel abria o ano avisando que "o exercicio 2027" nao
        # estava no portal.
        ausentes = [a for a in dfp.attrs.get("anos_ausentes", []) if a < ano]
        outras = list(dfp.attrs.get("anos_falhos", []))
        st.detalhe = (f"DFP {dfp['data_fim'].min().date()}..{dfp['data_fim'].max().date()}"
                      + (f" | ITR {itr['data_fim'].min().date()}..{itr['data_fim'].max().date()}"
                         if not itr.empty else " | ITR ausente")
                      + (f" | DFP não publicado: {ausentes}" if ausentes else "")
                      + (f" | DFP com erro: {len(outras)}" if outras else ""))
        status.dfp_ausentes = ausentes
        if ausentes:
            status.avisos.append(
                f"{'Exercício' if len(ausentes) == 1 else 'Exercícios'} {', '.join(map(str, ausentes))} sem DFP no portal da CVM "
                f"(HTTP 404 -- o arquivo não existe, não é falha de rede). Enquanto não "
                f"for publicado, o trecho correspondente da série do Ibovespa se apoia "
                f"no ITR, disponível desde {ITR_INICIO} em frequência trimestral.")
        cvm.salvar_cache(lucros, st.detalhe)
    except Exception as exc:  # noqa: BLE001
        st.detalhe = encurtar(str(exc), 600)
        log.error("lucros_cvm falhou: %s", str(exc)[:400])
        # Onde a conexao quebrou, em vez de "Max retries exceeded".
        try:
            diag = cvm.diagnostico_conectividade()
            st.detalhe += " || diagnóstico: " + json.dumps(diag, ensure_ascii=False)
            log.error("diagnóstico CVM: %s", diag)
        except Exception as exc2:  # noqa: BLE001
            log.warning("diagnóstico da CVM falhou: %s", exc2)
        cache = _lucros_do_cache(status, st)
        if cache is not None:
            lucros, acoes = cache
    status.add(st)
    return lucros, acoes


def _lucros_do_cache(status: Status, st: Stage) -> tuple[pd.DataFrame, pd.DataFrame] | None:
    """Lucros e acoes de uma coleta real anterior, com idade declarada; None sem cache."""
    cache, meta = cvm.carregar_cache()
    if cache.empty:
        return None
    st.ok, st.obs = True, len(cache)
    st.degradado = True
    st.inicio = str(meta.get("data_fim_min", "") or "")
    st.fim = str(meta.get("data_fim_max", "") or "")
    idade = meta.get("idade_dias", "?")
    st.detalhe = (f"CACHE de {meta.get('coletado_em_utc', '?')} ({idade} dias); "
                  f"{meta.get('data_fim_min', '?')}..{meta.get('data_fim_max', '?')}. "
                  f"CVM indisponível agora: {encurtar(st.detalhe, 220)}")
    status.avisos.append(
        f"Lucros da CVM vindos do CACHE local, coletado há {idade} dias. "
        f"São números de uma coleta real anterior, não estimativas -- mas "
        f"exercícios divulgados depois dessa data NÃO estão aqui.")
    log.warning("usando cache da CVM (%d linhas, %s dias)", len(cache), idade)
    return cache, cvm.carregar_acoes()


def _cadastro_b3(status: Status) -> pd.DataFrame:
    # --- Conciliacao composicao B3 <-> companhias CVM -----------------------
    # Por identificador, com CD_CVM como chave estavel. Ver src/reconcile.py
    # para o motivo -- em resumo: nome nao e chave, e CNPJ muda.
    st = Stage("cadastro_b3")
    empresas = pd.DataFrame()
    try:
        empresas = b3.fetch_empresas_listadas()
        st.ok, st.obs = True, len(empresas)
        st.detalhe = "ponte código de negociação -> CNPJ"
        b3.salvar_cadastro_cache(empresas)
    except Exception as exc:  # noqa: BLE001
        # A fonte caiu. Antes de cair para razao social -- que casou 31 de 76
        # ativos em 18/12/2026 e suprimiu a serie inteira do Ibovespa --, tenta
        # a ultima coleta real. Ver src/config.py, bloco CADASTRO_B3_CACHE.
        empresas, meta_cache = b3.carregar_cadastro_cache()
        if not empresas.empty:
            st.ok, st.obs, st.degradado = True, len(empresas), True
            st.detalhe = (f"CACHE de {meta_cache.get('coletado_em_utc', '?')} "
                          f"({meta_cache.get('idade_dias', '?')} dias); fonte indisponível: "
                          f"{encurtar(str(exc), 200)}")
            status.avisos.append(
                f"Cadastro de listadas da B3 indisponível: a conciliação usou a última "
                f"coleta real, de {meta_cache.get('idade_dias', '?')} dias atrás. Um "
                f"ticker que tenha entrado no índice depois disso não será reconhecido "
                f"-- e a cobertura por peso, abaixo, mostra o efeito.")
            log.warning("cadastro_b3 servido de cache: %s", st.detalhe[:200])
        else:
            st.detalhe = encurtar(str(exc), 400)
            status.avisos.append(
                f"Cadastro de listadas da B3 indisponível e sem cache utilizável: a "
                f"conciliação cai para razão social, que é menos confiável. "
                f"{encurtar(str(exc), 200)}")
            log.error("cadastro_b3 falhou: %s", str(exc)[:300])
    status.add(st)
    return empresas


def _conciliacao_ibov(status: Status, comp: pd.DataFrame, empresas: pd.DataFrame,
                      lucros: pd.DataFrame) -> tuple[pd.DataFrame, float]:
    """(ativos casados com a CVM, fracao do peso do indice coberta)."""
    st = Stage("conciliacao_ibov")
    casadas = pd.DataFrame()
    cobertura = 0.0
    try:
        casadas, cobertura, rel = reconcile.conciliar(comp, empresas, lucros)
        status.conciliacao = rel
        # A conciliacao ticker -> codigo CVM era calculada e descartada. Sem ela
        # nao da para reproduzir o agregado fora do runner -- e reproduzir fora
        # do runner foi exatamente o que permitiu achar o erro do 4T. Fica
        # gravada ao lado da carteira.
        if not casadas.empty:
            casadas.to_csv(PROCESSED / "ibov_conciliacao.csv", index=False)
        st.ok, st.obs = True, len(casadas)
        st.detalhe = (f"{rel['ativos']} ativos; cobertura por peso = {br(cobertura * 100)}%; "
                      f"{rel['por_codigo_cvm']} via código CVM, {rel['por_cnpj']} via CNPJ, "
                      f"{rel['por_nome']} via razão social")
        if rel["trocas_de_cnpj"]:
            status.avisos.append(
                f"{contar(len(rel['trocas_de_cnpj']), 'companhia trocou', 'companhias trocaram')} de CNPJ no período. "
                f"Os números antigos continuam resolvendo para o mesmo código CVM, de "
                f"modo que o lucro anterior à troca NÃO se perde. Detalhe em "
                f"status.json, campo conciliacao.trocas_de_cnpj.")
        if rel["cnpj_ambiguo"]:
            status.avisos.append(
                f"{contar(len(rel['cnpj_ambiguo']), 'CNPJ aponta', 'CNPJs apontam')} para mais de um código CVM. "
                f"A conciliação os recusou, em vez de desempatar por critério arbitrário.")
    except Exception as exc:  # noqa: BLE001
        st.detalhe = str(exc)
        cobertura = 0.0
        log.error("conciliacao_ibov falhou: %s", exc)
    status.add(st)
    return casadas, cobertura


def _pe_ibov(status: Status, out: pd.DataFrame, comp: pd.DataFrame, casadas: pd.DataFrame,
             lucros: pd.DataFrame, cobertura: float) -> None:
    """Lucro agregado e indicador de valuation, gravados em `out`."""
    st = Stage("pe_ibov")
    try:
        # Os dois lados passam pela MESMA normalizacao. Sem isso a conciliacao
        # reportava 100% de cobertura e a selecao devolvia zero linhas: a CVM
        # publica "000906" e a B3, "906". O portao abria e a serie saia vazia.
        keys = set(casadas["cd_cvm"].map(reconcile.normalizar_cd_cvm))
        sel = lucros[lucros["cd_cvm"].map(reconcile.normalizar_cd_cvm).isin(keys)].copy()
        if sel.empty:
            raise RuntimeError(
                f"conciliação casou {len(casadas)} ativos mas nenhuma linha de lucro "
                f"foi selecionada -- códigos CVM em formatos incompatíveis. "
                f"exemplos casados={list(keys)[:5]}; "
                f"exemplos na CVM={list(lucros['cd_cvm'].astype(str).unique()[:5])}")

        # DUAS armadilhas aqui, e eu cai nas duas na primeira versao:
        #
        # 1. A chave. `pesos` e indexado pelo codigo NORMALIZADO e sel traz o
        #    codigo cru da CVM, com zeros a esquerda. Sem normalizar os dois
        #    lados, todo get() devolve 0 e a serie inteira e filtrada -- foi
        #    exatamente o que aconteceu, e o sintoma foi "nenhuma data atingiu
        #    o minimo de peso" com cobertura de 100%.
        # 2. A soma. Uma companhia pode ter mais de um ativo na carteira
        #    (PETR3 e PETR4 sao a mesma empresa). dict(zip(...)) manteria so o
        #    ultimo peso; o certo e somar os dois, porque a companhia responde
        #    por ambos.
        sel["cd_cvm"] = sel["cd_cvm"].map(reconcile.normalizar_cd_cvm)
        pesos = (casadas.assign(_cd=casadas["cd_cvm"].map(reconcile.normalizar_cd_cvm))
                 .groupby("_cd")["participacao_pct"].sum().astype(float).to_dict())
        # Denominador: o peso da carteira INTEIRA, nao so o da parte conciliada.
        # Usar o peso conciliado como base esconderia o que ficou de fora.
        peso_total = float(comp.get("participacao_pct", pd.Series(dtype=float)).sum()) \
            or sum(pesos.values()) or 1.0

        # Lucro de 12 meses por COMPANHIA, na melhor frequencia que cada uma
        # tem: LTM trimestral (ITR + 4T derivado da DFP) onde os quatro
        # trimestres existem, exercicio anual da DFP onde nao. Ate 09/2026 o
        # pipeline montava um agregado so de ITR e outro so de DFP e escolhia um
        # por data -- e o de ITR somava as quatro ultimas LINHAS do ITR, que
        # nao tem 4T. Ver metrics.ttm_from_quarterly e metrics.soma_mista.
        lucro_diario, cob, cob_tri = metrics.soma_mista(
            sel, out.index, REPORTING_LAG_DAYS_PIT,
            MAX_STALE_DAYS_LUCRO_ANUAL, MAX_STALE_DAYS_LUCRO_TRIMESTRAL, pesos=pesos,
            lag_dezembro=REPORTING_LAG_DAYS_PIT_DEZEMBRO)

        # Mesmo criterio do portao de cobertura, aplicado data a data, na mesma
        # unidade dele.
        min_peso = COBERTURA_MINIMA_IBOV * peso_total
        out["lucro_agregado"] = lucro_diario.where(cob >= min_peso)
        valido = out["lucro_agregado"].notna()
        out["peso_coberto_pct"] = (cob / peso_total * 100.0).where(valido)
        # Quanto do peso COBERTO vem de LTM trimestral. Substitui o rotulo
        # binario anterior: com a escolha feita por companhia, uma data pode
        # ter 90% do lucro trimestral e 10% anual, e o rotulo diria "trimestral"
        # sem mencionar os 10%.
        out["peso_trimestral_pct"] = (cob_tri / cob.where(cob > 0) * 100.0).where(valido)
        out["freq_lucro"] = np.where(out["peso_trimestral_pct"] >= 50.0, "trimestral", "anual")
        out.loc[~valido, "freq_lucro"] = ""

        # Ancoragem: o indice e o agregado tem escalas diferentes (o indice e uma
        # media ponderada com redutor; o agregado e lucro em BRL). A razao entre
        # eles nao e um P/E em nivel -- e um indicador de valuation na mesma
        # unidade ao longo do tempo, normalizado para 100 na primeira data valida.
        razao = out["preco"] / out["lucro_agregado"].where(out["lucro_agregado"] > 0)
        primeira = razao.first_valid_index()
        out["valuation_idx"] = (razao / razao.loc[primeira] * 100.0) if primeira else np.nan
        out["valuation_z"] = metrics.rolling_zscore(razao, STAT_WINDOW)
        out["valuation_pct"] = metrics.rolling_percentile(razao, STAT_WINDOW)
        st.ok, st.obs = True, int(razao.notna().sum())
        pc = out.loc[out["lucro_agregado"].notna(), "peso_coberto_pct"]
        st.detalhe = (f"cobertura da carteira {br(cobertura * 100)}%; {len(sel)} linhas de lucro "
                      f"de {sel['cd_cvm'].nunique()} companhias; exigido >= "
                      f"{COBERTURA_MINIMA_IBOV:.0%} do PESO em cada data (coberto: min "
                      f"{br(pc.min())}%, mediana {br(pc.median())}%)" if len(pc) else
                      f"cobertura da carteira {br(cobertura * 100)}%; nenhuma data atingiu o "
                      f"mínimo de peso")
        st.detalhe += ("; indicador normalizado (base 100), NÃO é P/E em nível -- "
                       "ver METODOLOGIA.md seção 4")
    except Exception as exc:  # noqa: BLE001
        st.detalhe = str(exc)
        log.error("pe_ibov falhou: %s", exc)
    status.add(st)


def _pl_nivel(status: Status, out: pd.DataFrame, comp: pd.DataFrame,
              casadas: pd.DataFrame, lucros: pd.DataFrame, acoes: pd.DataFrame) -> None:
    """P/L do Ibovespa em nivel, com a carteira vigente. Ver src/ibov_nivel.py."""
    st = Stage("pl_ibov_nivel")
    try:
        if acoes is None or acoes.empty:
            raise RuntimeError("sem número de ações da CVM (composição do capital)")
        cas = casadas.copy()
        cas["cd_cvm"] = cas["cd_cvm"].map(reconcile.normalizar_cd_cvm)
        cas = cas.merge(comp[["codigo", "qtd_teorica"]], on="codigo", how="left")
        lu = lucros.copy()
        lu["cd_cvm"] = lu["cd_cvm"].map(reconcile.normalizar_cd_cvm)
        lu = lu[lu["cd_cvm"].isin(set(cas["cd_cvm"]))]
        lu["cnpj"] = lu["cnpj"].fillna("").astype(str).replace("nan", "")
        cnpj_por_cd = (lu[lu["cnpj"].str.len() > 0]
                       .sort_values("data_fim").groupby("cd_cvm")["cnpj"].last().to_dict())
        carteira = ibov_nivel.montar_carteira(cas, acoes, cnpj_por_cd)

        lucro_emp = metrics.lucro_diario_por_empresa(
            lu, out.index, REPORTING_LAG_DAYS_PIT, MAX_STALE_DAYS_LUCRO_ANUAL,
            MAX_STALE_DAYS_LUCRO_TRIMESTRAL, lag_dezembro=REPORTING_LAG_DAYS_PIT_DEZEMBRO,
            coluna="lucro_ctrl")

        # Hoje, com o numerador da propria B3 (indice x redutor).
        res = {}
        redutor = comp.attrs.get("redutor")
        data_cart = comp.attrs.get("data_carteira")
        if redutor and data_cart:
            ref = out["preco"].loc[:pd.Timestamp(data_cart) - pd.Timedelta(days=1)].dropna()
            if not ref.empty:
                d_ref = ref.index[-1]
                lucro_hoje = lucro_emp.loc[d_ref].dropna()
                r = ibov_nivel.pl_pelo_redutor(float(ref.iloc[-1]), float(redutor),
                                               carteira, lucro_hoje)
                tab = r.pop("tabela")
                tab.sort_values("peso_pct", ascending=False).round(6).to_csv(
                    PROCESSED / "ibov_pl_empresas.csv", index=False)
                res.update({k: (round(float(v), 4) if isinstance(v, (int, float, np.floating)) else v)
                            for k, v in r.items()})
                res.update({"data": str(d_ref.date()), "data_carteira": data_cart,
                            "indice": float(ref.iloc[-1]), "redutor": float(redutor)})

        # Serie historica: soma(q x P) com o preco de cada papel.
        try:
            precos = ativos.fetch_ativos(sorted(cas["codigo"].astype(str).unique()))
            serie = ibov_nivel.serie_pl(precos, cas, carteira, lucro_emp,
                                        minimo=COBERTURA_MINIMA_IBOV)
            out["pl_nivel"] = serie["pl"]
            out["pl_nivel_cobertura_pct"] = serie["cobertura_pct"].where(serie["pl"].notna())
            # Posicao historica medida sobre L/P, nao sobre o P/L: ver
            # ibov_nivel.posicao_historica (lucro agregado perto de zero).
            pos = ibov_nivel.posicao_historica(serie["valor_carteira"],
                                               serie["lucro_carteira"], STAT_WINDOW)
            out["pl_nivel_ey"] = pos["ey"]
            out["pl_nivel_pct"] = pos["pct"]
            out["pl_nivel_z"] = pos["z"]
            sem_preco = sorted(set(cas["codigo"]) - set(precos.columns))
            valida = serie["pl"].dropna()
            res.update({"serie_inicio": str(valida.index.min().date()) if len(valida) else "",
                        "serie_fim": str(valida.index.max().date()) if len(valida) else "",
                        "serie_ultimo": round(float(valida.iloc[-1]), 3) if len(valida) else None,
                        "papeis_sem_preco": sem_preco})
            if res.get("data") and pd.Timestamp(res["data"]) in serie.index:
                v_yf = serie.loc[pd.Timestamp(res["data"]), "valor_carteira"]
                if np.isfinite(v_yf) and res.get("valor_coberto"):
                    # As duas medidas do numerador, para o mesmo conjunto de companhias.
                    res["checagem_numerador_pct"] = round(
                        (float(v_yf) / float(res["valor_coberto"]) - 1.0) * 100.0, 2)
        except Exception as exc:  # noqa: BLE001
            res["serie_erro"] = str(exc)[:300]
            log.error("série do P/L em nível falhou: %s", str(exc)[:300])

        excl = carteira[~np.isfinite(carteira["f"])]
        res["excluidas"] = [f"{r.codigos}: {r.motivo_exclusao}" for r in excl.itertuples()]
        res["peso_excluido_pct"] = round(float(excl["peso_pct"].sum()), 3)
        status.pl_ibov = res
        if not res.get("pl") and not res.get("serie_ultimo"):
            raise RuntimeError(f"nenhuma medida de P/L produzida: {res}")
        st.ok = True
        st.obs = int(out["pl_nivel"].notna().sum()) if "pl_nivel" in out.columns else 0
        st.detalhe = (f"P/L 12m {br(res.get('pl', float('nan')), 2)}x em {res.get('data', '?')} "
                      f"(índice x redutor; cobertura {br(res.get('cobertura_pct', 0))}% do peso)"
                      + (f"; série por papel {res['serie_inicio']}..{res['serie_fim']}, último "
                         f"{br(res['serie_ultimo'], 2)}x" if res.get("serie_ultimo") else "")
                      + (f"; numerador por papel x B3: {br(res['checagem_numerador_pct'], 2, sinal=True)}%"
                         if "checagem_numerador_pct" in res else "")
                      + (f"; excluídas {len(res['excluidas'])} ({br(res['peso_excluido_pct'])}% do peso)"
                         if res["excluidas"] else ""))
    except Exception as exc:  # noqa: BLE001
        st.detalhe = encurtar(str(exc), 400)
        log.error("pl_ibov_nivel falhou: %s", str(exc)[:300])
    status.add(st)


# ---------------------------------------------------------------------------

def main() -> int:
    PROCESSED.mkdir(parents=True, exist_ok=True)
    status = Status(gerado_em_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))

    spx = build_spx(status)
    ibov, _ = build_ibov(status)

    if not spx.empty:
        spx.round(6).to_csv(PROCESSED / "spx.csv", index_label="data")
    if not ibov.empty:
        ibov.round(6).to_csv(PROCESSED / "ibov.csv", index_label="data")

    if "pe" in spx.columns and "valuation_idx" in ibov.columns:
        comb = pd.DataFrame({"spx_pe": spx["pe"], "ibov_valuation_idx": ibov["valuation_idx"]})
        comb.dropna(how="all").round(6).to_csv(PROCESSED / "comparativo.csv",
                                               index_label="data")

    (PROCESSED / "status.json").write_text(
        json.dumps(asdict(status), ensure_ascii=False, indent=2), encoding="utf-8")

    ok = sum(1 for e in status.estagios if e["ok"])
    log.info("Concluido: %d/%d estágios com sucesso", ok, len(status.estagios))
    for a in status.avisos:
        log.warning("AVISO: %s", a)
    # Saida 0 mesmo com falhas parciais: o dashboard deve refletir o estado real.
    # Saida != 0 apenas se NADA foi obtido.
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

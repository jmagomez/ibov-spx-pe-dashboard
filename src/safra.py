"""Safra do insumo fundamental de cada numero publicado.

O painel e o e-mail mostram razoes: preco sobre lucro. O numerador e diario; o
denominador, nao. Em 18/12/2026 o P/E do S&P 500 aparecia sob o titulo
"Situacao atual" com data do pregao anterior e idade zero -- e com um LPA de
01/06/2026, 200 dias, no denominador. Nenhum numero estava errado e nenhuma
trava foi violada: a planilha de Shiller interpola LPA de 12 meses do lucro
trimestral, o 2T26 ainda era o ultimo trimestre fechado publicado, e o teto de
validade (MAX_STALE_DAYS_EPS_MENSAL = 210 dias) existe exatamente para isso. O
defeito era de LEITURA: o cartao nao dizia de quando era o lucro.

Este modulo nao cria limiar novo -- inventar um segundo criterio de "velho"
seria inventar numero. Ele so responde, para cada cartao, qual e a safra do
insumo que sustenta o denominador, e se esse insumo veio de fonte substituta.
Quem decide o que fazer com isso e o leitor.
"""
from __future__ import annotations

import pandas as pd

ROTULO_INSUMO = {
    "eps_spx": "LPA 12m",
    "cape_shiller": "lucro medio de 10 anos (CAPE)",
    "lucro_cvm": "lucro 12m (CVM)",
    "ust10": "juro nominal de 10 anos",
    "tips10": "juro real de 10 anos",
}

# Qual fonte sustenta o DENOMINADOR de cada cartao. O preco esta de fora de
# proposito: ele e diario nos dois mercados e a sua idade ja e a da serie.
INSUMOS_DO_CARTAO = {
    "spx_pe": ("eps_spx",),
    "spx_ey": ("eps_spx",),
    "spx_pct": ("eps_spx",),
    "spx_cape": ("cape_shiller",),
    "ibov_pl": ("lucro_cvm",),
    "ibov_pl_pct": ("lucro_cvm",),
    "ibov_val": ("lucro_cvm",),
    "ibov_pct": ("lucro_cvm",),
    # O painel e o e-mail nomeiam as mesmas metricas de formas diferentes. Os
    # dois nomes ficam aqui, em vez de um mapa de traducao em cada ponta: um
    # cartao sem entrada nesta tabela simplesmente nao declara safra, e esse e
    # o tipo de omissao que ninguem percebe.
    "eps_yoy": ("eps_spx",),
    "spx_eps_yoy": ("eps_spx",),
    "ey_menos_real": ("eps_spx", "tips10"),
    "spx_ey_real": ("eps_spx", "tips10"),
    "cape_yield_menos_real": ("cape_shiller", "tips10"),
    "spx_cape_real": ("cape_shiller", "tips10"),
}

# De qual estagio vem o juizo de qualidade de cada insumo. Serve para dizer
# "fonte substituta" no cartao quando o estagio saiu degradado.
ESTAGIO_DO_INSUMO = {
    "eps_spx": "eps_spx",
    "cape_shiller": "cape_shiller",
    "lucro_cvm": "lucros_cvm",
    "ust10": "juros_fred",
    "tips10": "juros_fred",
}


def safras(status: dict, ultimo_pregao) -> dict:
    """fonte -> {data, idade_dias, degradada} a partir do status da execucao.

    As vigencias ja trazem a ultima observacao de EPS, CAPE e juros. O lucro da
    CVM nao tem vigencia registrada (o teto dele e aplicado por empresa, em
    lucro_diario_por_empresa), entao a safra vem do fim do estagio lucros_cvm --
    que e a data do ultimo demonstrativo lido, nao a data da execucao.
    """
    estagios = {e.get("nome"): e for e in (status.get("estagios") or [])}
    out: dict = {}
    for v in status.get("vigencias") or []:
        fonte = v.get("fonte")
        if not fonte or not v.get("ultima_observacao"):
            continue
        out[fonte] = {"data": v["ultima_observacao"],
                      "idade_dias": v.get("defasagem_dias")}
    fim_cvm = (estagios.get("lucros_cvm") or {}).get("fim") or ""
    # "DFP ..|ITR .." nao e data; so entra o que o pandas souber ler.
    ultima_cvm = pd.to_datetime(str(fim_cvm)[-10:], errors="coerce")
    if pd.notna(ultima_cvm):
        idade = (int((ultimo_pregao - ultima_cvm).days)
                 if pd.notna(ultimo_pregao) else None)
        out["lucro_cvm"] = {"data": str(ultima_cvm.date()), "idade_dias": idade}
    for fonte, info in out.items():
        est = estagios.get(ESTAGIO_DO_INSUMO.get(fonte, "")) or {}
        info["degradada"] = bool(est.get("degradado"))
    return out


def insumo_do_cartao(chave: str, safras_por_fonte: dict) -> dict | None:
    """O insumo MAIS VELHO do cartao, ja rotulado para exibicao.

    Mais velho, e nao o primeiro da lista: num cartao que subtrai juro real do
    rendimento do lucro, quem define a idade do numero e o pior dos dois.
    """
    candidatos = []
    for fonte in INSUMOS_DO_CARTAO.get(chave, ()):
        info = safras_por_fonte.get(fonte)
        if not info or info.get("idade_dias") is None:
            continue
        candidatos.append((info["idade_dias"], fonte, info))
    if not candidatos:
        return None
    idade, fonte, info = max(candidatos)
    return {
        "fonte": fonte,
        "rotulo": ROTULO_INSUMO.get(fonte, fonte),
        "data": pd.Timestamp(info["data"]).strftime("%d/%m/%Y"),
        "idade_dias": idade,
        "degradada": bool(info.get("degradada")),
    }



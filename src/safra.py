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
    # O CAPE e um ponto MENSAL da planilha de Shiller, calculado sobre o preco
    # medio do mes, e repetido em todos os pregoes do mes. Em 12/2026 ficou em
    # 38,33 de 01 a 22/12 com o S&P 500 entre 6.893 e 7.406: o rotulo antigo
    # ("lucro medio de 10 anos") nao dizia que o preco tambem e do mes.
    "cape_shiller": "CAPE mensal da Shiller (preço médio do mês)",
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
                      "idade_dias": v.get("defasagem_dias"),
                      "vencida": bool(v.get("vencida")),
                      "vigente_ate": v.get("vigente_ate")}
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


# Metricas que ja sao taxa, spread ou percentil. A variacao delas se le em pontos:
# "percentil 32,8, -1,9%" nao quer dizer nada, e sobre base negativa o relativo
# troca de sinal -- o e-mail chegou a publicar "+0,01 (+-3,83%)" no premio.
EM_PONTOS = frozenset({
    "spx_ey", "spx_pct", "ibov_pct", "ibov_pl_pct", "eps_yoy", "spx_eps_yoy",
    "ey_menos_real", "spx_ey_real", "cape_yield_menos_real", "spx_cape_real",
})


def motivo_da_ausencia(chave: str, safras_por_fonte: dict) -> str | None:
    """Por que este cartao nao tem numero -- quando da para saber.

    "fonte nao retornou dados" era a unica explicacao oferecida, e ela sera
    FALSA no caso mais provavel a partir de 28/12/2026: a fonte retorna, o
    numero existe, e some porque a ultima observacao passou do teto de validade
    (MAX_STALE_DAYS_*). As duas situacoes pedem acoes opostas -- uma e problema
    na origem, a outra e dado que envelheceu --, e um painel que chama a segunda
    de primeira manda procurar defeito onde nao ha.

    Devolve None quando nao ha vigencia que explique: nesse caso a mensagem
    antiga continua valendo, porque aí a fonte realmente nao trouxe nada.
    """
    for fonte in INSUMOS_DO_CARTAO.get(chave, ()):
        info = safras_por_fonte.get(fonte) or {}
        if info.get("vencida"):
            rotulo = ROTULO_INSUMO.get(fonte, fonte)
            ate = info.get("vigente_ate")
            data = info.get("data")
            quando = f", vigente até {pd.Timestamp(ate).strftime('%d/%m/%Y')}" if ate else ""
            de = f" de {pd.Timestamp(data).strftime('%d/%m/%Y')}" if data else ""
            return (f"insumo vencido: {rotulo}{de}{quando}. A fonte respondeu; "
                    f"o dado é que passou do teto de validade.")
    return None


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

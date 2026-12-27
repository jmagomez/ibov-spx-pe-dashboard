"""Monta o resumo diario a partir do que foi publicado em data/processed/.

Tres arquivos saem daqui:

  data/processed/digest.html    corpo do e-mail
  data/processed/digest.txt     mesmo conteudo em texto puro
  data/processed/digest_assunto.txt   linha de assunto

E um quarto, que nao e saida e sim memoria:

  data/processed/digest_estado.json   estado da execucao anterior

O estado existe por um motivo especifico. Um resumo que repete todo dia os
mesmos avisos deixa de ser lido na segunda semana, e o dia em que um aviso NOVO
aparece e justamente o dia em que ele se perde no meio dos antigos. Entao o
e-mail separa duas coisas: o que MUDOU desde ontem, que vai no topo, e o estado
corrente, que vai abaixo. A comparacao e contra o arquivo de estado, versionado
junto com os dados.

Regra herdada do resto do repositorio e valida aqui tambem: este modulo nao
calcula indicador nenhum. Ele le o que o build publicou. Se um numero nao esta
no CSV, ele nao aparece no e-mail -- nao ha "ultimo valor conhecido" aqui.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
from datetime import datetime, timezone
from html import escape

import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.formato import datas_br  # noqa: E402
from src.safra import EM_PONTOS, insumo_do_cartao, safras  # noqa: E402

PROCESSED = ROOT / "data" / "processed"
ESTADO = PROCESSED / "digest_estado.json"

DASHBOARD_URL = "https://jmagomez.github.io/ibov-spx-pe-dashboard/"
REPO_URL = "https://github.com/jmagomez/ibov-spx-pe-dashboard"

# Um valor com mais dias que isto nao e "de hoje". Cobre feriado prolongado em
# qualquer das duas pracas sem disparar alarme falso.
IDADE_MAXIMA_DIAS = 7

# Faixas de percentil que valem uma linha no topo do e-mail quando sao
# cruzadas. Nao sao sinal de compra ou venda -- sao mudanca de regime
# estatistico da propria serie, que e o que o painel mede.
FAIXA_ALTA = 80.0
FAIXA_BAIXA = 20.0


# ---------------------------------------------------------------------------
# Leitura
# ---------------------------------------------------------------------------

def _ler_csv(nome: str) -> pd.DataFrame:
    p = PROCESSED / nome
    if not p.exists():
        return pd.DataFrame()
    return pd.read_csv(p, parse_dates=["data"]).set_index("data")


def _ler_status() -> dict:
    p = PROCESSED / "status.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def ultimo(df: pd.DataFrame, col: str, referencia: pd.Timestamp | None) -> dict | None:
    """Ultimo valor da coluna, com variacao contra a observacao anterior.

    "Observacao anterior" e da propria serie, nao o dia anterior do calendario:
    o CAPE e mensal e o lucro e trimestral. Chamar de "variacao diaria" o passo
    de uma serie mensal seria rotulo errado, e o rotulo no e-mail diz isso.
    """
    if df.empty or col not in df.columns:
        return None
    s = df[col].dropna()
    if s.empty:
        return None
    atual = float(s.iloc[-1])
    anterior = float(s.iloc[-2]) if len(s) > 1 else None
    data = s.index[-1]
    idade = int((referencia - data).days) if referencia is not None else 0
    return {
        "valor": atual,
        "data": data.strftime("%d/%m/%Y"),
        "data_iso": data.strftime("%Y-%m-%d"),
        "delta": (atual - anterior) if anterior is not None else None,
        "delta_pct": ((atual / anterior - 1) * 100.0
                      if anterior not in (None, 0) else None),
        "idade_dias": idade,
        "vencido": idade > IDADE_MAXIMA_DIAS,
    }


# Tres estados, nao dois. "degradado" = a fonte nao respondeu e o estagio
# publicou a partir de cache de coleta real anterior, dentro do teto de
# validade. Chamar isso de "ok" esconderia a falha; chamar de "falhou" diria que
# o numero sumiu -- e foi exatamente para ele NAO sumir que o cache existe.
OK, DEGRADADO, FALHA = "ok", "degradado", "falha"


def estado_do_estagio(e: dict) -> str:
    if not e.get("ok"):
        return FALHA
    return DEGRADADO if e.get("degradado") else OK


def _normalizar_estado(v) -> str:
    """digest_estado.json gravado antes de 12/2026 guardava bool (True/False)."""
    if isinstance(v, bool):
        return OK if v else FALHA
    return v if v in (OK, DEGRADADO, FALHA) else FALHA


def coletar(spx: pd.DataFrame, ibov: pd.DataFrame, status: dict) -> dict:
    referencia = max([d.index.max() for d in (spx, ibov) if not d.empty], default=None)
    metricas = {
        "spx_pe": ("S&P 500 - P/E trailing 12m", "", ultimo(spx, "pe", referencia)),
        "spx_cape": ("S&P 500 - CAPE", "", ultimo(spx, "cape", referencia)),
        "spx_ey": ("S&P 500 - earnings yield", "%", ultimo(spx, "earnings_yield", referencia)),
        "spx_pct": ("S&P 500 - percentil do P/E (10a)", "", ultimo(spx, "pe_pct", referencia)),
        "ibov_pl": ("Ibovespa - P/L 12m da carteira atual", "x",
                    ultimo(ibov, "pl_nivel", referencia)),
        "ibov_pl_pct": ("Ibovespa - percentil do P/L (10a)", "",
                        ultimo(ibov, "pl_nivel_pct", referencia)),
        "ibov_val": ("Ibovespa - índice de valuation (base 100, série anterior)", "",
                     ultimo(ibov, "valuation_idx", referencia)),
        "spx_eps_yoy": ("S&P 500 - LPA 12m, variação a/a", "%",
                        ultimo(spx, "eps_yoy_pct", referencia)),
        "spx_ey_real": ("S&P 500 - earnings yield menos juro real 10a", " pp",
                        ultimo(spx, "ey_menos_real", referencia)),
        "spx_cape_real": ("S&P 500 - 1/CAPE menos juro real 10a", " pp",
                          ultimo(spx, "cape_yield_menos_real", referencia)),
    }
    for chave, (_, _, m) in metricas.items():
        if m:
            m["em_pontos"] = chave in EM_PONTOS
    estagios = {e["nome"]: estado_do_estagio(e) for e in status.get("estagios", [])}
    vencidas = sorted(v["fonte"] for v in status.get("vigencias", []) if v.get("vencida"))
    # Safra do insumo: a data grande de cada linha e a do preco. Sem esta, o
    # e-mail repete todo dia um P/E "de hoje" com lucro de meses atras.
    por_fonte = safras(status, referencia)
    insumos = {k: insumo_do_cartao(k, por_fonte) for k in metricas}
    return {
        "referencia": referencia.strftime("%d/%m/%Y") if referencia is not None else "-",
        "referencia_iso": referencia.strftime("%Y-%m-%d") if referencia is not None else "",
        "metricas": metricas,
        "insumos": {k: v for k, v in insumos.items() if v},
        "estagios": estagios,
        "vencidas": vencidas,
        "avisos": [datas_br(a) for a in status.get("avisos", [])],
        "gerado_em_utc": status.get("gerado_em_utc", ""),
        "historico": dict(status.get("historico_longo", {}) or {}),
    }


# ---------------------------------------------------------------------------
# O que mudou desde ontem
# ---------------------------------------------------------------------------

def _faixa(pct: float | None) -> str:
    if pct is None:
        return "sem_dado"
    if pct >= FAIXA_ALTA:
        return "alta"
    if pct <= FAIXA_BAIXA:
        return "baixa"
    return "intermediaria"


def _sinal(m: dict | None) -> str:
    if not m:
        return "sem_dado"
    return "negativo" if m["valor"] < 0 else "positivo"


def estado_atual(d: dict) -> dict:
    def _pct(chave):
        m = d["metricas"].get(chave, (None, None, None))[2]
        return m["valor"] if m else None
    return {
        "referencia_iso": d["referencia_iso"],
        "estagios": d["estagios"],
        "vencidas": d["vencidas"],
        "faixa_spx": _faixa(_pct("spx_pct")),
        # O percentil do P/L em nivel substitui o do indice base 100 quando existe.
        "faixa_ibov": _faixa(_pct("ibov_pl_pct") if _pct("ibov_pl_pct") is not None
                             else _pct("ibov_pct")),
        "sinal_premio_cape": _sinal(d["metricas"].get("spx_cape_real", (None, None, None))[2]),
        "series_vazias": sorted(k for k, (_, _, m) in d["metricas"].items() if m is None),
    }


PRIMEIRA_EXECUCAO = ("Primeira execução com o resumo diário ligado: não há execução "
                     "anterior contra a qual comparar. A partir de amanhã esta seção "
                     "traz só o que mudou.")


def mudancas(atual: dict, anterior: dict | None) -> list[str]:
    """Diferencas entre esta execucao e a anterior, em linguagem de gente.

    Primeira execucao nao produz lista de mudancas: nao ha contra o que comparar,
    e inventar "tudo novo" encheria o primeiro e-mail de ruido.
    """
    if not anterior:
        return []
    out = []

    ant_est = {k: _normalizar_estado(v) for k, v in anterior.get("estagios", {}).items()}
    at_est = {k: _normalizar_estado(v) for k, v in atual.get("estagios", {}).items()}
    for nome, estado in at_est.items():
        if nome in ant_est and ant_est[nome] != estado:
            if estado == FALHA:
                out.append(f"Estágio '{nome}' passou a FALHAR.")
            elif estado == DEGRADADO:
                out.append(f"Estágio '{nome}' passou a operar DEGRADADO: a fonte não "
                           f"respondeu e os números vêm do cache da última coleta (ver avisos).")
            else:
                out.append(f"Estágio '{nome}' passou a FUNCIONAR normalmente.")
    for nome in at_est.keys() - ant_est.keys():
        out.append(f"Estágio novo no pipeline: '{nome}'.")

    novas = set(atual.get("vencidas", [])) - set(anterior.get("vencidas", []))
    for f in sorted(novas):
        out.append(f"A fonte '{f}' VENCEU: a última observação dela perdeu lastro e o "
                   f"trecho final da série fica vazio.")
    voltou = set(anterior.get("vencidas", [])) - set(atual.get("vencidas", []))
    for f in sorted(voltou):
        out.append(f"A fonte '{f}' voltou a ter observação vigente.")

    sumiram = set(atual.get("series_vazias", [])) - set(anterior.get("series_vazias", []))
    for s in sorted(sumiram):
        out.append(f"A série '{s}' ficou SEM valor publicável nesta execução.")
    voltaram = set(anterior.get("series_vazias", [])) - set(atual.get("series_vazias", []))
    for s in sorted(voltaram):
        out.append(f"A série '{s}' voltou a ter valor publicável.")

    rotulo = {"alta": f"acima do percentil {FAIXA_ALTA:.0f}",
              "baixa": f"abaixo do percentil {FAIXA_BAIXA:.0f}",
              "intermediaria": "na faixa intermediária",
              "sem_dado": "sem dado"}
    a, b = anterior.get("sinal_premio_cape"), atual.get("sinal_premio_cape")
    if a in ("positivo", "negativo") and b in ("positivo", "negativo") and a != b:
        out.append("S&P 500: o rendimento do lucro normalizado (1/CAPE) passou a ficar "
                   + ("ABAIXO" if b == "negativo" else "ACIMA")
                   + " do juro real de 10 anos (TIPS). É leitura de valuation relativo a "
                     "juros, não sinal de compra ou venda.")
    for chave, nome in (("faixa_spx", "S&P 500"), ("faixa_ibov", "Ibovespa")):
        a, b = anterior.get(chave), atual.get(chave)
        if a and b and a != b:
            out.append(f"{nome}: o percentil saiu de '{rotulo.get(a, a)}' para "
                       f"'{rotulo.get(b, b)}'. É mudança de posição na própria "
                       f"distribuição, não sinal de compra ou venda.")
    return out


# ---------------------------------------------------------------------------
# Formatacao
# ---------------------------------------------------------------------------

def _momento(iso: str) -> str:
    """"2026-12-25T18:17:20+00:00" vira "25/12/2026 18:17 UTC"."""
    t = pd.to_datetime(iso or None, utc=True, errors="coerce")
    return "-" if pd.isna(t) else t.strftime("%d/%m/%Y %H:%M UTC")


def _num(v: float, casas: int = 2) -> str:
    return f"{v:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _linha_delta(m: dict) -> str:
    if m["delta"] is None:
        return "-"
    sinal = "+" if m["delta"] > 0 else ""
    if m.get("em_pontos"):
        return f"{sinal}{_num(m['delta'])} pp"
    if m["delta_pct"] is None:
        return f"{sinal}{_num(m['delta'])}"
    return f"{sinal}{_num(m['delta'])} ({sinal}{_num(m['delta_pct'])}%)"


def assunto(d: dict, muds: list[str]) -> str:
    """Linha de assunto.

    Um numero vencido NAO entra aqui com a cara de numero do dia. A linha de
    assunto e o unico pedaco do e-mail que a pessoa le sem falta, e no celular
    ela aparece sozinha, sem a data em letra pequena embaixo. Serie sem lastro
    recente vira "sem lastro" em vez de virar um valor de dois anos atras.
    """
    partes = []
    ibov = (("ibov_pl", "IBOV P/L") if d["metricas"].get("ibov_pl", (0, 0, None))[2]
            else ("ibov_val", "IBOV val"))
    for chave, rotulo in (("spx_pe", "S&P P/E"), ibov):
        m = d["metricas"].get(chave, (None, None, None))[2]
        if not m:
            partes.append(f"{rotulo} indisponível")
        elif m["vencido"]:
            partes.append(f"{rotulo} sem lastro")
        else:
            partes.append(f"{rotulo} {_num(m['valor'])}")
    corpo = " | ".join(partes)
    prefixo = "[!] " if muds else ""
    return f"{prefixo}P/E Ibovespa x S&P 500 - {d['referencia']} - {corpo}"


def historia_longa_linhas(d: dict) -> list[str]:
    """O percentil de 10 anos dos cartoes, recolocado contra a historia inteira."""
    h = d.get("historico") or {}
    L = []
    if "pe" in h:
        x = h["pe"]
        L.append(f"P/E {_num(x['atual'])} no percentil {_num(x['percentil'], 0)} desde "
                 f"{x['inicio'][:4]} (mediana histórica {_num(x['mediana'], 1)})")
    if "cape" in h:
        x = h["cape"]
        L.append(f"CAPE {_num(x['atual'])} no percentil {_num(x['percentil'], 0)} desde "
                 f"{x['inicio'][:4]} (mediana {_num(x['mediana'], 1)}; máximo "
                 f"{_num(x['maximo'], 1)} em {x['data_maximo'][5:7]}/{x['data_maximo'][:4]})")
    if not L:
        return []
    return ["HISTÓRIA LONGA (planilha de Shiller)"] + [f"  {x}" for x in L]


def texto(d: dict, muds: list[str]) -> str:
    L = [f"P/E Ibovespa x S&P 500 - dados até {d['referencia']}", ""]
    if muds:
        L.append("MUDOU DESDE A EXECUÇÃO ANTERIOR")
        L += [f"  - {m}" for m in muds]
        L.append("")
    else:
        L += ["Nada mudou de estado desde a execução anterior.", ""]
    L.append("NÚMEROS")
    for chave, (rotulo, suf, m) in d["metricas"].items():
        if not m:
            L.append(f"  {rotulo}: indisponível (fonte não retornou dado)")
            continue
        marca = f"  [sem atualização há {m['idade_dias']} dias]" if m["vencido"] else ""
        L.append(f"  {rotulo}: {_num(m['valor'])}{suf}  "
                 f"vs anterior {_linha_delta(m)}  (em {m['data']}){marca}")
        ins = (d.get("insumos") or {}).get(chave)
        if ins:
            L.append(f"      {ins['rotulo']}: {ins['data']} ({ins['idade_dias']} dias)"
                     + ("  [fonte substituta]" if ins.get("degradada") else ""))
    L += [""] + historia_longa_linhas(d)
    falhos = [n for n, e in d["estagios"].items() if _normalizar_estado(e) == FALHA]
    degradados = [n for n, e in d["estagios"].items() if _normalizar_estado(e) == DEGRADADO]
    L += ["", f"COLETA: {len(d['estagios']) - len(falhos)}/{len(d['estagios'])} estágios ok"]
    if falhos:
        L.append("  falharam: " + ", ".join(falhos))
    if degradados:
        L.append("  degradados (cache ou fonte substituta, ver avisos): "
                 + ", ".join(degradados))
    if d["avisos"]:
        L += ["", "AVISOS DO PIPELINE"]
        L += [f"  - {a}" for a in d["avisos"]]
    L += ["", f"Dashboard: {DASHBOARD_URL}", f"Repositório: {REPO_URL}", "",
          "Material informativo. Não é recomendação de investimento.",
          "O P/L do Ibovespa é o da carteira atual (viés de sobrevivência no histórico).",
          "Comparar os dois índices em nível é frágil: setores, contabilidade e moeda",
          "explicam boa parte da diferença. Ver LIMITACOES.md."]
    return "\n".join(L)


_CSS_TD = "padding:7px 10px;border-bottom:1px solid #DCE6EB;font-size:14px"


def html(d: dict, muds: list[str]) -> str:
    """Corpo do e-mail. Estilo inline: cliente de e-mail nao aplica <style>."""
    linhas = []
    for chave, (rotulo, suf, m) in d["metricas"].items():
        if not m:
            linhas.append(
                f'<tr><td style="{_CSS_TD}">{rotulo}</td>'
                f'<td style="{_CSS_TD};text-align:right;color:#B4442E">indisponível</td>'
                f'<td style="{_CSS_TD};text-align:right;color:#6E8087">-</td>'
                f'<td style="{_CSS_TD};color:#6E8087">fonte não retornou dado</td></tr>')
            continue
        cor = "#2E7D52" if (m["delta"] or 0) > 0 else ("#B4442E" if (m["delta"] or 0) < 0
                                                       else "#6E8087")
        obs = (f'<span style="color:#8A5A12">sem atualização há {m["idade_dias"]} dias</span>'
               if m["vencido"] else f'em {m["data"]}')
        # A idade do insumo vai na MESMA celula da data, e nao numa coluna
        # nova: coluna extra em e-mail quebra no telefone, e o que importa e
        # que as duas datas -- a do preco e a do lucro -- sejam lidas juntas.
        ins = (d.get("insumos") or {}).get(chave)
        if ins:
            obs += (f'<br><span style="color:#6E8087">{ins["rotulo"]}: {ins["data"]} '
                    f'&middot; {ins["idade_dias"]} dia'
                    + ("" if ins["idade_dias"] == 1 else "s")
                    + ('<br><span style="color:#8A5A12">fonte substituta</span>'
                       if ins.get("degradada") else "")
                    + '</span>')
        linhas.append(
            f'<tr><td style="{_CSS_TD}">{rotulo}</td>'
            f'<td style="{_CSS_TD};text-align:right;font-weight:700;font-size:16px">'
            f'{_num(m["valor"])}{suf}</td>'
            f'<td style="{_CSS_TD};text-align:right;color:{cor}">{_linha_delta(m)}</td>'
            f'<td style="{_CSS_TD};color:#6E8087;font-size:12.5px">{obs}</td></tr>')

    if muds:
        bloco = ('<div style="border:1px solid #E0A458;background:#FDF6EC;border-radius:6px;'
                 'padding:12px 16px;margin:0 0 18px">'
                 '<b style="color:#11324A">Mudou desde a execução anterior</b>'
                 '<ul style="margin:8px 0 0;padding-left:20px">'
                 + "".join(f"<li style='font-size:13.5px;margin:3px 0'>{escape(m)}</li>" for m in muds)
                 + "</ul></div>")
    else:
        bloco = ('<p style="font-size:13.5px;color:#6E8087;margin:0 0 18px">'
                 'Nada mudou de estado desde a execução anterior: mesmas fontes vigentes, '
                 'mesmos estágios funcionando, percentis na mesma faixa.</p>')

    falhos = [n for n, e in d["estagios"].items() if _normalizar_estado(e) == FALHA]
    degradados = [n for n, e in d["estagios"].items() if _normalizar_estado(e) == DEGRADADO]
    coleta = (f'{len(d["estagios"]) - len(falhos)}/{len(d["estagios"])} estágios ok'
              + (f' &middot; <b style="color:#B4442E">falharam: {", ".join(falhos)}</b>'
                 if falhos else "")
              + (f' &middot; <b style="color:#8A5A12">degradados (cache/fonte substituta): {", ".join(degradados)}</b>'
                 if degradados else ""))
    avisos = ""
    if d["avisos"]:
        avisos = ('<p style="font-size:13px;color:#11324A;margin:16px 0 4px"><b>'
                  'Avisos do pipeline</b></p><ul style="margin:0;padding-left:20px">'
                  + "".join(f"<li style='font-size:12.5px;color:#6E8087;margin:3px 0'>{escape(a)}</li>"
                            for a in d["avisos"]) + "</ul>")

    hl = historia_longa_linhas(d)
    historia_html = ""
    if hl:
        historia_html = ('<p style="font-size:13px;color:#11324A;margin:16px 0 4px"><b>'
                         'História longa (planilha de Shiller)</b></p>'
                         '<ul style="margin:0;padding-left:20px">'
                         + "".join(f"<li style='font-size:13px;margin:3px 0'>{x}</li>"
                                   for x in hl[1:]) + "</ul>")

    return f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8"></head>
<body style="margin:0;background:#F4F7F9;
             font-family:'Segoe UI',Calibri,system-ui,sans-serif;color:#1E2933">
<div style="max-width:720px;margin:0 auto;background:#fff">
  <div style="background:#0E2A3B;color:#fff;padding:22px 26px">
    <div style="font-size:20px;font-weight:700">P/E do Ibovespa e do S&amp;P 500</div>
    <div style="font-size:13px;color:#CADCEC;margin-top:4px">
      Dados até {d['referencia']} &middot; execução de {_momento(d['gerado_em_utc'])}</div>
  </div>
  <div style="padding:22px 26px">
    {bloco}
    <table style="width:100%;border-collapse:collapse">
      <thead><tr>
        <th style="{_CSS_TD};background:#EAF1F5;text-align:left;color:#11324A">Métrica</th>
        <th style="{_CSS_TD};background:#EAF1F5;text-align:right;color:#11324A">Valor</th>
        <th style="{_CSS_TD};background:#EAF1F5;text-align:right;color:#11324A">vs. anterior</th>
        <th style="{_CSS_TD};background:#EAF1F5;text-align:left;color:#11324A">Referência</th>
      </tr></thead>
      <tbody>{"".join(linhas)}</tbody>
    </table>
    {historia_html}
    <p style="font-size:13px;color:#6E8087;margin:14px 0 0">Coleta: {coleta}</p>
    {avisos}
    <p style="margin:22px 0 6px">
      <a href="{DASHBOARD_URL}" style="background:#065A82;color:#fff;text-decoration:none;
         padding:10px 18px;border-radius:5px;font-size:14px;display:inline-block">
         Abrir o dashboard</a></p>
    <p style="font-size:12px;color:#6E8087;margin:16px 0 0;line-height:1.6">
      O P/L do Ibovespa é o da carteira atual da B3 (quantidade teórica x preço sobre o
      lucro de 12 meses de cada companhia, na fração que o índice carrega); o histórico é o
      que esta carteira teria tido. Comparar os dois índices em nível é frágil: setores,
      contabilidade e moeda explicam boa parte da diferença. Material informativo; não é
      recomendação de investimento. <a href="{REPO_URL}" style="color:#065A82">Metodologia e limitações</a>.
    </p>
  </div>
</div></body></html>"""


# ---------------------------------------------------------------------------

def main() -> int:
    spx, ibov = _ler_csv("spx.csv"), _ler_csv("ibov.csv")
    status = _ler_status()
    if spx.empty and ibov.empty and not status:
        print("digest: nada publicado em data/processed; nada a resumir.")
        return 1

    d = coletar(spx, ibov, status)
    anterior = json.loads(ESTADO.read_text(encoding="utf-8")) if ESTADO.exists() else None
    atual = estado_atual(d)
    muds = mudancas(atual, anterior) if anterior else [PRIMEIRA_EXECUCAO]

    PROCESSED.mkdir(parents=True, exist_ok=True)
    (PROCESSED / "digest.html").write_text(html(d, muds), encoding="utf-8")
    (PROCESSED / "digest.txt").write_text(texto(d, muds), encoding="utf-8")
    linha_assunto = PROCESSED / "digest_assunto.txt"
    if os.environ.get("GITHUB_EVENT_NAME") == "push":
        # Merge de codigo roda o pipeline, mas nao ha fechamento novo a anunciar:
        # em 23/12/2026 o mesmo pregao foi por e-mail varias vezes. Sem a linha
        # de assunto, update.yml nao envia. O estado tambem fica como estava,
        # senao a mudanca vista agora sumiria do e-mail de amanha.
        linha_assunto.unlink(missing_ok=True)
        print(texto(d, muds))
        return 0
    linha_assunto.write_text(assunto(d, muds), encoding="utf-8")
    atual["escrito_em_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    ESTADO.write_text(json.dumps(atual, ensure_ascii=False, indent=2), encoding="utf-8")

    print(texto(d, muds))
    return 0


if __name__ == "__main__":
    sys.exit(main())

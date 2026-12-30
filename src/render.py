"""Gera docs/index.html a partir de data/processed/.

O dashboard so plota o que existe em disco. Se um estagio falhou, o painel de
diagnostico mostra a falha e o grafico correspondente aparece vazio, com a
razao escrita. Nao ha placeholder numerico em lugar nenhum.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

import pandas as pd

from .config import DOCS, PROCESSED, RAW_BASE
from .formato import momento_br
from .safra import EM_PONTOS, insumo_do_cartao, motivo_da_ausencia, safras

log = logging.getLogger("render")

# Amostragem para o grafico: manter todos os pregoes desde 2010 gera um JSON
# grande sem ganho visual. Amostrar preserva a forma da serie; o CSV completo
# continua disponivel para quem quiser o dado bruto.
PASSO_PLOT = 3


# Buraco maior que isto (dias corridos) entre dois pontos plotados e lacuna de
# dado, nao fim de semana nem amostragem: o grafico precisa interromper a linha.
LACUNA_DIAS = 15


def _js(obj) -> str:
    """JSON para dentro de <script>: um "</script>" vindo da fonte fecharia a tag."""
    return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c")


def _serie(df: pd.DataFrame, col: str) -> list:
    """Pontos [data, valor] para o grafico, com [data, None] onde a serie some.

    Sem o None, o Chart.js liga o ultimo ponto antes do buraco ao primeiro
    depois dele, e o trecho sem dado vira uma reta que parece dado. Foi o que
    aconteceu com o P/L do Ibovespa em 2016: com lucro agregado negativo, o P/L
    nao existe por oito meses, e o grafico desenhava uma rampa de 50x a 126x.
    """
    if df.empty or col not in df.columns:
        return []
    # Conta a partir do fim: o ultimo pregao entra sempre. Contando do inicio, o
    # grafico podia parar ate dois pregoes antes do numero mostrado no cartao.
    s = df[col].dropna().iloc[::-PASSO_PLOT].iloc[::-1]
    out = []
    anterior = None
    for d, v in s.items():
        if anterior is not None and (d - anterior).days > LACUNA_DIAS:
            out.append([(anterior + pd.Timedelta(days=1)).strftime("%Y-%m-%d"), None])
        out.append([d.strftime("%Y-%m-%d"), round(float(v), 4)])
        anterior = d
    return out


def _load(nome: str) -> pd.DataFrame:
    p = PROCESSED / nome
    if not p.exists():
        return pd.DataFrame()
    return pd.read_csv(p, parse_dates=["data"]).set_index("data")


def main() -> int:
    DOCS.mkdir(parents=True, exist_ok=True)
    spx, ibov = _load("spx.csv"), _load("ibov.csv")
    comp_path = PROCESSED / "ibov_composicao.csv"
    comp = pd.read_csv(comp_path) if comp_path.exists() else pd.DataFrame()
    st_path = PROCESSED / "status.json"
    status = json.loads(st_path.read_text(encoding="utf-8")) if st_path.exists() else {}

    ultimo_pregao = max([d.index.max() for d in (spx, ibov) if not d.empty],
                        default=pd.NaT)

    dados = {
        "spx_pe": _serie(spx, "pe"),
        "spx_pe_pit": _serie(spx, "pe_pit"),
        "spx_pe_operating": _serie(spx, "pe_operating"),
        "spx_cape": _serie(spx, "cape"),
        "spx_ey": _serie(spx, "earnings_yield"),
        "spx_z": _serie(spx, "pe_z"),
        "spx_pct": _serie(spx, "pe_pct"),
        "ibov_val": _serie(ibov, "valuation_idx"),
        "ibov_z": _serie(ibov, "valuation_z"),
        "ibov_pct": _serie(ibov, "valuation_pct"),
        "ibov_preco": _serie(ibov, "preco"),
        "spx_preco": _serie(spx, "preco"),
        "ust10": _serie(spx, "ust10"),
        "tips10": _serie(spx, "tips10"),
        "cape_yield": _serie(spx, "cape_yield"),
        "ey_menos_real": _serie(spx, "ey_menos_real"),
        "cape_yield_menos_real": _serie(spx, "cape_yield_menos_real"),
        "eps_yoy": _serie(spx, "eps_yoy_pct"),
        "ibov_pl": _serie(ibov, "pl_nivel"),
        "ibov_pl_pct": _serie(ibov, "pl_nivel_pct"),
        "ibov_pl_z": _serie(ibov, "pl_nivel_z"),
    }

    def _ult(df: pd.DataFrame, col: str):
        """Ultimo valor da serie, com variacao e IDADE.

        A idade e o campo que faltava, e a ausencia dela era um defeito de
        leitura, nao de estilo: sob o titulo "Situacao atual" o cartao exibia,
        em letra garrafal, o P/E de junho de 2024 -- ultimo valor com lastro --
        com a data verdadeira em cinza, 11px, embaixo. Quem bate o olho le o
        numero grande. Agora o cartao diz na propria cara quantos dias tem o
        numero, e se marca como vencido quando a serie parou de andar.
        """
        if df.empty or col not in df.columns:
            return None
        s = df[col].dropna()
        if s.empty:
            return None
        atual = float(s.iloc[-1])
        anterior = float(s.iloc[-2]) if len(s) > 1 else None
        data = s.index[-1]
        idade = int((ultimo_pregao - data).days) if pd.notna(ultimo_pregao) else 0
        return {
            "data": data.strftime("%d/%m/%Y"),
            "valor": round(atual, 2),
            "delta": round(atual - anterior, 2) if anterior is not None else None,
            "delta_pct": (round((atual / anterior - 1) * 100, 2)
                          if anterior not in (None, 0) else None),
            "idade_dias": idade,
            # 7 dias cobre feriado prolongado em qualquer das duas pracas. Acima
            # disso a serie nao e "de hoje", e o cartao para de fingir que e.
            "vencido": idade > 7,
        }

    safras_por_fonte = safras(status, ultimo_pregao)

    cartoes = {
        "spx_pe": _ult(spx, "pe"),
        "spx_cape": _ult(spx, "cape"),
        "spx_ey": _ult(spx, "earnings_yield"),
        "spx_pct": _ult(spx, "pe_pct"),
        "ibov_val": _ult(ibov, "valuation_idx"),
        "ibov_pct": _ult(ibov, "valuation_pct"),
        "eps_yoy": _ult(spx, "eps_yoy_pct"),
        "ey_menos_real": _ult(spx, "ey_menos_real"),
        "cape_yield_menos_real": _ult(spx, "cape_yield_menos_real"),
        "ibov_pl": _ult(ibov, "pl_nivel"),
        "ibov_pl_pct": _ult(ibov, "pl_nivel_pct"),
    }
    # Sem a serie por papel, o cartao do P/L do Ibovespa ainda pode vir do
    # calculo pelo redutor da B3 (so a data da carteira, sem historico).
    pl = status.get("pl_ibov") or {}
    if cartoes["ibov_pl"] is None and isinstance(pl.get("pl"), (int, float)) and pl["pl"] == pl["pl"]:
        d = pd.Timestamp(pl["data"])
        cartoes["ibov_pl"] = {"data": d.strftime("%d/%m/%Y"), "valor": round(pl["pl"], 2),
                              "delta": None, "delta_pct": None, "idade_dias": 0,
                              "vencido": False}

    # A safra do insumo e anexada DEPOIS que os cartoes existem, para valer
    # inclusive para o P/L do Ibovespa vindo do redutor (bloco acima).
    ausencias = {}
    for chave, cartao in cartoes.items():
        if cartao is None:
            # Cartao vazio tambem merece explicacao, e a certa: se o insumo
            # venceu, nao foi a fonte que faltou.
            motivo = motivo_da_ausencia(chave, safras_por_fonte)
            if motivo:
                ausencias[chave] = motivo
            continue
        cartao["em_pontos"] = chave in EM_PONTOS
        ins = insumo_do_cartao(chave, safras_por_fonte)
        if ins:
            cartao["insumo"] = ins

    emp_path = PROCESSED / "ibov_pl_empresas.csv"
    pl_emp = []
    if emp_path.exists():
        e = pd.read_csv(emp_path)
        e = e.sort_values("peso_pct", ascending=False).head(20)
        for r in e.itertuples():
            pl_emp.append([r.codigos, round(float(r.peso_pct), 3),
                           None if pd.isna(r.f) else round(float(r.f), 3),
                           None if pd.isna(r.lucro_12m) else round(float(r.lucro_12m) / 1e9, 2),
                           None if pd.isna(r.pl_implicito) else round(float(r.pl_implicito), 1),
                           str(r.motivo_exclusao) if isinstance(r.motivo_exclusao, str) else ""])

    comp_rows = []
    if not comp.empty:
        cols = [c for c in ("codigo", "empresa", "tipo", "participacao_pct")
                if c in comp.columns]
        d = comp[cols]
        if "participacao_pct" in d.columns:
            d = d.sort_values("participacao_pct", ascending=False)
        comp_rows = d.head(30).fillna("").values.tolist()

    html = TEMPLATE.replace("__DADOS__", _js(dados))
    html = html.replace("__CARTOES__", _js(cartoes))
    html = html.replace("__AUSENCIAS__", _js(ausencias))
    html = html.replace("__STATUS__", _js(status))
    html = html.replace("__COMPOSICAO__", _js(comp_rows))
    html = html.replace("__PLEMP__", _js(pl_emp))
    html = html.replace("__GERADO__",
                        momento_br(datetime.now(timezone.utc)))
    html = html.replace("__RAW__", RAW_BASE)
    # "Gerado em" e a hora do job; "dados ate" e a ultima data com numero. Sao
    # coisas diferentes e confundi-las e o jeito mais facil de olhar um painel
    # parado e achar que esta atualizado, porque o rodape mudou de hora.
    html = html.replace("__DADOS_ATE__",
                        ultimo_pregao.strftime("%d/%m/%Y") if pd.notna(ultimo_pregao)
                        else "sem dados")
    (DOCS / "index.html").write_text(html, encoding="utf-8")
    log.info("docs/index.html gerado")
    return 0


TEMPLATE = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>P/E do Ibovespa e do S&amp;P 500 — base diária desde 2010</title>
<meta name="description" content="P/L do Ibovespa e P/E do S&amp;P 500 em base diária desde 2010: CAPE, percentil histórico e prêmio sobre o juro real, só com fontes primárias.">
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/luxon@3.4.4/build/global/luxon.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/chartjs-adapter-luxon@1.3.1/dist/chartjs-adapter-luxon.umd.min.js"></script>
<style>
:root{--navy:#0E2A3B;--navy2:#11324A;--teal:#1C7293;--deep:#065A82;--gold:#E0A458;
--tint:#EAF1F5;--line:#DCE6EB;--gray:#5C6D74;--ink:#1E2933;--bad:#B4442E;--ok:#2A764D;}
*{box-sizing:border-box}
body{margin:0;font:15px/1.55 "Segoe UI",Calibri,system-ui,sans-serif;color:var(--ink);background:#fff}
header{background:var(--navy);color:#fff;padding:28px 32px}
header h1{margin:0 0 6px;font-size:26px;letter-spacing:-.2px}
header p{margin:0;color:#CADCEC;font-size:14px;max-width:960px}
.wrap{max-width:1280px;margin:0 auto;padding:24px 32px 64px}
h2{font-size:18px;margin:34px 0 12px;color:var(--navy2)}
.alert{border:1px solid var(--gold);background:#FDF6EC;border-radius:6px;padding:14px 18px;margin:20px 0;font-size:13.5px}
.alert b{color:var(--navy2)}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin:18px 0}
.card{border:1px solid var(--line);border-radius:6px;padding:14px 16px;background:#fff}
.card .lbl{font-size:11.5px;text-transform:uppercase;letter-spacing:.6px;color:var(--gray)}
.card .val{font-size:27px;font-weight:700;color:var(--deep);margin:4px 0 2px}
.card .dt{font-size:11.5px;color:var(--gray)}
.card .na{font-size:15px;font-weight:600;color:var(--bad);margin:8px 0 2px}
.card .delta{font-size:12.5px;font-weight:600;margin-left:7px;vertical-align:3px}
.card .delta.up{color:var(--ok)} .card .delta.down{color:var(--bad)}
.card .delta.flat{color:var(--gray)}
/* Valor sem lastro recente não pode ter a mesma aparencia de valor de hoje. */
.card.stale{border-color:var(--gold);background:#FDF9F2}
.card.stale .val{color:var(--gray)}
.card .insumo{font-size:11.5px;color:var(--gray);margin-top:3px;border-top:1px dotted var(--line);
  padding-top:4px}
.card .insumo b{color:var(--deep);font-weight:600}
.card .insumo .subst{color:#8A5A12;font-weight:600}
.card .stale-tag{display:inline-block;margin-top:6px;padding:2px 8px;border-radius:11px;
  background:#F6E7CE;color:#8A5A12;font-size:11px;font-weight:600}
.chartbox{border:1px solid var(--line);border-radius:6px;padding:16px;margin:14px 0;background:#fff}
.chartbox h3{margin:0 0 2px;font-size:15px;color:var(--navy2)}
.chartbox .sub{margin:0 0 12px;font-size:12.5px;color:var(--gray)}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
@media(max-width:900px){.grid2{grid-template-columns:1fr}}
/* Sem isto o grafico (300px por padrao) mais a borda passam de uma tela de 360px. */
.grid2>*{min-width:0}
canvas{max-height:330px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line)}
th{background:var(--tint);color:var(--navy2);font-weight:600}
td.num,th.num{text-align:right}
/* A tabela rola dentro da propria caixa; sem isto o celular encolhe a pagina toda. */
.rolavel{overflow-x:auto}
.rolavel:focus-visible{outline:2px solid var(--deep);outline-offset:2px}
.pill{display:inline-block;padding:2px 9px;border-radius:11px;font-size:11.5px;font-weight:600}
.pill.ok{background:#E4F2EA;color:var(--ok)}
.pill.fail{background:#FBE9E5;color:var(--bad)}
.pill.warn{background:#FBF1DE;color:#8A5A12}
.empty{padding:34px 14px;text-align:center;color:var(--gray);font-size:13.5px;background:var(--tint);border-radius:5px}
footer{border-top:1px solid var(--line);margin-top:40px;padding-top:16px;font-size:12px;color:var(--gray)}
a{color:var(--deep)}
code{background:var(--tint);padding:1px 5px;border-radius:3px;font-size:12.5px}
</style>
</head>
<body>
<header>
  <h1>P/E do Ibovespa e do S&amp;P 500 — base diária desde 2010</h1>
  <p>Pipeline reprodutível, fontes primárias e nenhum número estimado. Onde a fonte não cobre o período,
     a série fica vazia em vez de preenchida. Metodologia, limitações e referências no repositório.</p>
  <p style="margin-top:10px;color:#8FB7D4;font-size:13px">
     Dados até <b style="color:#fff">__DADOS_ATE__</b> &middot; execução de __GERADO__</p>
</header>
<div class="wrap">

<div class="alert">
  <b>Leia antes de usar.</b> As duas séries não são diretamente comparáveis em nível.
  O S&amp;P 500 tem P/E em nível verdadeiro, calculado com o LPA contábil (GAAP, "as reported") do
  índice: o da S&amp;P Dow Jones Indices quando ela responde, e o da planilha de Shiller — mesma
  linhagem — quando não; o painel de diagnóstico diz qual foi usado. O Ibovespa não tem série
  pública de LPA do índice: o P/L dele é calculado aqui, com a <i>carteira vigente</i> da B3
  (quantidade teórica de cada papel) e o lucro de 12 meses de cada companhia na CVM. O valor de hoje é
  o P/L da carteira de hoje; o histórico é o P/L que <i>esta</i> carteira teria tido, e não o do índice
  na época (viés de sobrevivência). Mesmo em nível, comparar os dois P/L é frágil: setores, contabilidade
  (IFRS x US GAAP) e moeda explicam boa parte da diferença. Ver <code>METODOLOGIA.md</code> e
  <code>LIMITACOES.md</code>.
</div>

<h2>Situação atual</h2>
<p class="sub">A data em cinza, sob cada número, é a do último ponto da série — na prática, a do
  <i>preço</i>. A linha de baixo diz de quando é o <i>insumo</i> que está no denominador: o LPA de
  12 meses, o lucro médio de 10 anos do CAPE ou o lucro da CVM. As duas datas raramente coincidem,
  e essa distância não é defeito — lucro é trimestral e chega com atraso regulatório. O que seria
  defeito é não dizer. Quando o insumo passa do teto de validade da fonte, o cartão é marcado; até
  lá, a leitura é de quem lê.</p>
<div class="cards" id="cards"></div>

<h2>S&amp;P 500 — P/E em nível</h2>
<div class="chartbox">
  <h3>P/E trailing 12 meses</h3>
  <p class="sub">Preço de fechamento dividido pelo LPA contábil (GAAP) acumulado em 12 meses.
     A linha tracejada aplica defasagem de 75 dias entre o fim do trimestre e a data em que o lucro
     era efetivamente conhecido — a diferença entre as duas é o quanto a convenção de índice antecipa informação.
     <b>Não é o P/E que a imprensa cita.</b> O número de manchete costuma ser o P/E <i>projetado</i>
     (preço sobre o lucro esperado para os próximos 12 meses), mais baixo sempre que se espera
     crescimento de lucro. E o LPA GAAP inclui itens não recorrentes: quando eles são ganhos — como a
     marcação a mercado de participações em empresas de IA em 2025-26 —, o P/E daqui fica
     <i>abaixo</i> do que seria sobre lucro recorrente. Ver <code>LIMITACOES.md</code>, seção 9.</p>
  <div id="w-spxpe"><canvas id="c-spxpe"></canvas></div>
</div>
<div class="grid2">
  <div class="chartbox">
    <h3>CAPE (Shiller P/E)</h3>
    <p class="sub">Lucro real médio de 10 anos no denominador. Imune ao colapso mecânico do
       lucro em recessão, que é o que distorce o P/E trailing justamente no fundo do ciclo.</p>
    <div id="w-cape"><canvas id="c-cape"></canvas></div>
  </div>
  <div class="chartbox">
    <h3>Earnings yield (% a.a.)</h3>
    <p class="sub">Inverso do P/E. É a forma comparável a juros — e a única em que
       a pergunta "caro em relação a quê?" tem resposta.</p>
    <div id="w-ey"><canvas id="c-ey"></canvas></div>
  </div>
</div>
<div class="chartbox">
  <h3>Posição do P/E na própria história (percentil, janela de 10 anos)</h3>
  <p class="sub">Percentil contra a própria distribuição. Nível absoluto de P/E diz pouco;
     posição relativa ao próprio histórico diz mais — e ainda assim não é sinal de compra ou venda.</p>
  <div id="w-pct"><canvas id="c-pct"></canvas></div>
</div>

<h2>Caro em relação a quê? O rendimento do lucro contra os juros</h2>
<div class="chartbox">
  <h3>Rendimento do lucro (1/P/E e 1/CAPE) e juros de 10 anos dos EUA, % a.a.</h3>
  <p class="sub">O lucro de uma empresa cresce com a inflação; por isso o comparável ao rendimento
     do lucro é o juro <i>real</i> (TIPS), e não o nominal. Quando 1/CAPE — o rendimento do lucro
     médio de 10 anos — fica abaixo do TIPS, o investidor recebe menos de lucro normalizado por
     dólar aplicado em ações do que recebe, sem risco de crédito e protegido da inflação, em
     título do Tesouro. Fonte dos juros: o CSV diário do Tesouro dos EUA (a fonte primária) ou,
     se ele não responder, o FRED (DGS10 e DFII10, que republicam a mesma curva). Se nenhum dos dois responder, o painel usa as
     observações da última coleta (cache) por no máximo 10 dias corridos e marca o estágio
     como <i>degradado</i> — o diagnóstico diz qual foi usado.</p>
  <div id="w-juros"><canvas id="c-juros"></canvas></div>
</div>
<div class="chartbox">
  <h3>Prêmio do rendimento do lucro sobre o juro real de 10 anos, pontos percentuais</h3>
  <p class="sub">Proxy grosseira do prêmio de risco de ações: não desconta crescimento esperado nem
     recompras, e usa lucro contábil. Serve para ler <b>direção e nível relativo</b>. Abaixo de
     zero, o lucro normalizado rende menos que o título real sem risco. A posição do valor atual
     dentro da própria série (desde 2010) está na tabela de história longa, logo abaixo.</p>
  <div id="w-premio"><canvas id="c-premio"></canvas></div>
</div>

<h2>Posição na história longa (planilha de Shiller)</h2>
<p style="font-size:13.5px;color:var(--gray);margin-top:-4px">
  O percentil dos cartões e dos gráficos acima é medido contra os últimos 10 anos — uma década
  que foi, ela própria, das mais caras já registradas. Esta tabela mede contra toda a história
  disponível. 150 anos de lucro não são homogêneos (norma contábil, payout, setores mudaram), então
  o percentil longo mede distância da história; não prova reversão a ela.</p>
<div class="rolavel" role="region" tabindex="0" aria-label="Posição na história longa"><table id="t-hist"><thead><tr>
  <th>Métrica</th><th class="num">Atual</th><th class="num">Percentil</th><th class="num">Mediana</th>
  <th class="num">Faixa p10-p90</th><th class="num">Máximo</th><th>Série</th>
</tr></thead><tbody></tbody></table></div>

<h2>Ibovespa — P/L em nível (carteira vigente)</h2>
<div class="chartbox">
  <h3>P/L trailing 12 meses da carteira atual do Ibovespa</h3>
  <p class="sub">soma(quantidade teórica x preço) / soma(fração da companhia no índice x lucro de 12 meses
     atribuível à controladora). A fração é a quantidade teórica da B3 sobre as ações em circulação da
     CVM: o índice carrega só parte de cada companhia, e o lucro entra na mesma proporção. Lucro
     point-in-time (75 dias após o trimestre, 92 após o exercício). O histórico mantém a carteira de
     hoje congelada: é o P/L que ela teria tido, não o do índice na época. Preço dos papéis: yfinance.
     Escala logarítmica: quando o lucro agregado se aproxima de zero o P/L explode (~140x entre 12/2016
     e 03/2017, após as baixas de Petrobras e Vale no 4T15), e com lucro negativo (04/2016 a meados de 12/2016) ele
     não existe — o gráfico fica vazio.</p>
  <p class="sub" id="pl-b3"></p>
  <div id="w-ibov"><canvas id="c-ibov"></canvas></div>
</div>
<div class="chartbox">
  <h3>Posição do P/L na própria história (z-score, janela de 10 anos)</h3>
  <p class="sub">Calculado sobre o rendimento de lucro (L/P), com o sinal invertido: positivo = mais caro
     que a média de 10 anos. Sobre o próprio P/L o z-score não serve — os meses de lucro perto de zero
     levam a média a ~18x e o desvio-padrão a ~22x (09/2026). O percentil (cartão e gráfico comparativo) usa o
     mesmo L/P, o que inclui os meses de prejuízo como os mais caros da janela. Zero é a média da
     janela; não há nível "certo".</p>
  <div id="w-ibovz"><canvas id="c-ibovz"></canvas></div>
</div>
<h3 style="font-size:15px;color:var(--navy2);margin:22px 0 4px">De onde vem o lucro: as 20 maiores posições</h3>
<p style="font-size:13.5px;color:var(--gray);margin:0 0 10px">
  P/L implícito = valor da companhia na carteira (peso x índice x redutor) / (fração x lucro de 12 meses).
  Serve para conferir o agregado contra o que se sabe de cada companhia. Lucro negativo entra na soma
  (reduz o denominador) e aparece sem P/L.</p>
<div class="rolavel" role="region" tabindex="0" aria-label="P/L por companhia"><table id="t-plemp"><thead><tr>
  <th>Papéis</th><th class="num">Peso (%)</th><th class="num">Fração no índice</th>
  <th class="num">Lucro 12m (R$ bi)</th><th class="num">P/L implícito</th><th>Observação</th>
</tr></thead><tbody></tbody></table></div>
<div class="chartbox" style="margin-top:18px">
  <h3>Série anterior: índice de valuation (base 100)</h3>
  <p class="sub">Preço do índice sobre o lucro TOTAL das companhias (sem ponderar pela fração de cada uma
     no índice), normalizado em 100 na primeira data. Mantida para comparação; o P/L em nível acima a
     substitui.</p>
  <div id="w-ibovold"><canvas id="c-ibovold"></canvas></div>
</div>

<h2>A única comparação que os dois índices admitem</h2>
<div class="chartbox">
  <h3>Percentil de cada índice contra a própria história (janela de 10 anos)</h3>
  <p class="sub">Aqui as duas linhas podem ficar no mesmo eixo, e só aqui. Não se compara o
     P/E do S&amp;P com o indicador do Ibovespa — compara-se onde CADA UM está dentro da
     própria distribuição dos últimos dez anos. Uma linha em 90 quer dizer "caro para o
     próprio padrão", não "caro em relação ao outro índice". As janelas podem começar em
     datas diferentes, conforme o início de cada série.</p>
  <div id="w-cmp"><canvas id="c-cmp"></canvas></div>
</div>

<h2>Diagnóstico da coleta</h2>
<p style="font-size:13.5px;color:var(--gray);margin-top:-4px">
  Estado real de cada fonte na última execução. Um estágio com falha significa gráfico vazio,
  nunca gráfico preenchido por estimativa.</p>
<div class="rolavel" role="region" tabindex="0" aria-label="Diagnóstico da coleta"><table id="t-status"><thead><tr>
  <th>Estágio</th><th>Situação</th><th class="num">Observações</th><th>Período</th><th>Detalhe</th>
</tr></thead><tbody></tbody></table></div>

<h3 style="font-size:15px;color:var(--navy2);margin:26px 0 4px">Validade da última observação de cada fonte</h3>
<p style="font-size:13.5px;color:var(--gray);margin:0 0 10px">
  Uma fonte que para de ser atualizada não muda de aparência no gráfico — a linha
  simplesmente continua. Esta tabela diz até quando cada uma tem lastro.</p>
<div class="rolavel" role="region" tabindex="0" aria-label="Validade da última observação"><table id="t-vig"><thead><tr>
  <th>Fonte</th><th>Última observação</th><th>Vigente até</th>
  <th class="num">Defasagem (dias)</th><th>Situação</th>
</tr></thead><tbody></tbody></table></div>

<div id="avisos"></div>

<h2>Carteira vigente do Ibovespa (30 maiores pesos)</h2>
<p style="font-size:13.5px;color:var(--gray);margin-top:-4px">
  Composição atual, obtida da B3. A B3 não publica em formato aberto o histórico de composição
  desde 2010 — é essa ausência que gera o viés de sobrevivência descrito nas limitações.</p>
<div class="rolavel" role="region" tabindex="0" aria-label="Composição do índice"><table id="t-comp"><thead><tr>
  <th>Código</th><th>Empresa</th><th>Tipo</th><th class="num">Participação (%)</th>
</tr></thead><tbody></tbody></table></div>

<h2>Dados brutos</h2>
<p style="font-size:13.5px;color:var(--gray);margin-top:-4px">
  Os CSVs têm a mesma granularidade dos gráficos — nada foi agregado ou suavizado para a tela.
  O <code>status.json</code> é o diagnóstico completo desta execução, incluindo o que está
  resumido acima.</p>
<p style="font-size:13.5px">
  <a href="__RAW__/spx.csv">spx.csv</a> &middot;
  <a href="__RAW__/ibov.csv">ibov.csv</a> &middot;
  <a href="__RAW__/comparativo.csv">comparativo.csv</a> &middot;
  <a href="__RAW__/ibov_composicao.csv">ibov_composicao.csv</a> &middot;
  <a href="__RAW__/ibov_pl_empresas.csv">ibov_pl_empresas.csv</a> &middot;
  <a href="__RAW__/ibov_conciliacao.csv">ibov_conciliacao.csv</a> &middot;
  <a href="__RAW__/status.json">status.json</a>
</p>

<footer>
  Execução de __GERADO__ — dados até __DADOS_ATE__ — atualização automática de terça a
  sábado, programada para as 9h (Brasília); o GitHub costuma atrasá-la em algumas horas — Este material é informativo e não constitui recomendação de investimento.
</footer>
</div>

<script>
const DADOS = __DADOS__;
const CARTOES = __CARTOES__;
const AUSENCIAS = __AUSENCIAS__;
const STATUS = __STATUS__;
const COMPOSICAO = __COMPOSICAO__;

const CSS = getComputedStyle(document.documentElement);
const c = n => CSS.getPropertyValue(n).trim();
// Texto de status e de aviso cita o que a fonte respondeu, e a fonte pode
// responder HTML (Stooq, 26/12/2026). Tudo que nao e nosso passa por aqui.
// Datas dos textos do Python chegam em ISO (2026-12-24); o leitor ve 24/12/2026.
// O "--" das mensagens do Python (ASCII de log) vira travessao.
// So vale para texto exibido: os dados dos graficos seguem em ISO.
const dataBR = t => t.replace(/\b(\d{4})-(\d{2})-(\d{2})\b/g, '$3/$2/$1')
  .replace(/(\d{2}\/\d{2}\/\d{4})(?: -> |\.\.)(?=\d{2}\/)/g, '$1 a ')
  .replace(/(\s)--(?=[\s,])/g, '$1—');
const mesBR = t => t.slice(5,7) + '/' + t.slice(0,4);
function esc(t){
  return dataBR(String(t === null || t === undefined ? '' : t)).replace(/[&<>"']/g, function(ch){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch];
  });
}
// Pagina em portugues: 24,76 e nao 24.76. toFixed() ignora a localidade.
const num = (v, casas) => Number(v).toLocaleString('pt-BR',
  {minimumFractionDigits: casas, maximumFractionDigits: casas})
  // O que arredonda a zero sai sem sinal: "-0,00%" anuncia uma queda e a desmente.
  .replace(/^-(?=[0.,]+$)/, '');
const comSinal = (v, casas) => (v > 0 && /[1-9]/.test(num(v, casas)) ? '+' : '') + num(v, casas);

function pts(arr){ return arr.map(([d,v]) => ({x:d, y:v})); }

// Chart.js vem de CDN. Se o CDN nao responder -- rede corporativa, leitura
// offline do artefato, bloqueio de dominio -- o `new Chart` levanta e, sem esta
// guarda, a excecao interrompe o script inteiro: some o diagnostico da coleta,
// some a carteira, some tudo o que e renderizado depois dos graficos. O painel
// sem grafico ainda e util; o painel em branco nao e.
const TEM_CHART = (typeof Chart !== 'undefined');

// O canvas é invisível para leitor de tela. Cada gráfico ganha nome (o título que o
// antecede) e o último valor de cada série, refeitos sempre que os dados mudam.
function descreveGrafico(chart){
  const alvo = chart.canvas;
  const antes = [...document.querySelectorAll('h1,h2,h3')]
    .filter(h => h.compareDocumentPosition(alvo) & Node.DOCUMENT_POSITION_FOLLOWING).pop();
  const h = antes ? antes.cloneNode(true) : null;
  if (h) h.querySelectorAll('button,.tip,[aria-hidden=true]').forEach(e => e.remove());
  const titulo = alvo.dataset.titulo || (h ? h.textContent.replace(/ⓘ/g, '').replace(/\s+/g, ' ').trim().replace(/\.$/, '') : 'Gráfico');
  const n = v => v.toLocaleString('pt-BR', {maximumFractionDigits: 2});
  const data = t => { const m = /^(\d{4})-(\d{2})(?:-(\d{2}))?/.exec(String(t)); return m ? [m[3], m[2], m[1]].filter(Boolean).join('/') : String(t); };
  const valor = p => typeof p === 'number' ? p : (p && !Array.isArray(p) && typeof p.y === 'number' ? p.y : null);
  const rotulos = chart.data.labels || [];
  const partes = [];
  const pizza = ['pie', 'doughnut'].includes(chart.config.type);
  if (pizza){
    const s = (chart.data.datasets[0] || {}).data || [];
    s.forEach((v, i) => { if (typeof v === 'number' && i < 6) partes.push(rotulos[i] + ': ' + n(v)); });
  } else {
    chart.data.datasets.forEach((s, k) => {
      if (partes.length === 6 || !s.label || !chart.isDatasetVisible(k)) return;
      for (let i = (s.data || []).length - 1; i >= 0; i--){
        const v = valor(s.data[i]);
        if (v === null || !isFinite(v)) continue;
        partes.push(s.label + ' em ' + data(s.data[i].x ?? rotulos[i]) + ': ' + n(v));
        break;
      }
    });
  }
  alvo.setAttribute('role', 'img');
  alvo.setAttribute('aria-label', 'Gráfico: ' + titulo + (partes.length ? (pizza ? '. Maiores fatias: ' : '. Último valor: ') + partes.join('; ') : ''));
}
if (TEM_CHART) Chart.register({ id: 'descricao', afterUpdate(chart){ try { descreveGrafico(chart); } catch (e) { /* nunca derruba o gráfico */ } } });

function aviso(wrapId, texto){
  const el = document.getElementById(wrapId);
  if (el) el.innerHTML = '<div class="empty">' + texto + '</div>';
}

function linha(canvasId, wrapId, series, opts){
  const vazio = series.every(s => !s.data || s.data.length === 0);
  if (vazio){
    aviso(wrapId, 'Sem dados publicáveis para este gráfico nesta execução.<br>' +
                  'Consulte o diagnóstico da coleta abaixo para a causa.');
    return;
  }
  if (!TEM_CHART){
    aviso(wrapId, 'A biblioteca de gráficos (Chart.js, via CDN) não carregou.<br>' +
                  'Os dados existem e estão nos CSVs linkados no fim da página.');
    return;
  }
  try {
  new Chart(document.getElementById(canvasId), {
    type:'line',
    data:{ datasets: series.map(s => ({
      label:s.label, data:pts(s.data), borderColor:s.cor, backgroundColor:s.cor,
      borderWidth:s.w||1.6, borderDash:s.dash||[], pointRadius:0, tension:0,
      fill:false, spanGaps:false })) },
    options:{
      responsive:true, maintainAspectRatio:false, animation:false,
      interaction:{mode:'index', intersect:false},
      plugins:{
        legend:{display:series.length>1, labels:{boxWidth:12, font:{size:11.5}}},
        tooltip:{filter:x => x.parsed.y !== null && isFinite(x.parsed.y),
                 callbacks:{label:x => x.dataset.label + ': ' + num(x.parsed.y, 2)}}
      },
      scales:{
        x:{type:'time', time:{unit:'year'}, grid:{display:false},
           ticks:{font:{size:11}, color:c('--gray')}},
        y:{type:(opts&&opts.log)?'logarithmic':'linear',
           grid:{color:c('--line')}, ticks:{font:{size:11}, color:c('--gray'),
                  callback:v => Number(v).toLocaleString('pt-BR')},
           title:{display:!!(opts&&opts.y), text:(opts&&opts.y)||'',
                  font:{size:11}, color:c('--gray')}}
      }
    }
  });
  } catch (e) {
    aviso(wrapId, 'Falha ao desenhar este gráfico: ' + e.message);
  }
}

const defs = [
  ['spx_pe','S&P 500 — P/E trailing',''],
  ['spx_cape','S&P 500 — CAPE',''],
  ['spx_ey','S&P 500 — Earnings yield','%'],
  ['spx_pct','S&P 500 — Percentil do P/E',''],
  (CARTOES.ibov_pl ? ['ibov_pl','Ibovespa — P/L 12m (carteira atual)','x']
                    : ['ibov_val','Ibovespa — Índice de valuation (base 100)','']),
  (CARTOES.ibov_pl_pct ? ['ibov_pl_pct','Ibovespa — Percentil do P/L (10a)','']
                       : ['ibov_pct','Ibovespa — Percentil','']),
  ['eps_yoy','S&P 500 — LPA 12m, variação a/a','%'],
  ['ey_menos_real','Earnings yield − juro real 10a',' pp'],
  ['cape_yield_menos_real','1/CAPE − juro real 10a',' pp'],
];
// Sinais que o numero sozinho nao mostra. Nao sao alarme de compra/venda:
// sao avisos de LEITURA.
function aviso_cartao(k, v){
  if (k === 'eps_yoy' && Math.abs(v.valor) >= 20)
    return 'variação atípica do lucro: conferir itens não recorrentes';
  if ((k === 'ey_menos_real' || k === 'cape_yield_menos_real') && v.valor < 0)
    return 'lucro rende menos que o título real sem risco';
  return '';
}
// A data grande do cartao e a do ULTIMO PONTO DA SERIE -- isto e, do preco.
// Esta linha diz de quando e o lucro que esta no denominador. Sem ela, um P/E
// calculado com LPA de junho se apresenta como numero de dezembro.
function insumoHtml(v){
  const i = v.insumo;
  if (!i) return '';
  return '<div class="insumo">' + i.rotulo + ': <b>' + i.data + '</b> &middot; ' +
    i.idade_dias + ' dia' + (i.idade_dias === 1 ? '' : 's') +
    (i.degradada ? ' &middot; <span class="subst">fonte substituta</span>' : '') +
    '</div>';
}
function deltaHtml(v){
  if (v.delta === null || v.delta === undefined) return '';
  const mudou = /[1-9]/.test(num(v.delta, 2));
  const cls = !mudou ? 'flat' : (v.delta > 0 ? 'up' : 'down');
  // Taxa, spread e percentil variam em pontos; ver EM_PONTOS em src/safra.py.
  const pct = v.em_pontos ? ' pp' : (v.delta_pct === null || v.delta_pct === undefined)
      ? '' : ' ('+comSinal(v.delta_pct, 2)+'%)';
  return '<span class="delta '+cls+'">'+comSinal(v.delta, 2)+pct+'</span>';
}

document.getElementById('cards').innerHTML = defs.map(function(d){
  const k = d[0], lbl = d[1], suf = d[2];
  const v = CARTOES[k];
  if (!v){
    // "fonte nao retornou dados" so vale quando e verdade. Quando o insumo
    // venceu, o painel diz isso -- sao causas opostas.
    const motivo = AUSENCIAS[k] || 'fonte não retornou dados';
    return '<div class="card"><div class="lbl">'+lbl+'</div>' +
      '<div class="na">indisponível</div>' +
      '<div class="dt">'+motivo+'</div></div>';
  }
  // A comparacao e com a observacao anterior DA PROPRIA SERIE, que nem sempre e
  // o pregao anterior: o CAPE e mensal. Por isso o rotulo diz "vs. anterior".
  return '<div class="card'+(v.vencido ? ' stale' : '')+'">' +
    '<div class="lbl">'+lbl+'</div>' +
    '<div class="val">'+num(v.valor, 2)+suf+deltaHtml(v)+'</div>' +
    '<div class="dt">em '+v.data+' &middot; vs. anterior</div>' +
    (v.vencido ? '<div class="stale-tag">sem atualização há '+v.idade_dias+' dias</div>' : '') +
    insumoHtml(v) +
    (aviso_cartao(k, v) ? '<div class="stale-tag">'+aviso_cartao(k, v)+'</div>' : '') +
    '</div>';
}).join('');

linha('c-spxpe','w-spxpe',[
  {label:'P/E trailing (convenção de índice)', data:DADOS.spx_pe, cor:c('--deep'), w:1.8},
  {label:'P/E trailing (point-in-time, 75d)', data:DADOS.spx_pe_pit, cor:c('--teal'), dash:[5,4]},
  {label:'P/E operating', data:DADOS.spx_pe_operating, cor:c('--gold'), w:1.2},
], {y:'vezes'});
linha('c-cape','w-cape',[{label:'CAPE', data:DADOS.spx_cape, cor:c('--navy2'), w:1.8}], {y:'vezes'});
linha('c-ey','w-ey',[{label:'Earnings yield', data:DADOS.spx_ey, cor:c('--teal'), w:1.8}], {y:'% a.a.'});
linha('c-pct','w-pct',[
  {label:'Percentil do P/E (0-100)', data:DADOS.spx_pct, cor:c('--deep'), w:1.8},
], {y:'percentil'});
linha('c-juros','w-juros',[
  {label:'Earnings yield (1/P/E)', data:DADOS.spx_ey, cor:c('--teal'), w:1.6},
  {label:'Rendimento do CAPE (1/CAPE)', data:DADOS.cape_yield, cor:c('--navy2'), w:1.8},
  {label:'TIPS 10a (juro real)', data:DADOS.tips10, cor:c('--bad'), w:1.6},
  {label:'Treasury 10a (nominal)', data:DADOS.ust10, cor:c('--gray'), w:1.2, dash:[5,4]},
], {y:'% a.a.'});
linha('c-premio','w-premio',[
  {label:'Earnings yield − TIPS 10a', data:DADOS.ey_menos_real, cor:c('--teal'), w:1.6},
  {label:'1/CAPE − TIPS 10a', data:DADOS.cape_yield_menos_real, cor:c('--navy2'), w:1.8},
], {y:'pontos percentuais'});
linha('c-ibov','w-ibov',[
  {label:'Ibovespa — P/L 12m da carteira atual', data:DADOS.ibov_pl, cor:c('--gold'), w:1.8},
], {y:'vezes (escala logarítmica)', log:true});
linha('c-ibovz','w-ibovz',[
  {label:'Ibovespa — z-score (sobre L/P, sinal invertido)', data:(DADOS.ibov_pl_z.length ? DADOS.ibov_pl_z : DADOS.ibov_z),
   cor:c('--gold'), w:1.8},
], {y:'desvios-padrão'});
linha('c-ibovold','w-ibovold',[
  {label:'Ibovespa — índice de valuation (base 100)', data:DADOS.ibov_val, cor:c('--gray'), w:1.4},
], {y:'base 100'});
linha('c-cmp','w-cmp',[
  {label:'S&P 500 — percentil do P/E', data:DADOS.spx_pct, cor:c('--deep'), w:1.8},
  {label:'Ibovespa — percentil do P/L', data:(DADOS.ibov_pl_pct.length ? DADOS.ibov_pl_pct : DADOS.ibov_pct),
   cor:c('--gold'), w:1.8},
], {y:'percentil (0-100)'});

const PL = STATUS.pl_ibov || {};
if (typeof PL.pl === 'number' && isFinite(PL.pl)){
  document.getElementById('pl-b3').innerHTML =
    'Pelo numerador da própria B3 (índice x redutor da carteira de ' + esc(PL.data_carteira||'?') +
    '): <b>P/L ' + num(PL.pl, 2) + 'x</b> em ' + esc(PL.data) + ', com ' + num(PL.cobertura_pct, 1) +
    '% do peso coberto' +
    (typeof PL.checagem_numerador_pct === 'number'
      ? '; soma(quantidade x preço) pelos preços do yfinance difere ' +
        num(PL.checagem_numerador_pct, 2) + '% desse valor' : '') + '.';
}
const PLEMP = __PLEMP__;
const tpe = document.querySelector('#t-plemp tbody');
if (PLEMP.length){
  PLEMP.forEach(function(r){
    const f = v => (v === null ? '-' : num(v, 2));
    const tr = document.createElement('tr');
    tr.innerHTML = '<td><b>'+esc(r[0])+'</b></td><td class="num">'+num(r[1], 3)+'</td>' +
      '<td class="num">'+(r[2]===null?'-':num(r[2]*100, 1)+'%')+'</td>' +
      '<td class="num">'+f(r[3])+'</td><td class="num">'+(r[4]===null?'-':num(r[4], 1)+'x')+'</td>' +
      '<td style="font-size:12px;color:var(--gray)">'+esc(r[5])+'</td>';
    tpe.appendChild(tr);
  });
} else {
  tpe.innerHTML = '<tr><td colspan="6" class="empty">P/L por companhia indisponível nesta execução ' +
    '(ver estágio pl_ibov_nivel no diagnóstico).</td></tr>';
}

const tb = document.querySelector('#t-status tbody');
(STATUS.estagios||[]).forEach(function(e){
  const tr = document.createElement('tr');
  tr.innerHTML =
    '<td><code>'+e.nome+'</code></td>' +
    // Tres estados: "degradado" = fonte fora, numero vindo de cache de coleta
    // real anterior, dentro do teto de validade. Ver tools/digest.py.
    '<td><span class="pill '+(!e.ok?'fail':(e.degradado?'warn':'ok'))+'">'+
      (!e.ok?'falhou':(e.degradado?'degradado':'ok'))+'</span></td>' +
    '<td class="num">'+(e.obs||0)+'</td>' +
    '<td>'+((e.inicio||e.fim) ? esc((e.inicio||'?')+' -> '+(e.fim||'?')) : '-')+'</td>' +
    '<td style="font-size:12px;color:var(--gray)">'+esc(e.detalhe)+'</td>';
  tb.appendChild(tr);
});
const th = document.querySelector('#t-hist tbody');
const HL = STATUS.historico_longo || {};
const rotHL = {pe:'S&P 500 — P/E trailing (GAAP)', cape:'S&P 500 — CAPE',
               premio_cape:'1/CAPE − TIPS 10a, pp (aqui, percentil BAIXO = ações caras)'};
const linhasHL = ['pe','cape','premio_cape'].filter(function(k){ return HL[k]; });
if (linhasHL.length){
  linhasHL.forEach(function(k){
    const h = HL[k];
    const tr = document.createElement('tr');
    tr.innerHTML = '<td>'+rotHL[k]+'</td>' +
      '<td class="num"><b>'+num(h.atual, 2)+'</b></td>' +
      '<td class="num"><b>'+num(h.percentil, 1)+'</b></td>' +
      '<td class="num">'+num(h.mediana, 2)+'</td>' +
      '<td class="num">'+num(h.p10, 1)+' a '+num(h.p90, 1)+'</td>' +
      '<td class="num">'+num(h.maximo, 2)+' ('+mesBR(h.data_maximo)+')</td>' +
      '<td style="font-size:12px;color:var(--gray)">'+mesBR(h.inicio)+' a '+mesBR(h.fim)+
        ', '+h.n+' obs.; '+h.acima_do_atual+' acima do atual</td>';
    th.appendChild(tr);
  });
} else {
  th.innerHTML = '<tr><td colspan="7" class="empty">História longa indisponível nesta execução ' +
    '(ver estágio historia_longa_shiller no diagnóstico).</td></tr>';
}

const tv = document.querySelector('#t-vig tbody');
const vigs = STATUS.vigencias || [];
if (vigs.length){
  vigs.forEach(function(v){
    const tr = document.createElement('tr');
    tr.innerHTML =
      '<td><code>'+v.fonte+'</code></td>' +
      '<td>'+esc(v.ultima_observacao||'-')+'</td>' +
      '<td>'+esc(v.vigente_ate||'-')+'</td>' +
      '<td class="num">'+(v.defasagem_dias!=null ? Math.max(0, v.defasagem_dias) : '-')+'</td>' +
      '<td><span class="pill '+(v.vencida?'fail':'ok')+'">' +
        (v.vencida?'vencida':'vigente')+'</span></td>';
    tv.appendChild(tr);
  });
} else {
  tv.innerHTML = '<tr><td colspan="5" class="empty">' +
    'Nenhuma fonte com teto de validade aplicável nesta execução.</td></tr>';
}

if ((STATUS.avisos||[]).length){
  document.getElementById('avisos').innerHTML =
    STATUS.avisos.map(function(a){ return '<div class="alert">'+esc(a)+'</div>'; }).join('');
}

const tc = document.querySelector('#t-comp tbody');
if (COMPOSICAO.length){
  COMPOSICAO.forEach(function(r){
    const tr = document.createElement('tr');
    tr.innerHTML = '<td><b>'+esc(r[0])+'</b></td><td>'+esc(r[1])+'</td><td>'+esc(r[2])+'</td>' +
                   '<td class="num">'+(typeof r[3]==='number' ? num(r[3], 3) : r[3])+'</td>';
    tc.appendChild(tr);
  });
} else {
  tc.innerHTML = '<tr><td colspan="4" class="empty">Composição não obtida nesta execução.</td></tr>';
}
</script>
</body></html>
"""

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(main())

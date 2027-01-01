"""Parametros centrais do pipeline.

Nenhum valor de mercado e definido aqui. Apenas datas de corte, URLs de fontes
publicas e convencoes de calculo que estao documentadas em METODOLOGIA.md.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
DOCS = ROOT / "docs"

# Inicio da janela de analise solicitada.
START_DATE = "2010-01-01"

# --- Enderecos publicados ---------------------------------------------------
# O GitHub Pages serve APENAS a pasta /docs. Um link relativo para
# ../data/processed a partir do dashboard publicado quebra, porque data/ nao
# esta dentro da raiz servida. Os CSVs sao linkados pelo endereco raw do
# repositorio, e o dashboard, pelo endereco do Pages. Os dois entram tambem no
# e-mail diario.
REPO_URL = "https://github.com/jmagomez/ibov-spx-pe-dashboard"
RAW_BASE = f"{REPO_URL}/raw/main/data/processed"
DASHBOARD_URL = "https://jmagomez.github.io/ibov-spx-pe-dashboard/"

# --- Fontes -----------------------------------------------------------------
# Precos diarios dos indices (CSV livre, sem chave).
STOOQ_TEMPLATE = "https://stooq.com/q/d/l/?s={symbol}&i=d"
SYMBOL_SPX = "^spx"   # S&P 500
SYMBOL_IBOV = "^bvp"  # Ibovespa

# S&P Dow Jones Indices - "S&P 500 Earnings and Estimate Report".
# Contem EPS trimestral as-reported e operating do indice, serie longa.
SPDJI_EPS_XLSX = (
    "https://www.spglobal.com/spdji/en/documents/additional-material/sp-500-eps-est.xlsx"
)

# Robert Shiller (Yale) - planilha ie_data, base do CAPE e fonte alternativa de
# LPA 12m do S&P 500.
#
# ATENCAO, e a causa de um defeito que ficou dois anos no ar: o endereco
# ".../downloads/ie_data.xls", sem o segmento de pasta, continua respondendo 200
# e continua entregando um XLS -- so que CONGELADO em 2024. Foi por isso que a
# serie de lucro do S&P parou em 06/2024 e o CAPE em 09/2024, com todas as
# fontes marcadas "ok" no diagnostico: o arquivo veio, e estava velho.
#
# O endereco vigente, o que o shillerdata.com de fato linka, tem um segmento de
# pasta a mais. O parametro ?ver= e cache-buster do CDN e muda a cada publicacao;
# a URL sem ele serve o mesmo arquivo, entao ela vem primeiro e a versionada
# fica como reserva.
#
# Manter o endereco antigo na lista tem um custo que precisa ser neutralizado:
# se ele voltar a responder antes dos outros, o pipeline volta a 2024 sem avisar.
# Por isso a escolha NAO e "o primeiro que responder", e sim "o que trouxer a
# observacao mais recente" -- ver src/sources/shiller.py, escolher_espelho().
# ATUALIZACAO DE 2026-12-21: fixar o UUID reproduziu o defeito de 2024 um nivel
# acima. O UUID abaixo (70fec4f5...) e o do upload de 02/09/2026; em 21/12/2026 a
# pagina ja servia o de 04/12/2026 (0d0587e6...). Foram 106 execucoes diarias
# seguidas, todas "ok", lendo a copia de setembro -- coluna E parada em
# 2026-06-01, a dez dias de vencer o teto de validade e esvaziar o P/E do S&P.
# O endereco e cache do CDN de um construtor de site: NENHUM e estavel. O que e
# estavel e a PAGINA. Por isso o pipeline agora resolve o href na pagina
# (shiller.resolver_no_site) e so cai para a lista fixa abaixo se a pagina
# falhar -- e, nesse caso, o painel avisa que leu de endereco fixo.
SHILLER_PAGINA = "https://shillerdata.com/"

SHILLER_XLS_URLS = (
    "https://img1.wsimg.com/blobby/go/e5e77e0b-59d1-44d9-ab25-4763ac982e53/"
    "downloads/70fec4f5-727f-4e53-b5f1-179af109c5fa/ie_data.xls",
    "https://img1.wsimg.com/blobby/go/e5e77e0b-59d1-44d9-ab25-4763ac982e53/"
    "downloads/70fec4f5-727f-4e53-b5f1-179af109c5fa/ie_data.xls?ver=1788371540009",
    "https://img1.wsimg.com/blobby/go/e5e77e0b-59d1-44d9-ab25-4763ac982e53/"
    "downloads/ie_data.xls",
)
# Compatibilidade com quem importava o nome antigo.
SHILLER_XLS = SHILLER_XLS_URLS[0]

# B3 - composicao vigente do Ibovespa (endpoint do portal de indices).
B3_INDEX_PORTFOLIO = (
    "https://sistemaswebb3-listados.b3.com.br/indexProxy/indexCall/GetPortfolioDay/"
)

# B3 - fechamento diario oficial do indice, um ano por chamada. Nao documentado.
B3_INDEX_CLOSE = (
    "https://sistemaswebb3-listados.b3.com.br/indexStatisticsProxy/IndexCall/GetPortfolioDay/"
)

# B3 - cadastro de companhias listadas. E a ponte entre o codigo de negociacao
# (unico identificador que a carteira do indice traz) e o CNPJ (unico
# identificador que a CVM aceita). Sem ela a conciliacao volta a depender de
# razao social, que casou 47,9% do peso do indice.
B3_LISTED_COMPANIES = (
    "https://sistemaswebb3-listados.b3.com.br/listedCompaniesProxy/CompanyCall/"
    "GetInitialCompanies/"
)

# CVM - dados abertos de companhias abertas.
CVM_DFP_BASE = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS/"
CVM_ITR_BASE = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/ITR/DADOS/"

# --- Convencoes de calculo --------------------------------------------------
# Defasagem entre o fim do trimestre e a data a partir da qual o lucro daquele
# trimestre passa a compor o LPA 12m usado no denominador.
#
#   0  = convencao de indice (S&P DJI/Bloomberg): o trimestre entra na serie
#        datado do proprio fim de trimestre. Comparavel a dados de mercado,
#        mas NAO e point-in-time: no dia 30/06 ninguem conhecia o lucro do 2T.
#   >0 = modo point-in-time. 75 dias cobrem o prazo do ITR (45 dias) com folga
#        e o ciclo trimestral de reporte dos EUA.
#
# CORRECAO de 26/09/2026: este comentario dizia que 75 dias cobriam tambem o
# prazo da DFP "com folga". Nao cobrem: a DFP tem prazo de TRES meses apos o fim
# do exercicio (31/03 para quem fecha em dezembro), e 31/12 + 75 dias = 16/03.
# Para o Ibovespa, observacoes de dezembro (exercicio anual e 4T derivado)
# passam a usar REPORTING_LAG_DAYS_PIT_DEZEMBRO.
#
# O pipeline gera as DUAS series. A convencao de indice e a exibida por padrao
# no dashboard, por ser a comparavel ao que o mercado publica; a point-in-time
# aparece como sobreposicao, e a diferenca entre elas e o proprio objeto de uma
# das analises criticas.
REPORTING_LAG_DAYS_INDEX = 0
REPORTING_LAG_DAYS_PIT = 75
# 31/12 + 92 dias = 02/04: cobre o prazo de 31/03 da DFP. So o Ibovespa usa;
# o LPA do S&P vem mensal, ja com o ciclo de reporte americano embutido.
REPORTING_LAG_DAYS_PIT_DEZEMBRO = 92

# Primeiro ano de ITR coletado. ATE 26/09/2026 o pipeline buscava so os
# ultimos cinco anos, e a documentacao dizia que o portal da CVM "mantem apenas
# os ultimos cinco anos". Nao mantem: o diretorio ITR/DADOS tem arquivos de
# 2011 em diante (conferido em 26/09/2026). O corte artificial deixava o trecho
# 2011-2021 da serie do Ibovespa com lucro ANUAL, defasado em ate 15 meses --
# em 2021 o P/L saia com o lucro de 2020 (pandemia) e chegava ao dobro do que o
# mercado media. Ver ESTADO.md.
ITR_INICIO = 2011

# Numero minimo de trimestres necessarios para formar um LPA 12m.
TTM_QUARTERS = 4

# Janela para z-score e percentil historico (dias uteis). 2520 ~ 10 anos.
STAT_WINDOW = 2520

# --- Validade da ultima observacao de cada fonte ----------------------------
# O ffill de uma serie-degrau estende o ultimo valor para sempre. Sem um teto,
# uma fonte que para de ser atualizada continua alimentando o dashboard com um
# denominador vencido -- e o grafico nao muda de aparencia. Os limites abaixo
# definem por quanto tempo a ultima observacao de cada fonte ainda tem lastro.
#
# EPS trimestral: 92 dias de trimestre + 45 dias de prazo de divulgacao + folga.
MAX_STALE_DAYS_EPS_TRIMESTRAL = 180
# EPS mensal (planilha Shiller). Era 120 dias, e 120 dias esvaziariam o P/E do
# S&P a partir de 29/09/2026 sem que nada estivesse errado: a coluna E da
# planilha e LPA de 12 meses interpolado a partir do lucro TRIMESTRAL, e o
# ultimo trimestre fechado (2T26, datado 06/2026) so e sucedido quando o 3T26
# for compilado pela S&P e incorporado por Shiller -- em geral dezembro. O LPA
# de junho e, ate la, o LPA de 12 meses mais recente que existe, e nao um dado
# vencido. 210 dias = fim do trimestre seguinte + ~120 dias de compilacao.
MAX_STALE_DAYS_EPS_MENSAL = 210
# CAPE: mensal, mesma tolerancia.
MAX_STALE_DAYS_CAPE = 120
# Lucro anual (DFP): exercicio + 3 meses de prazo regulatorio + folga de um ano,
# porque a serie anual e degrau por construcao e vale ate o exercicio seguinte.
MAX_STALE_DAYS_LUCRO_ANUAL = 550
MAX_STALE_DAYS_LUCRO_TRIMESTRAL = 200
# Juros diarios do FRED: a serie so tem buraco em feriado. Dez dias corridos
# cobrem feriado prolongado; mais que isso e fonte parada.
MAX_STALE_DAYS_JUROS = 10

# --- Cache dos juros (FRED / Tesouro) ---------------------------------------
# Observacoes REAIS de coletas anteriores, por serie, com a fonte e a data da
# coleta. Existe por causa de 02 e 03/12/2026: o FRED deu ReadTimeout (como em
# toda execucao desde novembro), o Tesouro respondeu HTTP 404 para os 17 anos
# pedidos, e o estagio inteiro caiu -- levando junto o premio do lucro sobre o
# juro real (spx_ey_real, spx_cape_real), que depende so do TIPS. Em 04/12 o
# mesmo endereco do Tesouro voltou a responder. Uma queda de dois dias na fonte
# nao deveria apagar uma serie diaria cujo teto de validade e de dez.
#
# O cache NAO estende a validade: a serie servida dele passa pelo mesmo
# MAX_STALE_DAYS_JUROS, entao, se a fonte ficar fora mais de dez dias corridos,
# o trecho final some do painel do mesmo jeito. O que ele evita e perder o que
# ja foi observado. Mesmo padrao do cache da CVM (CVM_CACHE).
JUROS_CACHE = PROCESSED / "juros_cache.csv"
JUROS_CACHE_META = PROCESSED / "juros_cache_meta.json"
# Com cache, a coleta pede so a janela recente: 1 ou 2 CSVs anuais do Tesouro em
# vez de 17 por serie (0,3 s medido no runner em 06/12/2026). Encurtar o pedido
# NAO resolveu o FRED: ele deu ReadTimeout tambem com a janela de 45 dias -- ver
# o disjuntor em src/sources/juros.py. 45 dias cobrem revisao
# de observacao recente e a virada de ano; revisao mais antiga que isso nao e
# capturada -- o FRED e o Tesouro nao revisam essas series na pratica, e o
# `tools/diagnostico.py` permite conferir.
JUROS_JANELA_INCREMENTAL_DIAS = 45

# --- Cache do cadastro de listadas da B3 ------------------------------------
# A ponte codigo de negociacao -> CNPJ/codigo CVM e o unico ponto em que o
# universo da B3 e o da CVM se tocam. Sem ela a conciliacao cai para razao
# social, que casa menos.
#
# Em 18/12/2026 o endpoint de listadas deu ReadTimeout nas tres tentativas. A
# conciliacao caiu de 76/76 para 31/76 -- 43,3% do peso do indice --, abaixo do
# minimo de 80%, e a trava suprimiu a serie inteira do Ibovespa naquele dia.
# Nos vinte pregoes anteriores a cobertura tinha sido 100%. Uma queda de um dia
# em UM endpoint nao deveria apagar o lado do painel que da nome ao projeto.
#
# O cache guarda a ultima coleta real e e servido quando a fonte nao responde,
# com o estagio marcado como DEGRADADO (nem ok, nem falhou).
#
# Por que um teto tao largo: esta tabela e quase estatica -- CNPJ de companhia
# listada muda raramente, e codigo CVM praticamente nunca. O risco de servir
# cache nao e numero errado, e sim nao conhecer um ticker que ENTROU no indice
# depois da ultima coleta; e esse risco ja tem guarda propria, porque um ticker
# desconhecido derruba a cobertura por peso e a trava de 80% age. Noventa dias
# cobrem com folga qualquer indisponibilidade plausivel desse endpoint.
CADASTRO_B3_CACHE = PROCESSED / "cadastro_b3_cache.csv"
CADASTRO_B3_CACHE_META = PROCESSED / "cadastro_b3_cache_meta.json"
MAX_STALE_DAYS_CADASTRO = 90

# --- Cache da carteira do Ibovespa ------------------------------------------
# Em 01/01/2027 o endpoint da carteira respondeu HTTP 403 nas tres tentativas.
# Era a unica fonte do lado brasileiro sem cache, e o painel perdeu o P/L e o
# indice de valuation inteiros por causa dela, com lucro e cadastro em maos.
#
# A carteira so troca de composicao na primeira segunda-feira de janeiro, maio e
# setembro. O cache vale dentro da mesma vigencia (composicao_cache.inicio_da_vigencia) e por
# no maximo MAX_STALE_DAYS_COMPOSICAO dias, porque evento corporativo muda a
# quantidade teorica e o redutor no meio do caminho.
COMPOSICAO_CACHE = PROCESSED / "ibov_composicao.csv"
COMPOSICAO_CACHE_META = PROCESSED / "ibov_composicao_meta.json"
MAX_STALE_DAYS_COMPOSICAO = 30

# --- Faixa de plausibilidade do CAPE ---------------------------------------
# O CAPE do S&P 500 oscilou entre ~5 (1920, 1982) e ~44 (2000) em toda a serie
# de Shiller. Uma leitura fora de [3, 100] nao e um CAPE: e coluna errada.
# A planilha traz, lado a lado, "CAPE", "TR CAPE" e "Excess CAPE Yield" -- e a
# ultima, sendo um rendimento (~0,02), passa despercebida se a selecao de
# coluna for por substring. A verificacao abaixo existe por causa disso.
CAPE_MIN_PLAUSIVEL = 3.0
CAPE_MAX_PLAUSIVEL = 100.0

# --- Espelhos e alternativas ------------------------------------------------
# O host da CVM recusou conexao a partir do runner do GitHub Actions em todas as
# execucoes ate 08/08/2026. Manter o esquema http como alternativa custa nada e
# distingue bloqueio de TLS de bloqueio de rota.
CVM_DFP_BASES = (
    "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS/",
    "http://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS/",
)
CVM_ITR_BASES = (
    "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/ITR/DADOS/",
    "http://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/ITR/DADOS/",
)

# Cache de lucros ja coletados da CVM. NAO e dado sintetico: e o proprio
# resultado de uma coleta bem-sucedida, com a data em que foi obtido gravada
# junto. Quando a CVM nao responde, o pipeline usa o cache e ANUNCIA que usou,
# com a idade em dias. Se o cache nao existir, a serie do IBOV fica vazia.
CVM_CACHE = PROCESSED / "lucros_cvm.csv"
CVM_CACHE_META = PROCESSED / "lucros_cvm_meta.json"

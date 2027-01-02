# CLAUDE.md — guia operacional do repositório

Pipeline diário que publica o P/L do **S&P 500** e do **Ibovespa** desde 2010, a
partir de fonte primária e gratuita. Este arquivo cobre o que quebra se alguém
mexer sem saber. O que ele deliberadamente não repete:

| onde | o que está lá |
|---|---|
| `README.md` | o produto, o público e a restrição que define o projeto |
| `METODOLOGIA.md` | como cada número é construído, conta a conta |
| `LIMITACOES.md` | o que o dado não permite afirmar |
| `ESTADO.md` | o que está feito, o que falta, e por quê |
| `REFERENCIAS.md` | as fontes, com endereço |

## A restrição que governa tudo

Para o S&P 500 existe LPA do índice publicado pela própria administradora
(S&P DJI), então o P/L em nível é preço sobre LPA 12m e vale como número de
mercado. Para o Ibovespa não existe equivalente gratuito, e o painel constrói o
múltiplo agregando lucro companhia a companhia (CVM) contra a carteira vigente
(B3), ponderado pela quantidade teórica.

São duas construções diferentes, com propriedades diferentes. Qualquer mudança
que as trate como a mesma coisa — um gráfico só, um eixo só, uma frase que
compare os níveis sem ressalva — rompe a premissa do repositório. `README.md`
explica por quê.

## Fluxo (uma linha por etapa)

`update.yml` → `pytest` → `python -m src.build` (coleta por estágios
independentes; grava `data/processed/*.csv`, `status.json` e os caches da CVM e
dos juros) →
`tools/reparar_validade.py` (aplica o teto de validade ao que já está em disco)
→ `python -m src.render` (gera `docs/index.html` lendo só o que existe) →
`tools/digest.py` (resumo do dia, compara com `digest_estado.json`) →
`tools/summary.py` → commit de `data/processed` e `docs` → e-mail →
`tools/gate.py`.

Fontes, uma por módulo em `src/sources/`: `spdji` (LPA do S&P), `shiller`
(CAPE e LPA mensal), `prices` (Stooq), `cvm` (DFP e ITR), `b3` (carteira e
cadastro), `ativos`, `juros` (FRED). Cálculo puro em `src/metrics.py`,
conciliação em `src/reconcile.py`, P/L em nível em `src/ibov_nivel.py`. A safra
do insumo de cada número publicado (qual lucro está no denominador, de quando
e se veio de fonte substituta) sai de `src/safra.py`, lido pelo painel **e**
pelo e-mail — o mapa cartão → fonte mora num lugar só, de propósito.

## Invariantes (não negociáveis)

1. **Falha parcial é estado legítimo; falha total, não.** Um estágio que cai
   não derruba os demais: ele é registrado em `status.json` e aparece no painel
   de diagnóstico. `tools/gate.py` só reprova a execução quando **nenhuma**
   fonte respondeu — aí o silêncio enganaria. Estágio tem **três** estados:
   `ok`, `degradado` (`ok=True, degradado=True`: há número, mas não pelo caminho
   pretendido — cache de coleta real dentro do teto de validade, ou **fonte
   substituta**, como o LPA da planilha de Shiller quando a S&P DJI não
   responde) e falha. Quem lê
   `status.json` (render, digest, summary) mostra os três; tratar `degradado`
   como `ok` esconde a falha, e como falha diz que o número sumiu.
2. **Nenhum número sem fonte.** `src/sources/http.py` levanta exceção quando a
   fonte não responde. Não há default, média, interpolação de lucro nem último
   valor conhecido travado. Gráfico vazio com a razão escrita é resultado
   aceitável. Cache (CVM, juros, cadastro da B3) é permitido sob duas condições, sem as quais
   ele vira "último valor travado": só guarda observação que veio da fonte
   (nunca o resultado de um `ffill`) e **não estende a validade** — a série
   servida dele passa pelo mesmo `MAX_STALE_DAYS_*`, e o uso é anunciado em
   `status.avisos` com a data da coleta.
   **Todo número publicado declara a safra do insumo que o sustenta.** Razão é
   preço sobre lucro: o numerador é diário, o denominador não. A data grande do
   cartão é a do preço; a linha de baixo, a do LPA, do CAPE ou do lucro da CVM,
   com a idade em dias e a marca de fonte substituta. Não há limiar novo aqui —
   `MAX_STALE_DAYS_*` segue sendo o único critério de *vencido*; inventar um
   segundo limiar seria inventar número. O que não se admite é o silêncio.
3. **Série com lastro insuficiente é suprimida, não publicada com ressalva.**
   `COBERTURA_MINIMA_IBOV = 0.80`, medida em **peso** da carteira e não em
   contagem de companhias, e verificada data a data. Uma companhia de 0,06% não
   pode ter o mesmo poder de veto de uma de 8,5%.
4. **Toda fonte tem teto de validade.** O `ffill` de uma série-degrau a
   estenderia para sempre; os `MAX_STALE_DAYS_*` em `src/config.py` cortam o
   trecho sem lastro. Cada teto tem, no comentário ao lado, o motivo do número.
5. **Cálculo em `src/metrics.py`, sem I/O e sem rede.** O `render` lê e formata.
6. **A conciliação B3↔CVM é por CNPJ.** Casar por razão social acertou 47,9% do
   peso do índice, e o portão de cobertura suprimiu a série — corretamente.
7. **Nenhum teste toca a rede**, e as fixtures vêm do que as fontes de fato
   devolvem (`tests/test_layout_real.py`).

## Comandos

```bash
pip install -r requirements.txt
pytest tests -q                    # mesmo gate do workflow
python -m src.build                # coleta (rede; demora, a CVM é o estágio longo)
python tools/reparar_validade.py   # idempotente
python -m src.render               # gera docs/index.html
python tools/digest.py             # resumo do dia
python tools/diagnostico.py        # ponto de entrada; roda juros e S&P DJI. Não corrige nada
python tools/diagnostico_juros.py  # onde Tesouro/FRED quebram, nos timeouts de produção
python tools/diagnostico_spdji.py  # rede x bloqueio de WAF x layout, na planilha da S&P DJI
```

`tools/diagnostico.py` existe para que a correção seguinte seja informada, e
não chutada. Rode-o antes de mexer num parser. Diagnóstico é descartável:
quando a pergunta dele vira código com teste, ele sai (foi o caso de
`diagnostico2.py` e `diagnostico3.py`, removidos em 12/2026; ficam no
histórico do git). Pergunta nova sobre uma fonte ganha um
`diagnostico_<fonte>.py` que só lê e imprime — não grava em `data/processed`,
onde viraria artefato órfão commitado a cada execução.

## Workflows

| arquivo | o que faz | quando roda | escreve no repo |
|---|---|---|---|
| `update.yml` | pipeline inteiro, commit e e-mail | `0 12 * * 2-6` (09h BRT, terça a sábado); push em `src/`, `tools/`, `requirements.txt` ou nele mesmo; manual | **sim** |

Terça a sábado, e não todo dia: cada execução fecha o pregão **anterior**.
Rodar na segunda produziria um segundo e-mail sobre a mesma sexta.

O `workflow_dispatch` aceita três entradas: `motivo`, `diagnostico` (roda
`tools/diagnostico.py`) e `enviar_email`, que é opt-in — testar o pipeline às
15h não deve disparar e-mail de fechamento.

O e-mail tem duas tentativas, com 60 s entre elas. Se as duas falham, a execução
fica vermelha **depois** de publicar os dados. Até 29/12/2026 a falha era
silenciosa, e o resumo se perdia: o estado já estava gravado, então a execução
seguinte não o reenviava.

O filtro de caminhos do gatilho `push` é o que evita laço: o job commita em
`data/processed` e `docs`, e nenhum dos dois está na lista.

## Armadilhas

- **O endereço congelado da planilha Shiller — duas vezes.** O endereço antigo
  continua respondendo 200 e continua entregando um XLS — parado em 2024. O
  defeito ficou dois anos no ar com todas as fontes marcadas "ok". Por isso a
  escolha em `src/sources/shiller.py:escolher_espelho()` é *o espelho com a
  observação mais recente*, e nunca *o primeiro que responder*. Não simplifique
  isso.
  **E não pare aí:** a correção de 2024 — fixar o endereço "vigente", com o UUID
  da pasta — reproduziu o mesmo defeito um nível acima. O arquivo é servido pelo
  CDN de um construtor de site (`img1.wsimg.com`), que guarda **uma cópia por
  upload**: cada publicação nova ganha um UUID novo e a anterior continua
  servindo a cópia antiga, para sempre. Medido em 21/12/2026: o UUID fixado
  (`70fec4f5…`) era o upload de 02/09/2026, a página já publicava o de
  04/12/2026 (`0d0587e6…`), e o painel tinha somado **106 execuções diárias
  consecutivas**, todas com os estágios `ok`, sobre a cópia de setembro — com a
  coluna E parada em 01/06/2026, a dez dias de vencer o teto de validade e
  esvaziar P/E, earnings yield, percentil e prêmio de juro real 10a de uma vez.
  Desde então o pipeline resolve o `href` na própria página
  (`shiller.resolver_no_site`, `SHILLER_PAGINA`) e só cai para a lista fixa se a
  página falhar — caso em que a origem vira `pin` no `status.json` e **aviso no
  painel**. Regra geral, para qualquer fonte servida assim: nenhum **endereço**
  é estável; o que é estável é a **página**. Fixar endereço é adiar o mesmo
  defeito, não corrigi-lo.
- **Juros: a reserva virou a fonte e ninguém viu.** O FRED dá ReadTimeout no
  runner em toda execução de 11/2026 a 23/12/2026 — e não é tamanho de pedido: em
  06/12/2026, com a janela de 45 dias, DNS, TCP e TLS ok e 63 s sem resposta
  HTTP. **Não era bloqueio de IP**, como este arquivo dizia: em 23/12 o
  `b3-derivatives-dashboard` leu o FRED do mesmo tipo de runner, com o cabeçalho
  padrão do `requests`. Aqui a chamada se apresentava como Chrome. **Causa medida**
  no run #150 (23/12/2026), mesma máquina e mesma URL: HTTP 200 em 3,2 s com
  a identificação da biblioteca e ReadTimeout em 30 s com o cabeçalho de navegador. Desde
  02/01/2027 **toda** fonte recebe `http.UA`, com o nome e o endereço do projeto, e
  `tests/test_identificacao.py` proíbe imitar navegador. Exceção fora do nosso código: o
  `yfinance` se conecta ao Yahoo com a identificação de navegador da própria biblioteca. O FRED sai
  um dia depois do Tesouro, mais um motivo para continuar como reserva. O estágio aparecia "ok" porque o Tesouro respondia, e cada execução
  queimava ~2 minutos esperando o FRED. Hoje o **Tesouro vem primeiro** (é a
  fonte primária; o FRED republica a mesma curva) e o FRED tem disjuntor por
  execução (`_FRED_FORA_NESTA_EXECUCAO`, rearmado por teste em `conftest.py`). Em 02-03/12/2026 o Tesouro
  devolveu HTTP 404 para todos os anos e o estágio caiu, levando `spx_ey_real` e
  `spx_cape_real`. Hoje: coleta **incremental** (`JUROS_JANELA_INCREMENTAL_DIAS`)
  quando há cache, cache por série em `data/processed/juros_cache.csv`, e cada
  série coletada **separadamente** — o TIPS é o insumo dos dois prêmios reais e
  não pode cair junto com o Treasury nominal. Não volte a coletar as duas num
  `dict comprehension`, não grave no cache a série já projetada em pregões
  (`step_to_daily` faz `ffill`) e não tire o `1/CAPE` de fora do estágio: ele
  não depende de juro.
- **Um endpoint fora do ar apagou a metade brasileira do painel.** Em 18/12/2026 o cadastro
  de listadas da B3 deu `ReadTimeout` nas três tentativas. Sem a ponte código → CNPJ a
  conciliação caiu para razão social, casou **31 de 76** ativos (43,3% do peso), e a trava de
  80% suprimiu a série inteira do Ibovespa — nos vinte pregões anteriores a cobertura tinha
  sido 100%. Hoje há cache (`CADASTRO_B3_CACHE`, teto `MAX_STALE_DAYS_CADASTRO`) e o estágio
  sai como **degradado**, não como falha. O teto é largo (90 dias) de propósito: essa tabela é
  quase estática, e o risco de servi-la velha não é número errado — é não conhecer um ticker
  que **entrou** no índice depois da última coleta, risco que a própria cobertura por peso já
  denuncia.
- **Dois `git push` na mesma janela: quem chega depois perde os dados.** O run #117
  (20/12/2026) coletou tudo, gerou os CSV e o painel, passou nos testes — e **falhou** no
  último passo, com `! [rejected] main -> main (fetch first)`, porque outra execução
  empurrou primeiro. O `concurrency: group: atualizacao` não fecha essa porta: ele serializa
  execuções **desta** workflow e não impede outro ator de empurrar na mesma ref. O passo de
  commit agora faz `git pull --rebase --autostash` e tenta de novo, até três vezes, e só então
  falha alto. Dado publicado não pode depender de quem chegou primeiro.
- **Passo pulado não escreve nada no log, e isso esconde a pergunta.** No mesmo run #117 o
  diagnóstico saiu `skipped` porque a entrada não veio como `sim` — e no log "não houve
  diagnóstico" ficou indistinguível de "o diagnóstico não achou nada". Duas correções: a
  entrada `diagnostico` virou `type: choice` (`nao`/`sim`), para que "Sim", "s" ou "true" não
  possam mais virar um pulo mudo, e há um passo que imprime `::notice::` dizendo qual valor
  chegou quando o diagnóstico é pulado num disparo manual.
- **"Indisponível" não é diagnóstico — e aqui o diagnóstico já saiu.** A S&P DJI é a fonte
  **primária** do LPA do S&P 500 e não responde desde 16/12/2026. O run #119 (21/12/2026,
  `diagnostico=sim`) mediu, do IP do runner, e o veredito é **bloqueio de borda, não defeito
  nosso**:

  | o que foi medido | resultado |
  |---|---|
  | DNS / TCP / TLS | `23.48.104.200`, `23.55.176.181` (Akamai), TCP ok, **TLSv1.3** — rede sã |
  | GET com os cabeçalhos da coleta | **HTTP 403**, 2.011 bytes, `content-type: text/html` |
  | GET com `Referer` da página pública + `Accept` de xlsx | **HTTP 403 idêntico**, mesmos 2.011 bytes |
  | corpo | `<title>Error | S&amp</title>`, CSS de `stagingciq.com` |
  | host legado `us.spindices.com` | **DNS não resolve mais** (`No address associated with hostname`) |
  | custo da substituta, hoje | LPA 12m até **01/06/2026 — 203 dias** |

  Ou seja: não é cabeçalho (os dois conjuntos levam o mesmo 403), não é layout (o que chega
  não é planilha nenhuma) e não há espelho legado para onde ir. É recusa por cliente/faixa de
  IP, e **insistir até passar não é engenharia, é evasão de WAF** — não se faz aqui. **Decisão
  tomada em 21/12/2026: a planilha de Shiller passa a ser a fonte do LPA do S&P 500, em
  definitivo** — não mais "substituta até resolver". O estágio continua saindo `degradado`,
  com aviso próprio, e cada cartão declara a safra do insumo; a tentativa diária contra a
  S&P DJI continua (custa 9 s) porque bloqueio de borda é reversível sem aviso.
  **Revisão de 22/12/2026 — o veredito "bloqueio de borda" não resiste a um controle.** O
  diagnóstico acima mediu o arquivo, mas não mediu um arquivo vizinho. Medido depois, de fora do
  runner: `sp-500-buyback.xlsx`, na **mesma pasta** (`additional-material/`), baixa normalmente
  como xlsx, e `sp-500-eps-est.xlsx` segue com 403 (inclusive via `/premium/`). A página pública
  do índice (`SPDJI_PAGINA_INDICE`), que lista os documentos "Additional Info", mostra brochure,
  scorecard GICS e buybacks — **nenhuma planilha de LPA**. Isso aponta para arquivo retirado ou
  movido, não para recusa da faixa de IP (a Akamai devolve a mesma página de erro para os dois
  casos, e foi isso que enganou o diagnóstico). Contexto, de fonte secundária: o autor da
  planilha, Howard Silverblatt, se aposentou em 31/01/2026. Não há prova de qual foi a causa; o
  que há é que o controle contradiz a hipótese anterior. `spdji.py` agora consulta a página
  quando o arquivo falha: se ela lista outro arquivo de LPA, usa-o; se não lista nenhum, o aviso
  diz "AUSENTE da pagina publica" (causa no início, porque `build.py` corta o aviso em 150
  caracteres); se lista o endereço antigo e ele é recusado, diz "bloqueio". Mesma regra do
  Shiller: o que é estável é a página, não o endereço. **A decisão de 21/12 não muda** — Shiller
  é a fonte do LPA —, mas deixa de ser "enquanto a S&P não volta" para "até que a S&P publique
  de novo, o que pode não acontecer".
  **Primeira execução com o código novo (22/12/2026, 23h44 UTC):** do runner, a **página** do
  índice também falhou — então o runner não enxerga nem a página que, de fora, abre normalmente.
  Logo as duas hipóteses coexistem e o runner não consegue separá-las: do runner, a faixa de IP
  é recusada em todo o domínio; de fora, o arquivo some do índice e só ele devolve 403. O aviso
  passou a dizer isso ("o runner nao enxerga o dominio") com o status HTTP da página. Não há
  como descobrir de dentro do runner se o arquivo existe; qualquer afirmação além disso seria
  palpite.
- **Antecedência de aviso é relativa ao teto da fonte, nunca absoluta.** O aviso prévio nasceu
  com 21 dias fixos, pensado na cadência mensal da Shiller — e a primeira execução em produção
  (21/12/2026, 02h27) mostrou o preço disso: saíram **quatro** avisos, e dois não informavam
  nada. `ust10` e `tips10` são fontes **diárias** com teto de 10 dias, então a vigência termina
  sempre ~10 dias à frente e `10 <= 21` vale **todo dia**, com a fonte perfeitamente em dia.
  Aviso que nasce ligado ensina a ignorar avisos — o mesmo mal que o silêncio, pela outra ponta.
  `_antecedencia_do_aviso(teto)` limita a antecedência a **um terço** do prazo de validade:
  21 dias para EPS (210) e CAPE (120), **3 dias** para os juros (10) — ou seja, fonte parada há
  7 dias, quando feriado prolongado nas duas praças cabe em 4 ou 5. Conferido contra o estado
  de 18/12: EPS e CAPE avisam, juros calam.
- **"Fonte não retornou dados" era a única explicação para cartão vazio — e será falsa a
  partir de 28/12/2026.** Quando o insumo vence, a fonte respondeu normalmente: o que sumiu foi
  o dado, por força do teto de validade. As duas causas pedem ações opostas (problema na origem
  × dado que envelheceu), e chamar a segunda de primeira manda procurar defeito onde não há.
  `safra.motivo_da_ausencia` devolve a frase certa — *"insumo vencido: LPA 12m de 01/06/2026,
  vigente até 28/12/2026. A fonte respondeu; o dado é que passou do teto de validade"* — e o
  cartão a exibe no lugar da mensagem genérica. Conferido simulando o estado de 29/12: os cinco
  cartões que dependem do LPA passam a explicar o próprio vazio.
- **Aceitar a Shiller tem uma consequência com data marcada.** A coluna E é LPA de 12 meses
  interpolado do trimestral, e o teto dela é `MAX_STALE_DAYS_EPS_MENSAL = 210` dias. Com o dado
  parado em **01/06/2026**, a vigência termina em **28/12/2026** — dez dias depois do pregão de
  18/12. Nessa data o P/E do S&P, o earnings yield, o percentil e o prêmio sobre o juro real
  somem **todos juntos**, a menos que Shiller publique o 3T26 antes. **Correção de
  21/12/2026:** o 3T26 já estava publicado — o arquivo fixado é que era de setembro (ver a
  armadilha do endereço congelado). A tentação, aqui, era subir o teto de 210 dias para o
  painel não esvaziar: o teto estava certo, o endereço é que estava errado, e subir o teto
  teria escondido um congelamento nosso atrás de uma folga de validade inventada. Por isso o
  `_registrar_vigencia` passou a avisar **antes** do vencimento
  (`AVISO_VENCIMENTO_DIAS = 21`, limitado a um terço do teto de cada fonte — ver a armadilha
  do aviso permanente), e não só depois: o aviso antigo explicava um gráfico que já tinha
  esvaziado; este dá tempo de agir. Vinte e um dias cobrem três semanas de publicação
  mensal — pelo menos duas execuções com o aviso à vista antes do esvaziamento.
- **O que chega pode não ser planilha, mesmo com HTTP 200.** `src/sources/spdji.py` agora
  confere a assinatura (`PK\x03\x04` ou OLE2) antes de entregar ao pandas, e diz
  "não são planilha; provável bloqueio de borda" com o tamanho e o início do corpo. Sem isso,
  o erro chega como *"Excel file format cannot be determined, you must specify an engine
  manually"*, que manda procurar defeito na leitura — foi literalmente o que o diagnóstico
  imprimiu na seção de abas. `tests/test_spdji_bloqueio.py` trava os dois lados.
- **Idade zero num número que tem lucro de seis meses atrás.** Em 18/12/2026 o
  cartão do P/E do S&P 500 mostrava `24,76` sob "Situação atual", data do pregão
  anterior e idade **0** — com LPA de **01/06/2026**, 200 dias, no denominador,
  porque a S&P DJI não respondia e a planilha de Shiller (coluna E, LPA 12m
  interpolado do trimestral) assumiu. Nada violava trava nenhuma: o teto é de
  210 dias, e o 2T26 era mesmo o último trimestre fechado. O defeito era de
  leitura. A idade da série de uma razão mede o numerador; quem quiser saber a
  idade do número precisa da safra do denominador (`src/safra.py`).
- **O CAPE do cartão é um ponto mensal, e a data grande do cartão não é a dele.** A planilha de
  Shiller traz um CAPE por mês, calculado sobre o **preço médio do mês** (ele próprio descreve
  assim o preço na página `shillerdata.com`), e `step_to_daily` repete esse ponto em todos os
  pregões do mês. Em dezembro/2026 o CAPE ficou em 38,33 nos 16 pregões de 01 a 22/12 enquanto o
  S&P 500 foi de 6.893 a 7.406 (7,4% de amplitude); o e-mail mostrava "em 22/12/2026" e variação
  0,00, o que lê como CAPE de hoje. O número não está errado — é de outro preço. O rótulo do
  insumo (`safra.ROTULO_INSUMO`) agora diz "CAPE mensal da Shiller (preco medio do mes)". Não
  reescalar o CAPE pelo preço do dia sem decisão explícita: seria uma estimativa derivada, e o
  repositório publica só o que a fonte trouxe. Se a decisão for reescalar, o denominador é
  `preco_shiller_do_mes / cape_do_mes` (já está em `fetch_tabela`), constante dentro do mês.
- **Conferência de 22/12/2026: o LPA substituto não está mais velho do que a primária estaria.**
  Medido de fora do runner: a página da Shiller publica o mesmo upload que o pipeline lê (UUID
  `0d0587e6…`), então não há planilha mais nova; a S&P DJI segue recusando (também de fora do
  runner) e a página pública do índice não expõe link para a planilha de LPA. O 3T26 é o último
  trimestre fechado nas duas. Contra a FactSet (*Earnings Insight* de 18/12/2026, P/E trailing
  22,6 no fechamento de 7.196,60), o painel dá 24,35 no mesmo fechamento: a diferença é de
  **base de lucro** (LPA de 295,52 aqui contra ~318,4 implícito lá; o painel usa GAAP), não de
  trimestre. Os "112 dias" do cartão contam a partir do 1º dia do mês do 3T26 (01/09), então
  superestimam em 29 dias a idade desde o fim do trimestre.
- **A barra do dia em curso entrava como fechamento.** `yfinance` devolve, durante o pregão, a
  barra de hoje com o último preço negociado, e `fetch_index_close` a aceitava como qualquer outra.
  Em 22/12/2026 as execuções disparadas por push entre 15h e 19h UTC gravaram **7.302, 7.309, 7.310,
  7.306 e 7.312** como o "fechamento" do S&P 500 em `spx.csv` — um número diferente a cada
  execução, porque o pregão estava aberto. **E não era só push** (uma versão anterior deste item
  dizia que o agendado nunca foi atingido; era falso). O cron é 12h UTC, mas o GitHub o dispara com
  horas de atraso, já com o pregão aberto. Medido no histórico do git contra o fechamento final: de
  22/09 a 22/12/2026, **40 pregões do S&P 500 e 42 do Ibovespa** foram publicados com preço
  provisório (desvio médio de 0,17% e 0,34%; máximo de 0,65% em 30/09 e 1,57% em 02/10). A execução
  seguinte corrigia a série, mas painel e e-mail do dia saíram com o número provisório. `prices.somente_consolidado` descarta toda barra cuja data ainda não passou no
  fuso da bolsa (`FUSO_DA_PRACA`). O critério é a data, não o horário de fechamento: o
  fechamento de D só entra a partir da meia-noite local de D+1, que é o contrato do projeto
  ("cada execução fecha o pregão anterior"). Consequência a saber: uma execução manual às
  19h de Nova York ainda mostra o pregão **anterior**.
- **Provedor atrasado não é provedor que falhou.** Em 23/12/2026, às 12h UTC, o histórico longo do
  Yahoo veio sem o fechamento de 22/12 e o painel ficou um pregão atrás com o estágio `ok`.
  `prices.completar_ponta` busca só os dias que faltam (a fonte oficial — B3 para o
  Ibovespa, FRED para o S&P —, depois yfinance 5d, último negócio do Yahoo e stooq) e só aceita a barra se a fonte concordar
  em dois pregões em comum. O `detalhe` diz quem completou ou por que cada fonte não completou. O
  último negócio de um pregão já encerrado **serve** de fechamento: em 22/12 o Yahoo dava
  165.944,875 para o Ibovespa e a B3 publicou 165.944,87. (A primeira redação deste item dizia o
  contrário, porque os fechamentos recentes da série eram inteiros.) No runner, o stooq não
  responde; o FRED não respondia (ver o item dos juros). As versões 1.5.2 e 1.9.0 do yfinance tratam igual a barra nula: não foi o bump.
- **Cache da CVM servido como `ok` limpo.** O estágio `lucros_cvm` montava o
  aviso de cache e mesmo assim não marcava `degradado` — o painel mostrava
  pastilha verde para número vindo de coleta antiga. Corrigido junto com o item
  acima; os três estados só valem se forem escritos.
- **"O último ano que deu certo" não é "o ano corrente".** O fallback do Tesouro
  checava `partes[-1]`, que é o último CSV que respondeu — pode ser 2019. A
  checagem certa é se o ano corrente veio (`_via_treasury`).
- **Erro agregado precisa da causa, não da URL.** `SourceUnavailable` carrega
  `causa` e `http_status` (`.resumo()` → "HTTPError 404"). Cortar a mensagem em N
  caracteres deixava só a URL, e o diagnóstico de 02/12 exigiu abrir o log do
  Actions. Use `juros.resumir_erros` ou `.resumo()` ao agregar.
- **`secrets` não existe em `if:` de step, só `env`.** Sem a ponte
  `env: MAIL_USERNAME`, a condição do passo de e-mail seria sempre falsa e o
  envio nunca aconteceria, em silêncio.
- **Quantidade de ações vem em unidades ou em milhares, conforme a companhia.**
  O Itaú informa 5.617.743 ON — são milhares. A detecção está em
  `src/ibov_nivel.py` e tem teste nomeado.
- **Lucro da controladora e lucro consolidado são contas distintas.** Banco do
  Brasil, DFP 2025: 16,8 bi consolidado contra 13,7 bi da controladora. A
  subconta zerada ou ausente fica com a conta mãe (Klabin, BB Seguridade).
- **A CVM zera código à esquerda e o mapa de pesos não.** Há teste de regressão.
- **PETR3 e PETR4 são a mesma companhia**: o peso dela é a soma dos dois papéis.
- **Crescimento sobre lucro negativo não tem leitura.** A função devolve `NaN`,
  e não −300%.
- O cadastro da B3 é paginado e chega a 2.500 companhias. O teto antigo de 20
  páginas parava em 2.000, e o laço precisa parar no total que a B3 informa.

## Convenções

- Português; comentário e identificador sem acento, texto de tela com acento.
- Constante de regra de negócio em maiúscula, no topo do módulo, com o
  comentário do porquê daquele número.
- Mudança entra por pull request com CI verde — e desde 21/12/2026 existe CI para ficar
  verde: `ci.yml` roda `pytest tests -q` em `push` na `main` e em **todo pull request**
  (ignorando `data/` e `docs/`). Até então a promessa não tinha quem a cumprisse: os testes
  rodavam só dentro do pipeline diário, ou seja, na manhã **seguinte** ao merge — os PRs #9 a
  #13 entraram com o campo de checks vazio, verificados apenas na execução local. `ruff` fica
  de fora de propósito: o repositório não tem configuração de ruff e as regras padrão acusam
  dezenas de avisos pré-existentes; gate que nasce vermelho é gate que se aprende a ignorar.
- `data/processed/` é saída do pipeline: não editar à mão.

## Convenções comuns a todos os pipelines

@CONVENCOES-COMUNS.md

Esse arquivo é uma cópia sincronizada de
https://github.com/jmagomez/convencoes-claude. Não edite a cópia daqui: a
próxima sincronização a sobrescreve sem avisar. Mude a fonte, e o workflow
"Sincronizar convenções" traz a mudança de volta.

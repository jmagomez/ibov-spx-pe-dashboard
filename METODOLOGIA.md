# Metodologia

## 1. Definição da métrica

O múltiplo preço/lucro de um índice é, por construção:

```
P/E_índice = Σ(preço_i × quantidade_i) / Σ(LPA_i × quantidade_i)
```

isto é, a capitalização agregada dos componentes dividida pelo lucro agregado dos mesmos
componentes, com os mesmos pesos. É um múltiplo **ponderado por capitalização**, não a média
dos P/E individuais. A distinção não é acadêmica: a média simples dos P/E de 500 empresas é
dominada por casos de lucro próximo de zero, que produzem P/E arbitrariamente grandes, e não
descreve o índice. A S&P Dow Jones Indices usa a forma agregada acima. Nem todo agregador faz
o mesmo: o Investidor10, conferido em 26/09/2026, publica para o Ibovespa uma média ponderada de
P/L individuais — e a diferença entre as duas construções aparece na comparação (`ESTADO.md`).

## 2. S&P 500 — P/E em nível

**Numerador.** Fechamento diário do índice.

**Denominador.** LPA do índice acumulado em 12 meses. A fonte primária é a planilha *S&P 500
Earnings and Estimate Report*, publicada pela S&P Dow Jones Indices — a própria administradora
do índice —, com soma móvel de quatro trimestres **consecutivos do calendário**. **Trimestre
faltante não é preenchido**: a janela exige as quatro observações, e o resultado é `NaN` caso
contrário.

Desde 08/2026 a S&P DJI responde 403 ao runner, e o LPA vem da coluna E da planilha de
Shiller: mesma linhagem (S&P, *as reported*), mensal, já acumulada em 12 meses — entra direto,
sem nova soma móvel. O painel de diagnóstico diz, a cada execução, qual das duas foi usada.

**As-reported como série principal.** A planilha traz LPA *as reported* (GAAP) e *operating*.
A série principal é a as-reported, porque o LPA operating exclui itens a critério das
companhias e do provedor, e essas exclusões são sistematicamente assimétricas: despesas
extraordinárias são excluídas com muito mais frequência do que receitas extraordinárias.
O resultado é um denominador estruturalmente maior e um P/E estruturalmente menor. O
operating é publicado como série secundária, para que a diferença seja visível em vez de
escondida na escolha de fonte.

**Remoção de estimativas.** A planilha inclui trimestres futuros com consenso de analistas.
São descartados. Uma série rotulada como histórica não pode conter projeção.

### 2.1 Convenção de índice versus point-in-time

Este é o ponto metodológico mais frequentemente ignorado em séries de P/E.

Provedores de índice datam o lucro de um trimestre pelo **fim do trimestre**. Assim, o P/E
de 30/06 usa no denominador o lucro do 2º trimestre — que naquela data ainda não havia sido
divulgado por praticamente nenhuma companhia. A série resultante é internamente consistente
e comparável ao que o mercado publica, mas **não é observável em tempo real**: ela embute
informação futura.

O pipeline gera as duas versões:

| Série | `lag` | Significado |
|---|---|---|
| `pe` | 0 dia | Convenção de índice. Comparável ao P/E divulgado pelo mercado. |
| `pe_pit` | 75 dias | Point-in-time. O lucro só entra depois de plausivelmente divulgado. |

75 dias cobrem com folga o prazo do ITR (45 dias) e o ciclo típico de reporte trimestral nos
EUA. **Não** cobrem o prazo da DFP, que é de três meses após o fim do exercício — até
26/09/2026 a documentação dizia o contrário. Na série do Ibovespa, observações de dezembro
(exercício anual e 4T derivado) usam 92 dias: 31/12 + 92 = 02/04, depois do prazo de 31/03.

A distância entre as duas linhas mede exatamente **quanta informação futura
a convenção de índice antecipa** — e ela é maior justamente nas viradas de ciclo, que é
quando a leitura do múltiplo mais importa. Qualquer backtest construído sobre a série de
convenção de índice tem viés de antecipação (*look-ahead bias*).

## 3. CAPE e earnings yield

**CAPE** (*cyclically adjusted P/E*): preço real dividido pela média móvel de 10 anos do
lucro real. Vem da planilha `ie_data` de Robert Shiller. Existe no dashboard porque o P/E
trailing tem uma patologia conhecida: em recessão o denominador colapsa mais rápido que o
preço, e o múltiplo **sobe** no exato momento em que o mercado ficou mais barato. O CAPE
suaviza isso. Em contrapartida, tem críticas próprias — mudanças de norma contábil ao longo
de 10 anos, e a discussão sobre se sua média de longo prazo ainda é referência válida.
Nenhuma das duas métricas é suficiente sozinha.

**Earnings yield** = 1 ÷ (P/E), em % a.a. É a forma comparável a taxa de juros. "P/E de 22"
não responde a "caro em relação a quê"; "earnings yield de 4,5% contra um título de 10 anos
a X%" responde. Até 09/2026 este documento dizia que o prêmio sobre o juro não era calculado
por falta de série de juro real. Para os EUA a série existe e é observada, não estimada: o
rendimento do TIPS de 10 anos (FRED, DFII10). O painel passou a publicar
`earnings_yield − TIPS` e `1/CAPE − TIPS` (seção 6). Para o Brasil o equivalente seria a NTN-B
contra o rendimento do P/L em nível do Ibovespa (seção 4) — ainda não implementado.

## 4. Ibovespa — P/L em nível com a carteira vigente

Não existe série pública de LPA do Ibovespa. Até 26/09/2026 o painel publicava, no lugar, um
índice normalizado (base 100): preço do índice sobre a soma do lucro **total** das companhias da
carteira. Isso tinha três defeitos — lucro total não é o lucro que o índice carrega, holdings e
controladas no mesmo índice pesavam errado, e o lucro consolidado inclui minoritários. O painel
agora calcula o P/L em nível, com a mesma identidade da seção 1:

```
P/L = Σ(q_i × P_i) / Σ(q_i × LPA_i) = Σ(q_i × P_i) / Σ_c(f_c × L_c)
```

- **q_i** — quantidade teórica do papel na carteira do dia da B3. Uma unit conta como as ações que
  representa (BPAC11 = 1 ON + 2 PN; tabela em `src/ibov_nivel.py`).
- **L_c** — lucro de 12 meses da companhia **atribuível aos sócios da controladora** (subconta
  "Atribuído a Sócios da Empresa Controladora", 3.11.01 no plano da CVM; publicada por 432 de 438
  companhias no DFP 2025). Onde ela falta ou vem zerada, fica a conta-mãe.
- **f_c** — fração da companhia que o índice carrega: soma dos q dos papéis dela (em ações) sobre as
  ações em circulação (composição do capital da CVM, integralizadas menos tesouraria). O arquivo da
  CVM não informa escala e mistura unidades e milhares (Itaú, Vale, Santander, Taesa e Itaúsa vêm em
  milhares); a escala é resolvida contra a própria quantidade teórica — q maior que o número de ações
  só é possível se o número estiver em milhares — e f fora de [3%, 105%] exclui a companhia.

Com a ponderação por f, holding e controlada no mesmo índice (Itaúsa e Itaú, Bradespar e Vale,
Metalúrgica Gerdau e Gerdau, Cosan e Rumo) deixam de ser dupla contagem: o índice carrega as duas, e o
P/L do índice é exatamente Σ valor / Σ lucro das duas.

**Duas medidas do numerador, que se conferem.** Pela metodologia da B3, índice = Σ(q × P) / redutor,
e o redutor vem no cabeçalho da carteira do dia. Então Σ(q × P) = índice × redutor — o P/L de hoje sai
com o numerador da própria B3. A segunda medida soma q × preço de cada papel (yfinance, preço ajustado
por desdobramento e não por dividendo). Em 26/09/2026 as duas diferiram **0,04%**, o que valida de uma
vez os preços, as quantidades e o redutor.

**Série histórica.** Mantém a carteira de hoje congelada: é o P/L que *esta* carteira teria tido, com
o lucro de cada companhia medido em base point-in-time (seção 2.1) e f constante. Em cada data só
entram companhias com preço de todos os papéis e lucro vigente, e a data só é publicada com pelo menos
80% do peso coberto (seção 5). Não é o P/L histórico do índice: a composição da época não é pública
(viés de sobrevivência, `LIMITACOES.md` §2).

**Lucro de 12 meses por companhia.** Cada companhia entra com o lucro de 12 meses mais recente que ela
de fato tem:

- **LTM trimestral**, onde há quatro trimestres consecutivos. O ITR traz 1T, 2T e 3T; o 4T é
  derivado como `exercício anual (DFP) − (1T + 2T + 3T)`, só quando as quatro peças existem e o
  exercício fecha em dezembro. Trimestre ausente não é estimado: a janela que dependeria dele
  fica vazia.
- **Exercício anual da DFP**, onde não há LTM válido (em 2010-11, antes de o ITR, publicado desde
  2011, formar a primeira janela completa, e em companhias com buraco no ITR ou exercício fora de
  dezembro).

Nas datas de dezembro as duas coincidem por construção — é a identidade que os testes usam como
prova. Lucro exatamente zero é tratado como dado ausente (DRE consolidada vazia), não como lucro zero.

**Defasagem.** A série do Ibovespa usa exclusivamente a convenção point-in-time: 75 dias para
trimestres do ITR e 92 dias para observações de dezembro (exercício anual e 4T derivado).

**P/L agregado com lucro perto de zero.** O P/L é Σ valor / Σ lucro, a mesma construção da S&P DJI
(que publicou P/E *as reported* acima de 100x em 2009). Quando companhias grandes da carteira têm
prejuízo, o denominador encolhe e o P/L explode: com a carteira de 09/2026, as baixas de Petrobras e
Vale no 4T15 levam o agregado a ~140x entre 12/2016 e 03/2017, e de 04/2016 a meados de 12/2016 o lucro da
carteira é **negativo** — o P/L não existe e a série fica vazia. O 1T20 (baixa da Petrobras) leva o
P/L a 25-40x entre 06/2020 e 03/2021. Isso não é defeito: é o que o lucro contábil agregado foi. Mas
muda como as estatísticas de posição precisam ser calculadas (seção 6).

**A série anterior** (índice base 100 sobre lucro total) continua publicada em `ibov.csv`
(`valuation_idx`) e num gráfico secundário, para comparação. Não deve ser lida como P/L.

## 5. Portão de cobertura

A conciliação entre a carteira da B3 e as companhias da CVM usa o cadastro de listadas da
B3, que traz código CVM e CNPJ de cada emissor. Razão social normalizada — sem acento, sem
sufixo societário, com correspondência por prefixo — só entra como último recurso, quando o
cadastro não responde. Os pares casados, com a via de cada um, ficam em
`data/processed/ibov_conciliacao.csv`.

Por isso o pipeline mede a **cobertura por peso**: a soma da participação no índice dos
ativos efetivamente conciliados. Se ficar abaixo de **80%**, a série do Ibovespa é
**suprimida inteira**, e o motivo aparece no dashboard.

O raciocínio: um agregado que deixa de fora 30% do peso do índice não é o lucro do Ibovespa
— é o lucro de um subconjunto arbitrário dele, e a razão calculada sobre isso não mede o que
o rótulo diz medir. Publicar com ressalva em nota de rodapé seria pior que não publicar,
porque o gráfico é lido e a nota não.

## 6. Estatísticas de posição

**Z-score** e **percentil** são calculados contra janela móvel de 2.520 pregões (~10 anos),
com mínimo de metade da janela. Servem para responder "onde este múltiplo está em relação à
sua própria história recente", que é uma pergunta melhor que "o múltiplo está alto".

**Para o Ibovespa, sobre L/P, não sobre o P/L.** Com os meses de lucro perto de zero (seção 4), a
média de 10 anos do P/L vai a ~18x e o desvio-padrão a ~22x (09/2026): o z-score do P/L deixa de dizer
qualquer coisa. E o percentil do P/L descarta justamente os meses mais caros, os de prejuízo, em que o
P/L é indefinido. O rendimento de lucro L/P é contínuo na passagem por zero. O percentil de −L/P
coincide com o do P/L sempre que o lucro é positivo e põe os meses de prejuízo no topo; o z-score de
−L/P não é dominado pelos extremos. Sinal invertido nos dois, para manter a leitura "alto = caro"
(`ibov_nivel.posicao_historica`; colunas `pl_nivel_pct`, `pl_nivel_z` e `pl_nivel_ey` em `ibov.csv`).

Limitação incontornável: a janela de 10 anos sobre uma série que começa em 2010 significa
que o percentil só passa a existir por volta de 2015, e que ele é medido contra um período
histórico específico — juros baixos, expansão de múltiplos, uma pandemia. Um percentil de
90 não significa "caro em termos absolutos"; significa "alto em relação a estes 10 anos".

**História longa.** Para o S&P 500, o painel calcula também o percentil do P/E e do CAPE de hoje
contra toda a série mensal da planilha de Shiller (P/E desde 1871, com preço médio do mês e LPA
12m; CAPE desde 1881). É a leitura que responde "caro em termos absolutos", com a ressalva de
comparabilidade descrita em `LIMITACOES.md`, seções 6 e 9.

**Juros.** Treasury e TIPS de 10 anos, diários: o CSV diário do Tesouro dos EUA, que é a fonte
primária, e o FRED (DGS10 e DFII10, que republicam a mesma curva) de reserva. Até 12/2026 a ordem
era a inversa. De 11/2026 a 23/12/2026 o FRED não respondeu ao runner, porque a coleta imitava um
navegador; com a identificação do projeto, voltou a responder. Os valores das duas fontes conferem
(DFII10 = 2,78 / 2,88 / 2,91 em 30/11, 01/12 e 02/12/2026). O painel publica
`earnings_yield − TIPS` e `1/CAPE − TIPS`, em pontos percentuais. O comparável ao rendimento do
lucro é o juro **real**, porque o lucro de uma empresa cresce com a inflação. `1/CAPE − TIPS` é a
construção do *excess CAPE yield* de Shiller, com juro real de mercado no lugar do juro real que
ele estima a partir da inflação passada — por isso os dois números não coincidem exatamente.

*Coleta e cache.* Cada série (`ust10`, `tips10`) é coletada **separadamente**: o estágio vale pelo
TIPS, de que dependem os dois prêmios reais, e a queda do Treasury nominal não o derruba. As
observações coletadas ficam em `data/processed/juros_cache.csv` (só observação da fonte, sem
preenchimento; o dia sem dado fica vazio), com a fonte e a data da coleta em
`juros_cache_meta.json`. Com cache, a coleta pede apenas os últimos
`JUROS_JANELA_INCREMENTAL_DIAS = 45` dias e, na sobreposição, a observação nova substitui a
guardada (revisão da fonte). Se FRED e Tesouro falharem, a série vem do cache, o estágio fica
`degradado` e o `status.json` ganha um aviso com a data da coleta e o erro de cada fonte. O teto de
validade (`MAX_STALE_DAYS_JUROS = 10` dias corridos) se aplica igual à série vinda do cache: o
cache preserva o que foi observado, não prolonga a vigência da última observação. `1/CAPE` não
depende de juro e é calculado mesmo com o estágio fora.

## 7. Decomposição preço = múltiplo × lucro

`metrics.decompose_price_change` separa a variação do preço em contribuição do lucro e
contribuição do múltiplo, usando logaritmos:

```
ln(P_t / P_t-n) = ln(PE_t / PE_t-n) + ln(E_t / E_t-n)
```

A identidade em log é **exatamente aditiva**, sem termo cruzado — motivo pelo qual é usada
aqui em vez da versão em variação percentual simples, que deixa resíduo. Um teste unitário
verifica que o resíduo é numericamente zero.

A leitura é o ponto: uma alta de índice puxada por expansão de múltiplo tem natureza
diferente de uma alta puxada por crescimento de lucro, e o gráfico de preço não distingue as
duas.

## 8. Reprodutibilidade

Versões travadas em `requirements.txt`. Funções de cálculo isoladas de I/O em `src/metrics.py`
e cobertas por testes que rodam sem rede. Cada execução grava `data/processed/status.json`
com o estado de cada fonte, a contagem de observações e o período coberto — de modo que
qualquer gráfico pode ser auditado contra o que a coleta efetivamente obteve naquele dia.

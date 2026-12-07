"""Ponto de entrada do diagnostico das fontes -- `diagnostico=sim` no disparo manual.

Nao corrige nada. Mede o que as fontes devolvem AGORA, a partir da rede do
runner, para que a correcao seguinte seja informada e nao chutada.

Hoje roda so o diagnostico de juros (`diagnostico_juros.py`): e a fonte com
historico de queda intermitente e a unica cujo modo de falha o `status.json`
nao basta para explicar (Tesouro com HTTP 404 em 02-03/12/2026; FRED sem
resposta HTTP ao runner desde 11/2026).

O que saiu, e por que (12/2026). Os diagnosticos anteriores -- `diagnostico2.py`
(LPA do S&P depois de 2024, anos de DFP com falha, cobertura por peso, LPA na
CVM) e `diagnostico3.py` (redutor da B3, contas 3.11.01 e 3.99 da CVM, escala
da quantidade de acoes) -- responderam as perguntas para as quais foram
escritos, e as respostas viraram codigo com teste (`src/ibov_nivel.py`,
`src/sources/cvm.py`, `tests/test_ibov_nivel.py`). O que eles mediam e hoje
exercitado em toda execucao pelos estagios `lucros_cvm`, `conciliacao_ibov` e
`pl_ibov_nivel`, com o detalhe no `status.json`; o `diagnostico3` ainda
custava ~5 minutos de download da CVM a cada disparo. Os dois continuam no
historico do git (commits ff7a46f e 8253bcc) para quem quiser reproduzir a
investigacao.

Pergunta nova sobre uma fonte? Escreva um `diagnostico_<fonte>.py` com o mesmo
contrato -- so le, imprime, nao grava em `data/processed` -- e chame-o daqui.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import diagnostico_juros  # noqa: E402

if __name__ == "__main__":
    sys.exit(diagnostico_juros.main())

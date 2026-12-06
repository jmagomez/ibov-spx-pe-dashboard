"""Ponto de entrada do diagnostico executado no runner.

O runner alcanca B3, CVM e a planilha do Shiller; o ambiente onde este codigo e
escrito, nao. Sem ver a resposta real dessas fontes, qualquer correcao vira
chute -- e ja errei duas vezes assim antes de criar este arquivo.

As duas perguntas originais (qual coluna traz o CAPE, e por que 22 ativos nao
conciliavam) foram respondidas e viraram correcao com teste. O que roda agora
sao as quatro perguntas abertas, em diagnostico2.py:

  (a) existe fonte de LPA do S&P mais recente que 06/2024?
  (b) quais anos de DFP falham, e por que?
  (c) qual a cobertura POR PESO ao longo do tempo?
  (d) a CVM publica lucro por acao, e a B3 quantidade teorica?

O arquivo diagnostico_cape_conciliacao.py fica no repositorio como registro de
como as duas primeiras foram descobertas. As quatro de diagnostico2.py tambem
foram respondidas. A pergunta de diagnostico3.py (P/L do Ibovespa em NIVEL) tambem foi
respondida e virou src/ibov_nivel.py; ele continua aqui como verificacao.

Desde 12/2026 este ponto de entrada tambem roda diagnostico_juros.py: onde a
conexao com o FRED e com o Tesouro quebra, com os timeouts de producao, e o
estado do cache de juros.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import diagnostico3  # noqa: E402
import diagnostico_juros  # noqa: E402

if __name__ == "__main__":
    # Juros primeiro: e rapido (segundos) e e a fonte com historico de queda
    # intermitente (FRED com ReadTimeout desde 11/2026; Tesouro com 404 em
    # 02-03/12/2026). O diagnostico3 baixa a CVM e demora.
    diagnostico_juros.main()
    diagnostico3.main()

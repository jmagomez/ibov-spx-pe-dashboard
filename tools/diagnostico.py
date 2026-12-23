"""Ponto de entrada do diagnostico das fontes -- `diagnostico=sim` no disparo manual.

Nao corrige nada. Mede o que as fontes devolvem AGORA, a partir da rede do
runner, para que a correcao seguinte seja informada e nao chutada.

Rodam dois, pelas fontes cujo modo de falha o `status.json` nao basta para
explicar:

  - `diagnostico_juros.py` -- Tesouro com HTTP 404 em 02-03/12/2026 e FRED sem
    resposta HTTP ao runner desde 11/2026;
  - `diagnostico_spdji.py` -- a S&P DJI, fonte PRIMARIA do LPA do S&P 500, nao
    responde desde pelo menos 16/12/2026, e o painel vem publicando o P/E com o
    LPA da fonte substituta (Shiller). "Indisponivel" cabe em rede, em bloqueio
    de WAF e em mudanca de layout da planilha, que pedem correcoes opostas.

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

import contextlib
import io
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import diagnostico_juros  # noqa: E402
import diagnostico_spdji  # noqa: E402
import diagnostico_yfinance  # noqa: E402


class _Copia(io.StringIO):
    """Guarda o que e impresso e repassa na hora para o stdout de verdade.

    So guardar, para reimprimir no fim, perderia o log inteiro se um dos
    diagnosticos levantasse excecao -- justo quando ele mais importa.
    """

    def __init__(self, destino) -> None:
        super().__init__()
        self._destino = destino

    def write(self, s: str) -> int:
        self._destino.write(s)
        return super().write(s)

    def flush(self) -> None:
        self._destino.flush()


def _espelhar_conclusoes(saida: str) -> None:
    """Copia os blocos CONCLUSAO para o Step Summary da execucao.

    O log completo do diagnostico tem centenas de linhas, e a conclusao fica no
    fim de cada bloco -- tres cliques e um olho treinado para achar. O veredito
    e justamente a parte que alguem precisa copiar para um PR. No Step Summary
    ele aparece na PRIMEIRA tela da execucao, ja renderizado.

    Nao substitui o log: o texto continua inteiro no passo, para quem quiser a
    medicao completa. Isto e um indice do que importa.
    """
    dest = os.environ.get("GITHUB_STEP_SUMMARY")
    if not dest:
        return
    # `_cabecalho` imprime a moldura em tres linhas: separador, titulo,
    # separador. Entao, depois de achar o titulo CONCLUSAO, a PRIMEIRA linha de
    # separador ainda e moldura -- e o fim do bloco e a seguinte.
    blocos: list[str] = []
    guardando = False
    moldura_pendente = False
    for linha in saida.splitlines():
        if linha.strip() == "CONCLUSAO":
            guardando, moldura_pendente = True, True
            blocos.append("")
            continue
        if guardando:
            if linha.startswith("=" * 20):
                if moldura_pendente:
                    moldura_pendente = False
                    continue
                guardando = False
                continue
            moldura_pendente = False
            blocos.append(linha)
    if not blocos:
        return
    with open(dest, "a", encoding="utf-8") as fh:
        fh.write("\n## Diagnostico das fontes - conclusoes\n\n```\n"
                 + "\n".join(blocos).strip("\n") + "\n```\n")


if __name__ == "__main__":
    # Soma dos codigos de saida: um diagnostico que falha nao impede o outro de
    # ser impresso -- a execucao manual existe para colher as duas respostas de
    # uma vez.
    # O de yfinance entra aqui, e nao num workflow novo, por um motivo
    # pratico: a entrada `diagnostico` de update.yml ja existe e ja e
    # `type: choice`, entao a comparacao fica a um disparo manual de distancia
    # sem que nenhum arquivo de workflow precise mudar. Ele instala a candidata
    # num diretorio temporario -- os outros dois so fazem GET --, e por isso
    # custa alguns minutos a mais quando o disparo pede diagnostico.
    copia = _Copia(sys.stdout)
    try:
        with contextlib.redirect_stdout(copia):
            codigo = (diagnostico_juros.main()
                      + diagnostico_spdji.main()
                      + diagnostico_yfinance.main())
    finally:
        _espelhar_conclusoes(copia.getvalue())
    sys.exit(codigo)

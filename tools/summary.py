"""Escreve o resumo da execucao no GitHub Step Summary."""
from __future__ import annotations

import json
import os
import pathlib
import sys

STATUS = pathlib.Path("data/processed/status.json")


def _entradas_do_disparo() -> dict:
    """Entradas do workflow_dispatch, lidas do payload do evento.

    O workflow nao exporta `inputs` como variavel de ambiente, mas o GitHub
    sempre grava o payload do evento no arquivo apontado por GITHUB_EVENT_PATH,
    e qualquer passo pode le-lo. E dai que sai a resposta para "o diagnostico
    rodou?".
    """
    caminho = os.environ.get("GITHUB_EVENT_PATH")
    if not caminho or not pathlib.Path(caminho).exists():
        return {}
    try:
        return json.loads(pathlib.Path(caminho).read_text(encoding="utf-8")).get(
            "inputs") or {}
    except Exception:  # noqa: BLE001
        return {}


def secao_do_diagnostico() -> list[str]:
    """Diz, em TODA execucao, se o diagnostico rodou -- e por que nao, se nao.

    Existe por causa de um defeito do proprio aviso que eu havia escrito. O
    workflow tem dois passos: o diagnostico (`if: inputs.diagnostico == 'sim'`) e
    uma nota explicando a ausencia (`if: github.event_name == 'workflow_dispatch'
    && inputs.diagnostico != 'sim'`). A nota so fala em disparo MANUAL. Numa
    execucao por `push` ou por agendamento, os dois sao pulados e a interface
    mostra dois circulos cinza de 0s, sem uma linha de explicacao -- exatamente
    o silencio que a nota deveria eliminar. Foi o que aconteceu em 23/12/2026:
    o diagnostico foi procurado numa execucao disparada por push.

    Aqui a resposta aparece sempre, porque este passo roda com `if: always()`.
    """
    evento = os.environ.get("GITHUB_EVENT_NAME", "")
    if not evento:
        return []
    pedido = str(_entradas_do_disparo().get("diagnostico", "")).strip().lower()
    out = ["\n## Diagnostico das fontes\n"]
    if evento == "workflow_dispatch" and pedido == "sim":
        out.append("Rodou nesta execucao. A comparacao e a conclusao estao no "
                   "passo `Diagnostico das fontes`, acima.\n")
        return out
    if evento == "workflow_dispatch":
        out.append(f"**Nao rodou**: disparo manual com `diagnostico='{pedido or 'nao'}'`. "
                   "O passo so roda com `sim`.\n")
    else:
        out.append(f"**Nao rodou**: esta execucao foi disparada por `{evento}`, e o "
                   "diagnostico so roda em disparo manual.\n")
    # Os nomes sao os que a tela mostra: o `name:` do workflow e a DESCRICAO da
    # entrada, porque o formulario do GitHub nao exibe o id `diagnostico`.
    out.append("Para obter: **Actions -> Atualizacao diaria -> Run workflow** e, no "
               "campo **Rodar tools/diagnostico.py e imprimir o resultado**, `sim`.\n")
    return out


def main() -> int:
    out = []
    if not STATUS.exists():
        out.append("## Resultado da coleta\n")
        out.append("`status.json` nao foi gerado - a coleta falhou antes de escrever "
                   "o diagnostico. Ver o log do passo `Coletar e processar`.\n")
    else:
        s = json.loads(STATUS.read_text(encoding="utf-8"))
        estagios = s.get("estagios", [])
        ok = sum(1 for e in estagios if e.get("ok"))
        out.append("## Resultado da coleta\n")
        out.append(f"Gerado em `{s.get('gerado_em_utc', '?')}` - "
                   f"**{ok}/{len(estagios)}** estagios com sucesso.\n")
        out.append("| Estagio | Situacao | Obs | Periodo | Detalhe |")
        out.append("|---|---|---:|---|---|")
        for e in estagios:
            periodo = (f"{e.get('inicio') or '?'} -> {e.get('fim') or '?'}"
                       if (e.get("inicio") or e.get("fim")) else "-")
            det = (e.get("detalhe") or "").replace("|", "\\|")[:180]
            situacao = ("**FALHOU**" if not e.get("ok")
                        else ("ok (**degradado**: cache ou fonte substituta)"
                              if e.get("degradado") else "ok"))
            out.append(f"| `{e['nome']}` | {situacao} "
                       f"| {e.get('obs', 0)} | {periodo} | {det} |")
        for a in s.get("avisos", []):
            out.append(f"\n> {a}\n")
    out.extend(secao_do_diagnostico())
    texto = "\n".join(out) + "\n"
    print(texto)
    dest = os.environ.get("GITHUB_STEP_SUMMARY")
    if dest:
        with open(dest, "a", encoding="utf-8") as fh:
            fh.write(texto)
    return 0


if __name__ == "__main__":
    sys.exit(main())

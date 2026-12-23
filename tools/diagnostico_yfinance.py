"""Diagnostico do yfinance: compara a versao instalada com a candidata.

Existe para destravar uma decisao que estava presa havia semanas. O
`requirements.txt` fixa `yfinance==1.5.2` e o Dependabot propoe 1.9.0 (PR #22);
o `CLAUDE.md` exige, antes de subir o teto, "uma execucao com rede comparando
as duas camadas". Esse criterio nao podia ser cumprido no ambiente onde o
codigo e escrito -- a rede de la e restrita a uma lista de dominios e o Yahoo
nao esta nela --, de modo que a exigencia virou, na pratica, um bloqueio
permanente. O runner do GitHub tem a rede; falta so o instrumento, e e este.

Nao corrige nada e nao muda versao nenhuma. Mede, e imprime, para que a decisao
de subir o teto seja informada em vez de chutada -- ou para que a recusa tenha
motivo escrito.

As duas camadas, e por que sao duas
-----------------------------------
O jeito ruim de avaliar este bump seria "instalei 1.9.0 e o pipeline rodou".
Isso mistura duas perguntas que falham de formas diferentes:

  CAMADA 1 - ASSINATURA (nao precisa de rede). Os cinco argumentos que
    `src/sources/prices.py:_via_yfinance` passa -- period, interval,
    auto_adjust, actions, timeout, raise_errors -- continuam existindo na
    candidata? Argumento removido quebra na hora, com TypeError, e e o tipo de
    quebra que um teste offline pega.

    Atencao a um detalhe que custou tempo no diagnostico equivalente do
    b3-derivatives: desde a 1.x, `Ticker.history` e so um encaminhador
    `(*args, **kwargs)`. Ler a assinatura dele nao diz nada. A assinatura de
    verdade esta em `yfinance.scrapers.history.PriceHistory.history`.

  CAMADA 2 - FORMA DO RETORNO (precisa de rede). O DataFrame devolvido mantem
    a coluna `Close`, o indice com fuso, a mesma quantidade de pregoes? Aqui a
    quebra e MUDA: a coleta "funciona", o painel publica, e o numero sai
    diferente. Coluna renomeada, ajuste de proventos ligado por padrao ou
    indice sem fuso nao levantam excecao nenhuma -- mudam o preco.

A segunda camada e a razao de o criterio exigir rede. A primeira sozinha
aprovaria um bump que altera o preco publicado sem avisar.

Como a comparacao e feita
-------------------------
As duas versoes nao convivem no mesmo processo. Entao: a instalada e sondada
em processo; a candidata e instalada com `pip install --target` num diretorio
temporario e sondada num SUBPROCESSO, com PYTHONPATH apontando para la. As
duas sondas sao o mesmo codigo -- este arquivo, chamado com `--sonda` --, o que
garante que a diferenca medida venha da biblioteca, e nao de duas medicoes
diferentes.

Uso:
    python tools/diagnostico_yfinance.py            # candidata = a mais nova do PyPI
    YFINANCE_CANDIDATA=1.8.3 python tools/diagnostico_yfinance.py
    python tools/diagnostico_yfinance.py --sonda    # so a sonda, em JSON

Contrato (igual ao `diagnostico_juros.py` e ao `diagnostico_spdji.py`): so le,
imprime, e nao grava em `data/processed`. O diretorio temporario da instalacao
fica fora do repositorio e e apagado no fim.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

# Os cinco argumentos que a coleta de fato passa, em prices.py:_via_yfinance.
# Qualquer um que suma da candidata e quebra imediata, com TypeError.
ARGUMENTOS_USADOS = ("period", "interval", "auto_adjust", "actions", "timeout",
                     "raise_errors")

# Os dois indices do painel. `^BVSP` entra de proposito: o Yahoo trata pregao
# brasileiro com fuso e feriado proprios, e ja houve divergencia so nele.
SIMBOLOS = ("^GSPC", "^BVSP")

# Vazia = a mais nova do PyPI. Era "1.9.0" fixo, e no dia em que a 1.9.0 entrou no
# requirements.txt o diagnostico passou a compara-la com ela mesma e a "aprovar".
CANDIDATA_PADRAO = ""


def _cabecalho(titulo: str) -> None:
    print("=" * 72 + f"\n{titulo}\n" + "=" * 72)


# ---------------------------------------------------------------------------
# A sonda: roda dentro de QUALQUER versao do yfinance e descreve o que achou
# ---------------------------------------------------------------------------

def sondar() -> dict:
    """Descreve a biblioteca importavel agora. Devolve dado, nao veredito.

    Rodar a mesma funcao nas duas versoes e o que torna a comparacao honesta:
    se a sonda fosse escrita duas vezes, a diferenca medida poderia estar na
    sonda.
    """
    out: dict = {"versao": None, "assinatura": {}, "retorno": {}, "erros": []}
    try:
        import yfinance as yf
    except Exception as exc:  # noqa: BLE001
        out["erros"].append(f"import yfinance: {type(exc).__name__}: {exc}")
        return out
    out["versao"] = getattr(yf, "__version__", "desconhecida")

    # Camada 1 -- assinatura, sem rede.
    try:
        import inspect

        from yfinance.scrapers.history import PriceHistory

        params = inspect.signature(PriceHistory.history).parameters
        out["assinatura"] = {a: (a in params) for a in ARGUMENTOS_USADOS}
        out["assinatura_origem"] = "yfinance.scrapers.history.PriceHistory.history"
    except Exception as exc:  # noqa: BLE001
        out["erros"].append(f"assinatura: {type(exc).__name__}: {exc}")

    # Camada 2 -- forma do retorno, com rede. Mesma chamada de prices.py.
    for simbolo in SIMBOLOS:
        try:
            df = yf.Ticker(simbolo).history(
                period="max", interval="1d", auto_adjust=False,
                actions=False, timeout=45, raise_errors=True)
        except Exception as exc:  # noqa: BLE001
            out["retorno"][simbolo] = {"erro": f"{type(exc).__name__}: {str(exc)[:200]}"}
            continue
        if df is None or getattr(df, "empty", True):
            out["retorno"][simbolo] = {"erro": "vazio"}
            continue
        idx = df.index
        # So barras de dias ja encerrados na praca: a do dia em curso muda entre
        # uma sonda e outra e acusaria divergencia que e do pregao, nao da versao.
        hoje = pd.Timestamp.now(tz=idx.tz).normalize()
        fechado = df["Close"][idx < hoje].dropna() if "Close" in df.columns else []
        out["retorno"][simbolo] = {
            "linhas": int(len(df)),
            "colunas": [str(c) for c in df.columns],
            "tem_close": "Close" in df.columns,
            "tz": str(getattr(idx, "tz", None)),
            "primeira": str(idx.min())[:10],
            "ultima": str(idx.max())[:10],
            # O ultimo fechamento consolidado: e o numero que vira preco no painel.
            # Duas versoes que devolvem o mesmo numero aqui concordam no que
            # importa; divergencia aqui e divergencia de dado publicado.
            "ultimo_close": (round(float(fechado.iloc[-1]), 4)
                             if len(fechado) else None),
        }
    return out


# ---------------------------------------------------------------------------
# A comparacao
# ---------------------------------------------------------------------------

def sondar_candidata(versao: str) -> dict:
    """Instala a candidata num diretorio temporario e a sonda num subprocesso.

    `--target` + PYTHONPATH, e nao venv: o objetivo nao e um ambiente completo,
    e so fazer a candidata (com as dependencias dela, inclusive o curl_cffi que
    faz a impersonacao de TLS) preceder a instalada no caminho de importacao do
    subprocesso.
    """
    alvo = tempfile.mkdtemp(prefix="yf-candidata-")
    try:
        inst = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", "--target", alvo,
             f"yfinance=={versao}" if versao else "yfinance"],
            capture_output=True, text=True, timeout=900)
        if inst.returncode != 0:
            cauda = (inst.stderr or inst.stdout or "").strip().splitlines()[-3:]
            return {"erros": [f"pip install yfinance {versao or '(mais nova)'} falhou: "
                              + " | ".join(cauda)]}
        env = dict(os.environ)
        env["PYTHONPATH"] = alvo + os.pathsep + env.get("PYTHONPATH", "")
        exe = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--sonda"],
            capture_output=True, text=True, env=env, timeout=600)
        if exe.returncode != 0 or not exe.stdout.strip():
            cauda = (exe.stderr or "").strip().splitlines()[-3:]
            return {"erros": [f"sonda da candidata falhou (codigo {exe.returncode}): "
                              + " | ".join(cauda)]}
        return json.loads(exe.stdout)
    except Exception as exc:  # noqa: BLE001
        return {"erros": [f"{type(exc).__name__}: {str(exc)[:200]}"]}
    finally:
        shutil.rmtree(alvo, ignore_errors=True)


def _imprimir_assinatura(inst: dict, cand: dict) -> list[str]:
    _cabecalho("CAMADA 1 - assinatura (nao precisa de rede)")
    print(f"  origem da assinatura: {inst.get('assinatura_origem', '?')}")
    print(f"  {'argumento':14} {'instalada':>12} {'candidata':>12}")
    faltando = []
    for arg in ARGUMENTOS_USADOS:
        a = inst.get("assinatura", {}).get(arg)
        b = cand.get("assinatura", {}).get(arg)
        print(f"  {arg:14} {str(a):>12} {str(b):>12}")
        if a and not b:
            faltando.append(arg)
    if faltando:
        print(f"  VEREDITO: a candidata NAO aceita {faltando}. "
              "Subir o teto quebra a coleta na primeira chamada.")
    else:
        print("  VEREDITO: todos os argumentos usados pela coleta continuam "
              "existindo na candidata.")
    return faltando


def lacunas_da_medicao(inst: dict, cand: dict) -> list[str]:
    """O que NAO foi medido. Qualquer item aqui impede aprovar.

    Sem isto, as duas versoes falhando na rede nao geravam divergencia nenhuma, e
    a conclusao saia "as duas camadas batem, medido com rede" sem medicao.
    """
    faltas = []
    for nome, lado in (("instalada", inst), ("candidata", cand)):
        if not lado.get("assinatura"):
            faltas.append(f"{nome}: assinatura nao lida")
        for simbolo in SIMBOLOS:
            r = lado.get("retorno", {}).get(simbolo) or {"erro": "sem medicao"}
            if "erro" in r:
                faltas.append(f"{nome} {simbolo}: {r['erro']}")
    return faltas


def _imprimir_retorno(inst: dict, cand: dict) -> list[str]:
    _cabecalho("CAMADA 2 - forma do retorno (precisa de rede)")
    divergencias = []
    for simbolo in SIMBOLOS:
        a = inst.get("retorno", {}).get(simbolo, {})
        b = cand.get("retorno", {}).get(simbolo, {})
        print(f"  {simbolo}")
        if not a or not b:
            print("    uma das versoes nao mediu este simbolo")
            divergencias.append(f"{simbolo}: medicao ausente")
            continue
        if "erro" in a or "erro" in b:
            print(f"    instalada: {a.get('erro', 'ok')}")
            print(f"    candidata: {b.get('erro', 'ok')}")
            if "erro" in b and "erro" not in a:
                divergencias.append(f"{simbolo}: candidata falhou e instalada nao")
            continue
        for campo in ("linhas", "tem_close", "tz", "primeira", "ultima",
                      "ultimo_close", "colunas"):
            va, vb = a.get(campo), b.get(campo)
            marca = "  " if va == vb else "<<"
            print(f"    {campo:13} instalada={va!r:28} candidata={vb!r} {marca}")
            # Diferenca de contagem de linhas na ponta do historico e normal
            # entre duas execucoes separadas por minutos; o que NAO pode mudar
            # e a estrutura nem o ultimo fechamento.
            if va != vb and campo in ("tem_close", "tz", "primeira",
                                      "ultimo_close", "colunas"):
                divergencias.append(f"{simbolo}.{campo}: {va!r} -> {vb!r}")
    if divergencias:
        print(f"  VEREDITO: {len(divergencias)} divergencia(s) de ESTRUTURA ou "
              "de PRECO. Este e o caso que nao levanta excecao e muda numero "
              "publicado:")
        for d in divergencias:
            print(f"    - {d}")
    elif lacunas_da_medicao(inst, cand):
        print("  VEREDITO: sem veredito, a medicao ficou incompleta.")
    else:
        print("  VEREDITO: estrutura e ultimo fechamento identicos nos dois "
              "indices.")
    return divergencias


def main() -> int:
    versao = os.environ.get("YFINANCE_CANDIDATA", CANDIDATA_PADRAO)
    _cabecalho(f"yfinance: instalada vs candidata {versao or '(mais nova do PyPI)'}")
    print("  Criterio do CLAUDE.md: subir o teto exige uma execucao COM REDE")
    print("  comparando as duas camadas. E esta execucao.")
    print()

    instalada = sondar()
    print(f"  instalada: {instalada.get('versao')}")
    for e in instalada.get("erros", []):
        print(f"    erro: {e}")

    candidata = sondar_candidata(versao)
    print(f"  candidata: {candidata.get('versao')}")
    for e in candidata.get("erros", []):
        print(f"    erro: {e}")
    print()

    if candidata.get("erros") and not candidata.get("versao"):
        _cabecalho("CONCLUSAO")
        print("  yfinance: INCONCLUSIVO. A candidata nao foi sondada:")
        for e in candidata["erros"]:
            print(f"    - {e}")
        return 1
    versao = candidata.get("versao")
    if versao == instalada.get("versao"):
        _cabecalho("CONCLUSAO")
        print(f"  yfinance: NADA A COMPARAR. Instalada e candidata sao a mesma {versao}.")
        return 0

    faltando = _imprimir_assinatura(instalada, candidata)
    divergencias = _imprimir_retorno(instalada, candidata)

    lacunas = lacunas_da_medicao(instalada, candidata)
    _cabecalho("CONCLUSAO")
    print(f"  yfinance {instalada.get('versao')} -> {versao}")
    if lacunas:
        print("  INCONCLUSIVO: medicao incompleta, nao serve para aprovar o bump.")
        for item in lacunas:
            print(f"    - {item}")
        return 1
    if faltando or divergencias:
        for item in [f"argumento removido: {a}" for a in faltando] + divergencias:
            print(f"    - {item}")
        print(f"  NAO subir para {versao} sem tratar o que esta acima.")
        print("  Registre o motivo no PR em vez de fechar sem explicacao.")
        return 1
    print("  As duas camadas batem. O criterio do CLAUDE.md esta cumprido para")
    print(f"  a {versao}: assinatura preservada e retorno identico em estrutura")
    print("  e no ultimo fechamento, medido com rede, nos dois indices.")
    print("  Cole esta saida no PR do bump -- e a evidencia que o criterio pede.")
    return 0


if __name__ == "__main__":
    if "--sonda" in sys.argv:
        # Modo sonda: so o JSON em stdout, para o processo que compara.
        print(json.dumps(sondar()))
        raise SystemExit(0)
    raise SystemExit(main())

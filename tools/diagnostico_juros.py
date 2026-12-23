"""Diagnostico das fontes de juros (FRED e Tesouro dos EUA), com a rede do runner.

Nao corrige nada. Responde, para cada endereco que o estagio `juros_fred` usa:
onde a conexao quebra (DNS, TCP, TLS, HTTP), qual status volta, quanto demora e
quantas observacoes vem -- nos MESMOS timeouts da coleta. Existe por causa de
02-03/12/2026: o status.json so dizia "sem o ano corrente" seguido de uma URL
cortada, e foi preciso abrir o log do Actions para descobrir que era HTTP 404
do Tesouro em todos os anos e ReadTimeout do FRED.

Uso: python tools/diagnostico_juros.py
"""
from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.sources import juros                                 # noqa: E402
from src.sources.http import SourceUnavailable, diagnosticar  # noqa: E402
from src.sources.prices import (FRED_CSV, FRED_HEADERS,       # noqa: E402
                                _BROWSER_HEADERS)


def _medir(rotulo: str, func) -> None:
    t0 = time.monotonic()
    try:
        s = func()
        print(f"  {rotulo}: OK {len(s)} obs, ate {s.index.max().date()} "
              f"({time.monotonic() - t0:.1f}s)")
    except SourceUnavailable as exc:
        print(f"  {rotulo}: FALHA {exc.resumo()} ({time.monotonic() - t0:.1f}s) -- {str(exc)[:200]}")
    except Exception as exc:  # noqa: BLE001
        print(f"  {rotulo}: FALHA {type(exc).__name__}: {str(exc)[:200]}")


def main() -> int:
    ano = datetime.now(timezone.utc).year
    desde = datetime.now(timezone.utc) - timedelta(days=juros.JUROS_JANELA_INCREMENTAL_DIAS)
    print("=" * 72 + "\nJUROS -- conectividade por etapa\n" + "=" * 72)
    urls = [FRED_CSV.format(series=sid) + f"&cosd={desde:%Y-%m-%d}" for sid in juros.SERIES.values()]
    urls += [juros.TREASURY_CSV.format(ano=ano, tipo=t) for t in juros.TREASURY_TIPO.values()]
    for u in urls:
        fred = u.startswith("https://fred.")
        print(f"  {diagnosticar(u, headers=FRED_HEADERS if fred else None)}")

    # Mesma URL, mesma maquina, so o cabecalho muda. Propria OK e navegador em
    # timeout confirma que a causa era a identificacao; as duas iguais, derruba.
    print("=" * 72 + "\nFRED -- a identificacao muda a resposta?\n" + "=" * 72)
    for rotulo, cab in (("propria", FRED_HEADERS), ("navegador", _BROWSER_HEADERS)):
        t0 = time.monotonic()
        d = diagnosticar(urls[0], headers=cab)
        print(f"  {rotulo}: http={d.get('http')} ({time.monotonic() - t0:.1f}s)")

    print("=" * 72 + "\nJUROS -- coleta com os timeouts de producao\n" + "=" * 72)
    import pandas as pd
    d = pd.Timestamp(desde.date())
    for nome in juros.SERIES:
        _medir(f"{nome} FRED incremental", lambda n=nome: juros._via_fred(n, d))
        _medir(f"{nome} FRED historico", lambda n=nome: juros._via_fred(n, None))
        _medir(f"{nome} Tesouro incremental", lambda n=nome: juros._via_treasury(n, d))

    cache, meta = juros.carregar_cache()
    print("=" * 72 + "\nJUROS -- cache em disco\n" + "=" * 72)
    if cache.empty:
        print("  sem cache (a proxima coleta bem-sucedida o cria)")
    for nome in cache.columns:
        s = cache[nome].dropna()
        print(f"  {nome}: {len(s)} obs ate {s.index.max().date()}; {meta.get(nome, {})}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

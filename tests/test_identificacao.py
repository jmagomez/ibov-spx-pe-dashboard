"""Toda fonte recebe a identificacao do projeto, nunca a de navegador.

De 11/2026 a 23/12/2026 as chamadas ao FRED com cabecalho de Chrome deram ReadTimeout em
toda execucao. Corrigiu-se so o FRED; as outras fontes seguiram com o disfarce ate 02/01/2027.
"""
from pathlib import Path

import pytest

from src.sources import http, juros, prices

CSV = b"observation_date,X\n2026-12-21,5.01\n2026-12-22,5.02\n"


class _Resposta:
    content = CSV

    def raise_for_status(self):
        pass


@pytest.mark.parametrize("chamar", [
    lambda: prices._via_fred("spx"),
    lambda: prices._via_fred_curto("spx"),
    lambda: juros._via_fred("tips10"),
])
def test_pedido_leva_o_nome_do_projeto(monkeypatch, chamar):
    vistos = []
    monkeypatch.setattr(http.requests, "get",
                        lambda url, headers=None, **_: vistos.append(headers) or _Resposta())
    assert len(chamar()) == 2
    assert vistos[0]["User-Agent"].startswith("ibov-spx-pe-dashboard/")
    assert "https://github.com/jmagomez/" in vistos[0]["User-Agent"]


def test_nenhum_modulo_imita_navegador():
    raiz = Path(__file__).resolve().parents[1]
    for pasta in ("src", "tools"):
        for arquivo in (raiz / pasta).rglob("*.py"):
            assert "Mozilla/" not in arquivo.read_text(encoding="utf-8"), arquivo.name

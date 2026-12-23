"""O FRED recebe a identificacao da biblioteca, nunca a de navegador.

De 11/2026 a 23/12/2026 as chamadas com cabecalho de Chrome deram ReadTimeout em
toda execucao, enquanto outro repositorio, do mesmo tipo de runner e com o cabecalho
padrao do requests, leu as series normalmente.
"""
import pytest

from src.sources import juros, prices

CSV = b"observation_date,X\n2026-12-21,5.01\n2026-12-22,5.02\n"


@pytest.mark.parametrize("modulo, chamar", [
    (prices, lambda: prices._via_fred("spx")),
    (prices, lambda: prices._via_fred_curto("spx")),
    (juros, lambda: juros._via_fred("tips10")),
])
def test_fred_nao_se_apresenta_como_navegador(monkeypatch, modulo, chamar):
    vistos = []

    def falso(url, headers=None, **_):
        vistos.append((url, headers))
        return CSV

    monkeypatch.setattr(modulo, "get", falso)
    assert len(chamar()) == 2
    (url, headers), = vistos
    assert url.startswith("https://fred.stlouisfed.org/")
    assert headers["User-Agent"].startswith("python-requests/")

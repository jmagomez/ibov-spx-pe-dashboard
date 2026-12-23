"""O diagnostico nao pode aprovar o que nao mediu.

A primeira versao concluia "as duas camadas batem, medido com rede" quando as duas
versoes falhavam na rede, e tambem quando comparava uma versao com ela mesma.
"""
from __future__ import annotations

import copy
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
import diagnostico_yfinance as dy  # noqa: E402

_RETORNO = {"linhas": 10, "colunas": ["Close"], "tem_close": True, "tz": "UTC",
            "primeira": "2010-01-04", "ultima": "2026-12-22", "ultimo_close": 7000.0}


def _sonda(versao):
    return {"versao": versao, "erros": [],
            "assinatura": {a: True for a in dy.ARGUMENTOS_USADOS},
            "retorno": {s: copy.deepcopy(_RETORNO) for s in dy.SIMBOLOS}}


def _rodar(monkeypatch, capsys, inst, cand):
    monkeypatch.delenv("YFINANCE_CANDIDATA", raising=False)
    monkeypatch.setattr(dy, "sondar", lambda: inst)
    monkeypatch.setattr(dy, "sondar_candidata", lambda versao: cand)
    codigo = dy.main()
    return codigo, capsys.readouterr().out.rsplit("CONCLUSAO", 1)[1]


def test_iguais_aprova(monkeypatch, capsys):
    codigo, fim = _rodar(monkeypatch, capsys, _sonda("1.5.2"), _sonda("1.9.0"))
    assert codigo == 0 and "batem" in fim


def test_rede_fora_nas_duas_e_inconclusivo(monkeypatch, capsys):
    a, b = _sonda("1.5.2"), _sonda("1.9.0")
    for lado in (a, b):
        lado["retorno"] = {s: {"erro": "CONNECT 403"} for s in dy.SIMBOLOS}
    codigo, fim = _rodar(monkeypatch, capsys, a, b)
    assert codigo == 1 and "INCONCLUSIVO" in fim and "batem" not in fim


def test_mesma_versao_nao_e_aprovacao(monkeypatch, capsys):
    _, fim = _rodar(monkeypatch, capsys, _sonda("1.9.0"), _sonda("1.9.0"))
    assert "NADA A COMPARAR" in fim and "batem" not in fim


@pytest.mark.parametrize("campo,valor", [("ultimo_close", 6999.0), ("tz", "None")])
def test_divergencia_reprova_e_diz_qual(monkeypatch, capsys, campo, valor):
    b = _sonda("1.9.0")
    b["retorno"]["^GSPC"][campo] = valor
    codigo, fim = _rodar(monkeypatch, capsys, _sonda("1.5.2"), b)
    assert codigo == 1 and "NAO subir" in fim and campo in fim


def test_candidata_que_nao_instala_e_inconclusiva(monkeypatch, capsys):
    codigo, fim = _rodar(monkeypatch, capsys, _sonda("1.5.2"), {"erros": ["pip falhou"]})
    assert codigo == 1 and "INCONCLUSIVO" in fim and "pip falhou" in fim

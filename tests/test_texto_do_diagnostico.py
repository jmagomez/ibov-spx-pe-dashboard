"""O texto do diagnostico: em portugues e sem marcacao de terceiro.

Caso real (26/12/2026): o Stooq respondeu uma pagina HTML com HTTP 200. O erro
citava "colunas=['<!DOCTYPE html><html>..." e o painel inseria isso com
innerHTML, isto e, a pagina de outro site era interpretada dentro da nossa. O
mesmo quadro saia como "85.7%" e "indisponivel".
"""
from __future__ import annotations

import ast
import json
import pathlib
import re

import pytest

from src import render
from src.formato import aviso_br, br, encurtar, mes_br
from src.sources import prices
from src.sources.http import SourceUnavailable
from tools import digest

RAIZ = pathlib.Path(__file__).resolve().parents[1]


def test_stooq_em_html_vira_mensagem_e_nao_marcacao(monkeypatch):
    monkeypatch.setattr(prices, "get", lambda *a, **k: b"\n<!DOCTYPE html><html><body>x</body></html>")
    with pytest.raises(SourceUnavailable, match="página HTML") as e:
        prices._via_stooq("spx")
    assert "<" not in str(e.value)


def test_json_embutido_nao_fecha_a_tag_script():
    malicioso = {"detalhe": "</script><script>alert(1)</script>"}
    saida = render._js(malicioso)
    assert "<" not in saida
    assert json.loads(saida) == malicioso, "o dado chega inteiro ao navegador"


def test_texto_da_fonte_passa_pelo_escape():
    corpo = render.TEMPLATE
    assert "function esc(" in corpo
    for trecho in ("esc(e.detalhe)", "esc(a)", "esc(r[1])", "esc(r[5])"):
        assert trecho in corpo, trecho
    assert "(e.detalhe||" not in corpo


def test_aviso_no_email_sai_escapado():
    fonte = pathlib.Path(digest.__file__).read_text(encoding="utf-8")
    assert "{escape(a)}</li>" in fonte and "{escape(m)}</li>" in fonte


@pytest.mark.parametrize("valor, casas, sinal, esperado", [
    (85.7, 1, False, "85,7"), (1234.5, 1, False, "1.234,5"),
    (-0.004, 2, True, "0,00"), (0.004, 2, True, "0,00"), (-0.04, 1, False, "0,0"),
    (-0.006, 2, True, "-0,01"), (0.31, 2, True, "+0,31"), (-1.2, 1, True, "-1,2"),
])
def test_br(valor, casas, sinal, esperado):
    assert br(valor, casas, sinal) == esperado


@pytest.mark.parametrize("delta, pct, esperado", [
    (-0.001, -0.002, "0,00 (0,00%)"), (0.001, 0.02, "0,00 (+0,02%)"), (-0.35, -1.4, "-0,35 (-1,40%)"),
])
def test_delta_do_email_que_arredonda_a_zero_sai_sem_sinal(delta, pct, esperado):
    assert digest._linha_delta({"delta": delta, "delta_pct": pct}) == esperado


def test_pagina_tambem_tira_o_sinal_do_zero():
    assert "replace(/^-(?=[0.,]+$)/, '')" in render.TEMPLATE
    assert "comSinal(v.delta, 2)" in render.TEMPLATE


def test_pagina_usa_travessao_e_nao_dois_hifens():
    corpo = render.TEMPLATE
    visivel = corpo[corpo.index('<div class="wrap">'):corpo.index("const CARTOES")]
    assert not re.search(r"\s--[\s,]", visivel)
    assert "replace(/(\\s)--(?=[\\s,])/g, '$1—')" in corpo, "o texto do status tambem"


def test_separador_e_travessao_e_subtracao_e_sinal_de_menos():
    """"S&P 500 - CAPE" separava e "1/CAPE - juro real" subtraia, com o mesmo sinal."""
    corpo = render.TEMPLATE
    visivel = corpo[corpo.index("<h1>"):corpo.index("const CARTOES")]
    assert " - " not in visivel
    assert "1/CAPE − juro real" in corpo and "1/CAPE - " not in corpo
    assert "S&P 500 — CAPE" in corpo and "S&P 500 - " not in corpo


def test_corte_de_mensagem_respeita_a_palavra():
    msg = "o runner não enxerga o domínio, causa não determinada"
    assert encurtar(msg, 200) == msg
    assert encurtar(msg, 45) == "o runner não enxerga o domínio, causa não…"


def test_aviso_do_email_sem_dois_hifens_nem_data_iso():
    assert aviso_br("não respondeu -- spdji, dado até 2026-09-01") == "não respondeu — spdji, dado até 01/09/2026"


SEM_ACENTO = re.compile(
    r"\b(nao|sao|ate|ultim[oa]|indice|pregoes|indisponivel|primaria|pagina|serie|minimo|"
    r"codigo|numero|[a-z]{3,}(cao|coes))\b", re.IGNORECASE)

ARQUIVO_OU_CAMPO = re.compile(r"\w+\.\w+|\{\w+\}")


@pytest.mark.parametrize("arquivo", ["build.py", *(
    f"sources/{n}.py" for n in ("ativos", "b3", "cvm", "http", "juros", "prices", "shiller", "spdji"))])
def test_mensagens_tem_acento(arquivo):
    arvore = ast.parse((RAIZ / "src" / arquivo).read_text(encoding="utf-8"))
    doc = {id(n.body[0].value) for n in ast.walk(arvore)
           if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body
           and isinstance(n.body[0], ast.Expr)}
    achados = [f"{n.lineno}: {m.group(0)}" for n in ast.walk(arvore)
               if isinstance(n, ast.Constant) and isinstance(n.value, str)
               and id(n) not in doc and " " in n.value
               for m in SEM_ACENTO.finditer(ARQUIVO_OU_CAMPO.sub("", n.value))]
    assert not achados, achados


def test_mes_sai_em_portugues():
    """O diagnostico dizia "max 44,2 em 1999-12"."""
    assert mes_br("1999-12-01") == mes_br("1999-12") == "12/1999"


def test_rodape_diz_quando_a_rotina_roda():
    """Dizia "em dias uteis, as 9h"; ela roda de terca a sabado e atrasa horas."""
    pagina = (RAIZ / "src" / "render.py").read_text(encoding="utf-8")
    assert "dias úteis,\n  às 9h" not in pagina
    assert "programada para as 9h (Brasília)" in pagina

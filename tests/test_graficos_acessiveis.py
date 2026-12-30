"""O canvas é invisível para leitor de tela: cada gráfico precisa de nome."""

from src import render


def test_descricao_registrada_antes_do_primeiro_grafico():
    # Registrado depois, os gráficos da primeira carga ficariam sem descrição.
    pagina = render.TEMPLATE
    assert pagina.index("id: 'descricao'") < pagina.index("new Chart(")


def test_pagina_sem_chart_js_continua_de_pe():
    # O registro fora desta guarda levantaria exceção quando o CDN não responde.
    assert "if (TEM_CHART) Chart.register(" in render.TEMPLATE


def test_descricao_da_nome_ao_canvas():
    assert "setAttribute('role', 'img')" in render.TEMPLATE
    assert "setAttribute('aria-label', 'Gráfico: '" in render.TEMPLATE

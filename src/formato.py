"""Numero em portugues nos textos que vao para o painel e o e-mail.

O painel formata os cartoes no navegador; os textos de status e aviso saem
prontos do Python e traziam "85.7%" ao lado de "85,7%".
"""
from __future__ import annotations


def br(valor: float, casas: int = 1, sinal: bool = False) -> str:
    """1234.5 -> "1.234,5". `sinal=True` escreve o "+" dos positivos."""
    txt = f"{valor:{'+' if sinal else ''},.{casas}f}"
    return txt.translate(str.maketrans(",.", ".,"))

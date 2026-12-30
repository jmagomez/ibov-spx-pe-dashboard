"""Numero em portugues nos textos que vao para o painel e o e-mail.

O painel formata os cartoes no navegador; os textos de status e aviso saem
prontos do Python e traziam "85.7%" ao lado de "85,7%".
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone


def br(valor: float, casas: int = 1, sinal: bool = False) -> str:
    """1234.5 -> "1.234,5". `sinal=True` escreve o "+" dos positivos.

    O que arredonda a zero sai sem sinal: "-0,00%" anuncia uma queda e a desmente.
    """
    txt = f"{valor:{'+' if sinal else ''},.{casas}f}"
    if not re.search(r"[1-9a-z]", txt):
        txt = txt.lstrip("+-")
    return txt.translate(str.maketrans(",.", ".,"))


def contar(n: int, singular: str, plural: str | None = None) -> str:
    """1, "dia" -> "1 dia"; 10, "dia" -> "10 dias". Evita "dia(s)" no texto que o leitor ve."""
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"


def datas_br(texto: str) -> str:
    """2026-12-24 -> 24/12/2026 dentro de um texto. Mesma regra de `dataBR`, na pagina."""
    return re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", r"\3/\2/\1", texto)


def mes_br(data: str) -> str:
    """"1999-12-01" ou "1999-12" -> "12/1999"."""
    return re.sub(r"^(\d{4})-(\d{2}).*$", r"\2/\1", data)


def aviso_br(texto: str) -> str:
    """Aviso do pipeline para o e-mail: datas em portugues e "--" como travessao."""
    return re.sub(r"(?<=\s)--(?=[\s,])", "—", datas_br(texto))


def encurtar(texto: str, limite: int) -> str:
    """Corta em espaco e marca o corte com reticencias.

    `texto[:150]` publicou "causa não det" no lugar de "causa não determinada".
    """
    if len(texto) <= limite:
        return texto
    return texto[:limite].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"


BRASILIA = timezone(timedelta(hours=-3))   # sem horario de verao desde 2019 (Decreto 9.772)


def momento_br(quando: datetime) -> str:
    """Instante com fuso -> "30/12/2026 às 16:00 (Brasília)", o relogio de quem le."""
    return quando.astimezone(BRASILIA).strftime("%d/%m/%Y às %H:%M (Brasília)")

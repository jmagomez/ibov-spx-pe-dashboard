"""A S&P DJI responde HTML, nao planilha: a mensagem tem que dizer isso.

Em 21/12/2026 o diagnostico (run #119) mostrou o que chega do endereco da
planilha: HTTP 403 com 2.011 bytes de HTML e `<title>Error | S&amp</title>`.
Enquanto o status for 403 o `get()` ja levanta; o caso coberto aqui e o
vizinho silencioso -- WAF que responde HTTP 200 com a mesma pagina. Sem a
guarda, o pandas diz "Excel file format cannot be determined, you must specify
an engine manually", que manda procurar defeito no lugar errado.
"""
from __future__ import annotations

import pytest

from src.sources import spdji
from src.sources.http import SourceUnavailable

_PAGINA = (b"<!DOCTYPE html>\n<html>\n<head>\n<title>Error | S&amp</title>\n"
           b"</head>\n<body>Access denied</body>\n</html>\n")


class TestCorpoQueNaoEPlanilha:
    def test_html_com_200_vira_erro_que_nomeia_a_causa(self, monkeypatch):
        monkeypatch.setattr(spdji, "get", lambda *a, **k: _PAGINA)
        with pytest.raises(SourceUnavailable) as exc:
            spdji.fetch_sp500_quarterly_eps()
        msg = str(exc.value)
        assert "NÃO são planilha" in msg
        assert "bloqueio de borda" in msg
        # O tamanho e o inicio do corpo entram na mensagem: sem eles, quem le o
        # diagnostico nao sabe se veio pagina de erro, consentimento ou login.
        assert str(len(_PAGINA)) in msg
        assert "Error | S&amp" in msg

    def test_zip_passa_da_guarda(self, monkeypatch):
        """A guarda nao pode recusar planilha de verdade: zip segue adiante."""
        monkeypatch.setattr(spdji, "get", lambda *a, **k: b"PK\x03\x04lixo")
        with pytest.raises(Exception) as exc:
            spdji.fetch_sp500_quarterly_eps()
        # Falha depois, na leitura -- e nao com a mensagem de bloqueio.
        assert "bloqueio de borda" not in str(exc.value)

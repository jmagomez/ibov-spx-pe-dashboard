"""Em janeiro, o DFP do ano que acabou de comecar nao esta "ausente"."""
from datetime import datetime

import pandas as pd
import pytest

from src import build


@pytest.fixture
def status_dos_lucros(monkeypatch):
    """Roda o estagio da CVM em 04/01/2027, com os anos ausentes informados."""
    class Relogio(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 4, tzinfo=tz)

    def rodar(anos_ausentes):
        def fetch_range(anos, tipo, acoes_out=None):
            df = pd.DataFrame({"data_fim": [pd.Timestamp("2026-09-30")], "lucro": [1.0]})
            df.attrs["anos_ausentes"] = [a for a in anos if a in anos_ausentes]
            return df

        monkeypatch.setattr(build, "datetime", Relogio)
        monkeypatch.setattr(build.cvm, "fetch_range", fetch_range)
        monkeypatch.setattr(build.cvm, "salvar_acoes", lambda acoes: None)
        monkeypatch.setattr(build.cvm, "salvar_cache", lambda df, origem: None)
        status = build.Status()
        build._lucros_cvm(status)
        return status

    return rodar


def test_exercicio_que_acabou_de_comecar_nao_vira_aviso(status_dos_lucros):
    status = status_dos_lucros({2027})
    assert status.avisos == []
    assert status.dfp_ausentes == []


def test_exercicio_encerrado_sem_dfp_continua_avisado(status_dos_lucros):
    status = status_dos_lucros({2026, 2027})
    assert status.dfp_ausentes == [2026]
    assert "Exercício 2026 sem DFP" in status.avisos[0]

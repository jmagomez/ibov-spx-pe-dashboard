"""O silêncio de dois círculos cinza — e o que passou a dizer o porquê.

Caso real (23/12/2026): o diagnóstico foi procurado numa execução e os dois
passos apareceram pulados, 0s, sem uma linha de explicação. O `update.yml` tem
o passo do diagnóstico (`if: inputs.diagnostico == 'sim'`) e uma nota que
explica a ausência — mas a nota só fala em disparo MANUAL
(`github.event_name == 'workflow_dispatch' && inputs.diagnostico != 'sim'`).
Numa execução por `push` ou por agendamento os dois são pulados, e a interface
não diz nada.

O defeito era da nota que eu mesmo escrevi: ela cobria um dos dois jeitos de
não haver diagnóstico. `tools/summary.py` roda com `if: always()`, então é ele
quem pode responder sempre — e a resposta vai para o Step Summary, que é a
primeira tela da execução, em vez do fundo de um log.
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import sys

import pytest

# Carregado por caminho, como em tests/test_digest.py: `tools/` nao e pacote, e
# transforma-lo em um so para este teste mudaria o import que `diagnostico.py`
# faz dos seus vizinhos em tempo de execucao.
_SPEC = importlib.util.spec_from_file_location(
    "summary", pathlib.Path(__file__).resolve().parents[1] / "tools" / "summary.py")
summary = importlib.util.module_from_spec(_SPEC)
sys.modules["summary"] = summary
_SPEC.loader.exec_module(summary)


@pytest.fixture(autouse=True)
def _ambiente_limpo(monkeypatch):
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)


def _com_evento(monkeypatch, tmp_path, evento, entradas=None):
    monkeypatch.setenv("GITHUB_EVENT_NAME", evento)
    if entradas is not None:
        p = tmp_path / "evento.json"
        p.write_text(json.dumps({"inputs": entradas}), encoding="utf-8")
        monkeypatch.setenv("GITHUB_EVENT_PATH", str(p))


def test_fora_do_actions_nao_diz_nada(monkeypatch):
    """Rodando na máquina de alguém não há execução sobre a qual falar."""
    assert summary.secao_do_diagnostico() == []


def test_disparo_manual_com_sim_aponta_para_o_passo(monkeypatch, tmp_path):
    _com_evento(monkeypatch, tmp_path, "workflow_dispatch", {"diagnostico": "sim"})
    texto = "".join(summary.secao_do_diagnostico())
    assert "Rodou nesta execucao" in texto
    assert "Nao rodou" not in texto


def test_disparo_manual_sem_sim_diz_qual_entrada_veio(monkeypatch, tmp_path):
    _com_evento(monkeypatch, tmp_path, "workflow_dispatch", {"diagnostico": "nao"})
    texto = "".join(summary.secao_do_diagnostico())
    assert "**Nao rodou**" in texto
    assert "diagnostico='nao'" in texto


@pytest.mark.parametrize("evento", ["push", "schedule"])
def test_execucao_nao_manual_explica_o_silencio(monkeypatch, tmp_path, evento):
    """O caso que a nota do workflow não cobria — e o motivo deste arquivo."""
    _com_evento(monkeypatch, tmp_path, evento)
    texto = "".join(summary.secao_do_diagnostico())
    assert "**Nao rodou**" in texto
    assert f"`{evento}`" in texto
    # E não basta dizer que não rodou: tem de dizer como obter.
    assert "Run workflow" in texto and "`sim`" in texto


def test_payload_ilegivel_nao_derruba_o_resumo(monkeypatch, tmp_path):
    """Resumo que estoura por causa de um JSON torto apaga a informação toda."""
    p = tmp_path / "evento.json"
    p.write_text("{ isto nao e json", encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(p))
    texto = "".join(summary.secao_do_diagnostico())
    assert "**Nao rodou**" in texto

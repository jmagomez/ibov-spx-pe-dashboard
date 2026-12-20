"""Diagnostico da S&P Dow Jones Indices, fonte PRIMARIA do LPA do S&P 500.

Nao corrige nada. Mede, da rede do runner, o que o endereco da planilha
"S&P 500 Earnings and Estimate Report" devolve AGORA, e separa tres causas que
o `status.json` confunde numa frase so ("S&P DJI indisponivel"):

  1. rede  -- DNS, TCP ou TLS nao fecham, ou o host nao responde no prazo;
  2. acesso -- o host responde, mas com HTML (403/503 de WAF, pagina de
     consentimento, redirecionamento para portal de login). O corpo nao e
     planilha nenhuma, e o tamanho pode ate parecer razoavel;
  3. layout -- a planilha chega inteira e o leitor nao acha a coluna de EPS
     trimestral (a S&P muda a disposicao das abas de tempos em tempos).

As tres pedem correcoes opostas -- esperar, trocar de endereco ou reescrever o
leitor --, e e por isso que a distincao vale um modulo. Existe por causa de
16-19/12/2026: quatro execucoes seguidas com o LPA vindo da fonte SUBSTITUTA
(planilha de Shiller, coluna E, LPA 12m interpolado do trimestral), com o
denominador do P/E parado em 01/06/2026 enquanto o 3T26 ja estava fechado. O
estagio dizia "S&P DJI indisponivel" e nada mais: a excecao da fonte primaria
morria num `log.warning`.

O que ja se sabe, de 20/12/2026, quando a excecao passou a ser registrada: e
**HTTP 403**. Ou seja, nem rede nem layout -- o host RECUSA o pedido. Falta
saber se a recusa e por pedido (cabecalhos) ou por faixa de IP do runner, e e
exatamente essa a pergunta que este modulo responde.

Uso: python tools/diagnostico_spdji.py
Contrato (igual ao `diagnostico_juros.py`): so le, imprime, e nao grava em
`data/processed`.
"""
from __future__ import annotations

import io
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import requests  # noqa: E402

from src.config import SPDJI_EPS_XLSX  # noqa: E402
from src.sources import shiller, spdji  # noqa: E402
from src.sources.http import UA, SourceUnavailable, diagnosticar  # noqa: E402

# Enderecos a medir. O primeiro e o de producao; o segundo e o host legado da
# S&P (us.spindices.com), que durante anos redirecionou para o atual -- se o
# redirecionamento tiver sido desligado, isso aparece aqui, e nao em palpite.
# Nao ha mais nenhum candidato "inventado": endereco que ninguem publicou nao
# vira plano B.
CANDIDATOS = (
    SPDJI_EPS_XLSX,
    "https://us.spindices.com/documents/additional-material/sp-500-eps-est.xlsx",
)

# Assinaturas de conteudo. xlsx e um zip; qualquer coisa que comece com '<' e
# pagina, nao planilha -- e e justamente o caso que o `raise_for_status()` nao
# pega quando o WAF devolve 200.
_ASSINATURAS = ((b"PK\x03\x04", "xlsx/zip"), (b"\xd0\xcf\x11\xe0", "xls antigo (OLE2)"),
                (b"<!DOC", "HTML"), (b"<html", "HTML"), (b"<?xml", "XML"))


def _assinatura(head: bytes) -> str:
    for prefixo, nome in _ASSINATURAS:
        if head[:len(prefixo)].lower() == prefixo.lower():
            return nome
    return "desconhecida"


def _cabecalho(titulo: str) -> None:
    print("=" * 72 + f"\n{titulo}\n" + "=" * 72)


# Dois conjuntos de cabecalhos, para separar bloqueio POR IP de bloqueio POR
# PEDIDO. O segundo nao tem nada de clandestino: e o Referer da propria pagina
# publica que hospeda o link e o Accept que um navegador manda ao baixar xlsx --
# o mesmo que o coletor da B3 ja faz. Se os dois levarem 403, a conclusao e que
# o host recusa a faixa de IP do runner, e isso e informacao: o plano B passa a
# ser a fonte substituta declarada, nao um ajuste de cabecalho.
CABECALHOS = {
    "padrao da coleta": {"User-Agent": UA, "Accept": "*/*"},
    "navegador": {
        "User-Agent": UA,
        "Accept": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,"
                   "application/vnd.ms-excel,*/*;q=0.8"),
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.spglobal.com/spdji/en/indices/equity/sp-500/",
    },
}


def medir_endereco(url: str, rotulo: str = "padrao da coleta") -> None:
    """Conexao por etapa e, se o host responder, o que exatamente ele mandou."""
    print(f"  [{rotulo}] {diagnosticar(url)}")
    t0 = time.monotonic()
    try:
        r = requests.get(url, headers=CABECALHOS[rotulo],
                         timeout=(12, 60), allow_redirects=True)
    except Exception as exc:  # noqa: BLE001
        print(f"    GET: FALHA {type(exc).__name__}: {str(exc)[:200]} "
              f"({time.monotonic() - t0:.1f}s)")
        return
    corpo = r.content or b""
    print(f"    GET: HTTP {r.status_code}, {len(corpo)} bytes, "
          f"content-type={r.headers.get('Content-Type', '?')!r}, "
          f"assinatura={_assinatura(corpo)} ({time.monotonic() - t0:.1f}s)")
    if r.history:
        print("    redirecionamentos: "
              + " -> ".join(f"{h.status_code} {h.url[:80]}" for h in r.history)
              + f" -> {r.url[:80]}")
    # O corpo so vira evidencia quando NAO e planilha: dizer "403 do WAF" exige
    # mostrar a pagina que veio no lugar.
    if _assinatura(corpo) != "xlsx/zip":
        texto = corpo[:400].decode("utf-8", "replace").replace("\n", " ")
        print(f"    inicio do corpo: {texto!r}")
        for pista in ("cloudflare", "captcha", "access denied", "forbidden",
                      "bot", "incapsula", "akamai", "not found"):
            if pista in texto.lower():
                print(f"    PISTA: a resposta menciona {pista!r}")


def medir_leitura() -> None:
    """A coleta de producao, com os timeouts de producao, e o que ela diz."""
    t0 = time.monotonic()
    try:
        q = spdji.fetch_sp500_quarterly_eps()
    except SourceUnavailable as exc:
        print(f"  fetch_sp500_quarterly_eps: FALHA {exc.resumo()} "
              f"({time.monotonic() - t0:.1f}s)\n    {str(exc)[:400]}")
        return
    except Exception as exc:  # noqa: BLE001
        print(f"  fetch_sp500_quarterly_eps: FALHA {type(exc).__name__}: {str(exc)[:300]}")
        return
    print(f"  fetch_sp500_quarterly_eps: OK {len(q)} trimestres, "
          f"{q.index.min().date()}..{q.index.max().date()}, colunas {list(q.columns)} "
          f"({time.monotonic() - t0:.1f}s)")
    print(f"    ultimos 4: {q.tail(4).round(2).to_dict(orient='index')}")


def medir_abas() -> None:
    """Quando a planilha CHEGA mas nao serve, o problema e de layout.

    Aqui esta a diferenca entre "a S&P mudou a planilha" e "o download falhou":
    lista as abas e diz, aba por aba, o que o leitor achou -- ou por que
    desistiu dela.
    """
    try:
        raw = requests.get(SPDJI_EPS_XLSX, headers={"User-Agent": UA}, timeout=(12, 60)).content
        xls = pd.ExcelFile(io.BytesIO(raw))
    except Exception as exc:  # noqa: BLE001
        print(f"  planilha nao abriu: {type(exc).__name__}: {str(exc)[:200]}")
        return
    print(f"  abas: {xls.sheet_names}")
    for aba in xls.sheet_names:
        try:
            df = xls.parse(aba, header=None)
            parsed = spdji._scan_for_quarterly_eps(df)
            print(f"    {aba!r}: {len(parsed)} linhas, colunas {list(parsed.columns)}, "
                  f"ate {parsed.index.max().date()}")
        except Exception as exc:  # noqa: BLE001
            print(f"    {aba!r}: {type(exc).__name__}: {str(exc)[:160]}")


def medir_substituta() -> None:
    """De quanto e a defasagem que a fonte substituta impoe, hoje.

    Sem este numero o diagnostico nao diz qual e a URGENCIA: se o LPA da
    Shiller estiver no mesmo trimestre da S&P, a queda custa pouco; se estiver
    dois trimestres atras, o P/E publicado tem um denominador que ja envelheceu
    o suficiente para mudar a leitura.
    """
    try:
        eps = shiller.fetch_eps_ttm()
    except Exception as exc:  # noqa: BLE001
        print(f"  Shiller (substituta): FALHA {type(exc).__name__}: {str(exc)[:200]}")
        return
    ultima = eps.dropna().index.max()
    hoje = pd.Timestamp.utcnow().tz_localize(None).normalize()
    print(f"  Shiller (substituta): LPA 12m ate {ultima.date()} "
          f"({(hoje - ultima).days} dias), espelho {str(eps.attrs.get('espelho', ''))[-60:]!r}")


def main() -> int:
    _cabecalho("S&P DJI -- enderecos, etapa por etapa")
    for url in CANDIDATOS:
        for rotulo in CABECALHOS:
            medir_endereco(url, rotulo)
    _cabecalho("S&P DJI -- coleta com os timeouts de producao")
    medir_leitura()
    _cabecalho("S&P DJI -- abas da planilha (so se ela chegar)")
    medir_abas()
    _cabecalho("Fonte substituta -- quanto custa a queda")
    medir_substituta()
    return 0


if __name__ == "__main__":
    sys.exit(main())

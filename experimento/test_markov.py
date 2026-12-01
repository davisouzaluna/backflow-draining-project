#!/usr/bin/env python3
"""Testes do pipeline retrospectivo. Rode: python3 test_markov.py  (sem pytest)."""
import io
import os
import tempfile
import zipfile

import numpy as np
import pandas as pd

import dados_historicos as dh
import previsao_markov as pm

falhas = 0


def check(cond, msg):
    global falhas
    if not cond:
        print("FALHOU:", msg)
        falhas += 1


def test_classes():
    c = pm.classificar([0.0, 2.2, 8.3, 8.4, 60.0, np.nan], pm.BORDAS_CHUVA)
    check(list(c) == [0, 1, 1, 2, 4, -1], f"classes de chuva {list(c)}")
    m = pm.classificar([1.9, 2.0, 2.69, 2.7], pm.BORDAS_MARE)
    check(list(m) == [0, 1, 1, 2], f"classes de mare {list(m)}")


def test_markov_linhas_somam_1():
    d = pm.preparar(pm.gerar_sinteticos(anos=6, seed=3))
    cad = pm.CadeiaChuva().ajustar(d)
    for g in (0, 1):
        check(np.allclose(cad.matriz(g).sum(axis=1), 1.0), "linhas da matriz somam 1")


def test_sem_vazamento_de_futuro():
    d = pm.preparar(pm.gerar_sinteticos(anos=8, seed=4))
    pred = pm.avaliar(d, min_treino=3)
    check(pred["ano"].min() == d["ano"].min() + 3, "primeiro ano de teste vem depois de 3 anos de treino")
    # a previsao de um dia nao pode mudar se eu alterar a chuva desse dia
    d2 = d.copy()
    alvo = d2.index[d2["data"] == pd.Timestamp(f"{int(pred['ano'].max())}-06-15")][0]
    d2.loc[alvo, ["chuva_24h_mm"]] = 500.0
    d2 = pm.preparar(d2.drop(columns=["c", "m", "c_ant", "chuva_ant_mm", "saz_ant", "ano", "y"]))
    p1 = pm.avaliar(d, min_treino=3)
    p2 = pm.avaliar(d2, min_treino=3)
    a = p1.loc[p1["data"] == d.loc[alvo, "data"], "prev_markov_chuva_mare"].iloc[0]
    b = p2.loc[p2["data"] == d.loc[alvo, "data"], "prev_markov_chuva_mare"].iloc[0]
    check(abs(a - b) < 1e-12, "previsao do dia nao depende da chuva do proprio dia")


def test_recupera_efeito_da_mare():
    d = pm.preparar(pm.gerar_sinteticos(anos=11, seed=1))
    pred = pm.avaliar(d)
    prob, binarias, comp = pm.resumir(pred)
    r = comp.set_index("comparacao").loc["diag: chuva+mare - so chuva (tabela)"]
    check(r["dAUC"] > 0, "com efeito da mare, chuva+mare ganha em AUC")
    _, lrt, p = pm.teste_lrt_mare(d)
    check(p < 0.01, f"LRT detecta o efeito da mare (p={p:.4f})")


def test_inmet():
    cab = ("REGIAO:;NE\nUF:;PE\nESTACAO:;RECIFE\nCODIGO (WMO):;A301\nLATITUDE:;-8,05\n"
           "LONGITUDE:;-34,95\nALTITUDE:;10\nDATA DE FUNDACAO:;2003-01-01\n")
    linhas = ["Data;Hora UTC;PRECIPITAÇÃO TOTAL, HORÁRIO (mm);PRESSAO (mB);"]
    for h in range(24):
        v = "-9999" if h == 5 else ("10,5" if h == 15 else "0,0")   # 15 UTC = 12 h local
        linhas.append(f"2019-05-28;{h:02d}00 UTC;{v};1010,0;")
    texto = cab + "\n".join(linhas) + "\n"
    with tempfile.TemporaryDirectory() as t:
        z = os.path.join(t, "2019.zip")
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("INMET_NE_PE_A301_RECIFE_01-01-2019_A_31-12-2019.CSV", texto.encode("latin-1"))
            zf.writestr("INMET_NE_PE_A999_OUTRA_01-01-2019_A_31-12-2019.CSV", texto.replace("10,5", "99").encode("latin-1"))
        h = dh.ler_inmet([z], "A301")
        d = dh.chuva_diaria_de_horaria(h)
    # UTC-3: as horas 03..23 UTC caem no dia 28 local e 00..02 UTC caem no dia 27
    check(abs(d.loc["2019-05-28", "chuva_24h_mm"] - 10.5) < 1e-9, f"soma do dia local {d}")
    check(d.loc["2019-05-28", "chuva_max_1h_mm"] == 10.5, "maior chuva em 1 h")


def test_montar_diario():
    chuva = pd.DataFrame({"chuva_24h_mm": [1.0, 20.0, 0.0], "chuva_max_1h_mm": np.nan},
                         index=pd.to_datetime(["2020-05-01", "2020-05-02", "2020-05-03"]))
    mare = pd.Series([2.1, 2.4, 1.9], index=chuva.index, name="mare_max_m")
    alag = pd.DataFrame({"alag": [1], "registros": [3], "bairros_mare": [1]},
                        index=pd.to_datetime(["2020-05-02"]))
    d = dh.montar_diario(chuva, mare, alag)
    check(list(d["alag"]) == [0, 1, 0] and list(d["registros"]) == [0, 3, 0], "juncao por data")
    d = pm.rotular_tolerancia(d)
    check(list(d["alag_t1"]) == [1, 1, 0], f"tolerancia de 1 dia {list(d['alag_t1'])}")


if __name__ == "__main__":
    for nome, f in list(globals().items()):
        if nome.startswith("test_") and callable(f):
            f()
    print("OK: todos os testes passaram" if falhas == 0 else f"{falhas} falha(s)")
    raise SystemExit(1 if falhas else 0)

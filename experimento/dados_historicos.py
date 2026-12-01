"""Monta a tabela diaria (chuva, mare, alagamento) para a avaliacao retrospectiva.

Entradas:
  - chuva horaria do INMET (zip anual do portal, estacao A301 Recife) OU um CSV
    proprio com as colunas data,chuva_mm (um valor por dia);
  - tabuas de mare no formato do repositorio (data,hora,altura), varios anos;
  - dias_alagamento.csv gerado por preparar_defesa_civil.py (Defesa Civil).

Saida: um CSV com uma linha por dia:
  data, chuva_24h_mm, chuva_max_1h_mm, mare_max_m, alag, registros, bairros_mare

Uso pela linha de comando: veja `python previsao_markov.py montar --help`.
"""
import io
import re
import unicodedata
import zipfile

import numpy as np
import pandas as pd

from sensor_stats import carregar_tabua

UTC_OFFSET_H = -3          # Recife: UTC-3, sem horario de verao
MIN_HORAS_VALIDAS = 18     # abaixo disso o dia fica sem chuva (NaN)


def _sem_acento(txt):
    return unicodedata.normalize("NFKD", txt).encode("ascii", "ignore").decode().upper()


def _ler_inmet_texto(texto):
    """Le um CSV horario do INMET (8 linhas de cabecalho, ';', virgula decimal)."""
    linhas = texto.splitlines()
    cab = {}
    for ln in linhas[:8]:
        if ":" in ln:
            k, _, v = ln.partition(":")
            cab[_sem_acento(k).strip()] = v.strip(";").strip()
    # a linha de colunas comeca com "Data;" (o cabecalho tem "DATA DE FUNDACAO:", que nao serve)
    i = next((j for j, ln in enumerate(linhas) if re.match(r"\s*DATA\s*;", _sem_acento(ln))), 8)
    df = pd.read_csv(io.StringIO("\n".join(linhas[i:])), sep=";", dtype=str,
                     engine="python", index_col=False, on_bad_lines="skip")
    df.columns = [_sem_acento(str(c)).strip() for c in df.columns]
    col_chuva = next(c for c in df.columns if c.startswith("PRECIPITACAO"))
    col_data = df.columns[0]
    col_hora = df.columns[1]

    data = pd.to_datetime(df[col_data].str.replace("/", "-"), errors="coerce")
    hhmm = df[col_hora].fillna("").str.replace(r"\D", "", regex=True).str[:4].str.zfill(4)
    hora = pd.to_timedelta(hhmm.str[:2].astype(float) * 60 + hhmm.str[2:].astype(float), unit="m")
    utc = data + hora
    chuva = pd.to_numeric(df[col_chuva].str.replace(",", "."), errors="coerce")
    chuva = chuva.where(chuva > -9000)           # -9999 = ausente
    horario = pd.DataFrame({"instante_local": utc + pd.Timedelta(hours=UTC_OFFSET_H),
                            "chuva_mm": chuva}).dropna(subset=["instante_local"])
    return horario, cab


def ler_inmet(caminhos, codigo="A301"):
    """Junta arquivos .zip ou .csv do INMET e devolve a chuva horaria local.

    Em zips com varias estacoes, so entram os membros cujo nome ou cabecalho
    contem `codigo`.
    """
    partes = []
    for cam in caminhos:
        if str(cam).lower().endswith(".zip"):
            with zipfile.ZipFile(cam) as z:
                for nome in z.namelist():
                    if not nome.lower().endswith(".csv"):
                        continue
                    if codigo.upper() not in nome.upper():
                        continue
                    texto = z.read(nome).decode("latin-1")
                    partes.append(_ler_inmet_texto(texto)[0])
        else:
            texto = open(cam, encoding="latin-1").read()
            h, cab = _ler_inmet_texto(texto)
            if codigo.upper() in str(cab.get("CODIGO (WMO)", "")).upper() or codigo.upper() in str(cam).upper():
                partes.append(h)
    if not partes:
        raise ValueError(f"nenhum arquivo do INMET com a estacao {codigo}")
    h = pd.concat(partes).drop_duplicates("instante_local").sort_values("instante_local")
    return h.set_index("instante_local")["chuva_mm"]


def chuva_diaria_de_horaria(horaria):
    """chuva_24h (soma do dia civil local) e maior chuva em 1 h do dia."""
    dia = horaria.index.normalize()
    g = horaria.groupby(dia)
    out = pd.DataFrame({"chuva_24h_mm": g.sum(min_count=1),
                        "chuva_max_1h_mm": g.max(),
                        "n_horas": g.count()})
    out.loc[out["n_horas"] < MIN_HORAS_VALIDAS, ["chuva_24h_mm", "chuva_max_1h_mm"]] = np.nan
    return out.drop(columns="n_horas")


def ler_chuva_diaria_csv(caminho):
    """CSV proprio: colunas data,chuva_mm (e opcionalmente chuva_max_1h_mm)."""
    d = pd.read_csv(caminho)
    d["data"] = pd.to_datetime(d["data"])
    d = d.set_index("data").sort_index()
    d = d.rename(columns={"chuva_mm": "chuva_24h_mm"})
    if "chuva_max_1h_mm" not in d:
        d["chuva_max_1h_mm"] = np.nan
    return d[["chuva_24h_mm", "chuva_max_1h_mm"]]


def mare_diaria(caminhos):
    """Maior preamar de cada dia, juntando as tabuas de varios anos."""
    t = pd.concat([carregar_tabua(c) for c in caminhos]).drop_duplicates("instante")
    t["dia"] = t["instante"].dt.tz_localize(None).dt.normalize()
    return t.groupby("dia")["altura"].max().rename("mare_max_m")


def ler_dias_alagamento(caminho, min_registros=1):
    d = pd.read_csv(caminho)
    d["data"] = pd.to_datetime(d["data"])
    d = d.set_index("data").sort_index()
    d["alag"] = (d["registros"] >= min_registros).astype(int)
    return d[["alag", "registros", "bairros_mare"]]


def montar_diario(chuva_dia, mare_dia, alag_dias, inicio=None, fim=None):
    """Uma linha por dia do periodo coberto por chuva e mare."""
    idx = chuva_dia.index.intersection(mare_dia.index)
    if inicio:
        idx = idx[idx >= pd.Timestamp(inicio)]
    if fim:
        idx = idx[idx <= pd.Timestamp(fim)]
    d = pd.DataFrame(index=idx.sort_values())
    d = d.join(chuva_dia).join(mare_dia).join(alag_dias)
    d["alag"] = d["alag"].fillna(0).astype(int)
    d["registros"] = d["registros"].fillna(0).astype(int)
    d["bairros_mare"] = d["bairros_mare"].fillna(0).astype(int)
    d.index.name = "data"
    return d.reset_index()


def relatorio_cobertura(d):
    """Texto curto sobre o que falta, antes de rodar a avaliacao."""
    linhas = [f"dias: {len(d)} ({d['data'].min():%Y-%m-%d} a {d['data'].max():%Y-%m-%d})",
              f"dias sem chuva (NaN): {int(d['chuva_24h_mm'].isna().sum())}",
              f"dias sem mare (NaN): {int(d['mare_max_m'].isna().sum())}",
              f"dias com alagamento: {int(d['alag'].sum())} ({100 * d['alag'].mean():.1f}%)"]
    por_ano = d.groupby(d["data"].dt.year)["alag"].agg(["sum", "size"])
    linhas.append("alagamentos por ano: " + ", ".join(f"{a}:{int(r['sum'])}" for a, r in por_ano.iterrows()))
    if (por_ano["sum"] == 0).any():
        anos = ", ".join(str(a) for a in por_ano.index[por_ano["sum"] == 0])
        linhas.append(f"ATENCAO: anos sem nenhum alagamento ({anos}); confira se o CSV do ano existe e esta completo.")
    return "\n".join(linhas)

#!/usr/bin/env python3
"""Avaliacao retrospectiva do sensor e previsao de alagamento por cadeia de Markov.

Pergunta central (hipotese do artigo): a mare alta REDUZ a chuva necessaria para
alagar, de modo que chuva + mare identifica dias de alagamento melhor que a chuva
sozinha?

Dois usos, ambos sobre a tabela diaria (data, chuva_24h_mm, mare_max_m, alag):

  1. DIAGNOSTICO (o que o sensor faz): dado a chuva e a mare do dia, qual a
     probabilidade de alagamento? Compara regra do sensor, tabela chuva, tabela
     chuva+mare e regressao logistica de Firth.
  2. PREVISAO para o dia seguinte: a mare de amanha ja esta na tabua, so a chuva
     e incerta. Uma cadeia de Markov de 1a ordem nas classes de chuva (Souza et al.,
     2012) preve a chuva de amanha a partir da de hoje; a probabilidade de alagar
     e a soma, sobre as classes, de P(classe amanha | hoje) * P(alaga | classe, mare).

A validacao e temporal ("walk-forward" por ano): treina nos anos anteriores e testa
no ano seguinte. Nunca embaralhe dias.

Subcomandos:
  montar     junta INMET + tabuas + Defesa Civil em dados_diarios.csv
  avaliar    roda as duas avaliacoes e grava tabelas em --saida
  sintetico  gera dados falsos so para testar o pipeline (NAO sao resultados)

Exemplos:
  python previsao_markov.py sintetico --saida /tmp/sint.csv
  python previsao_markov.py avaliar --diario /tmp/sint.csv --saida /tmp/res
  python previsao_markov.py montar --inmet inmet/*.zip --mare tabuas/*.csv \\
      --alag dias_alagamento.csv --saida dados_diarios.csv
"""
import argparse
import os
import sys

import numpy as np
import pandas as pd
from scipy import stats
from sklearn.metrics import roc_auc_score

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sensor_stats import firth_logit, risco_offline  # noqa: E402

# Faixas de chuva diaria do Recife (Souza, Azevedo e Araujo, 2012), em mm.
BORDAS_CHUVA = (2.2, 8.4, 18.6, 55.3)
NOMES_CHUVA = ["seco", "fraca", "moderada", "forte", "muito forte"]
# Mare (m, datum DHN): abaixo de H; entre H e a mare que alaga sozinha; acima.
BORDAS_MARE = (2.0, 2.7)
NOMES_MARE = ["< 2,0 m", "2,0 a 2,7 m", ">= 2,7 m"]
FORCA_PRIOR = 5.0          # pseudo-observacoes do prior na tabela de alagamento
ALPHA_MARKOV = 1.0         # suavizacao de Laplace na matriz de transicao


# ---------------------------------------------------------------- classes

def classificar(x, bordas):
    """Indice da classe de cada valor; -1 onde falta dado."""
    x = np.asarray(x, float)
    c = np.digitize(x, bordas)
    return np.where(np.isnan(x), -1, c)


def estacao_chuvosa(datas):
    """1 em marco-agosto (quadra chuvosa do litoral leste do Nordeste), 0 no resto."""
    m = pd.DatetimeIndex(datas).month
    return ((m >= 3) & (m <= 8)).astype(int)


def preparar(d, rotulo="alag", bordas_chuva=BORDAS_CHUVA, bordas_mare=BORDAS_MARE):
    """Acrescenta classes e as variaveis do dia anterior. Exige dias seguidos."""
    d = d.copy()
    d["data"] = pd.to_datetime(d["data"])
    d = d.sort_values("data").reset_index(drop=True)
    d["y"] = d[rotulo].astype(int)
    d["c"] = classificar(d["chuva_24h_mm"], bordas_chuva)
    d["m"] = classificar(d["mare_max_m"], bordas_mare)
    seguido = d["data"].diff().dt.days.eq(1)
    d["c_ant"] = np.where(seguido, d["c"].shift(1), -1).astype(int)
    d["chuva_ant_mm"] = np.where(seguido, d["chuva_24h_mm"].shift(1), np.nan)
    d["saz_ant"] = estacao_chuvosa(d["data"] - pd.Timedelta(days=1))
    d["ano"] = d["data"].dt.year
    return d


def rotular_tolerancia(d):
    """alag_t1: alagamento no dia ou no dia seguinte (a equipe pode chegar depois)."""
    d = d.sort_values("data").copy()
    prox = d["alag"].shift(-1).fillna(0)
    d["alag_t1"] = ((d["alag"] + prox) > 0).astype(int)
    return d


# ---------------------------------------------------------------- modelos

class CadeiaChuva:
    """Cadeia de Markov de 1a ordem nas classes de chuva, por estacao do ano."""

    def __init__(self, k=len(NOMES_CHUVA), alpha=ALPHA_MARKOV, sazonal=True):
        self.k, self.alpha, self.sazonal = k, alpha, sazonal
        self.cont = np.zeros((2, k, k))

    def ajustar(self, d):
        ok = (d["c_ant"] >= 0) & (d["c"] >= 0)
        g = d.loc[ok, "saz_ant"].to_numpy() if self.sazonal else np.zeros(ok.sum(), int)
        for gi, a, b in zip(g, d.loc[ok, "c_ant"], d.loc[ok, "c"]):
            self.cont[gi, a, b] += 1
        return self

    def matriz(self, g=0):
        c = self.cont[g] + self.alpha
        return c / c.sum(axis=1, keepdims=True)

    def linhas(self, c_ant, saz):
        """Distribuicao da classe de hoje dado ontem (linhas, uma por dia)."""
        g = saz if self.sazonal else np.zeros_like(saz)
        P = np.stack([self.matriz(0), self.matriz(1)])
        return P[g, c_ant]


class TabelaAlagamento:
    """P(alaga | classe de chuva, classe de mare), com encolhimento ao pai.

    Cada celula (c, m) e encolhida para P(alaga | c); essa, para a taxa global.
    Com `usa_mare=False` a tabela so tem a chuva.
    """

    def __init__(self, usa_mare=True, forca=FORCA_PRIOR, kc=len(NOMES_CHUVA), km=len(NOMES_MARE)):
        self.usa_mare, self.forca, self.kc, self.km = usa_mare, forca, kc, km
        self.T = np.zeros((kc, km))

    def ajustar(self, c, m, y):
        ok = (c >= 0) & (m >= 0)
        c, m, y = c[ok], m[ok], np.asarray(y)[ok]
        g = (y.sum() + 0.5) / (len(y) + 1.0)
        pc = np.zeros(self.kc)
        for i in range(self.kc):
            s = c == i
            pc[i] = (y[s].sum() + self.forca * g) / (s.sum() + self.forca)
        for i in range(self.kc):
            for j in range(self.km):
                if self.usa_mare:
                    s = (c == i) & (m == j)
                    self.T[i, j] = (y[s].sum() + self.forca * pc[i]) / (s.sum() + self.forca)
                else:
                    self.T[i, j] = pc[i]
        return self

    def prob(self, c, m):
        out = np.full(len(c), np.nan)
        ok = (c >= 0) & (m >= 0)
        out[ok] = self.T[c[ok], m[ok]]
        return out


def _padronizar(X, ref):
    mu, sd = np.nanmean(ref, axis=0), np.nanstd(ref, axis=0)
    sd = np.where(sd == 0, 1.0, sd)
    return (X - mu) / sd, mu, sd


class LogisticaFirth:
    """Regressao logistica de Firth (estavel com eventos raros)."""

    def __init__(self, colunas, interacao=False):
        self.colunas, self.interacao = colunas, interacao

    def _X(self, d, mu=None, sd=None):
        cols = []
        for c in self.colunas:
            v = d[c].to_numpy(float)
            cols.append(np.log1p(np.clip(v, 0, None)) if c.startswith("chuva") else v)
        X = np.column_stack(cols)
        if mu is None:
            X, mu, sd = _padronizar(X, X)
        else:
            X = (X - mu) / sd
        if self.interacao and X.shape[1] >= 2:
            X = np.column_stack([X, X[:, 0] * X[:, 1]])
        return X, mu, sd

    def ajustar(self, d):
        ok = d[self.colunas].notna().all(axis=1)
        X, self.mu, self.sd = self._X(d[ok])
        self.beta, self.se, self.ll = firth_logit(X, d.loc[ok, "y"].to_numpy())
        return self

    def prob(self, d):
        ok = d[self.colunas].notna().all(axis=1).to_numpy()
        out = np.full(len(d), np.nan)
        if ok.any():
            X, _, _ = self._X(d[ok], self.mu, self.sd)
            z = self.beta[0] + X @ self.beta[1:]
            out[ok] = 1 / (1 + np.exp(-np.clip(z, -30, 30)))
        return out


# ---------------------------------------------------------------- metricas

def conf(y, p):
    y, p = np.asarray(y, bool), np.asarray(p, bool)
    return (int((y & p).sum()), int((~y & p).sum()), int((y & ~p).sum()), int((~y & ~p).sum()))


def metricas_bin(y, p):
    tp, fp, fn, tn = conf(y, p)
    div = lambda a, b: a / b if b else np.nan  # noqa: E731
    pod, pofd = div(tp, tp + fn), div(fp, fp + tn)
    return {"TP": tp, "FP": fp, "FN": fn, "TN": tn, "POD": pod,
            "FAR": div(fp, tp + fp), "CSI": div(tp, tp + fp + fn),
            "TSS": pod - pofd if not (np.isnan(pod) or np.isnan(pofd)) else np.nan}


def limiar_tss(y, p):
    """Limiar de probabilidade que maximiza o TSS no treino."""
    y = np.asarray(y, bool)
    ok = ~np.isnan(p)
    cand = np.unique(p[ok])
    melhor, lim = -2.0, 0.5
    for t in cand:
        tss = metricas_bin(y[ok], p[ok] >= t)["TSS"]
        if not np.isnan(tss) and tss >= melhor:
            melhor, lim = tss, t
    return lim


def metricas_prob(y, p, p_clim):
    y, p = np.asarray(y, float), np.asarray(p, float)
    ok = ~np.isnan(p)
    y, p, pc = y[ok], np.clip(p[ok], 1e-6, 1 - 1e-6), np.asarray(p_clim)[ok]
    brier = float(np.mean((p - y) ** 2))
    bref = float(np.mean((pc - y) ** 2))
    auc = roc_auc_score(y, p) if 0 < y.sum() < len(y) else np.nan
    ll = float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))
    return {"n": int(ok.sum()), "eventos": int(y.sum()), "Brier": brier,
            "BSS_vs_clima": 1 - brier / bref if bref else np.nan, "AUC": auc, "logloss": ll}


def bootstrap_diferenca(y, p1, p2, bloco=14, B=2000, seed=0):
    """IC 95% de (modelo 1 - modelo 2) em Brier e AUC, com blocos de `bloco` dias."""
    y, p1, p2 = (np.asarray(v, float) for v in (y, p1, p2))
    ok = ~(np.isnan(p1) | np.isnan(p2))
    y, p1, p2 = y[ok], p1[ok], p2[ok]
    n = len(y)
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(n / bloco))
    db, da = [], []
    for _ in range(B):
        ini = rng.integers(0, max(n - bloco, 1), nb)
        idx = np.concatenate([np.arange(i, min(i + bloco, n)) for i in ini])[:n]
        yy = y[idx]
        db.append(np.mean((p1[idx] - yy) ** 2) - np.mean((p2[idx] - yy) ** 2))
        if 0 < yy.sum() < len(yy):
            da.append(roc_auc_score(yy, p1[idx]) - roc_auc_score(yy, p2[idx]))
    q = lambda v: tuple(np.percentile(v, [2.5, 97.5])) if len(v) else (np.nan, np.nan)  # noqa: E731
    return {"dBrier": float(np.mean((p1 - y) ** 2) - np.mean((p2 - y) ** 2)), "dBrier_ic95": q(db),
            "dAUC": (roc_auc_score(y, p1) - roc_auc_score(y, p2)) if 0 < y.sum() < n else np.nan,
            "dAUC_ic95": q(da), "n": int(n), "eventos": int(y.sum())}


def teste_lrt_mare(d):
    """A mare melhora o ajuste alem da chuva? LRT de Firth: chuva vs chuva+mare+interacao (2 gl)."""
    ok = d[["chuva_24h_mm", "mare_max_m"]].notna().all(axis=1)
    x = d[ok]
    y = x["y"].to_numpy()
    c = np.log1p(np.clip(x["chuva_24h_mm"].to_numpy(), 0, None))
    m = x["mare_max_m"].to_numpy()
    c, m = (c - c.mean()) / (c.std() or 1), (m - m.mean()) / (m.std() or 1)
    b0, _, ll0 = firth_logit(c[:, None], y)
    b1, se1, ll1 = firth_logit(np.column_stack([c, m, c * m]), y)
    lrt = max(0.0, 2 * (ll1 - ll0))
    tab = pd.DataFrame({"coef": b1, "OR_por_dp": np.exp(b1), "se": se1},
                       index=["intercepto", "chuva", "mare", "chuva_x_mare"])
    return tab, lrt, float(stats.chi2.sf(lrt, 2))


# ---------------------------------------------------------------- avaliacao

def _clima(tr, te):
    """Taxa de alagamento no treino, por estacao do ano (prob. de referencia)."""
    g = tr["y"].mean()
    por = tr.groupby(estacao_chuvosa(tr["data"]))["y"].mean()
    s = estacao_chuvosa(te["data"])
    return np.array([por.get(i, g) for i in s])


def prob_previsao(cad, tabela, d):
    """P(alaga hoje) = sum_c P(classe hoje = c | ontem) * P(alaga | c, mare de hoje)."""
    ok = (d["c_ant"] >= 0).to_numpy() & (d["m"] >= 0).to_numpy()
    out = np.full(len(d), np.nan)
    if ok.any():
        L = cad.linhas(d["c_ant"].to_numpy()[ok], d["saz_ant"].to_numpy()[ok])
        m = d["m"].to_numpy()[ok]
        out[ok] = np.sum(L * tabela.T[:, m].T, axis=1)
    return out


def avaliar(d, min_treino=3, sazonal=True):
    """Walk-forward por ano. Devolve previsoes de cada modelo para todos os anos de teste."""
    anos = sorted(d["ano"].unique())
    saidas = []
    for ano in anos:
        tr, te = d[d["ano"] < ano], d[d["ano"] == ano]
        if tr["ano"].nunique() < min_treino or len(te) == 0:
            continue
        r = pd.DataFrame({"data": te["data"].to_numpy(), "ano": ano, "y": te["y"].to_numpy()})
        r["clima"] = _clima(tr, te)

        # --- diagnostico: chuva e mare do proprio dia
        t_c = TabelaAlagamento(usa_mare=False).ajustar(tr["c"].to_numpy(), tr["m"].to_numpy(), tr["y"])
        t_cm = TabelaAlagamento(usa_mare=True).ajustar(tr["c"].to_numpy(), tr["m"].to_numpy(), tr["y"])
        r["diag_tabela_chuva"] = t_c.prob(te["c"].to_numpy(), te["m"].to_numpy())
        r["diag_tabela_chuva_mare"] = t_cm.prob(te["c"].to_numpy(), te["m"].to_numpy())
        for nome, cols, inter in (("diag_logit_chuva", ["chuva_24h_mm"], False),
                                  ("diag_logit_chuva_mare", ["chuva_24h_mm", "mare_max_m"], True)):
            try:
                r[nome] = LogisticaFirth(cols, inter).ajustar(tr).prob(te)
            except Exception:
                r[nome] = np.nan
        # limiares de probabilidade escolhidos no treino
        for nome, t in (("diag_tabela_chuva", t_c), ("diag_tabela_chuva_mare", t_cm)):
            ptr = t.prob(tr["c"].to_numpy(), tr["m"].to_numpy())
            r[nome + "_lim"] = limiar_tss(tr["y"].to_numpy(), ptr)
        # regras fixas do sensor (binarias)
        r["regra_v1_R5_H2"] = (risco_offline(te["chuva_24h_mm"], te["mare_max_m"], 5.0, 2.0) >= 3).astype(float)
        r["regra_combinada_R8.4_H2"] = (risco_offline(te["chuva_24h_mm"], te["mare_max_m"], 8.4, 2.0) >= 3).astype(float)
        r["regra_3_condicoes"] = (risco_offline(te["chuva_24h_mm"], te["mare_max_m"], 8.4, 2.0,
                                                chuva_extrema=50.0, mare_extrema=2.7) >= 3).astype(float)
        r["regra_so_chuva_8.4"] = (te["chuva_24h_mm"].to_numpy() >= 8.4).astype(float)
        r["regra_so_chuva_50"] = (te["chuva_24h_mm"].to_numpy() >= 50.0).astype(float)
        r["regra_so_mare_2.7"] = (te["mare_max_m"].to_numpy() >= 2.7).astype(float)

        # --- previsao para o proprio dia a partir do dia anterior + mare da tabua
        cad = CadeiaChuva(sazonal=sazonal).ajustar(tr)
        r["prev_markov_chuva"] = prob_previsao(cad, t_c, te)
        r["prev_markov_chuva_mare"] = prob_previsao(cad, t_cm, te)
        r["prev_persistencia_chuva_mare"] = t_cm.prob(te["c_ant"].to_numpy(), te["m"].to_numpy())
        for nome, cols, inter in (("prev_logit_chuva", ["chuva_ant_mm"], False),
                                  ("prev_logit_chuva_mare", ["chuva_ant_mm", "mare_max_m"], True)):
            try:
                r[nome] = LogisticaFirth(cols, inter).ajustar(tr).prob(te)
            except Exception:
                r[nome] = np.nan
        r["prev_markov_chuva_mare_lim"] = limiar_tss(tr["y"].to_numpy(), prob_previsao(cad, t_cm, tr))
        saidas.append(r)
    if not saidas:
        raise ValueError("poucos anos: reduza --min_treino ou traga mais anos de dados")
    return pd.concat(saidas, ignore_index=True)


def resumir(pred):
    """Tabelas de metricas probabilisticas e binarias, e comparacoes pareadas."""
    y = pred["y"].to_numpy()
    prob_cols = [c for c in pred if c.startswith(("diag_tabela", "diag_logit", "prev_")) and not c.endswith("_lim")]
    rows = []
    for c in ["clima"] + prob_cols:
        rows.append({"modelo": c, **metricas_prob(y, pred[c], pred["clima"])})
    prob = pd.DataFrame(rows)

    rows = []
    for c in [c for c in pred if c.startswith("regra_")]:
        rows.append({"regra": c, **metricas_bin(y, pred[c] > 0)})
    for c in ("diag_tabela_chuva", "diag_tabela_chuva_mare", "prev_markov_chuva_mare"):
        lim = pred[c + "_lim"] if (c + "_lim") in pred else pd.Series(0.5, index=pred.index)
        rows.append({"regra": c + " (limiar do treino)", **metricas_bin(y, pred[c].to_numpy() >= lim.to_numpy())})
    binarias = pd.DataFrame(rows)

    pares = {"diag: chuva+mare - so chuva (tabela)": ("diag_tabela_chuva_mare", "diag_tabela_chuva"),
             "diag: chuva+mare - so chuva (logit)": ("diag_logit_chuva_mare", "diag_logit_chuva"),
             "prev: Markov chuva+mare - Markov so chuva": ("prev_markov_chuva_mare", "prev_markov_chuva"),
             "prev: Markov chuva+mare - persistencia": ("prev_markov_chuva_mare", "prev_persistencia_chuva_mare"),
             "prev: Markov chuva+mare - clima": ("prev_markov_chuva_mare", "clima")}
    comp = []
    for nome, (a, b) in pares.items():
        comp.append({"comparacao": nome, **bootstrap_diferenca(y, pred[a], pred[b])})
    return prob, binarias, pd.DataFrame(comp)


# ---------------------------------------------------------------- sinteticos

def gerar_sinteticos(anos=11, inicio=2014, seed=0, mare_importa=True):
    """Dados FALSOS com chuva em cadeia de Markov, mare de sizigia e alagamento por logit.

    Servem so para conferir que o codigo roda e recupera um efeito conhecido.
    """
    rng = np.random.default_rng(seed)
    datas = pd.date_range(f"{inicio}-01-01", periods=int(round(365.25 * anos)), freq="D")
    n = len(datas)
    saz = estacao_chuvosa(datas)
    chuva = np.zeros(n)
    molhado = False
    for i in range(n):
        p = (0.70 if saz[i] else 0.45) if molhado else (0.30 if saz[i] else 0.08)
        molhado = rng.random() < p
        if molhado:
            v = rng.gamma(0.55, 22.0 if saz[i] else 9.0)
            chuva[i] = v * (3.0 if rng.random() < 0.02 else 1.0)
    d = np.arange(n)
    mare = 2.05 + 0.40 * np.cos(2 * np.pi * d / 14.77) + 0.12 * np.cos(2 * np.pi * d / 182.6) \
        + rng.normal(0, 0.05, n)
    ef = mare - 2.0
    beta_m = 2.2 if mare_importa else 0.0
    beta_i = 0.9 if mare_importa else 0.0
    z = -7.6 + 1.55 * np.log1p(chuva) + beta_m * ef + beta_i * np.log1p(chuva) * ef
    p = 1 / (1 + np.exp(-z))
    alag = (rng.random(n) < p).astype(int)
    return pd.DataFrame({"data": datas, "chuva_24h_mm": chuva.round(1), "chuva_max_1h_mm": np.nan,
                         "mare_max_m": mare.round(2), "alag": alag,
                         "registros": alag * 5, "bairros_mare": 0})


# ---------------------------------------------------------------- saida

def _fmt(x, nd=3):
    return "-" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:.{nd}f}"


def texto_resumo(d, pred, prob, binarias, comp, tab_lrt, lrt, p_lrt, cad):
    L = []
    L.append(f"Dias: {len(d)} | alagamentos: {int(d['y'].sum())} ({100 * d['y'].mean():.1f}%)")
    L.append(f"Anos de teste: {[int(a) for a in sorted(pred['ano'].unique())]} | dias de teste: {len(pred)} | "
             f"eventos de teste: {int(pred['y'].sum())}")
    if pred["y"].sum() < 30:
        L.append("ATENCAO: menos de 30 eventos no teste. Os intervalos serao largos; nao conclua nada forte.")
    L.append("\nTeste de razao de verossimilhanca (Firth), todos os dias: a mare melhora o ajuste "
             f"alem da chuva?  LRT={lrt:.2f} (2 gl), p={p_lrt:.4f}")
    L.append(tab_lrt.round(3).to_string())
    L.append("\nMetricas probabilisticas (teste walk-forward):")
    L.append(prob.round(3).to_string(index=False))
    L.append("\nMetricas binarias:")
    L.append(binarias.round(3).to_string(index=False))
    L.append("\nDiferencas pareadas (IC 95% por bootstrap em blocos de 14 dias):")
    for _, r in comp.iterrows():
        L.append(f"  {r['comparacao']}: dBrier={_fmt(r['dBrier'], 4)} IC {tuple(round(float(v), 4) for v in r['dBrier_ic95'])}"
                 f" | dAUC={_fmt(r['dAUC'])} IC {tuple(round(float(v), 3) for v in r['dAUC_ic95'])}")
    L.append("  (dBrier < 0 e dAUC > 0 favorecem o primeiro modelo; so vale se o IC nao contem 0)")
    L.append("\nMatriz de transicao da chuva (ontem -> hoje), estacao chuvosa:")
    L.append(pd.DataFrame(cad.matriz(1), index=NOMES_CHUVA, columns=NOMES_CHUVA).round(3).to_string())
    return "\n".join(L)


def figuras(saida, cad, tab_cm):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(1, 2, figsize=(11, 4.2))
    paineis = ((ax[0], cad.matriz(1), "Chuva: ontem (linha) -> hoje (coluna), estacao chuvosa", NOMES_CHUVA),
               (ax[1], tab_cm, "P(alaga | classe de chuva, classe de mare)", NOMES_MARE))
    for a, M, tit, rot_x in paineis:
        im = a.imshow(M, cmap="Blues", vmin=0)
        a.set_title(tit, fontsize=9)
        a.set_xticks(range(M.shape[1]))
        a.set_xticklabels(rot_x, rotation=30, ha="right", fontsize=8)
        a.set_yticks(range(M.shape[0]))
        a.set_yticklabels(NOMES_CHUVA, fontsize=8)
        for i in range(M.shape[0]):
            for j in range(M.shape[1]):
                a.text(j, i, f"{M[i, j]:.2f}", ha="center", va="center", fontsize=7,
                       color="white" if M[i, j] > 0.5 * M.max() else "black")
        fig.colorbar(im, ax=a, shrink=0.8)
    fig.tight_layout()
    fig.savefig(os.path.join(saida, "markov_e_tabela.png"), dpi=160)
    plt.close(fig)


def cmd_avaliar(a):
    d = pd.read_csv(a.diario)
    d["data"] = pd.to_datetime(d["data"])
    if a.rotulo == "alag_t1":
        d = rotular_tolerancia(d)
    d = preparar(d, rotulo=a.rotulo)
    d = d[d["data"].dt.year.between(a.ano_ini, a.ano_fim)] if a.ano_ini else d
    pred = avaliar(d, min_treino=a.min_treino, sazonal=not a.sem_sazonal)
    prob, binarias, comp = resumir(pred)
    tab_lrt, lrt, p_lrt = teste_lrt_mare(d)
    cad = CadeiaChuva(sazonal=not a.sem_sazonal).ajustar(d)
    tcm = TabelaAlagamento(True).ajustar(d["c"].to_numpy(), d["m"].to_numpy(), d["y"])
    os.makedirs(a.saida, exist_ok=True)
    pred.to_csv(os.path.join(a.saida, "predicoes.csv"), index=False)
    prob.to_csv(os.path.join(a.saida, "metricas_prob.csv"), index=False)
    binarias.to_csv(os.path.join(a.saida, "metricas_binarias.csv"), index=False)
    comp.to_csv(os.path.join(a.saida, "comparacoes.csv"), index=False)
    pd.DataFrame(cad.matriz(1), index=NOMES_CHUVA, columns=NOMES_CHUVA).to_csv(
        os.path.join(a.saida, "matriz_transicao_chuvosa.csv"))
    pd.DataFrame(cad.matriz(0), index=NOMES_CHUVA, columns=NOMES_CHUVA).to_csv(
        os.path.join(a.saida, "matriz_transicao_seca.csv"))
    pd.DataFrame(tcm.T, index=NOMES_CHUVA, columns=NOMES_MARE).to_csv(
        os.path.join(a.saida, "tabela_alagamento.csv"))
    cont = pd.DataFrame({"n": pd.crosstab(d.loc[d["c"] >= 0, "c"], d.loc[d["m"] >= 0, "m"]).stack(),
                         "alag": d[(d["c"] >= 0) & (d["m"] >= 0)].groupby(["c", "m"])["y"].sum()}).fillna(0)
    cont.to_csv(os.path.join(a.saida, "contagens_por_celula.csv"))
    texto = texto_resumo(d, pred, prob, binarias, comp, tab_lrt, lrt, p_lrt, cad)
    open(os.path.join(a.saida, "resumo.txt"), "w", encoding="utf-8").write(texto + "\n")
    if a.figuras:
        figuras(a.saida, cad, tcm.T)  # tcm.T = matriz (classes de chuva x classes de mare)
    print(texto)
    print(f"\nArquivos em {a.saida}/")


def cmd_montar(a):
    import glob
    from dados_historicos import (chuva_diaria_de_horaria, ler_chuva_diaria_csv, ler_dias_alagamento,
                                  ler_inmet, mare_diaria, montar_diario, relatorio_cobertura)
    expand = lambda pats: [f for p in pats for f in sorted(glob.glob(p))]  # noqa: E731
    if a.inmet:
        chuva = chuva_diaria_de_horaria(ler_inmet(expand(a.inmet), a.estacao))
    else:
        chuva = ler_chuva_diaria_csv(a.chuva_csv)
    mare = mare_diaria(expand(a.mare))
    alag = ler_dias_alagamento(a.alag, a.min_registros)
    d = montar_diario(chuva, mare, alag, a.inicio, a.fim)
    d = rotular_tolerancia(d)
    d.to_csv(a.saida, index=False)
    print(relatorio_cobertura(d))
    print(f"\nGravado: {a.saida}")


def cmd_sintetico(a):
    d = gerar_sinteticos(a.anos, a.inicio, a.seed, mare_importa=not a.sem_efeito_mare)
    d.to_csv(a.saida, index=False)
    print(f"{len(d)} dias, {int(d['alag'].sum())} alagamentos -> {a.saida}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)

    m = sp.add_parser("montar", help="junta INMET + mare + Defesa Civil em dados_diarios.csv")
    m.add_argument("--inmet", nargs="+", help="zips/CSVs anuais do INMET (aceita curingas)")
    m.add_argument("--chuva_csv", help="alternativa ao INMET: CSV data,chuva_mm (ex.: CEMADEN diario)")
    m.add_argument("--estacao", default="A301", help="codigo INMET da estacao (Recife = A301)")
    m.add_argument("--mare", nargs="+", required=True, help="tabuas de mare (data,hora,altura), uma por ano")
    m.add_argument("--alag", required=True, help="dias_alagamento.csv de preparar_defesa_civil.py")
    m.add_argument("--min_registros", type=int, default=1, help="registros minimos para contar o dia como alagamento")
    m.add_argument("--inicio")
    m.add_argument("--fim")
    m.add_argument("--saida", default="dados_diarios.csv")
    m.set_defaults(f=cmd_montar)

    v = sp.add_parser("avaliar", help="avaliacao retrospectiva walk-forward")
    v.add_argument("--diario", required=True)
    v.add_argument("--saida", default="resultados")
    v.add_argument("--rotulo", choices=["alag", "alag_t1"], default="alag",
                   help="alag_t1 aceita o alagamento no dia seguinte (equipe chega depois)")
    v.add_argument("--min_treino", type=int, default=3, help="anos minimos de treino antes do 1o ano de teste")
    v.add_argument("--ano_ini", type=int)
    v.add_argument("--ano_fim", type=int, default=9999)
    v.add_argument("--sem_sazonal", action="store_true", help="uma matriz de Markov so, sem separar estacao chuvosa")
    v.add_argument("--figuras", action="store_true")
    v.set_defaults(f=cmd_avaliar)

    s = sp.add_parser("sintetico", help="dados falsos para testar o pipeline")
    s.add_argument("--anos", type=int, default=11)
    s.add_argument("--inicio", type=int, default=2014)
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--sem_efeito_mare", action="store_true", help="gera dados em que a mare NAO importa")
    s.add_argument("--saida", default="dados_sinteticos.csv")
    s.set_defaults(f=cmd_sintetico)

    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()

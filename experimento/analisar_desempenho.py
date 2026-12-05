"""Analise do experimento de desempenho do sensor virtual.

Uso:
    python3 experimento/analisar_desempenho.py <pasta>            # projeto completo
    python3 experimento/analisar_desempenho.py <pasta> --piloto   # so o piloto

Le <pasta>/corridas/N<n>_r<r>/ (gravadas por rodar_desempenho.sh) e grava em
<pasta>/analise/:
    por_corrida.csv, por_nivel.csv, resumo.txt,
    tabela_desempenho.tex (linhas da tabela), fig_desempenho.pdf/.png

Metodo (Jain, 1991):
  - media por nivel com IC de 95% (t de Student, r-1 graus de liberdade), sec. 13.2;
  - diferenca de cada nivel para N = 0 (observacoes nao pareadas), sec. 13.4.2;
  - ANOVA de um fator, cap. 20;
  - validacao por modelo (sec. 3.1): regressao linear da CPU por ciclo em N
    com os niveis ate --ajuste_ate e previsao dos niveis maiores (cap. 14);
  - piloto: numero de repeticoes para a precisao desejada, sec. 13.9.1.
"""
import argparse
import json
import math
import os
import re
import sys

import numpy as np
import pandas as pd
from scipy import stats

ETAPAS = ["leitura_ms", "reg_feedback_ms", "relatorio_ms", "log_ms", "publicacao_ms"]
NOME_ETAPA = {"leitura_ms": "coleta, interpretacao e regra",
              "reg_feedback_ms": "registro do contexto (trava)",
              "relatorio_ms": "relatorio no terminal",
              "log_ms": "registro no CSV",
              "publicacao_ms": "publicacao MQTT"}

# Metricas por corrida que entram na comparacao entre niveis.
PRINCIPAIS = {
    "cpu_ciclo_ms": "CPU do sensor por ciclo (ms)",
    "ciclo_media_ms": "duracao media do ciclo (ms)",
    "ciclo_p95_ms": "p95 da duracao do ciclo (ms)",
    "trava_media_ms": "espera media na trava (ms)",
    "rss_mb": "memoria residente (MB)",
}


# ---------------------------------------------------------------- leitura

def ler_corrida(pasta, aquecimento):
    m = re.match(r"N(\d+)_r(\d+)$", os.path.basename(pasta))
    if not m or not os.path.exists(os.path.join(pasta, "concluida")):
        return None
    n, r = int(m.group(1)), int(m.group(2))
    with open(os.path.join(pasta, "carga_resumo.json")) as f:
        resumo = json.load(f)
    ini, fim = resumo["inicio_epoch"], resumo["fim_epoch"]

    cic = pd.read_csv(os.path.join(pasta, "desempenho_ciclos.csv"))
    cic["fim_s"] = cic["epoch_ms"] / 1000.0
    cic["ini_periodo_s"] = cic["fim_s"].shift(1)
    cic = cic.iloc[aquecimento:]
    cic = cic[(cic["ini_periodo_s"] >= ini) & (cic["fim_s"] <= fim)]
    if len(cic) < 3:
        raise SystemExit(f"{pasta}: so {len(cic)} ciclos na janela de medicao; "
                         "aumente DURACAO_S ou reduza o aquecimento")
    t0, t1 = cic["ini_periodo_s"].iloc[0], cic["fim_s"].iloc[-1]

    fb_todos = pd.read_csv(os.path.join(pasta, "desempenho_feedback.csv"))
    fb = fb_todos[(fb_todos["epoch_ms"] / 1000.0 >= t0) & (fb_todos["epoch_ms"] / 1000.0 <= t1)]

    d = {"N": n, "rep": r, "ciclos": len(cic), "janela_s": t1 - t0,
         "conectados": resumo["conectados"], "enviadas": resumo["respostas"]}
    tot = cic["total_ms"]
    d["ciclo_media_ms"] = tot.mean()
    d["ciclo_p95_ms"] = tot.quantile(0.95)
    d["ciclo_max_ms"] = tot.max()
    for e in ETAPAS:
        d[e] = cic[e].mean()
    d["trava_media_ms"] = cic["reg_feedback_ms"].mean()
    d["trava_p95_ms"] = cic["reg_feedback_ms"].quantile(0.95)
    d["cpu_ciclo_ms"] = cic["cpu_processo_ms"].mean()
    d["cpu_thread_ms"] = cic["cpu_thread_ms"].mean()
    d["cpu_pct"] = 100.0 * cic["cpu_processo_ms"].sum() / 1000.0 / (t1 - t0)
    d["rss_mb"] = cic["rss_kb"].mean() / 1024.0
    d["rss_max_mb"] = cic["rss_kb"].max() / 1024.0
    d["conf_por_ciclo"] = cic["confirmacoes"].mean()
    d["descartadas"] = int(cic["descartadas"].sum())
    d["medicao_ms"] = cic["medicao_ms"].mean()
    d["processadas"] = len(fb_todos)
    d["processadas_frac"] = len(fb_todos) / resumo["respostas"] if resumo["respostas"] else math.nan
    if len(fb):
        us = fb["duracao_us"]
        d["trat_media_ms"] = us.mean() / 1000.0
        d["trat_p50_ms"] = us.quantile(0.50) / 1000.0
        d["trat_p95_ms"] = us.quantile(0.95) / 1000.0
        d["aceitas_frac"] = fb["aceito"].mean()
    else:
        d["trat_media_ms"] = d["trat_p50_ms"] = d["trat_p95_ms"] = d["aceitas_frac"] = math.nan

    # Conferencia externa (amostrar_proc.py): CPU acumulada lida em /proc.
    d["cpu_externa_razao"] = math.nan
    caminho = os.path.join(pasta, "proc.csv")
    if os.path.exists(caminho):
        pr = pd.read_csv(caminho)
        if len(pr) > 2 and pr["epoch"].iloc[0] <= t0 and pr["epoch"].iloc[-1] >= t1:
            ext = np.interp([t0, t1], pr["epoch"], pr["cpu_s"])
            interno = cic["cpu_processo_ms"].sum() / 1000.0
            if interno > 0:
                d["cpu_externa_razao"] = (ext[1] - ext[0]) / interno

    # Motivos de rejeicao (feedback_log.csv do proprio sensor; usuarios sinteticos).
    caminho = os.path.join(pasta, "feedback_log.csv")
    motivos = {}
    if os.path.exists(caminho):
        fl = pd.read_csv(caminho, dtype={"rejeicao": str})
        fl = fl[(fl["epoch"] >= math.floor(t0)) & (fl["epoch"] <= math.ceil(t1))]
        rot = np.where(fl["aceito"] == 1, "aceita", fl["rejeicao"].fillna("?"))
        motivos = pd.Series(rot).value_counts().to_dict()
    d["motivos"] = json.dumps(motivos, ensure_ascii=False)
    return d


# ------------------------------------------------------------ estatistica

def ic95(x):
    x = np.asarray(x, dtype=float)
    x = x[~np.isnan(x)]
    n = len(x)
    if n == 0:
        return math.nan, math.nan, 0
    if n == 1:
        return x[0], math.nan, 1
    return x.mean(), stats.t.ppf(0.975, n - 1) * x.std(ddof=1) / math.sqrt(n), n


def diferenca_nao_pareada(a, b):
    """Jain 13.4.2: media de a - b, IC de 95% com graus de liberdade efetivos."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        return math.nan, math.nan, math.nan
    va, vb = a.var(ddof=1) / na, b.var(ddof=1) / nb
    s = math.sqrt(va + vb)
    if s == 0:
        return a.mean() - b.mean(), 0.0, math.inf
    gl = (va + vb) ** 2 / (va ** 2 / (na + 1) + vb ** 2 / (nb + 1)) - 2
    gl = max(gl, 1.0)
    return a.mean() - b.mean(), stats.t.ppf(0.975, gl) * s, gl


def anova_um_fator(df, col):
    """Jain cap. 20: alocacao da variacao entre o fator (N) e o erro."""
    g = df[["N", col]].dropna()
    grupos = [v[col].values for _, v in g.groupby("N")]
    if len(grupos) < 2 or min(len(x) for x in grupos) < 2:
        return None
    media = g[col].mean()
    ssa = sum(len(x) * (x.mean() - media) ** 2 for x in grupos)
    sse = sum(((x - x.mean()) ** 2).sum() for x in grupos)
    sst = ssa + sse
    a, total = len(grupos), len(g)
    gla, gle = a - 1, total - a
    if sse == 0:
        return {"pct_N": 100.0, "pct_erro": 0.0, "F": math.inf, "p": 0.0}
    f = (ssa / gla) / (sse / gle)
    return {"pct_N": 100 * ssa / sst, "pct_erro": 100 * sse / sst, "F": f,
            "p": stats.f.sf(f, gla, gle)}


def regressao(df, col, ajuste_ate):
    """Jain cap. 14: y = b0 + b1 N com os niveis <= ajuste_ate; previsao com
    intervalo de 95% para a media de m observacoes futuras em cada nivel maior."""
    base = df[df["N"] <= ajuste_ate][["N", col]].dropna()
    if base["N"].nunique() < 2 or len(base) < 3:
        return None
    x, y = base["N"].values.astype(float), base[col].values
    n = len(x)
    b1, b0 = np.polyfit(x, y, 1)
    res = y - (b0 + b1 * x)
    se = math.sqrt((res ** 2).sum() / (n - 2))
    sxx = ((x - x.mean()) ** 2).sum()
    t = stats.t.ppf(0.975, n - 2)
    s_b1 = se / math.sqrt(sxx)
    r2 = 1 - (res ** 2).sum() / ((y - y.mean()) ** 2).sum() if n > 2 else math.nan
    prev = []
    for nivel, g in df[df["N"] > ajuste_ate].groupby("N"):
        m = g[col].notna().sum()
        yhat = b0 + b1 * nivel
        s_pred = se * math.sqrt(1.0 / m + 1.0 / n + (nivel - x.mean()) ** 2 / sxx)
        med, meia, _ = ic95(g[col])
        prev.append({"N": int(nivel), "previsto": yhat, "meia_previsao": t * s_pred,
                     "medido": med, "meia_medido": meia,
                     "dentro": abs(med - yhat) <= t * s_pred})
    return {"b0": b0, "b1": b1, "meia_b1": t * s_b1, "r2": r2, "n": n,
            "ajuste_ate": ajuste_ate, "previsoes": prev}


# ---------------------------------------------------------------- saidas

def virgula(v, casas=2):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "--"
    return f"{v:.{casas}f}".replace(".", ",")


def tabela_latex(nivel, caminho):
    linhas = ["% N & duracao do ciclo (ms) & CPU por ciclo (ms) & tratamento p95 (ms)"
              " & memoria (MB) & aceitas (%)"]
    for _, r in nivel.iterrows():
        linhas.append(
            f"{int(r['N'])} & {virgula(r['ciclo_media_ms'])} $\\pm$ {virgula(r['ciclo_media_ms_ic'])}"
            f" & {virgula(r['cpu_ciclo_ms'])} $\\pm$ {virgula(r['cpu_ciclo_ms_ic'])}"
            f" & {virgula(r['trat_p95_ms'], 3)}"
            f" & {virgula(r['rss_mb'], 1)}"
            f" & {virgula(100 * r['aceitas_frac'], 1)} \\\\")
    with open(caminho, "w") as f:
        f.write("\n".join(linhas) + "\n")


def figura(nivel, reg, caminho):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    tinta, tinta2, grade = "#191919", "#666666", "#e3e3e3"
    azul, laranja = "#257de0", "#f47230"
    plt.rcParams.update({"font.family": "serif", "font.size": 8, "axes.edgecolor": tinta2,
                         "axes.labelcolor": tinta, "xtick.color": tinta2,
                         "ytick.color": tinta2, "axes.linewidth": 0.6})
    fmt = FuncFormatter(lambda v, _: f"{v:g}".replace(".", ","))
    x = nivel["N"].values
    fig, (a, b) = plt.subplots(1, 2, figsize=(4.8, 2.0))

    a.errorbar(x, nivel["cpu_ciclo_ms"], yerr=nivel["cpu_ciclo_ms_ic"], fmt="o", ms=4,
               color=azul, ecolor=azul, elinewidth=1, capsize=2, zorder=3)
    if reg:
        xs = np.linspace(0, x.max(), 50)
        a.plot(xs, reg["b0"] + reg["b1"] * xs, "--", color=tinta2, lw=1, zorder=2)
        a.annotate(f"ajuste com N $\\leq$ {reg['ajuste_ate']}", xy=(xs[-1], reg["b0"] + reg["b1"] * xs[-1]),
                   xytext=(-4, 6), textcoords="offset points", ha="right", color=tinta2, fontsize=7)
    a.set_xlabel("clientes que respondem (N)")
    a.set_ylabel("CPU por ciclo (ms)")
    a.set_title("(a)", fontsize=8, color=tinta)

    b.errorbar(x, nivel["ciclo_media_ms"], yerr=nivel["ciclo_media_ms_ic"], fmt="o-", ms=4,
               color=azul, ecolor=azul, lw=1, elinewidth=1, capsize=2, label="média")
    b.errorbar(x, nivel["ciclo_p95_ms"], yerr=nivel["ciclo_p95_ms_ic"], fmt="s--", ms=4,
               color=laranja, ecolor=laranja, lw=1, elinewidth=1, capsize=2, label="p95")
    b.annotate("p95", xy=(x[-1], nivel["ciclo_p95_ms"].iloc[-1]), xytext=(4, 0),
               textcoords="offset points", va="center", color=tinta, fontsize=7)
    b.annotate("média", xy=(x[-1], nivel["ciclo_media_ms"].iloc[-1]), xytext=(4, 0),
               textcoords="offset points", va="center", color=tinta, fontsize=7)
    b.legend(frameon=False, fontsize=7, loc="upper left")
    b.set_xlabel("clientes que respondem (N)")
    b.set_ylabel("duração do ciclo (ms)")
    b.set_title("(b)", fontsize=8, color=tinta)

    # Rotula so os niveis que nao encostam no anterior (0, 1 e 10 ficam colados).
    rotulos, ultimo = [], None
    for v in x:
        if ultimo is None or v - ultimo >= 0.08 * x.max():
            rotulos.append(f"{v:g}")
            ultimo = v
        else:
            rotulos.append("")
    for ax in (a, b):
        ax.set_xticks(x)
        ax.set_xticklabels(rotulos)
        ax.yaxis.set_major_formatter(fmt)
        ax.set_ylim(bottom=0)
        ax.grid(axis="y", color=grade, lw=0.5)
        ax.set_axisbelow(True)
        for lado in ("top", "right"):
            ax.spines[lado].set_visible(False)
    b.set_xlim(right=x.max() * 1.15 if x.max() > 0 else 1)
    fig.tight_layout()
    fig.savefig(caminho + ".pdf")
    fig.savefig(caminho + ".png", dpi=200)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pasta")
    ap.add_argument("--aquecimento", type=int, default=2, help="ciclos iniciais descartados")
    ap.add_argument("--ajuste_ate", type=int, default=50, help="maior N usado no ajuste do modelo")
    ap.add_argument("--piloto", action="store_true")
    ap.add_argument("--precisao", type=float, default=5.0, help="precisao desejada (%%) no piloto")
    a = ap.parse_args()

    raiz = os.path.join(a.pasta, "corridas")
    if not os.path.isdir(raiz):
        sys.exit(f"nao achei {raiz}")
    linhas = [ler_corrida(os.path.join(raiz, p), a.aquecimento) for p in sorted(os.listdir(raiz))]
    df = pd.DataFrame([x for x in linhas if x is not None]).sort_values(["N", "rep"])
    if df.empty:
        sys.exit("nenhuma corrida concluida")
    saida = os.path.join(a.pasta, "analise")
    os.makedirs(saida, exist_ok=True)
    df.to_csv(os.path.join(saida, "por_corrida.csv"), index=False)

    cols = list(PRINCIPAIS) + ETAPAS + ["trava_p95_ms", "cpu_thread_ms", "cpu_pct", "rss_max_mb",
                                        "conf_por_ciclo", "trat_media_ms", "trat_p50_ms",
                                        "trat_p95_ms", "aceitas_frac", "medicao_ms",
                                        "processadas_frac", "cpu_externa_razao"]
    nivel = []
    for n, g in df.groupby("N"):
        d = {"N": n, "corridas": len(g), "ciclos": int(g["ciclos"].sum())}
        for c in cols:
            d[c], d[c + "_ic"], _ = ic95(g[c])
        nivel.append(d)
    nivel = pd.DataFrame(nivel)
    nivel.to_csv(os.path.join(saida, "por_nivel.csv"), index=False)

    out = []
    p = out.append
    p("ANALISE DO EXPERIMENTO DE DESEMPENHO DO SENSOR VIRTUAL")
    p(f"pasta: {os.path.abspath(a.pasta)}")
    p(f"corridas: {len(df)}; ciclos descartados no inicio de cada corrida: {a.aquecimento}")
    p("")
    p("1. MEDIA POR NIVEL (IC de 95%, t de Student; Jain sec. 13.2)")
    for _, r in nivel.iterrows():
        p(f"  N = {int(r['N'])} ({int(r['corridas'])} corridas, {int(r['ciclos'])} ciclos)")
        for c, nome in PRINCIPAIS.items():
            p(f"    {nome:34s} {virgula(r[c], 3):>9s} +- {virgula(r[c + '_ic'], 3)}")
        p(f"    {'CPU media do processo (%)':34s} {virgula(r['cpu_pct'], 3):>9s}")
        if r["N"] > 0:
            p(f"    {'confirmacoes por ciclo':34s} {virgula(r['conf_por_ciclo'], 1):>9s}")
            p(f"    {'tratamento p50 / p95 (ms)':34s} {virgula(r['trat_p50_ms'], 3):>9s} / "
              f"{virgula(r['trat_p95_ms'], 3)}")
            p(f"    {'aceitas (%)':34s} {virgula(100 * r['aceitas_frac'], 1):>9s}")
    p("")
    p("2. ONDE O CICLO GASTA O TEMPO (media das corridas, ms)")
    for _, r in nivel.iterrows():
        partes = ", ".join(f"{NOME_ETAPA[e]} {virgula(r[e], 3)}" for e in ETAPAS)
        p(f"  N = {int(r['N'])}: {partes}")
    p("")

    if 0 in set(df["N"]):
        p("3. DIFERENCA PARA N = 0 (observacoes nao pareadas; Jain sec. 13.4.2)")
        p("   Se o IC contem zero, o nivel nao difere da base com 95% de confianca.")
        base = df[df["N"] == 0]
        for c, nome in PRINCIPAIS.items():
            p(f"  {nome}")
            for n, g in df[df["N"] > 0].groupby("N"):
                dif, meia, _ = diferenca_nao_pareada(g[c].values, base[c].values)
                if math.isnan(dif):
                    p(f"    N = {n}: poucas corridas")
                    continue
                sinal = "difere" if abs(dif) > meia else "nao difere"
                p(f"    N = {n}: {virgula(dif, 3)} +- {virgula(meia, 3)} ({sinal})")
        p("")

    p("4. ANOVA DE UM FATOR (Jain cap. 20): parte da variacao explicada por N")
    for c, nome in PRINCIPAIS.items():
        r = anova_um_fator(df, c)
        if r is None:
            p(f"  {nome}: precisa de 2+ niveis com 2+ corridas")
        else:
            p(f"  {nome:34s} N explica {virgula(r['pct_N'], 1)}%, erro {virgula(r['pct_erro'], 1)}%,"
              f" F = {virgula(r['F'], 2)}, p = {r['p']:.3g}")
    p("")

    reg = regressao(df, "cpu_ciclo_ms", a.ajuste_ate)
    p(f"5. VALIDACAO POR MODELO (Jain sec. 3.1 e cap. 14): CPU por ciclo = b0 + b1 N, ajuste com N <= {a.ajuste_ate}")
    if reg is None:
        p("  dados insuficientes para o ajuste")
    else:
        p(f"  b0 = {virgula(reg['b0'], 3)} ms; b1 = {virgula(1000 * reg['b1'], 1)} +- "
          f"{virgula(1000 * reg['meia_b1'], 1)} us por cliente; R2 = {virgula(reg['r2'], 3)}")
        trat = nivel.loc[nivel["N"] > 0, "trat_media_ms"].mean()
        if not math.isnan(trat):
            p(f"  comparacao: tempo medio de tratamento medido dentro do sensor = {virgula(1000 * trat, 1)} us")
        for v in reg["previsoes"]:
            p(f"  N = {v['N']}: previsto {virgula(v['previsto'], 3)} +- {virgula(v['meia_previsao'], 3)} ms;"
              f" medido {virgula(v['medido'], 3)} +- {virgula(v['meia_medido'], 3)} ms -> "
              f"{'dentro da previsao' if v['dentro'] else 'FORA da previsao'}")
        if not reg["previsoes"]:
            p("  nenhum nivel acima do ajuste para validar")
    p("")

    p("6. CONFERENCIAS")
    p(f"  clientes conectados: {int(df['conectados'].sum())} de {int(df['N'].sum())}")
    p(f"  confirmacoes processadas / enviadas: {virgula(df.loc[df['N'] > 0, 'processadas_frac'].min(), 4)} (pior corrida)")
    p(f"  registros descartados pela fila da medicao: {int(df['descartadas'].sum())}")
    p(f"  custo da propria medicao por ciclo: {virgula(df['medicao_ms'].mean(), 3)} ms (media)")
    razao = df["cpu_externa_razao"].dropna()
    if len(razao):
        p(f"  CPU lida em /proc / CPU medida por getrusage: {virgula(razao.median(), 3)}"
          f" (mediana; resolucao de /proc = 10 ms)")
    mot = {}
    for s in df["motivos"]:
        for k, v in json.loads(s).items():
            mot[k] = mot.get(k, 0) + v
    if mot:
        p("  destino das confirmacoes (feedback_log.csv): " +
          ", ".join(f"{k} {v}" for k, v in sorted(mot.items(), key=lambda kv: -kv[1])))
    p("")

    if a.piloto:
        z = stats.norm.ppf(0.975)
        p(f"7. PILOTO: REPETICOES PARA PRECISAO DE {virgula(a.precisao, 0)}% (Jain sec. 13.9.1)")
        p("   r = (100 z s / (e media))^2, com s entre corridas do mesmo nivel")
        maior = 0
        # A espera na trava fica de fora: com media perto de zero, a precisao
        # relativa nao tem sentido.
        alvo = ["cpu_ciclo_ms", "ciclo_media_ms", "ciclo_p95_ms", "rss_mb"]
        for n, g in df.groupby("N"):
            for c in alvo:
                nome = PRINCIPAIS[c]
                x = g[c].dropna()
                if len(x) < 2 or x.mean() == 0:
                    continue
                r = max(1, math.ceil((100 * z * x.std(ddof=1) / (a.precisao * x.mean())) ** 2))
                maior = max(maior, r)
                p(f"  N = {n}: {nome:34s} r = {r}")
        p(f"  sugestao: REPETICOES = {max(3, min(maior, 10))} (minimo 3, teto 10;"
          " acima disso, aumente DURACAO_S)")
        p("")

    with open(os.path.join(saida, "resumo.txt"), "w") as f:
        f.write("\n".join(out) + "\n")
    tabela_latex(nivel, os.path.join(saida, "tabela_desempenho.tex"))
    if nivel["N"].nunique() >= 2:
        figura(nivel, reg, os.path.join(saida, "fig_desempenho"))
    print("\n".join(out))
    print(f"arquivos em {saida}")


if __name__ == "__main__":
    main()

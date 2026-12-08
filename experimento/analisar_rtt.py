"""Analise do experimento de RTT (experimento/rodar_rtt.sh).

RTT de uma resposta = fim do tratamento da resposta no sensor - instante em
que o sensor publicou a leitura a que ela responde. O fim do tratamento vem
de desempenho_feedback.csv (epoch_ms, relogio do sensor); o instante de
publicacao e o campo pub_ms do payload, que o sensor carimba logo antes de
publicar e que os clientes gravam em leituras_publicadas.csv. Sensor e
clientes rodam na mesma maquina, com o mesmo relogio. Cada resposta e
atribuida a ultima leitura daquele sensor publicada antes do fim do seu
tratamento (vale porque o RTT e muito menor que o periodo de leitura).

Uso:
  python3 experimento/analisar_rtt.py experimento/resultados/rtt [--descarte 2]

Gera em <pasta>/analise: por_corrida.csv, por_nivel.csv, resumo.txt,
fig_rtt.pdf, fig_rtt.png e tabela_rtt.tex.
"""
import argparse
import glob
import json
import os
import re

import numpy as np
import pandas as pd


def t_975(gl):
    try:
        from scipy.stats import t
        return float(t.ppf(0.975, gl))
    except ImportError:
        tab = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365,
               8: 2.306, 9: 2.262, 10: 2.228}
        return tab.get(gl, 1.96)


def rtt_sensor(pasta_s, pubs, descarte, inicio_ms, fim_ms):
    """RTTs (ms) das respostas a um sensor e numero de leituras consideradas."""
    fb = pd.read_csv(os.path.join(pasta_s, "desempenho_feedback.csv"))
    pubs = pubs.sort_values("pub_ms")
    t_pub = pubs.pub_ms.to_numpy()
    seq = pubs.seq.to_numpy()
    fim = fb.epoch_ms.to_numpy()
    idx = np.searchsorted(t_pub, fim, side="right") - 1
    ok = idx >= 0
    rtt = fim[ok] - t_pub[idx[ok]]
    ref = seq[idx[ok]]
    # Leituras consideradas: fora do aquecimento e publicadas com os clientes
    # ativos, com folga de 2 s antes do fim (para as respostas chegarem).
    validas = set(seq[(seq > descarte) & (t_pub >= inicio_ms) & (t_pub <= fim_ms - 2000)])
    sel = np.isin(ref, list(validas))
    return rtt[sel], len(validas)


def analisar_corrida(d, descarte):
    m = re.search(r"S(\d+)_C(\d+)_r(\d+)$", d)
    s, c, r = map(int, m.groups())
    with open(os.path.join(d, "clientes_resumo.json")) as f:
        res = json.load(f)
    inicio_ms, fim_ms = res["inicio_epoch"] * 1000.0, res["fim_epoch"] * 1000.0
    pubs = pd.read_csv(os.path.join(d, "leituras_publicadas.csv"))
    todos, leituras = [], 0
    for i in range(1, s + 1):
        rtt, n = rtt_sensor(os.path.join(d, f"s{i}"), pubs[pubs.sensor == f"s{i}"],
                            descarte, inicio_ms, fim_ms)
        todos.append(rtt)
        leituras += n
    rtt = np.concatenate(todos) if todos else np.array([])
    esperadas = leituras * c
    return {
        "sensores": s, "clientes": c, "repeticao": r,
        "leituras": leituras, "respostas": len(rtt), "esperadas": esperadas,
        "completude": len(rtt) / esperadas if esperadas else np.nan,
        "rtt_media_ms": rtt.mean() if len(rtt) else np.nan,
        "rtt_mediana_ms": np.median(rtt) if len(rtt) else np.nan,
        "rtt_p95_ms": np.percentile(rtt, 95) if len(rtt) else np.nan,
        "rtt_max_ms": rtt.max() if len(rtt) else np.nan,
    }


def resumir(df):
    linhas = []
    for (s, c), g in df.groupby(["sensores", "clientes"]):
        n = len(g)
        media = g.rtt_media_ms.mean()
        ic = t_975(n - 1) * g.rtt_media_ms.std(ddof=1) / np.sqrt(n) if n > 1 else np.nan
        linhas.append({"sensores": s, "clientes": c, "corridas": n,
                       "rtt_media_ms": media, "ic95_ms": ic,
                       "rtt_p95_ms": g.rtt_p95_ms.mean(),
                       "completude": g.completude.mean()})
    return pd.DataFrame(linhas).sort_values(["sensores", "clientes"])


def virgula(x, _pos=None):
    s = f"{x:g}"
    return s.replace(".", ",")


def figura(niv, saida):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    cores = ["#257de0", "#f47230", "#00b894", "#f2a600", "#6a4ce2"]
    marcas = ["o", "s", "^", "D", "v"]
    plt.rcParams.update({"font.size": 9, "font.family": "serif"})
    fig, ax = plt.subplots(figsize=(4.8, 2.9))
    for k, (s, g) in enumerate(niv.groupby("sensores")):
        rot = f"{s} sensor" if s == 1 else f"{s} sensores"
        ax.errorbar(g.clientes, g.rtt_media_ms, yerr=g.ic95_ms, label=rot,
                    color=cores[k % len(cores)], marker=marcas[k % len(marcas)],
                    markersize=5, linewidth=1.5, capsize=3, elinewidth=1)
    ax.set_xlabel("Número de clientes")
    ax.set_ylabel("RTT médio (ms)")
    ax.set_xticks(sorted(niv.clientes.unique()))
    ax.yaxis.set_major_formatter(FuncFormatter(virgula))
    ax.set_ylim(bottom=0)
    ax.grid(axis="y", color="#dddddd", linewidth=0.6)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    ax.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(os.path.join(saida, "fig_rtt.pdf"))
    fig.savefig(os.path.join(saida, "fig_rtt.png"), dpi=200)
    plt.close(fig)


def num(x, casas=2):
    return f"{x:.{casas}f}".replace(".", ",")


def tabela(niv, saida):
    sens = sorted(niv.sensores.unique())
    cli = sorted(niv.clientes.unique())
    lin = ["\\begin{tabular}{@{}r" + "r" * len(sens) + "@{}}", "\\hline",
           "Clientes & " + " & ".join(f"{s} sensor" if s == 1 else f"{s} sensores"
                                      for s in sens) + "\\\\", "\\hline"]
    for c in cli:
        cel = []
        for s in sens:
            g = niv[(niv.sensores == s) & (niv.clientes == c)]
            if g.empty:
                cel.append("--")
            else:
                v = g.iloc[0]
                ic = "" if np.isnan(v.ic95_ms) else f" $\\pm$ {num(v.ic95_ms)}"
                cel.append(num(v.rtt_media_ms) + ic)
        lin.append(f"{c} & " + " & ".join(cel) + "\\\\")
    lin += ["\\hline", "\\end{tabular}"]
    with open(os.path.join(saida, "tabela_rtt.tex"), "w") as f:
        f.write("\n".join(lin) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pasta")
    ap.add_argument("--descarte", type=int, default=2, help="ciclos iniciais ignorados")
    a = ap.parse_args()

    dirs = sorted(d for d in glob.glob(os.path.join(a.pasta, "corridas", "S*_C*_r*"))
                  if os.path.exists(os.path.join(d, "concluida")))
    if not dirs:
        raise SystemExit(f"nenhuma corrida concluida em {a.pasta}/corridas")
    df = pd.DataFrame([analisar_corrida(d, a.descarte) for d in dirs])
    df = df.sort_values(["sensores", "clientes", "repeticao"])
    niv = resumir(df)

    saida = os.path.join(a.pasta, "analise")
    os.makedirs(saida, exist_ok=True)
    df.to_csv(os.path.join(saida, "por_corrida.csv"), index=False)
    niv.to_csv(os.path.join(saida, "por_nivel.csv"), index=False)
    figura(niv, saida)
    tabela(niv, saida)

    txt = ["RTT por combinacao (media das corridas, IC de 95% pela t)", ""]
    txt.append(niv.to_string(index=False, float_format=lambda x: f"{x:.3f}"))
    txt += ["", "Checagens:"]
    baixa = df[df.completude < 0.95]
    if baixa.empty:
        txt.append("  todas as corridas receberam ao menos 95% das respostas esperadas")
    else:
        txt.append("  ATENCAO: corridas com menos de 95% das respostas esperadas:")
        txt.append(baixa[["sensores", "clientes", "repeticao", "completude"]].to_string(index=False))
    base = niv[(niv.sensores == niv.sensores.min()) & (niv.clientes == niv.clientes.min())]
    if not base.empty and base.iloc[0].rtt_media_ms > 20:
        txt.append("  ATENCAO: RTT acima de 20 ms com 1 sensor e 1 cliente; confira se o broker")
        txt.append("  esta com set_tcp_nodelay true (algoritmo de Nagle desligado)")
    texto = "\n".join(txt) + "\n"
    with open(os.path.join(saida, "resumo.txt"), "w") as f:
        f.write(texto)
    print(texto)
    print(f"arquivos em {saida}")


if __name__ == "__main__":
    main()

"""Monitor externo de um processo: le /proc/<pid> a cada intervalo e grava a
CPU acumulada (s) e a memoria residente (kB). Serve para conferir a medicao
interna do sensor (getrusage) por um caminho independente. Sai quando o
processo termina."""
import argparse
import os
import time


def ler(pid, tick):
    with open(f"/proc/{pid}/stat") as f:
        campos = f.read().rsplit(")", 1)[1].split()
    if campos[0] in ("Z", "X"):  # processo encerrado, ainda nao recolhido
        raise ProcessLookupError
    cpu_s = (int(campos[11]) + int(campos[12])) / tick  # utime + stime
    rss_kb = threads = -1
    with open(f"/proc/{pid}/status") as f:
        for linha in f:
            if linha.startswith("VmRSS:"):
                rss_kb = int(linha.split()[1])
            elif linha.startswith("Threads:"):
                threads = int(linha.split()[1])
    return cpu_s, rss_kb, threads


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--saida", required=True)
    ap.add_argument("--intervalo", type=float, default=1.0)
    a = ap.parse_args()
    tick = os.sysconf("SC_CLK_TCK")
    with open(a.saida, "w") as f:
        f.write("epoch,cpu_s,rss_kb,threads\n")
        while True:
            try:
                cpu_s, rss_kb, threads = ler(a.pid, tick)
            except (FileNotFoundError, ProcessLookupError, IndexError):
                break
            f.write(f"{time.time():.3f},{cpu_s:.2f},{rss_kb},{threads}\n")
            f.flush()
            time.sleep(a.intervalo)


if __name__ == "__main__":
    main()

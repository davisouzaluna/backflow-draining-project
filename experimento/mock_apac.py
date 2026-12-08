"""Servidor HTTP que imita o formato da APAC (so para testar o pipeline)."""
import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def corpo(cadencia_s, atraso_s, estacoes=4, base=0.0, historico_h=0):
    """Cada estacao devolve uma serie de registros (um por cadencia) nas ultimas
    `historico_h` horas, como o feed real. `base` e a chuva (mm) de CADA registro
    da estacao 0; as demais somam 0,5 mm por indice de estacao."""
    t = int(time.time()) - atraso_s
    t -= t % cadencia_s
    passos = int(historico_h * 3600 // cadencia_s) + 1
    itens = []
    for k in range(passos):
        dh = time.strftime("%Y-%m-%d %H:%M", time.localtime(t - k * cadencia_s))
        for i in range(estacoes):
            reg = {"cidade": "RECIFE", "codestacao": f"E{i:02d}",
                   "chuva": round(base + 0.5 * i, 1), "dataHora": dh}
            itens.append({"Dados_completos": json.dumps(reg)})
    dh0 = time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
    itens.append({"Dados_completos": json.dumps({"cidade": "OLINDA", "codestacao": "O01",
                                                 "chuva": 9.9, "dataHora": dh0})})
    return json.dumps(itens).encode()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--cadencia", type=int, default=600)
    ap.add_argument("--atraso", type=int, default=120)
    ap.add_argument("--chuva", type=float, default=0.0, help="chuva (mm) de cada registro da estacao 0; as outras somam 0,5*i")
    ap.add_argument("--historico_h", type=float, default=24.0, help="horas de serie por estacao (0 = so a ultima leitura)")
    ap.add_argument("--arquivo", help="devolve sempre este arquivo (ex.: uma resposta real gravada em data/raw)")
    a = ap.parse_args()
    fixo = open(a.arquivo, "rb").read() if a.arquivo else None

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            b = fixo if fixo is not None else corpo(a.cadencia, a.atraso, base=a.chuva,
                                                    historico_h=a.historico_h)
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *args):
            pass

    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()

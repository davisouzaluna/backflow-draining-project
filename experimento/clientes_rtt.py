"""Clientes do experimento de RTT, cada um em um processo separado.

Cada cliente emula um usuario do painel: assina as leituras de todos os
sensores (<base>/+/leitura, QoS 0, como o painel) e, a cada leitura nova,
responde a pergunta "Esta alagando na sua rua agora?" com a mesma mensagem
que o painel envia, {user, ref_boot, ref_seq, houve}, em QoS 1, no topico de
feedback do sensor que publicou a leitura (<base>/<sensor>/feedback).

O RTT termina no proprio sensor (fim do tratamento da resposta). Este script
gera a carga, conta as mensagens e grava, para cada leitura recebida, o
instante em que o sensor a publicou (campo pub_ms do payload), em
leituras_publicadas.csv; a analise usa esse instante como inicio do RTT.

Uso:
  python3 clientes_rtt.py --clientes 10 --duracao 300 --base rtt/recife --saida <pasta>
  python3 clientes_rtt.py --limpar --base rtt/recife --sensores 10
"""
import argparse
import csv
import json
import multiprocessing as mp
import os
import random
import time

import paho.mqtt.client as mqtt


def novo_cliente(client_id):
    try:
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id,
                           protocol=mqtt.MQTTv311)
    except AttributeError:  # paho-mqtt 1.x
        return mqtt.Client(client_id=client_id, protocol=mqtt.MQTTv311)


def codigo(rc):
    return getattr(rc, "value", rc)


def cliente(i, a, pronto, parar, fila):
    """Corpo de um processo: um usuario do painel."""
    usuario = f"cli{i:04d}"
    rng = random.Random(a.semente * 100003 + i)
    cont = {"usuario": usuario, "conectou": 0, "recebidas": 0, "respostas": 0,
            "retidas": 0, "invalidas": 0}
    pubs = {}
    ativo = [True]

    def on_connect(c, userdata, flags, rc, *resto):
        if codigo(rc) == 0:
            c.subscribe(f"{a.base}/+/leitura", qos=0)
            cont["conectou"] = 1
            pronto.release()

    def on_message(c, userdata, msg):
        if msg.retain:
            cont["retidas"] += 1
            return
        if not ativo[0]:
            return
        try:
            d = json.loads(msg.payload)
            boot, seq = d["boot_id"], d["seq"]
        except (ValueError, KeyError, TypeError):
            cont["invalidas"] += 1
            return
        cont["recebidas"] += 1
        sensor = msg.topic.split("/")[-2]
        if "pub_ms" in d:
            pubs[(sensor, int(seq))] = float(d["pub_ms"])
        corpo = json.dumps({"user": usuario, "ref_boot": boot, "ref_seq": seq,
                            "houve": rng.random() < a.p_houve}, separators=(",", ":"))
        topico = msg.topic[: -len("/leitura")] + "/feedback"
        c.publish(topico, corpo, qos=1)
        cont["respostas"] += 1

    c = novo_cliente(f"{a.prefixo}-{usuario}")
    c.on_connect = on_connect
    c.on_message = on_message
    c.connect_async(a.host, a.porta, keepalive=60)
    c.loop_start()
    parar.wait()
    ativo[0] = False
    c.disconnect()
    c.loop_stop()
    fila.put((cont, pubs))


def limpar(a):
    """Apaga as mensagens retidas dos topicos dos sensores."""
    c = novo_cliente(f"{a.prefixo}-limpeza")
    c.connect(a.host, a.porta, keepalive=10)
    c.loop_start()
    for s in range(1, a.sensores + 1):
        for t in ("leitura", "status"):
            c.publish(f"{a.base}/s{s}/{t}", b"", qos=1, retain=True).wait_for_publish(5)
    c.disconnect()
    c.loop_stop()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clientes", type=int, default=1)
    ap.add_argument("--duracao", type=float, default=300.0, help="segundos de carga")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--porta", type=int, default=1883)
    ap.add_argument("--base", default="rtt/recife", help="prefixo dos topicos")
    ap.add_argument("--prefixo", default="rtt")
    ap.add_argument("--semente", type=int, default=1)
    ap.add_argument("--p_houve", type=float, default=0.5, help="chance de responder 'sim'")
    ap.add_argument("--espera_conexao", type=float, default=60.0)
    ap.add_argument("--saida", default=".")
    ap.add_argument("--limpar", action="store_true")
    ap.add_argument("--sensores", type=int, default=10, help="so para --limpar")
    a = ap.parse_args()

    if a.limpar:
        limpar(a)
        return

    ctx = mp.get_context("fork")
    pronto = ctx.Semaphore(0)
    parar = ctx.Event()
    fila = ctx.Queue()
    procs = [ctx.Process(target=cliente, args=(i, a, pronto, parar, fila), daemon=True)
             for i in range(1, a.clientes + 1)]
    for p in procs:
        p.start()
        time.sleep(0.01)

    limite = time.time() + a.espera_conexao
    conectados = 0
    while conectados < a.clientes and time.time() < limite:
        if pronto.acquire(timeout=max(0.0, limite - time.time())):
            conectados += 1

    inicio = time.time()
    time.sleep(a.duracao)
    fim = time.time()
    parar.set()

    resultados, pubs = [], {}
    for _ in procs:
        try:
            cont, p_pubs = fila.get(timeout=30)
        except Exception:
            break
        resultados.append(cont)
        pubs.update(p_pubs)
    for p in procs:
        p.join(timeout=10)
        if p.is_alive():
            p.terminate()

    os.makedirs(a.saida, exist_ok=True)
    campos = ["usuario", "conectou", "recebidas", "respostas", "retidas", "invalidas"]
    with open(os.path.join(a.saida, "clientes.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        for r in sorted(resultados, key=lambda r: r["usuario"]):
            w.writerow(r)
    with open(os.path.join(a.saida, "leituras_publicadas.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sensor", "seq", "pub_ms"])
        for (sensor, seq), pub in sorted(pubs.items()):
            w.writerow([sensor, seq, f"{pub:.3f}"])
    resumo = {
        "clientes": a.clientes, "conectados": conectados, "processos": len(procs),
        "inicio_epoch": inicio, "fim_epoch": fim, "duracao_s": a.duracao,
        "recebidas": sum(r["recebidas"] for r in resultados),
        "respostas": sum(r["respostas"] for r in resultados),
        "p_houve": a.p_houve, "semente": a.semente,
    }
    with open(os.path.join(a.saida, "clientes_resumo.json"), "w") as f:
        json.dump(resumo, f, indent=1)
    print(f"clientes={a.clientes} conectados={conectados} respostas={resumo['respostas']}")
    if conectados < a.clientes:
        raise SystemExit(f"apenas {conectados} de {a.clientes} clientes conectaram")


if __name__ == "__main__":
    main()

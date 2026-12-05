"""Gerador de carga do experimento de desempenho do sensor virtual.

Emula N usuarios do painel. Cada um assina o topico de leitura (QoS 0, como o
painel) e, a cada leitura nova, responde a pergunta "Esta alagando na sua rua
agora?" com a mesma mensagem que o painel envia: {user, ref_boot, ref_seq,
houve} em QoS 1. Por padrao todos respondem a toda leitura (pior caso: uma
rajada de N confirmacoes por ciclo). Com --so_perguntas, so respondem quando o
sensor pergunta, como o painel real.

Com --clientes 0 o script so espera a duracao, para a corrida de base.
Com --limpar, apaga as mensagens retidas dos topicos e sai.
"""
import argparse
import csv
import json
import os
import random
import threading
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


class Painel:
    def __init__(self, i, a):
        self.a = a
        self.usuario = f"carga{i:04d}"
        self.rng = random.Random(a.semente * 100003 + i)
        self.conectou = threading.Event()
        self.ativo = True
        self.recebidas = 0
        self.respostas = 0
        self.retidas = 0
        self.invalidas = 0
        self.c = novo_cliente(f"{a.prefixo}-{i:04d}")
        self.c.on_connect = self.on_connect
        self.c.on_message = self.on_message

    def on_connect(self, c, userdata, flags, rc, *resto):
        if codigo(rc) == 0:
            c.subscribe(self.a.topico_leitura, qos=0)
            self.conectou.set()

    def on_message(self, c, userdata, msg):
        if msg.retain:
            self.retidas += 1
            return
        if not self.ativo:
            return
        try:
            d = json.loads(msg.payload)
            boot, seq = d["boot_id"], d["seq"]
        except (ValueError, KeyError, TypeError):
            self.invalidas += 1
            return
        self.recebidas += 1
        if self.a.so_perguntas and not (d.get("pergunta") or {}).get("ativa"):
            return
        corpo = json.dumps({"user": self.usuario, "ref_boot": boot, "ref_seq": seq,
                            "houve": self.rng.random() < self.a.p_houve},
                           separators=(",", ":"))
        c.publish(self.a.topico_feedback, corpo, qos=1)
        self.respostas += 1

    def iniciar(self):
        self.c.connect_async(self.a.host, self.a.porta, keepalive=60)
        self.c.loop_start()

    def parar(self):
        self.ativo = False
        self.c.disconnect()
        self.c.loop_stop()


def limpar(a):
    c = novo_cliente(f"{a.prefixo}-limpeza")
    c.connect(a.host, a.porta, keepalive=10)
    c.loop_start()
    for t in (a.topico_leitura, a.topico_status):
        c.publish(t, b"", qos=1, retain=True).wait_for_publish(5)
    c.disconnect()
    c.loop_stop()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clientes", type=int, default=0)
    ap.add_argument("--duracao", type=float, default=600.0, help="segundos de carga")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--porta", type=int, default=1883)
    ap.add_argument("--topico_leitura", default="desempenho/recife/leitura")
    ap.add_argument("--topico_status", default="desempenho/recife/status")
    ap.add_argument("--topico_feedback", default="desempenho/recife/feedback")
    ap.add_argument("--prefixo", default="carga")
    ap.add_argument("--semente", type=int, default=1)
    ap.add_argument("--p_houve", type=float, default=0.5, help="chance de responder 'sim'")
    ap.add_argument("--so_perguntas", action="store_true")
    ap.add_argument("--espera_conexao", type=float, default=30.0)
    ap.add_argument("--saida", default=".")
    ap.add_argument("--limpar", action="store_true")
    a = ap.parse_args()

    if a.limpar:
        limpar(a)
        return

    paineis = [Painel(i, a) for i in range(1, a.clientes + 1)]
    for p in paineis:
        p.iniciar()
        time.sleep(0.01)
    limite = time.time() + a.espera_conexao
    for p in paineis:
        p.conectou.wait(max(0.0, limite - time.time()))
    conectados = sum(p.conectou.is_set() for p in paineis)

    inicio = time.time()
    time.sleep(a.duracao)
    fim = time.time()
    for p in paineis:
        p.ativo = False
    for p in paineis:
        p.parar()

    os.makedirs(a.saida, exist_ok=True)
    with open(os.path.join(a.saida, "carga_clientes.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["usuario", "conectou", "recebidas", "respostas", "retidas", "invalidas"])
        for p in paineis:
            w.writerow([p.usuario, int(p.conectou.is_set()), p.recebidas, p.respostas,
                        p.retidas, p.invalidas])
    resumo = {
        "clientes": a.clientes, "conectados": conectados,
        "inicio_epoch": inicio, "fim_epoch": fim, "duracao_s": a.duracao,
        "respostas": sum(p.respostas for p in paineis),
        "recebidas": sum(p.recebidas for p in paineis),
        "p_houve": a.p_houve, "so_perguntas": a.so_perguntas, "semente": a.semente,
    }
    with open(os.path.join(a.saida, "carga_resumo.json"), "w") as f:
        json.dump(resumo, f, indent=1)
    print(f"clientes={a.clientes} conectados={conectados} respostas={resumo['respostas']}")
    if conectados < a.clientes:
        raise SystemExit(f"apenas {conectados} de {a.clientes} clientes conectaram")


if __name__ == "__main__":
    main()

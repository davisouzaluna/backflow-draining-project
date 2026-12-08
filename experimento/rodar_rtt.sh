#!/usr/bin/env bash
# Experimento de RTT do sistema (fatores: numero de sensores e numero de
# clientes; cada sensor e cada cliente e um processo separado).
#
# RTT: tempo entre a publicacao de uma leitura pelo sensor e o fim do
# tratamento, no mesmo sensor, da resposta de um cliente a essa leitura
# (sensor -> broker -> cliente -> broker -> sensor). As duas marcas de tempo
# vem do relogio do proprio sensor (desempenho_ciclos.csv e
# desempenho_feedback.csv).
#
# O script nao edita include/config.h nem o codigo do sensor. Para cada
# sensor i ele grava <saida>/build/s<i>/parametros.h (identificador MQTT,
# topicos rtt/recife/s<i>/... e pasta de dados propria) e compila um binario
# separado com "-include parametros.h"; o build de producao fica intacto.
#
# Antes de rodar, desative o algoritmo de Nagle no broker (senao o RTT com
# poucos clientes fica em ~40 ms por causa do ACK atrasado do TCP):
#   echo "set_tcp_nodelay true" | sudo tee /etc/mosquitto/conf.d/nodelay.conf
#   sudo service mosquitto restart
#
# Uso (na raiz do repositorio):
#   experimento/rodar_rtt.sh iniciar   # roda o plano; retoma se parar
#   experimento/rodar_rtt.sh estado    # progresso
#   experimento/rodar_rtt.sh parar     # interrompe
# Depois:
#   python3 experimento/analisar_rtt.py experimento/resultados/rtt
#
# Variaveis (opcionais):
#   SENSORES="1 10 50"  CLIENTES="1 10 50 100"  REPETICOES=3  DURACAO_S=300
#   INTERVALO=30  MQTT_HOST=127.0.0.1  MQTT_PORTA=1883  MOCK_PORTA=8098
#   FEED=<resposta gravada da APAC>  (padrao: a mais nova em data/raw)
#   SEMENTE=1  P_HOUVE=0.5  SAIDA=experimento/resultados/rtt  FORCAR=0

set -u

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
EXP="$RAIZ/experimento"
CMD="${1:-}"

# Impede a suspensao da maquina durante o experimento, se possivel.
if [ "$CMD" = "iniciar" ] && [ -z "${INIBIDO:-}" ] &&
   command -v systemd-inhibit >/dev/null 2>&1 &&
   systemd-inhibit --what=sleep:idle true >/dev/null 2>&1; then
    export INIBIDO=1
    exec systemd-inhibit --what=sleep:idle --who=rodar_rtt \
        --why="experimento de RTT" bash "$EXP/rodar_rtt.sh" "$@"
fi

SENSORES="${SENSORES:-1 10 50}"
CLIENTES="${CLIENTES:-1 10 50 100}"
REPETICOES="${REPETICOES:-3}"
DURACAO_S="${DURACAO_S:-300}"
INTERVALO="${INTERVALO:-30}"
MQTT_HOST="${MQTT_HOST:-127.0.0.1}"
MQTT_PORTA="${MQTT_PORTA:-1883}"
MOCK_PORTA="${MOCK_PORTA:-8098}"
SEMENTE="${SEMENTE:-1}"
P_HOUVE="${P_HOUVE:-0.5}"
FORCAR="${FORCAR:-0}"
SAIDA="${SAIDA:-$EXP/resultados/rtt}"
SAIDA="$(realpath -m "$SAIDA")"

BASE_TOPICO="rtt/recife"
BUILD="$SAIDA/build"
ATIVO="$SAIDA/ativo"
TRAVA="$SAIDA/.executando"
MAX_S=0
for s in $SENSORES; do [ "$s" -gt "$MAX_S" ] && MAX_S="$s"; done

PIDS_SENSOR=()
PID_CLIENTES=""
PID_MOCK=""
CORRIDA=""

msg() { printf '[%s] %s\n' "$(date '+%d/%m %H:%M:%S')" "$*"; }
erro() { msg "ERRO: $*" >&2; exit 1; }

porta_aberta() {  # host porta -> 0 se alguem escuta
    python3 - "$1" "$2" <<'PY'
import socket, sys
s = socket.socket()
s.settimeout(2)
try:
    s.connect((sys.argv[1], int(sys.argv[2])))
except OSError:
    sys.exit(1)
PY
}

escolher_feed() {
    if [ -n "${FEED:-}" ]; then
        [ -f "$FEED" ] || erro "FEED=$FEED nao existe"
        return
    fi
    FEED="$(ls -1t "$RAIZ"/data/raw/apac_*.json 2>/dev/null | head -n 1 || true)"
}

checar_ambiente() {
    local cmd ultima hoje
    for cmd in cmake cc python3; do
        command -v "$cmd" >/dev/null 2>&1 || erro "falta o comando $cmd"
    done
    python3 -c "import paho.mqtt.client" 2>/dev/null ||
        erro "falta o paho-mqtt (pip install -r experimento/requirements.txt)"
    porta_aberta "$MQTT_HOST" "$MQTT_PORTA" ||
        erro "broker MQTT nao responde em $MQTT_HOST:$MQTT_PORTA"
    if porta_aberta 127.0.0.1 "$MOCK_PORTA"; then
        erro "a porta $MOCK_PORTA ja esta em uso (outro mock?); troque MOCK_PORTA"
    fi
    if [ -f "$TRAVA" ] && kill -0 "$(cat "$TRAVA")" 2>/dev/null; then
        erro "ja existe um experimento rodando (pid $(cat "$TRAVA"))"
    fi
    if pgrep -x device_recife >/dev/null 2>&1 && [ "$FORCAR" != "1" ]; then
        erro "ha um device_recife rodando (producao?). Ele disputa a CPU; pare-o ou use FORCAR=1"
    fi
    ultima="$(tail -n 1 "$RAIZ/data/mare_recife.csv" | tr '\t' ',' | cut -d, -f1)"
    hoje="$(date +%F)"
    [[ "$ultima" > "$hoje" ]] ||
        erro "a tabua de mare termina em $ultima; baixe a tabua do proximo ano"
    escolher_feed
    if [ -z "$FEED" ]; then
        msg "AVISO: sem resposta gravada da APAC em data/raw; o mock usa o feed sintetico"
    fi
}

compilar_sensor() {  # i -> binario $BUILD/s<i>/device_recife
    local i="$1" dir="$BUILD/s$1"
    local novo="$dir/parametros.h.novo"
    mkdir -p "$dir" "$ATIVO/s$i/data"
    cat >"$novo" <<EOF
/* Gerado por experimento/rodar_rtt.sh. Vale so para este build. */
#define MEDIR_DESEMPENHO 1
#define INTERVALO_LEITURA $INTERVALO
#define APAC_URL "http://127.0.0.1:$MOCK_PORTA/"
#define MQTT_HOST "$MQTT_HOST"
#define MQTT_PORTA $MQTT_PORTA
#define MQTT_CLIENT_ID "rtt-sensor-$i"
#define MQTT_TOPICO_LEITURA "$BASE_TOPICO/s$i/leitura"
#define MQTT_TOPICO_STATUS "$BASE_TOPICO/s$i/status"
#define MQTT_TOPICO_FEEDBACK "$BASE_TOPICO/s$i/feedback"
EOF
    if [ -x "$dir/device_recife" ] && cmp -s "$novo" "$dir/parametros.h"; then
        rm -f "$novo"
        return
    fi
    mv "$novo" "$dir/parametros.h"
    msg "compilando o sensor $i"
    cmake -S "$RAIZ" -B "$dir/cmake" -DSENSOR_DATA_DIR="$ATIVO/s$i/data" \
        -DCMAKE_C_FLAGS="-include $dir/parametros.h" >"$dir/cmake.log" 2>&1 ||
        erro "cmake falhou (veja $dir/cmake.log)"
    cmake --build "$dir/cmake" --target device_recife -j >>"$dir/cmake.log" 2>&1 ||
        erro "compilacao falhou (veja $dir/cmake.log)"
    cp "$dir/cmake/device_recife" "$dir/device_recife"
}

compilar() {
    local i
    for i in $(seq 1 "$MAX_S"); do compilar_sensor "$i"; done
}

criar_plano() {
    local cab="sensores=$SENSORES;clientes=$CLIENTES;repeticoes=$REPETICOES;duracao=$DURACAO_S;intervalo=$INTERVALO"
    if [ -f "$SAIDA/plano.txt" ]; then
        [ "$(head -n 1 "$SAIDA/plano.txt")" = "# $cab" ] ||
            erro "$SAIDA/plano.txt foi criado com outros parametros; use outra SAIDA ou apague a pasta"
        return
    fi
    python3 - "$SEMENTE" "$REPETICOES" "$SENSORES" "$CLIENTES" >"$SAIDA/plano.txt.tmp" <<'PY' || erro "falha no plano"
import random, sys
semente, reps = int(sys.argv[1]), int(sys.argv[2])
sensores, clientes = sys.argv[3].split(), sys.argv[4].split()
corridas = [(s, c, r) for s in sensores for c in clientes for r in range(1, reps + 1)]
random.Random(semente).shuffle(corridas)
for s, c, r in corridas:
    print(s, c, r)
PY
    { echo "# $cab"; cat "$SAIDA/plano.txt.tmp"; } >"$SAIDA/plano.txt"
    rm -f "$SAIDA/plano.txt.tmp"
}

registrar_manifesto() {
    local f="$SAIDA/manifesto.txt"
    {
        echo "=== sessao iniciada em $(date '+%F %T %z')"
        echo "maquina: $(uname -a)"
        echo "cpu: $(grep -m1 'model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2- | sed 's/^ *//') ($(nproc) nucleos)"
        echo "memoria: $(grep -m1 MemTotal /proc/meminfo 2>/dev/null | awk '{print $2 " kB"}')"
        echo "so: $(. /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-?}")"
        echo "mosquitto: $(mosquitto -h 2>/dev/null | head -n 1 || echo 'nao local')"
        echo "python: $(python3 --version 2>&1); paho: $(python3 -c 'import paho.mqtt as m; print(m.__version__)' 2>/dev/null)"
        echo "commit: $(git -C "$RAIZ" rev-parse --short HEAD 2>/dev/null) (arquivos alterados: $(git -C "$RAIZ" status --porcelain 2>/dev/null | wc -l))"
        echo "sensores: $SENSORES; clientes: $CLIENTES; repeticoes: $REPETICOES; duracao_s: $DURACAO_S; intervalo_s: $INTERVALO"
        echo "broker: $MQTT_HOST:$MQTT_PORTA; mock: 127.0.0.1:$MOCK_PORTA"
        if [ -n "$FEED" ]; then
            echo "feed: $FEED ($(wc -c <"$FEED") bytes, sha256 $(sha256sum "$FEED" | cut -c1-16))"
        else
            echo "feed: sintetico (mock_apac.py --historico_h 24 --chuva 3)"
        fi
        echo "semente: $SEMENTE; p_houve: $P_HOUVE"
    } >>"$f"
}

iniciar_mock() {
    local args=(--port "$MOCK_PORTA")
    if [ -n "$FEED" ]; then args+=(--arquivo "$FEED"); else args+=(--historico_h 24 --chuva 3); fi
    python3 "$EXP/mock_apac.py" "${args[@]}" >"$SAIDA/mock.log" 2>&1 </dev/null &
    PID_MOCK=$!
    for _ in $(seq 1 20); do
        porta_aberta 127.0.0.1 "$MOCK_PORTA" && return
        sleep 0.5
    done
    erro "o mock da APAC nao subiu (veja $SAIDA/mock.log)"
}

limpar_retidos() {
    python3 "$EXP/clientes_rtt.py" --limpar --host "$MQTT_HOST" --porta "$MQTT_PORTA" \
        --base "$BASE_TOPICO" --sensores "$MAX_S" \
        >/dev/null 2>&1 </dev/null || msg "AVISO: nao limpou as mensagens retidas"
}

preparar_dados() {  # n_sensores
    local i
    for i in $(seq 1 "$1"); do
        rm -rf "$ATIVO/s$i/data"
        mkdir -p "$ATIVO/s$i/data/raw"
        cp "$RAIZ/data/mare_recife.csv" "$RAIZ/data/drenagem_recife_antigo.csv" "$ATIVO/s$i/data/"
    done
}

encerrar_sensores() {
    local pid
    for pid in "${PIDS_SENSOR[@]}"; do
        kill -0 "$pid" 2>/dev/null && kill -TERM "$pid" 2>/dev/null
    done
    for pid in "${PIDS_SENSOR[@]}"; do
        for _ in $(seq 1 30); do
            kill -0 "$pid" 2>/dev/null || break
            sleep 0.5
        done
        kill -KILL "$pid" 2>/dev/null
        wait "$pid" 2>/dev/null
    done
    PIDS_SENSOR=()
}

limpar_tudo() {
    [ -n "$PID_CLIENTES" ] && kill -TERM "$PID_CLIENTES" 2>/dev/null
    encerrar_sensores
    [ -n "$PID_MOCK" ] && kill -TERM "$PID_MOCK" 2>/dev/null
    wait 2>/dev/null
    if [ -n "$CORRIDA" ]; then
        msg "corrida $CORRIDA interrompida; ela sera refeita na proxima execucao"
        CORRIDA=""
    fi
    rm -f "$TRAVA"
}

rodar_corrida() {
    local s="$1" c="$2" r="$3" id="S${1}_C${2}_r${3}"
    local dir="$SAIDA/corridas/$id" i rc
    [ -f "$dir/concluida" ] && return 0
    CORRIDA="$id"
    rm -rf "$dir"
    mkdir -p "$dir"
    preparar_dados "$s"
    limpar_retidos
    msg "corrida $id: $s sensores e $c clientes por $DURACAO_S s"

    for i in $(seq 1 "$s"); do
        "$BUILD/s$i/device_recife" >"$dir/sensor_s$i.out" 2>&1 </dev/null &
        PIDS_SENSOR+=($!)
    done
    sleep 3
    for i in $(seq 1 "$s"); do
        if ! kill -0 "${PIDS_SENSOR[$((i - 1))]}" 2>/dev/null; then
            tail -n 20 "$dir/sensor_s$i.out" >&2
            erro "o sensor $i terminou logo ao iniciar (veja $dir/sensor_s$i.out)"
        fi
    done

    python3 "$EXP/clientes_rtt.py" --clientes "$c" --duracao "$DURACAO_S" \
        --host "$MQTT_HOST" --porta "$MQTT_PORTA" --base "$BASE_TOPICO" \
        --prefixo "rtt-$id" --semente "$((SEMENTE * 1000 + r))" --p_houve "$P_HOUVE" \
        --saida "$dir" >"$dir/clientes.log" 2>&1 </dev/null &
    PID_CLIENTES=$!
    wait "$PID_CLIENTES"
    rc=$?
    PID_CLIENTES=""

    encerrar_sensores
    [ "$rc" -eq 0 ] || { tail -n 5 "$dir/clientes.log" >&2; erro "os clientes falharam na corrida $id"; }

    for i in $(seq 1 "$s"); do
        mkdir -p "$dir/s$i"
        for f in desempenho_ciclos.csv desempenho_feedback.csv leituras_log.csv feedback_log.csv; do
            [ -f "$ATIVO/s$i/data/$f" ] && mv "$ATIVO/s$i/data/$f" "$dir/s$i/"
        done
    done
    limpar_retidos
    date '+%F %T' >"$dir/concluida"
    CORRIDA=""
}

executar() {
    checar_ambiente
    mkdir -p "$SAIDA/corridas"
    echo $$ >"$TRAVA"
    trap 'limpar_tudo; exit 130' INT TERM
    trap 'limpar_tudo' EXIT
    compilar
    criar_plano
    registrar_manifesto
    iniciar_mock

    local total feitas s c r
    total=$(grep -vc '^#' "$SAIDA/plano.txt")
    while read -r s c r <&3; do
        case "$s" in '#'*|'') continue ;; esac
        rodar_corrida "$s" "$c" "$r"
        feitas=$(find "$SAIDA/corridas" -name concluida | wc -l)
        msg "progresso: $feitas de $total corridas"
        sleep 5
    done 3<"$SAIDA/plano.txt"
    msg "fim. Analise: python3 experimento/analisar_rtt.py $SAIDA"
}

estado() {
    [ -f "$SAIDA/plano.txt" ] || { echo "nenhum plano em $SAIDA"; return; }
    local total feitas
    total=$(grep -vc '^#' "$SAIDA/plano.txt")
    feitas=$(find "$SAIDA/corridas" -name concluida 2>/dev/null | wc -l)
    echo "pasta: $SAIDA"
    echo "corridas concluidas: $feitas de $total"
    echo "tempo restante estimado: $(( (total - feitas) * (DURACAO_S + 25) / 60 )) min"
    if [ -f "$TRAVA" ] && kill -0 "$(cat "$TRAVA")" 2>/dev/null; then
        echo "rodando (pid $(cat "$TRAVA"))"
    else
        echo "parado"
    fi
}

parar() {
    if [ -f "$TRAVA" ] && kill -0 "$(cat "$TRAVA")" 2>/dev/null; then
        kill -TERM "$(cat "$TRAVA")"
        echo "sinal enviado; a corrida atual sera descartada e refeita depois"
    else
        echo "nada rodando em $SAIDA"
    fi
}

case "$CMD" in
    iniciar) executar ;;
    estado) estado ;;
    parar) parar ;;
    *) sed -n '2,32p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac

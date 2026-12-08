#!/usr/bin/env bash
# Experimento de desempenho do sensor virtual (fator: numero de clientes que
# respondem a pergunta do painel).
#
# O script nao edita include/config.h. Ele grava os parametros temporarios em
# <saida>/build/parametros.h e compila um binario separado com
# "-include parametros.h"; o build de producao fica intacto.
#
# Uso (na raiz do repositorio):
#   experimento/rodar_desempenho.sh piloto    # 2 niveis x 2 repeticoes x 5 min
#   experimento/rodar_desempenho.sh iniciar   # projeto completo; retoma se parar
#   experimento/rodar_desempenho.sh estado    # progresso (estado piloto: do piloto)
#   experimento/rodar_desempenho.sh parar     # interrompe (parar piloto: o piloto)
# Depois:
#   python3 experimento/analisar_desempenho.py experimento/resultados/desempenho
#
# Variaveis (opcionais):
#   NIVEIS="0 1 10 50 100"  REPETICOES=5  DURACAO_S=600  INTERVALO=30
#   MQTT_HOST=127.0.0.1  MQTT_PORTA=1883  MOCK_PORTA=8098
#   FEED=<resposta gravada da APAC>  (padrao: a mais nova em data/raw)
#   SEMENTE=1  P_HOUVE=0.5  SO_PERGUNTAS=0
#   CPU_SENSOR=0  CPU_CARGA=1-3   (taskset; separa nucleos numa maquina so)
#   SAIDA=experimento/resultados/desempenho  TIPO_BUILD=  FORCAR=0

set -u

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
EXP="$RAIZ/experimento"
CMD="${1:-}"

# Impede a suspensao da maquina durante o experimento, se possivel.
if { [ "$CMD" = "iniciar" ] || [ "$CMD" = "piloto" ]; } && [ -z "${INIBIDO:-}" ] &&
   command -v systemd-inhibit >/dev/null 2>&1 && systemd-inhibit --list >/dev/null 2>&1; then
    export INIBIDO=1
    exec systemd-inhibit --what=sleep:idle --who=rodar_desempenho \
        --why="experimento de desempenho" bash "$EXP/rodar_desempenho.sh" "$@"
fi

NIVEIS="${NIVEIS:-0 1 10 50 100}"
REPETICOES="${REPETICOES:-5}"
DURACAO_S="${DURACAO_S:-600}"
INTERVALO="${INTERVALO:-30}"
MQTT_HOST="${MQTT_HOST:-127.0.0.1}"
MQTT_PORTA="${MQTT_PORTA:-1883}"
MOCK_PORTA="${MOCK_PORTA:-8098}"
SEMENTE="${SEMENTE:-1}"
P_HOUVE="${P_HOUVE:-0.5}"
SO_PERGUNTAS="${SO_PERGUNTAS:-0}"
CPU_SENSOR="${CPU_SENSOR:-}"
CPU_CARGA="${CPU_CARGA:-}"
TIPO_BUILD="${TIPO_BUILD:-}"
FORCAR="${FORCAR:-0}"
SAIDA="${SAIDA:-$EXP/resultados/desempenho}"

if [ "$CMD" = "piloto" ] || [ "${2:-}" = "piloto" ]; then
    NIVEIS="${NIVEIS_PILOTO:-0 100}"
    REPETICOES=2
    DURACAO_S="${DURACAO_PILOTO:-300}"
    SAIDA="${SAIDA}-piloto"
fi

SAIDA="$(realpath -m "$SAIDA")"

TOPICO_LEITURA="desempenho/recife/leitura"
TOPICO_STATUS="desempenho/recife/status"
TOPICO_FEEDBACK="desempenho/recife/feedback"
BUILD="$SAIDA/build"
BIN="$BUILD/device_recife"
ATIVO="$SAIDA/ativo/data"
TRAVA="$SAIDA/.executando"

PID_SENSOR=""
PID_AMOSTRA=""
PID_CARGA=""
PID_MOCK=""
CORRIDA=""

msg() { printf '[%s] %s\n' "$(date '+%d/%m %H:%M:%S')" "$*"; }
erro() { msg "ERRO: $*" >&2; exit 1; }

prefixo_cpu() {  # imprime "taskset -c LISTA" se pedido e disponivel
    if [ -n "$1" ] && command -v taskset >/dev/null 2>&1; then
        printf 'taskset -c %s' "$1"
    fi
}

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

compilar() {
    local novo="$BUILD/parametros.h.novo"
    mkdir -p "$BUILD" "$ATIVO"
    cat >"$novo" <<EOF
/* Gerado por experimento/rodar_desempenho.sh. Vale so para este build. */
#define MEDIR_DESEMPENHO 1
#define INTERVALO_LEITURA $INTERVALO
#define APAC_URL "http://127.0.0.1:$MOCK_PORTA/"
#define MQTT_HOST "$MQTT_HOST"
#define MQTT_PORTA $MQTT_PORTA
#define MQTT_CLIENT_ID "desempenho-sensor"
#define MQTT_TOPICO_LEITURA "$TOPICO_LEITURA"
#define MQTT_TOPICO_STATUS "$TOPICO_STATUS"
#define MQTT_TOPICO_FEEDBACK "$TOPICO_FEEDBACK"
EOF
    if [ -x "$BIN" ] && cmp -s "$novo" "$BUILD/parametros.h"; then
        rm -f "$novo"
        return
    fi
    mv "$novo" "$BUILD/parametros.h"
    msg "compilando o sensor com os parametros de $BUILD/parametros.h"
    cmake -S "$RAIZ" -B "$BUILD/cmake" -DSENSOR_DATA_DIR="$ATIVO" \
        -DCMAKE_BUILD_TYPE="$TIPO_BUILD" \
        -DCMAKE_C_FLAGS="-include $BUILD/parametros.h" >"$BUILD/cmake.log" 2>&1 ||
        erro "cmake falhou (veja $BUILD/cmake.log)"
    cmake --build "$BUILD/cmake" --target device_recife >>"$BUILD/cmake.log" 2>&1 ||
        erro "compilacao falhou (veja $BUILD/cmake.log)"
    cp "$BUILD/cmake/device_recife" "$BIN"
}

criar_plano() {
    local cab="niveis=$NIVEIS;repeticoes=$REPETICOES;duracao=$DURACAO_S;intervalo=$INTERVALO"
    if [ -f "$SAIDA/plano.txt" ]; then
        [ "$(head -n 1 "$SAIDA/plano.txt")" = "# $cab" ] ||
            erro "$SAIDA/plano.txt foi criado com outros parametros; use outra SAIDA ou apague a pasta"
        return
    fi
    python3 - "$SEMENTE" "$REPETICOES" $NIVEIS >"$SAIDA/plano.txt.tmp" <<'PY' || erro "falha no plano"
import random, sys
semente, reps, niveis = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3:]
corridas = [(n, r) for n in niveis for r in range(1, reps + 1)]
random.Random(semente).shuffle(corridas)
for n, r in corridas:
    print(n, r)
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
        echo "niveis: $NIVEIS; repeticoes: $REPETICOES; duracao_s: $DURACAO_S; intervalo_s: $INTERVALO"
        echo "broker: $MQTT_HOST:$MQTT_PORTA; mock: 127.0.0.1:$MOCK_PORTA"
        if [ -n "$FEED" ]; then
            echo "feed: $FEED ($(wc -c <"$FEED") bytes, sha256 $(sha256sum "$FEED" | cut -c1-16))"
        else
            echo "feed: sintetico (mock_apac.py --historico_h 24 --chuva 3)"
        fi
        echo "semente: $SEMENTE; p_houve: $P_HOUVE; so_perguntas: $SO_PERGUNTAS"
        echo "cpu_sensor: ${CPU_SENSOR:-livre}; cpu_carga: ${CPU_CARGA:-livre}; tipo_build: ${TIPO_BUILD:-padrao}"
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
    python3 "$EXP/carga_clientes.py" --limpar --host "$MQTT_HOST" --porta "$MQTT_PORTA" \
        --topico_leitura "$TOPICO_LEITURA" --topico_status "$TOPICO_STATUS" \
        >/dev/null 2>&1 </dev/null || msg "AVISO: nao limpou as mensagens retidas"
}

preparar_dados() {
    rm -rf "$ATIVO"
    mkdir -p "$ATIVO/raw"
    cp "$RAIZ/data/mare_recife.csv" "$RAIZ/data/drenagem_recife_antigo.csv" "$ATIVO/"
}

encerrar_sensor() {
    [ -n "$PID_SENSOR" ] || return
    if kill -0 "$PID_SENSOR" 2>/dev/null; then
        kill -TERM "$PID_SENSOR" 2>/dev/null
        for _ in $(seq 1 30); do
            kill -0 "$PID_SENSOR" 2>/dev/null || break
            sleep 0.5
        done
        kill -KILL "$PID_SENSOR" 2>/dev/null
    fi
    wait "$PID_SENSOR" 2>/dev/null
    PID_SENSOR=""
}

limpar_tudo() {
    [ -n "$PID_CARGA" ] && kill -TERM "$PID_CARGA" 2>/dev/null
    encerrar_sensor
    [ -n "$PID_AMOSTRA" ] && kill -TERM "$PID_AMOSTRA" 2>/dev/null
    [ -n "$PID_MOCK" ] && kill -TERM "$PID_MOCK" 2>/dev/null
    wait 2>/dev/null
    if [ -n "$CORRIDA" ]; then
        msg "corrida $CORRIDA interrompida; ela sera refeita na proxima execucao"
        CORRIDA=""
    fi
    rm -f "$TRAVA"
}

rodar_corrida() {
    local n="$1" r="$2" id="N${1}_r${2}"
    local dir="$SAIDA/corridas/$id" args
    [ -f "$dir/concluida" ] && return 0
    CORRIDA="$id"
    rm -rf "$dir"
    mkdir -p "$dir"
    preparar_dados
    limpar_retidos
    msg "corrida $id: $n clientes por $DURACAO_S s"

    # shellcheck disable=SC2046
    $(prefixo_cpu "$CPU_SENSOR") "$BIN" >"$dir/sensor.out" 2>&1 </dev/null &
    PID_SENSOR=$!
    python3 "$EXP/amostrar_proc.py" --pid "$PID_SENSOR" --saida "$dir/proc.csv" </dev/null &
    PID_AMOSTRA=$!
    sleep 3
    if ! kill -0 "$PID_SENSOR" 2>/dev/null; then
        tail -n 20 "$dir/sensor.out" >&2
        erro "o sensor terminou logo ao iniciar (veja $dir/sensor.out)"
    fi

    args=(--clientes "$n" --duracao "$DURACAO_S" --host "$MQTT_HOST" --porta "$MQTT_PORTA"
          --topico_leitura "$TOPICO_LEITURA" --topico_status "$TOPICO_STATUS"
          --topico_feedback "$TOPICO_FEEDBACK" --prefixo "carga-$id"
          --semente "$((SEMENTE * 1000 + r))" --p_houve "$P_HOUVE" --saida "$dir")
    [ "$SO_PERGUNTAS" = "1" ] && args+=(--so_perguntas)
    # shellcheck disable=SC2046
    $(prefixo_cpu "$CPU_CARGA") python3 "$EXP/carga_clientes.py" "${args[@]}" \
        >"$dir/carga.log" 2>&1 </dev/null &
    PID_CARGA=$!
    wait "$PID_CARGA"
    local rc=$?
    PID_CARGA=""

    encerrar_sensor
    wait "$PID_AMOSTRA" 2>/dev/null
    PID_AMOSTRA=""
    [ "$rc" -eq 0 ] || { tail -n 5 "$dir/carga.log" >&2; erro "o gerador de carga falhou na corrida $id"; }

    for f in desempenho_ciclos.csv desempenho_feedback.csv leituras_log.csv \
             feedback_log.csv limiares_estado.csv; do
        [ -f "$ATIVO/$f" ] && mv "$ATIVO/$f" "$dir/"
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

    local total feitas n r
    total=$(grep -vc '^#' "$SAIDA/plano.txt")
    while read -r n r <&3; do
        case "$n" in '#'*|'') continue ;; esac
        rodar_corrida "$n" "$r"
        feitas=$(find "$SAIDA/corridas" -name concluida | wc -l)
        msg "progresso: $feitas de $total corridas"
        sleep 5
    done 3<"$SAIDA/plano.txt"
    msg "fim. Analise: python3 experimento/analisar_desempenho.py $SAIDA"
}

estado() {
    [ -f "$SAIDA/plano.txt" ] || { echo "nenhum plano em $SAIDA"; return; }
    local total feitas
    total=$(grep -vc '^#' "$SAIDA/plano.txt")
    feitas=$(find "$SAIDA/corridas" -name concluida 2>/dev/null | wc -l)
    echo "pasta: $SAIDA"
    echo "corridas concluidas: $feitas de $total"
    echo "tempo restante estimado: $(( (total - feitas) * (DURACAO_S + 20) / 60 )) min"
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
    iniciar|piloto) executar ;;
    estado) estado ;;
    parar) parar ;;
    *) sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac

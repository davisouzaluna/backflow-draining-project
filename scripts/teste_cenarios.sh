#!/bin/bash
# Teste de ponta a ponta da regra de tres condicoes.
# Compila o sensor apontando para um feed falso (experimento/mock_apac.py) e para
# uma pasta de dados temporaria, monta uma tabua com a mare desejada e confere o
# estado e a condicao que disparou em cada cenario. Nao usa a internet nem MQTT.
# Uso, da raiz do projeto:  bash scripts/teste_cenarios.sh
set -u
RAIZ=$(cd "$(dirname "$0")/.." && pwd)
DADOS=$(mktemp -d)
BUILD="$RAIZ/build_cenarios"
PORTA=8099
export TZ=America/Recife

cmake -S "$RAIZ" -B "$BUILD" \
  -DSENSOR_DATA_DIR="$DADOS" \
  -DCMAKE_C_FLAGS="-DAPAC_URL=\\\"http://127.0.0.1:$PORTA/\\\"" >/dev/null || exit 1
make -C "$BUILD" device_recife >/dev/null || exit 1

falhas=0
# cenario NOME CHUVA_POR_REGISTRO HORAS_DE_SERIE MARE_M ESTADO_ESPERADO VIA_ESPERADA
# CHUVA vazia = feed fora do ar
cenario() {
  rm -rf "$DADOS"/*; mkdir -p "$DADOS/raw"
  cp "$RAIZ/data/drenagem_recife_antigo.csv" "$DADOS/"
  a=$(date -d '-3 hour' '+%Y-%m-%d,%H:%M'); b=$(date -d '+3 hour' '+%Y-%m-%d,%H:%M')
  printf "data,hora,altura\n%s,%s\n%s,%s\n" "$a" "$4" "$b" "$4" > "$DADOS/mare_recife.csv"
  M=""
  if [ -n "$2" ]; then
    python3 "$RAIZ/experimento/mock_apac.py" --port $PORTA --chuva "$2" --historico_h "$3" --atraso 0 >/dev/null 2>&1 &
    M=$!; sleep 1
  fi
  (cd "$BUILD" && ./device_recife --once >/dev/null 2>&1)
  [ -n "$M" ] && { kill $M; wait $M 2>/dev/null; }
  obtido=$(python3 -c "
import csv; r=list(csv.DictReader(open('$DADOS/leituras_log.csv')))[-1]
print(r['risco_codigo'], r['via_codigo'], r['chuva_24h_mm'])")
  set -- "$@" $obtido
  if [ "$7" = "$5" ] && [ "$8" = "$6" ]; then st="ok   "; else st="FALHA"; falhas=$((falhas+1)); fi
  printf "%s %-14s chuva24h=%-9s mare=%s  estado=%s (esperado %s)  via=%s (esperada %s)\n" \
    "$st" "$1" "$9" "$4" "$7" "$5" "$8" "$6"
}
# estados: 0 INDETERMINADO, 1 SEM RISCO, 2 POTENCIAL, 3 OCORRENDO
# vias:    0 nenhuma, 1 combinada, 2 so chuva, 3 so mare
cenario sem_risco     0    1  1.5  1 0   # ~5 mm em 24 h, mare baixa
cenario potencial     0.05 6  1.5  2 0   # ~31 mm, mare >= 0,7 H
cenario combinada     0.05 6  2.3  3 1   # ~31 mm e mare >= 2,0 m
cenario so_chuva      0    24 1.5  3 2   # ~108 mm >= 50 mm
cenario so_mare       0    1  2.8  3 3   # mare >= 2,7 m, pouca chuva
cenario sem_feed_mare ""   0  2.8  3 3   # sem chuva, mare extrema ainda alerta
cenario sem_feed      ""   0  2.0  0 0   # sem chuva e mare comum: indeterminado

rm -rf "$DADOS"
[ $falhas -eq 0 ] && echo "Todos os cenarios passaram." || echo "$falhas cenario(s) falharam."
exit $falhas

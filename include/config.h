#ifndef CONFIG_H
#define CONFIG_H

#ifndef DATA_DIR
#define DATA_DIR "../data"
#endif

#ifndef APAC_URL
#define APAC_URL "http://dados.apac.pe.gov.br:41120/cemaden/"
#endif
#define APAC_DATAHORA_UTC 0
#define CIDADE_ALVO "RECIFE"

#define ARQUIVO_MARE      DATA_DIR "/mare_recife.csv"
#define ARQUIVO_DRENAGEM  DATA_DIR "/drenagem_recife_antigo.csv"

#ifndef INTERVALO_LEITURA
#define INTERVALO_LEITURA 30
#endif
#define LINHA_MAX 256

#define HTTP_CONNECT_TIMEOUT_S 10L
#define HTTP_TIMEOUT_S 30L

#define JSON_CAMPO_ENVELOPE "Dados_completos"
#define JSON_CAMPO_CIDADE   "cidade"
#define JSON_CAMPO_CHUVA    "chuva"
#define JSON_CAMPO_DATAHORA "dataHora"
/* Nomes candidatos para o identificador da estacao no JSON da APAC. O
   primeiro que existir no registro vale. Confirme o nome real rodando
   scripts/inspecionar_apac.py e deixe so ele aqui. */
#define JSON_CAMPOS_ESTACAO { "codestacao", "codEstacao", "estacao", \
                              "idEstacao", "nomeEstacao", "nome" }

#define DRENAGEM_TIPO_BL "BL"
#define DRENAGEM_TIPO_PV "PV"
#define DRENAGEM_TIPO_CG "CG"

#define Z0_RECIFE 1.35
#define HABILITAR_MARE_HARMONICA 0

/* Chuva: acumulado por janela. Cada registro do feed e a chuva de um
   intervalo curto de uma estacao. O sensor soma os registros de cada
   estacao nas janelas abaixo (contadas para tras a partir do registro mais
   recente do feed) e tira a media entre as estacoes. */
#define CHUVA_JANELA_CURTA_MIN 60
#define CHUVA_JANELA_LONGA_MIN 1440
#define MAX_ESTACOES 128
/* Se o dado mais novo do feed tiver mais minutos que isto, a chuva fica
   indisponivel (estado INDETERMINADO). 0 desliga a regra. Ligue (ex.: 120)
   so depois de confirmar APAC_DATAHORA_UTC, senao a idade sai errada. */
#define CHUVA_ATRASO_MAX_MIN 0

/* Limiares iniciais (provisorios). R e o acumulado de chuva em 24 h (mm), H
   e a altura da mare (m, datum DHN). Condicao combinada: chuva24h >= R e
   mare >= H. Ha mais duas condicoes isoladas, nao adaptaveis: so chuva
   (>= LIMIAR_CHUVA_EXTREMA_MM) e so mare (>= LIMIAR_MARE_EXTREMA_M). Se o
   adaptador levar R a 0, a condicao combinada passa a depender so da mare.
   R = 8,4 mm/24 h e o inicio da faixa "chuva moderada" de Souza et al.
   (2012), que ja pode alagar no Recife. H = 2,0 m e provisorio (mare que
   agrava chuva, ver Santana et al.). 50 mm/24 h e a ordem de grandeza em que
   a chuva sozinha alaga a cidade. 2,7 m e a mare que alaga sem chuva
   (Silva Junior et al., 2020). Todos sao hipoteses a testar. */
#define LIMIAR_CHUVA_INICIAL_MM 8.4
#define LIMIAR_MARE_INICIAL_M   2.0
#define LIMIAR_CHUVA_EXTREMA_MM 50.0
#define LIMIAR_MARE_EXTREMA_M   2.7
#define LIMIAR_CHUVA_MIN_MM 0.0
#define LIMIAR_CHUVA_MAX_MM 50.0
#define LIMIAR_MARE_MIN_M   1.0
#define LIMIAR_MARE_MAX_M   2.7
#define MARGEM_POTENCIAL 0.7

#define MARE_DIF_MAX_MIN 480
#define MARE_GAP_MAX_S (10 * 3600)

#define ADAPT_HABILITADO 1
#define ADAPT_TAXA 0.3
#define ADAPT_PESO_PERDA 2.0
#define ADAPT_MARGEM 0.02
#define ADAPT_RAIO_CONFIANCA 0.15
#define ARQUIVO_ESTADO_LIMIARES DATA_DIR "/limiares_estado.csv"

#define MQTT_HABILITADO 1
#ifndef MQTT_HOST
#define MQTT_HOST "localhost"
#endif
#ifndef MQTT_PORTA
#define MQTT_PORTA 1883
#endif
#define MQTT_KEEPALIVE_S 60
#define MQTT_QOS 1
#ifndef MQTT_CLIENT_ID
#define MQTT_CLIENT_ID "sensor-virtual-recife"
#endif
#define MQTT_USUARIO ""
#define MQTT_SENHA ""
#ifndef MQTT_TOPICO_LEITURA
#define MQTT_TOPICO_LEITURA "backflow/recife/leitura"
#endif
#ifndef MQTT_TOPICO_STATUS
#define MQTT_TOPICO_STATUS  "backflow/recife/status"
#endif
#ifndef MQTT_TOPICO_FEEDBACK
#define MQTT_TOPICO_FEEDBACK "backflow/recife/feedback"
#endif

#define FEEDBACK_HABILITADO 1
#define FEEDBACK_VALIDADE_S 3600
#define FEEDBACK_MAX_POR_USUARIO_HORA 6
#define FEEDBACK_MAX_ATUALIZACOES_HORA 12
#define PERGUNTA_INTERVALO_MIN_S 900
#define PERGUNTA_EPSILON 0.02
#define FEEDBACK_SEMENTE 0
#define ARQUIVO_FEEDBACK DATA_DIR "/feedback_log.csv"


#define LOG_HABILITADO 1
#define ARQUIVO_LOG DATA_DIR "/leituras_log.csv"
#define LOG_BRUTO_HABILITADO 1
#define LOG_BRUTO_A_CADA 10
#define DIR_BRUTO DATA_DIR "/raw"

/* Medicao de desempenho (experimento/rodar_desempenho.sh). Com 1, o sensor
   grava o tempo de cada etapa do ciclo, a CPU e a memoria do processo e o
   tempo de tratamento de cada confirmacao. Com 0 (padrao), nada disso e
   compilado. */
#ifndef MEDIR_DESEMPENHO
#define MEDIR_DESEMPENHO 0
#endif
#define ARQUIVO_DESEMPENHO_CICLOS   DATA_DIR "/desempenho_ciclos.csv"
#define ARQUIVO_DESEMPENHO_FEEDBACK DATA_DIR "/desempenho_feedback.csv"

#endif

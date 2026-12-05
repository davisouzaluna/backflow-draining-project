#ifndef MEDICAO_H
#define MEDICAO_H

#include "sensor_virtual.h"

/* Etapas do ciclo de leitura, na ordem de main.c. */
enum {
    MED_LEITURA,        /* sensor_ler: coleta, interpretacao e regra */
    MED_REG_FEEDBACK,   /* feedback_registrar_leitura (inclui espera pela trava) */
    MED_RELATORIO,      /* relatorio_imprimir */
    MED_LOG,            /* log_csv_registrar */
    MED_PUBLICACAO,     /* mqtt_publicar_leitura */
    MED_ETAPAS
};

typedef struct {
    double inicio_ms;
    double ultima_ms;
    double etapa_ms[MED_ETAPAS];
    double cpu_thread_ms;
} MedicaoCiclo;

double medicao_agora_ms(void);
int medicao_iniciar(void);
void medicao_ciclo_inicio(MedicaoCiclo *m);
void medicao_etapa(MedicaoCiclo *m, int etapa);
void medicao_ciclo_fim(MedicaoCiclo *m, const LeituraVirtual *l);
void medicao_feedback(double inicio_ms, double fim_ms, int aceito);
void medicao_encerrar(void);

#endif

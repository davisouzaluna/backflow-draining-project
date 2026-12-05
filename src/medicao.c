#define _GNU_SOURCE
#include "config.h"
#include "medicao.h"

#if MEDIR_DESEMPENHO

#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>

/* Confirmacoes tratadas entre dois fins de ciclo ficam numa fila em memoria
   e vao para o disco no fim do ciclo seguinte, fora das etapas medidas. Assim
   a medicao nao escreve em disco dentro de feedback_processar. */
#define FILA_MAX 65536

typedef struct {
    double fim_epoch_ms;
    double duracao_us;
    int aceito;
} RegistroFeedback;

static pthread_mutex_t trava = PTHREAD_MUTEX_INITIALIZER;
static RegistroFeedback fila[FILA_MAX];
static RegistroFeedback copia[FILA_MAX];
static size_t n_fila;
static unsigned long descartadas;
static FILE *f_ciclos;
static FILE *f_feedback;
static double cpu_processo_ant_ms = -1.0;
static double custo_medicao_ms;

static double ts_ms(const struct timespec *t)
{
    return (double)t->tv_sec * 1000.0 + (double)t->tv_nsec / 1e6;
}

double medicao_agora_ms(void)
{
    struct timespec t;

    clock_gettime(CLOCK_MONOTONIC, &t);
    return ts_ms(&t);
}

static double epoch_ms(void)
{
    struct timespec t;

    clock_gettime(CLOCK_REALTIME, &t);
    return ts_ms(&t);
}

static double cpu_ms(int quem)
{
    struct rusage r;

    if (getrusage(quem, &r) != 0)
        return -1.0;
    return (double)(r.ru_utime.tv_sec + r.ru_stime.tv_sec) * 1000.0 +
           (double)(r.ru_utime.tv_usec + r.ru_stime.tv_usec) / 1000.0;
}

static long rss_kb(void)
{
    long paginas = 0, residentes = 0;
    FILE *f = fopen("/proc/self/statm", "r");

    if (f == NULL)
        return -1;
    if (fscanf(f, "%ld %ld", &paginas, &residentes) != 2)
        residentes = -1;
    fclose(f);
    if (residentes < 0)
        return -1;
    return residentes * (sysconf(_SC_PAGESIZE) / 1024);
}

static FILE *abrir(const char *caminho, const char *cabecalho)
{
    FILE *f = fopen(caminho, "a");

    if (f == NULL) {
        fprintf(stderr, "Medicao: nao abriu %s\n", caminho);
        return NULL;
    }
    if (ftell(f) == 0)
        fputs(cabecalho, f);
    return f;
}

int medicao_iniciar(void)
{
    f_ciclos = abrir(ARQUIVO_DESEMPENHO_CICLOS,
                     "epoch_ms,boot_id,seq,leitura_ms,reg_feedback_ms,relatorio_ms,"
                     "log_ms,publicacao_ms,total_ms,cpu_thread_ms,cpu_processo_ms,"
                     "rss_kb,confirmacoes,aceitas,descartadas,medicao_ms\n");
    f_feedback = abrir(ARQUIVO_DESEMPENHO_FEEDBACK,
                       "epoch_ms,ciclo_seq,duracao_us,aceito\n");
    return f_ciclos != NULL && f_feedback != NULL;
}

void medicao_ciclo_inicio(MedicaoCiclo *m)
{
    memset(m, 0, sizeof(*m));
    m->inicio_ms = medicao_agora_ms();
    m->ultima_ms = m->inicio_ms;
    m->cpu_thread_ms = cpu_ms(RUSAGE_THREAD);
}

void medicao_etapa(MedicaoCiclo *m, int etapa)
{
    double agora = medicao_agora_ms();

    if (etapa >= 0 && etapa < MED_ETAPAS)
        m->etapa_ms[etapa] = agora - m->ultima_ms;
    m->ultima_ms = agora;
}

static void gravar_fila(unsigned long ciclo_seq, int tem_seq,
                        size_t *n_out, size_t *aceitas_out, unsigned long *desc_out)
{
    size_t n, i, aceitas = 0;
    unsigned long desc;

    pthread_mutex_lock(&trava);
    n = n_fila;
    memcpy(copia, fila, n * sizeof(fila[0]));
    n_fila = 0;
    desc = descartadas;
    descartadas = 0;
    pthread_mutex_unlock(&trava);

    for (i = 0; i < n; i++) {
        aceitas += copia[i].aceito ? 1 : 0;
        if (f_feedback == NULL)
            continue;
        if (tem_seq)
            fprintf(f_feedback, "%.3f,%lu,%.3f,%d\n", copia[i].fim_epoch_ms,
                    ciclo_seq, copia[i].duracao_us, copia[i].aceito);
        else
            fprintf(f_feedback, "%.3f,,%.3f,%d\n", copia[i].fim_epoch_ms,
                    copia[i].duracao_us, copia[i].aceito);
    }
    if (n_out)
        *n_out = n;
    if (aceitas_out)
        *aceitas_out = aceitas;
    if (desc_out)
        *desc_out = desc;
}

void medicao_ciclo_fim(MedicaoCiclo *m, const LeituraVirtual *l)
{
    double total = m->ultima_ms - m->inicio_ms;
    double cpu_thread = cpu_ms(RUSAGE_THREAD) - m->cpu_thread_ms;
    double cpu_agora = cpu_ms(RUSAGE_SELF);
    double cpu_processo = cpu_processo_ant_ms < 0.0 ? cpu_agora
                                                    : cpu_agora - cpu_processo_ant_ms;
    long rss = rss_kb();
    double t0 = medicao_agora_ms();
    size_t n = 0, aceitas = 0;
    unsigned long desc = 0;

    cpu_processo_ant_ms = cpu_agora;
    gravar_fila(l->seq, 1, &n, &aceitas, &desc);
    if (f_ciclos != NULL) {
        fprintf(f_ciclos,
                "%.3f,%lld,%lu,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%ld,%zu,%zu,%lu,%.3f\n",
                epoch_ms(), l->boot_id, l->seq,
                m->etapa_ms[MED_LEITURA], m->etapa_ms[MED_REG_FEEDBACK],
                m->etapa_ms[MED_RELATORIO], m->etapa_ms[MED_LOG],
                m->etapa_ms[MED_PUBLICACAO], total, cpu_thread, cpu_processo,
                rss, n, aceitas, desc, custo_medicao_ms);
        fflush(f_ciclos);
    }
    if (f_feedback != NULL)
        fflush(f_feedback);
    custo_medicao_ms = medicao_agora_ms() - t0;
}

void medicao_feedback(double inicio_ms, double fim_ms, int aceito)
{
    double fim_epoch = epoch_ms();

    pthread_mutex_lock(&trava);
    if (n_fila < FILA_MAX) {
        fila[n_fila].fim_epoch_ms = fim_epoch;
        fila[n_fila].duracao_us = (fim_ms - inicio_ms) * 1000.0;
        fila[n_fila].aceito = aceito;
        n_fila++;
    } else {
        descartadas++;
    }
    pthread_mutex_unlock(&trava);
}

void medicao_encerrar(void)
{
    gravar_fila(0, 0, NULL, NULL, NULL);
    if (f_ciclos != NULL)
        fclose(f_ciclos);
    if (f_feedback != NULL)
        fclose(f_feedback);
    f_ciclos = NULL;
    f_feedback = NULL;
}

#else

typedef int medicao_desligada;

#endif

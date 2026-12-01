#ifndef CHUVA_H
#define CHUVA_H

#include <stddef.h>
#include "json_parser.h"

typedef struct {
    int disponivel;
    double soma_chuva;     /* soma de todos os registros do feed (diagnostico) */
    double maior_chuva;    /* maior registro isolado */
    double soma_1h;        /* soma dos registros na janela curta, todas as estacoes */
    double soma_24h;       /* soma dos registros na janela longa, todas as estacoes */
    int total_estacoes;    /* estacoes na janela longa (ver estacoes_ident) */
    int estacoes_ident;    /* 1 = contadas pelo id; 0 = estimadas pelo ultimo instante */
    int registros;         /* registros validos dentro da janela longa */
    char ultima_leitura[64];
    int curl_rc;
    long http_code;
    double fetch_ms;
    double connect_ms;
    double ttfb_ms;
    size_t bytes;
    double idade_dado_s;
} DadosChuva;

int chuva_agregar(const RegistroChuva *registros, size_t n, DadosChuva *saida);
int chuva_obter(const char *url, DadosChuva *saida);
double chuva_1h(const DadosChuva *c);
double chuva_24h(const DadosChuva *c);
/* Mantida por compatibilidade: igual a chuva_24h(). */
double chuva_media(const DadosChuva *c);

#endif

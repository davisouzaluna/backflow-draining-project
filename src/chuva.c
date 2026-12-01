#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "config.h"
#include "http_client.h"
#include "tempo_util.h"
#include "log_bruto.h"
#include "chuva.h"

static int id_novo(char ids[][48], int *n, const char *id)
{
    int i;

    for (i = 0; i < *n; i++)
        if (strcmp(ids[i], id) == 0)
            return 0;
    if (*n < MAX_ESTACOES) {
        strncpy(ids[*n], id, 47);
        ids[*n][47] = '\0';
        (*n)++;
    }
    return 1;
}

/* Soma os registros de cada janela, contada para tras a partir do registro
   mais recente do feed (assim o resultado nao depende do fuso do relogio).
   O acumulado por estacao e a soma de todos os registros dividida pelo numero
   de estacoes. Sem identificador no feed, o numero de estacoes e estimado
   pelo total de registros no instante mais recente. */
int chuva_agregar(const RegistroChuva *registros, size_t n, DadosChuva *saida)
{
    static char ids[MAX_ESTACOES][48];
    long long ultima = -1;
    time_t t_ref = 0;
    int tem_ref = 0, n_ids = 0, n_no_ref = 0;
    const long janela_curta = CHUVA_JANELA_CURTA_MIN * 60L;
    const long janela_longa = CHUVA_JANELA_LONGA_MIN * 60L;
    size_t i;

    if (saida == NULL)
        return 0;
    memset(saida, 0, sizeof(*saida));
    if (registros == NULL)
        return 0;

    for (i = 0; i < n; i++) {
        const RegistroChuva *r = &registros[i];
        long long chave = tempo_chave_datahora(r->data_hora);
        time_t t;

        if (chave >= ultima) {
            ultima = chave;
            strncpy(saida->ultima_leitura, r->data_hora,
                    sizeof(saida->ultima_leitura) - 1);
        }
        if (!r->tem_chuva)
            continue;
        saida->soma_chuva += r->chuva;
        if (r->chuva > saida->maior_chuva)
            saida->maior_chuva = r->chuva;
        if (tempo_epoch_datahora(r->data_hora, APAC_DATAHORA_UTC, &t) &&
            (!tem_ref || t > t_ref)) {
            t_ref = t;
            tem_ref = 1;
        }
    }
    if (!tem_ref)
        return 0;

    for (i = 0; i < n; i++) {
        const RegistroChuva *r = &registros[i];
        time_t t;
        double dt;

        if (!r->tem_chuva ||
            !tempo_epoch_datahora(r->data_hora, APAC_DATAHORA_UTC, &t))
            continue;
        dt = difftime(t_ref, t);
        if (dt < 0.0 || dt >= (double)janela_longa)
            continue;
        saida->soma_24h += r->chuva;
        saida->registros++;
        if (dt < (double)janela_curta)
            saida->soma_1h += r->chuva;
        if (dt == 0.0)
            n_no_ref++;
        if (r->estacao[0] != '\0')
            id_novo(ids, &n_ids, r->estacao);
    }

    if (n_ids > 0) {
        saida->total_estacoes = n_ids;
        saida->estacoes_ident = 1;
    } else {
        saida->total_estacoes = n_no_ref;
        saida->estacoes_ident = 0;
    }
    saida->disponivel = saida->registros > 0 && saida->total_estacoes > 0;
    return saida->disponivel;
}

int chuva_obter(const char *url, DadosChuva *saida)
{
    char *raw;
    RegistroChuva *registros = NULL;
    HttpMetricas hm;
    int n, ok = 0;
    time_t fonte;

    if (saida == NULL)
        return 0;
    memset(saida, 0, sizeof(*saida));

    raw = http_get_ex(url, &hm);
    if (raw != NULL) {
        log_bruto_salvar(raw);
        n = json_apac_extrair(raw, CIDADE_ALVO, &registros);
        free(raw);
        if (n > 0)
            ok = chuva_agregar(registros, (size_t)n, saida);
        free(registros);
    }

    saida->curl_rc = hm.curl_rc;
    saida->http_code = hm.http_code;
    saida->fetch_ms = hm.total_ms;
    saida->connect_ms = hm.connect_ms;
    saida->ttfb_ms = hm.ttfb_ms;
    saida->bytes = hm.bytes;
    saida->idade_dado_s = -1.0;
    if (saida->ultima_leitura[0] != '\0' &&
        tempo_epoch_datahora(saida->ultima_leitura, APAC_DATAHORA_UTC, &fonte))
        saida->idade_dado_s = difftime(time(NULL), fonte);
#if CHUVA_ATRASO_MAX_MIN > 0
    if (saida->idade_dado_s > CHUVA_ATRASO_MAX_MIN * 60.0)
        saida->disponivel = ok = 0;
#endif
    return ok;
}

double chuva_1h(const DadosChuva *c)
{
    if (c == NULL || c->total_estacoes <= 0)
        return 0.0;
    return c->soma_1h / c->total_estacoes;
}

double chuva_24h(const DadosChuva *c)
{
    if (c == NULL || c->total_estacoes <= 0)
        return 0.0;
    return c->soma_24h / c->total_estacoes;
}

double chuva_media(const DadosChuva *c)
{
    return chuva_24h(c);
}

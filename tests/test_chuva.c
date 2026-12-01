#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "config.h"
#include "chuva.h"
#include "json_parser.h"
#include "analisador.h"

static int falhas;

#define CHECK(cond, msg)                                              \
    do {                                                              \
        if (!(cond)) {                                                \
            printf("FALHOU: %s (linha %d)\n", msg, __LINE__);         \
            falhas++;                                                 \
        }                                                             \
    } while (0)

static RegistroChuva reg(const char *est, const char *dh, double mm)
{
    RegistroChuva r;

    memset(&r, 0, sizeof(r));
    r.tem_chuva = 1;
    r.chuva = mm;
    strncpy(r.data_hora, dh, sizeof(r.data_hora) - 1);
    if (est != NULL)
        strncpy(r.estacao, est, sizeof(r.estacao) - 1);
    return r;
}

/* Duas estacoes, janela de 24 h, uma leitura antiga fora da janela. */
static void test_janelas_por_estacao(void)
{
    RegistroChuva v[] = {
        reg("A", "2026-05-28 12:00", 1.0),
        reg("B", "2026-05-28 12:00", 3.0),
        reg("A", "2026-05-28 11:30", 2.0),   /* dentro de 1 h */
        reg("B", "2026-05-28 11:30", 4.0),
        reg("A", "2026-05-28 06:00", 5.0),   /* so na janela de 24 h */
        reg("B", "2026-05-28 06:00", 7.0),
        reg("A", "2026-05-27 11:59", 99.0),  /* mais de 24 h antes: fora */
    };
    DadosChuva c;

    CHECK(chuva_agregar(v, sizeof(v) / sizeof(v[0]), &c), "agregar devolve disponivel");
    CHECK(c.estacoes_ident == 1 && c.total_estacoes == 2, "2 estacoes pelo id");
    CHECK(fabs(c.soma_1h - 10.0) < 1e-9, "soma 1 h");
    CHECK(fabs(c.soma_24h - 22.0) < 1e-9, "soma 24 h ignora registro fora da janela");
    CHECK(fabs(chuva_1h(&c) - 5.0) < 1e-9, "media 1 h por estacao");
    CHECK(fabs(chuva_24h(&c) - 11.0) < 1e-9, "media 24 h por estacao");
    CHECK(strcmp(c.ultima_leitura, "2026-05-28 12:00") == 0, "ultima leitura");
}

/* Sem id de estacao: estima as estacoes pelo ultimo instante. */
static void test_sem_id_estima_estacoes(void)
{
    RegistroChuva v[] = {
        reg(NULL, "2026-05-28 12:00", 1.0),
        reg(NULL, "2026-05-28 12:00", 3.0),
        reg(NULL, "2026-05-28 11:00", 2.0),
        reg(NULL, "2026-05-28 11:00", 4.0),
    };
    DadosChuva c;

    chuva_agregar(v, 4, &c);
    CHECK(c.estacoes_ident == 0 && c.total_estacoes == 2, "estimativa: 2 estacoes");
    CHECK(fabs(chuva_24h(&c) - 5.0) < 1e-9, "24 h = 10 mm / 2 estacoes");
}

static void test_vazio_e_sem_valor(void)
{
    RegistroChuva v[1];
    DadosChuva c;

    CHECK(!chuva_agregar(NULL, 0, &c), "sem registros: indisponivel");
    memset(v, 0, sizeof(v));
    strcpy(v[0].data_hora, "2026-05-28 12:00");
    CHECK(!chuva_agregar(v, 1, &c), "registro sem valor numerico: indisponivel");
    CHECK(chuva_24h(&c) == 0.0, "acumulado 0 sem dado");
}

/* Parser: o id da estacao e extraido do JSON aninhado da APAC. */
static void test_parser_estacao(void)
{
    const char *json =
        "[{\"Dados_completos\":\"{\\\"cidade\\\":\\\"RECIFE\\\","
        "\\\"codEstacao\\\":\\\"260790201A\\\",\\\"chuva\\\":0.2,"
        "\\\"dataHora\\\":\\\"2026-05-28 12:00\\\"}\"},"
        "{\"Dados_completos\":\"{\\\"cidade\\\":\\\"OLINDA\\\","
        "\\\"codEstacao\\\":\\\"X\\\",\\\"chuva\\\":9.9,"
        "\\\"dataHora\\\":\\\"2026-05-28 12:00\\\"}\"}]";
    RegistroChuva *v = NULL;
    int n = json_apac_extrair(json, "RECIFE", &v);

    CHECK(n == 1, "so Recife");
    if (n == 1) {
        CHECK(strcmp(v[0].estacao, "260790201A") == 0, "id da estacao lido");
        CHECK(fabs(v[0].chuva - 0.2) < 1e-9, "valor lido");
    }
    free(v);
}

static Analise rodar(double chuva24, int chuva_ok, double mare, int mare_ok,
                     double R, double H)
{
    DadosChuva c;
    DadosMare m;
    Limiares l;

    memset(&c, 0, sizeof(c));
    memset(&m, 0, sizeof(m));
    l.chuva_mm = R;
    l.mare_m = H;
    c.disponivel = chuva_ok;
    c.soma_24h = chuva24;
    c.total_estacoes = 1;
    m.disponivel = mare_ok;
    m.altura = mare;
    return analisador_executar(&c, &m, l);
}

static void test_tres_condicoes(void)
{
    Analise a;

    a = rodar(10.0, 1, 2.2, 1, 8.4, 2.0);
    CHECK(a.risco == RISCO_OCORRENDO && a.via == VIA_COMBINADA, "chuva moderada + mare alta");
    a = rodar(10.0, 1, 1.5, 1, 8.4, 2.0);
    CHECK(a.risco != RISCO_OCORRENDO, "chuva moderada com mare baixa nao alerta");
    a = rodar(2.0, 1, 2.2, 1, 8.4, 2.0);
    CHECK(a.risco != RISCO_OCORRENDO, "mare alta sem chuva nao alerta");
    a = rodar(60.0, 1, 1.0, 1, 8.4, 2.0);
    CHECK(a.risco == RISCO_OCORRENDO && a.via == VIA_SO_CHUVA, "chuva extrema alerta sozinha");
    a = rodar(0.0, 1, 2.8, 1, 8.4, 2.0);
    CHECK(a.risco == RISCO_OCORRENDO && a.via == VIA_SO_MARE, "mare extrema alerta sozinha");
}

static void test_dado_faltando(void)
{
    Analise a;

    a = rodar(0.0, 0, 2.2, 1, 8.4, 2.0);
    CHECK(a.risco == RISCO_INDETERMINADO, "sem chuva e mare comum: indeterminado");
    a = rodar(0.0, 0, 2.8, 1, 8.4, 2.0);
    CHECK(a.risco == RISCO_OCORRENDO && a.via == VIA_SO_MARE,
          "sem chuva, mare extrema ainda alerta");
    a = rodar(60.0, 1, 0.0, 0, 8.4, 2.0);
    CHECK(a.risco == RISCO_OCORRENDO && a.via == VIA_SO_CHUVA,
          "sem mare, chuva extrema ainda alerta");
    a = rodar(10.0, 1, 0.0, 0, 8.4, 2.0);
    CHECK(a.risco == RISCO_INDETERMINADO, "sem mare e chuva comum: indeterminado");
}

int main(void)
{
    test_janelas_por_estacao();
    test_sem_id_estima_estacoes();
    test_vazio_e_sem_valor();
    test_parser_estacao();
    test_tres_condicoes();
    test_dado_faltando();
    if (falhas == 0)
        printf("OK: todos os testes de chuva passaram\n");
    return falhas != 0;
}

#include <string.h>
#include "config.h"
#include "analisador.h"

static int acima(const Avaliacao *a)
{
    return a->resultado == META_ACIMA;
}

Avaliacao analisador_avaliar(double valor, double meta, int disponivel)
{
    Avaliacao a;

    a.valor = valor;
    a.meta = meta;
    if (!disponivel)
        a.resultado = META_SEM_DADO;
    else
        a.resultado = (valor >= meta) ? META_ACIMA : META_ABAIXO;
    return a;
}

/* Tres condicoes, da mais forte para a mais fraca:
   1. so mare (>= LIMIAR_MARE_EXTREMA_M): alaga sem chuva;
   2. so chuva (>= LIMIAR_CHUVA_EXTREMA_MM): alaga com mare qualquer;
   3. combinada (chuva24h >= R e mare >= H): a mare alta baixa a chuva
      necessaria. R e H sao os limiares que o adaptador ajusta.
   As duas primeiras so precisam de uma das variaveis. */
static NivelRisco classificar_risco(const Analise *a, ViaRisco *via)
{
    *via = VIA_NENHUMA;
    if (acima(&a->mare_extrema)) {
        *via = VIA_SO_MARE;
        return RISCO_OCORRENDO;
    }
    if (acima(&a->chuva_extrema)) {
        *via = VIA_SO_CHUVA;
        return RISCO_OCORRENDO;
    }
    if (a->chuva_limiar.resultado == META_SEM_DADO ||
        a->mare_limiar.resultado == META_SEM_DADO)
        return RISCO_INDETERMINADO;
    if (acima(&a->chuva_limiar) && acima(&a->mare_limiar)) {
        *via = VIA_COMBINADA;
        return RISCO_OCORRENDO;
    }
    if (acima(&a->chuva_margem) && acima(&a->mare_margem))
        return RISCO_POTENCIAL;
    return RISCO_NENHUM;
}

Analise analisador_executar(const DadosChuva *chuva, const DadosMare *mare,
                            Limiares lim)
{
    Analise a;
    int ok_chuva = chuva != NULL && chuva->disponivel;
    int ok_mare = mare != NULL && mare->disponivel;
    int chuva_dispensavel = lim.chuva_mm <= 0.0;
    double media = ok_chuva ? chuva_24h(chuva) : 0.0;
    double h = ok_mare ? mare_altura_efetiva(mare) : 0.0;
    int usa_chuva = ok_chuva || chuva_dispensavel;

    memset(&a, 0, sizeof(a));
    a.limiares = lim;
    a.mare_m = h;
    a.chuva_limiar = analisador_avaliar(media, lim.chuva_mm, usa_chuva);
    a.chuva_margem = analisador_avaliar(media, lim.chuva_mm * MARGEM_POTENCIAL, usa_chuva);
    a.mare_limiar = analisador_avaliar(h, lim.mare_m, ok_mare);
    a.mare_margem = analisador_avaliar(h, lim.mare_m * MARGEM_POTENCIAL, ok_mare);
    a.chuva_extrema = analisador_avaliar(media, LIMIAR_CHUVA_EXTREMA_MM, ok_chuva);
    a.mare_extrema = analisador_avaliar(h, LIMIAR_MARE_EXTREMA_M, ok_mare);
    a.risco = classificar_risco(&a, &a.via);
    a.alerta = a.risco == RISCO_OCORRENDO;
    return a;
}

const char *analisador_nome_comparacao(ComparacaoMeta c)
{
    switch (c) {
    case META_ACIMA:  return "ACIMA";
    case META_ABAIXO: return "ABAIXO";
    default:          return "SEM DADO";
    }
}

const char *analisador_nome_risco(NivelRisco r)
{
    switch (r) {
    case RISCO_OCORRENDO: return "ALAGAMENTO COMPOSTO EM OCORRENCIA";
    case RISCO_POTENCIAL: return "RISCO DE ALAGAMENTO COMPOSTO";
    case RISCO_NENHUM:    return "SEM RISCO";
    default:              return "DADOS INSUFICIENTES";
    }
}

const char *analisador_nome_via(ViaRisco v)
{
    switch (v) {
    case VIA_COMBINADA: return "chuva e mare";
    case VIA_SO_CHUVA:  return "so chuva";
    case VIA_SO_MARE:   return "so mare";
    default:            return "nenhuma";
    }
}

# Experimentos do sensor virtual

Esta pasta reúne dois experimentos e as ferramentas de coleta do sensor.

| Experimento | Situação | Seção(do projet da disciplina) |
|---|---|---|
| RTT do sistema com vários sensores e clientes | pronto para rodar; alimenta o artigo da disciplina | [7](#7-experimento-de-rtt-sensores-e-clientes) |
| Desempenho do sensor com N clientes (piloto) | concluído; substituído pelo experimento de RTT | [1](#1-experimento-de-desempenho) |
| Validação retrospectiva (acerto dos alertas) | planejado; depende de ocorrências reais de alagamento | [3](#3-validação-retrospectiva-planejada) |

Os números que saem em modo sintético (`gerar_sinteticos.py`, `simulador_feedback.py`, notebook em modo `sintetico`) servem só para testar o código. Não use esses números como resultado.

---

## 1. Experimento de desempenho

### 1.1 O que mede

- **Sistema:** só o processo `device_recife`. O broker e o painel ficam fora da medição.
- **Fator:** N clientes que respondem à pergunta do painel em toda leitura (pior caso), com N ∈ {0, 1, 10, 50, 100}.
- **Métricas:** duração do ciclo (média e p95) e de cada etapa; CPU do processo por ciclo; tempo de tratamento de cada confirmação; memória residente.
- **Parâmetros fixos:** ciclo de 30 s; limites do feedback (`include/config.h`); feed da APAC servido por um mock local que repete uma resposta real gravada.

O script `rodar_desempenho.sh` não altera `include/config.h`. Ele grava os parâmetros do experimento em `<saída>/build/parametros.h`, compila um binário separado com `MEDIR_DESEMPENHO=1` e deixa o build de produção intacto.

### 1.2 Requisitos (uma vez)

```bash
sudo apt install -y build-essential cmake libcurl4-openssl-dev libcjson-dev libmosquitto-dev mosquitto tmux

python3 -m venv .venv
source .venv/bin/activate
pip install -r experimento/requirements.txt
```

### 1.3 Antes de cada sessão

1. Deixe o Mosquitto rodando (`mosquitto -c deploy/mosquitto.conf` num terminal à parte, se ele não sobe como serviço). O experimento usa os tópicos `desempenho/recife/*`, separados dos de produção.
2. Pare o sensor de produção, se ele roda na mesma máquina: `sudo systemctl stop sensor-virtual`. O script se recusa a rodar se encontrar outro `device_recife` ativo (`FORCAR=1` ignora a checagem).
3. Confira se existe uma resposta real da APAC em `data/raw/apac_*.json`. O sensor de produção grava uma a cada 10 ciclos. Sem ela, o script usa um feed sintético e avisa.
4. Confira se a tábua de maré (`data/mare_recife.csv`) cobre pelo menos até amanhã. O script verifica isso.

### 1.4 Executar

Rode tudo **da raiz do repositório**, **sem `sudo`** e dentro do `tmux` (fechar o terminal mata o experimento):

```bash
tmux new -s exp
source .venv/bin/activate

# 1) Piloto (~22 min): N = 0 e 100, 2 repetições de 5 min
experimento/rodar_desempenho.sh piloto
python3 experimento/analisar_desempenho.py experimento/resultados/desempenho-piloto --piloto

# 2) Completo (~4 h no padrão): 5 níveis x 5 repetições x 10 min, em ordem aleatória
experimento/rodar_desempenho.sh iniciar
```

A seção 7 do `resumo.txt` do piloto sugere quantas repetições usar no experimento completo.

Comandos úteis:

```bash
experimento/rodar_desempenho.sh estado    # corridas feitas e tempo restante
experimento/rodar_desempenho.sh parar     # interrompe
```

Para sair do tmux sem parar nada, aperte `Ctrl+B` e depois `D`; para voltar, use `tmux attach -t exp`. Se a máquina desligar, rode `iniciar` de novo: as corridas concluídas ficam e a interrompida recomeça.

### 1.5 Variáveis

Passe as variáveis na frente do comando, por exemplo `REPETICOES=3 DURACAO_S=300 experimento/rodar_desempenho.sh iniciar`.

| Variável | Padrão | Uso |
|---|---|---|
| `NIVEIS` | `0 1 10 50 100` | valores de N; acrescente `200` para passar do limite de 128 usuários da tabela do feedback |
| `REPETICOES` | `5` | repetições por nível |
| `DURACAO_S` | `600` | duração de cada corrida em segundos |
| `INTERVALO` | `30` | período do ciclo; mantenha 30, que é o valor do sistema |
| `FEED` | a mais nova em `data/raw` | resposta gravada da APAC que o mock repete |
| `CPU_SENSOR`, `CPU_CARGA` | vazio | núcleos para o sensor e para a carga (`taskset`), por exemplo `0-1` e `2-3` |
| `SAIDA` | `experimento/resultados/desempenho` | pasta dos resultados |
| `SEMENTE` | `1` | semente da ordem aleatória das corridas |
| `INIBIDO` | vazio | use `INIBIDO=1` para pular o bloqueio de suspensão (necessário no WSL) |

Escolha as variáveis antes do primeiro `iniciar` e mantenha até o fim. Se mudar no meio, o script recusa continuar; use outra `SAIDA` ou apague a pasta.

Tempo aproximado: cada corrida leva `DURACAO_S` + 20 s. Com `DURACAO_S=300`, cada corrida tem só 8 ciclos úteis, e o p95 da duração do ciclo fica quase igual ao máximo.

### 1.6 Resultados

```
experimento/resultados/desempenho/
├── manifesto.txt          máquina, CPU, memória, SO, commit, feed e parâmetros
├── plano.txt              ordem das corridas
├── build/                 binário do experimento e parametros.h
├── corridas/N<n>_r<r>/
│   ├── desempenho_ciclos.csv     uma linha por ciclo: tempo de cada etapa, CPU, memória
│   ├── desempenho_feedback.csv   uma linha por confirmação: tempo de tratamento, aceita ou não
│   ├── proc.csv                  monitor externo (/proc a cada 1 s)
│   ├── feedback_log.csv          destino de cada confirmação (aceita, limite_usuario...)
│   └── carga_resumo.json         início e fim da carga, clientes conectados, respostas enviadas
└── analise/               (gerada pelo analisar_desempenho.py)
```

A pasta `experimento/resultados/` está no `.gitignore`.

### 1.7 Análise

```bash
python3 experimento/analisar_desempenho.py experimento/resultados/desempenho
```

Saídas em `experimento/resultados/desempenho/analise/`:

| Arquivo | Conteúdo |
|---|---|
| `resumo.txt` | média e IC de 95% por nível; tempo por etapa; diferença de cada nível para N = 0; ANOVA de um fator; validação do modelo linear (ajuste com N ≤ 50, previsão em N = 100); conferências |
| `por_corrida.csv` | uma linha por corrida, com todas as métricas |
| `por_nivel.csv` | média e meia largura do IC por nível |
| `tabela_desempenho.tex` | linhas prontas para a tabela do artigo |
| `fig_desempenho.pdf` / `.png` | (a) CPU por ciclo × N com a reta do modelo; (b) duração do ciclo × N |

A análise descarta os 2 primeiros ciclos de cada corrida (aquecimento; `--aquecimento` muda isso). Para outros gráficos, comece pelo `por_corrida.csv`; para distribuições, use os CSV de cada corrida.

### 1.8 Problemas comuns

| Mensagem | Causa e solução |
|---|---|
| `Failed to inhibit: Access denied` | o usuário não pode bloquear a suspensão (comum no WSL). Rode com `INIBIDO=1`. No WSL, desative a suspensão do Windows em *Configurações → Sistema → Energia* durante o experimento. |
| `Failed to execute : No such file or directory` | o script foi chamado como `bash rodar_desempenho.sh`. Chame como `experimento/rodar_desempenho.sh` a partir da raiz. |
| `falta o paho-mqtt` | o `.venv` não está ativo, ou o script rodou com `sudo`. Ative o `.venv` e rode sem `sudo`. |
| `plano.txt foi criado com outros parametros` | as variáveis mudaram depois do primeiro `iniciar`. Use outra `SAIDA` ou apague a pasta. |
| pastas de resultado com dono `root` | o script rodou com `sudo`. Corrija com `sudo chown -R "$USER": experimento/resultados`. |

---

## 2. Coleta contínua

### 2.1 Primeiro dia

```bash
python3 scripts/inspecionar_apac.py --salvar data/raw/amostra.json
cmake -S . -B build && cmake --build build && ctest --test-dir build
```

Leia o "VEREDITO SOBRE HISTÓRICO" do `inspecionar_apac.py`:

- Se o feed traz uma série de várias horas, coletas esparsas ainda reconstroem o período entre elas.
- Se traz só a última leitura, cada buraco de coleta é perda definitiva, e a coleta redundante (2.2) passa a ser necessária.

Confirme também a janela do campo `chuva` e o fuso de `dataHora`. Se `idade_dado_s` vier deslocada em horas, ajuste `APAC_DATAHORA_UTC` em `include/config.h`.

### 2.2 Quando nenhuma máquina fica ligada o tempo todo

A coleta não deve depender de uma máquina só, e toda interrupção precisa aparecer nos dados.

1. **VM da universidade(tipo uma nuvem) (principal):** `deploy/sensor-virtual.service` (systemd, `Restart=always`). O serviço volta sozinho após queda ou reinício, e os campos `boot_id` e `seq` do log mostram cada reinício e cada salto.
2. **PC pessoal (secundário):** `deploy/coletar_once.sh` no cron (`*/10 * * * *`), com outra pasta `data/` para não misturar o estado dos limiares.
3. **Unir os logs** (dentro de `experimento/`):
   ```bash
   python3 mesclar_logs.py vm.csv pc.csv -o ../data/leituras_mescladas.csv --intervalo 600
   ```
   Os campos de risco dos coletores secundários usam os limiares deles. Na análise, use chuva e maré brutas e recalcule o risco com os limiares do coletor principal.
4. **Checar todo dia** (dentro de `experimento/`):
   ```bash
   python3 checar_experimento.py --log ../data/leituras_log.csv --tabua ../data/mare_recife.csv \
       [--ocorrencias ocorrencias.csv] [--feedback ../data/feedback_log.csv]
   ```
   O relatório sai em `resultados/checagem.md` e cobre três camadas:
   - **A, coleta:** cobertura no tempo, lacunas, reinícios, cobertura por fase da maré e por chuva, idade do dado.
   - **B, implementação:** maré do C igual à recalculada em Python; estado registrado igual à regra recalculada; nenhum alerta sem chuva.
   - **C, acerto:** só com ocorrências (seção 3).

---

## 3. Validação retrospectiva (planejada)

Depende de `experimento/ocorrencias.csv` (modelo em `ocorrencias_template.csv`), que ainda não existe. Congele este plano antes de olhar o período de teste.

- **Unidade:** janela de 1 h (sensibilidade com 30 min e 3 h; antecedência de 0, 1 e 3 h). O rótulo indica se houve ocorrência na janela.
- **Divisão temporal:** os primeiros ~60% calibram; o restante testa com limiares congelados (`ADAPT_HABILITADO 0`).
- **Desfecho principal:** TSS no teste, com IC de 95% por bootstrap em blocos de 24 janelas. Secundários: POD, FAR, CSI, MCC e antecedência.
- **Hipótese central:** chuva e maré juntas superam cada uma isolada (interação por Firth com LRT, ΔAUC por bootstrap em blocos, McNemar exato pareado, correção de Holm).
- **Controle:** placebo por deslocamento temporal das ocorrências.
- **Tamanho da amostra:** cerca de 10 eventos por preditor; cerca de 60 eventos para um IC de largura 0,20 em POD = 0,8. Com menos, reporte a regra simples com IC exato e estudos de caso.

Análise em `experimento.ipynb` e `sensor_stats.py`.

---

## 4. Simulador do feedback

```bash
cd experimento
python3 simulador_feedback.py --seeds 30 --paridade ../build/replay_passo
```

Compara quatro políticas (estática, só confirmação de alertas, completa e oráculo) em 10 cenários, como limiar inicial alto ou baixo, deriva, ruído e envenenamento. A opção `--paridade` confere se a regra do C e a do Python dão o mesmo resultado. O simulador valida o mecanismo, mas não prova utilidade com usuários reais. Um piloto com usuários exige avaliação ética (CEP, Resolução CNS 510/2016).

---

## 5. Limitações

- O rótulo é alagamento registrado, não refluxo comprovado, e os registros subestimam os eventos.
- A maré vem da previsão da tábua, sem a parcela meteorológica.
- Os limiares iniciais são provisórios.
- O feedback anônimo é vulnerável a envenenamento; o simulador mede o dano só em dois modelos simples de atacante.
- O simulador ajudou a projetar a regra de adaptação; valide a regra em cenários que não entraram no projeto.
- O experimento de desempenho mede o sensor na máquina usada no teste. Se essa máquina não for a de produção (por exemplo, WSL num PC pessoal), declare isso no artigo.

---

## 6. Arquivos

| Arquivo | Uso |
|---|---|
| `rodar_desempenho.sh` | roda o experimento de desempenho |
| `carga_clientes.py` | N clientes MQTT que respondem como o painel |
| `amostrar_proc.py` | monitor externo de CPU e memória |
| `analisar_desempenho.py` | estatística, tabela e figura do desempenho |
| `rodar_rtt.sh` | roda o experimento de RTT (sensores e clientes) |
| `clientes_rtt.py` | clientes MQTT, um processo cada, que respondem como o painel |
| `analisar_rtt.py` | RTT por combinação, tabela e figura |
| `mock_apac.py` | serve uma resposta da APAC localmente (só teste) |
| `mesclar_logs.py` | une logs de coletores diferentes |
| `checar_experimento.py` | checagem diária da coleta |
| `sensor_stats.py`, `experimento.ipynb` | análise da validação retrospectiva |
| `simulador_feedback.py` | simulação do mecanismo de feedback |
| `previsao_markov.py`, `dados_historicos.py` | análises auxiliares |
| `frescor.py`, `mqtt_logger.py` | experimento de frescor (fora do artigo atual) |
| `gerar_sinteticos.py` | dados sintéticos (só teste) |
| `ocorrencias_template.csv` | modelo do arquivo de ocorrências |

---

## 7. Experimento de RTT (sensores e clientes)

### 7.1 O que mede

- **Métrica:** RTT de cada resposta, do instante em que o sensor publica a leitura (`pub_ms` do payload) até o fim do tratamento da resposta no mesmo sensor (`desempenho_feedback.csv`). O caminho é sensor, broker, cliente, broker e sensor. As duas marcas usam o relógio da mesma máquina.
- **Fatores:** número de sensores, S ∈ {1, 10, 50}, e número de clientes, C ∈ {1, 10, 50, 100}. Cada sensor e cada cliente é um processo.
- **Carga:** cada cliente assina as leituras de todos os sensores e responde a toda leitura (pior caso), com QoS 1, no tópico de feedback do sensor que a publicou.
- **Parâmetros fixos:** ciclo de 30 s; limites do feedback (`include/config.h`); feed da APAC servido por um mock local (resposta real gravada, se houver em `data/raw`).

O script não altera o código do sensor. Para cada sensor i, ele compila um binário com identificador MQTT, tópicos (`rtt/recife/s<i>/...`) e pasta de dados próprios.

### 7.2 Antes de rodar: desligar o algoritmo de Nagle no broker

Sem isso, o RTT com poucos clientes fica em torno de 40 ms por causa da interação entre o algoritmo de Nagle e o ACK atrasado do TCP.

```bash
echo "set_tcp_nodelay true" | sudo tee /etc/mosquitto/conf.d/nodelay.conf
sudo service mosquitto restart
```

### 7.3 Executar

Na raiz do repositório, com o `.venv` ativo e sem `sudo`:

```bash
# 3 x 4 combinações x 3 repetições x 5 min, em ordem aleatória (~3 h 30)
INIBIDO=1 experimento/rodar_rtt.sh iniciar

# mais curto: corridas de 3 min (~2 h 20)
INIBIDO=1 DURACAO_S=180 experimento/rodar_rtt.sh iniciar

experimento/rodar_rtt.sh estado     # progresso
experimento/rodar_rtt.sh parar      # interrompe; retoma com iniciar
python3 experimento/analisar_rtt.py experimento/resultados/rtt
```

Variáveis: `SENSORES`, `CLIENTES`, `REPETICOES`, `DURACAO_S`, `INTERVALO`, `MQTT_HOST`, `MQTT_PORTA`, `MOCK_PORTA`, `FEED`, `SEMENTE`, `P_HOUVE`, `SAIDA`.

### 7.4 Resultados

Em `experimento/resultados/rtt/analise`: `por_corrida.csv`, `por_nivel.csv` (média das corridas e IC de 95%), `resumo.txt`, `fig_rtt.pdf`/`.png` (RTT médio por número de clientes, uma linha por número de sensores) e `tabela_rtt.tex`. O `resumo.txt` avisa se alguma corrida recebeu menos de 95% das respostas esperadas ou se o RTT com 1 sensor e 1 cliente passou de 20 ms (sinal de que o Nagle continua ligado).

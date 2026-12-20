# Notebooks de exemplo

O repositório traz cinco notebooks em `notebooks/examples/`. No [JupyterLab](../services/jupyterlab.md) eles aparecem na pasta `examples/`, que é **somente leitura**: copie o notebook para `notebooks/` (botão direito no navegador de arquivos, ou `cp` em um terminal) quando quiser alterá-lo.

| Notebook | O que mostra |
|---|---|
| [`01_quickstart`](#notebook-01) | Spark Connect, uma tabela Delta, o limite de 64 MiB e o caminho para contorná-lo, e polars, DuckDB e `deltalake` lendo a mesma tabela |
| [`02_parallelism`](#notebook-02) | Tarefas, cores e partições com um worker, e o que um segundo worker muda |
| [`03_delta_time_travel`](#notebook-03) | `MERGE`, `DESCRIBE HISTORY`, `VERSION AS OF`, `RESTORE`, `OPTIMIZE` e `VACUUM` por SQL |
| [`04_stress_test`](#notebook-04) | Um teste de estresse medido de Spark, paralelismo e Delta, com a escala que você escolher |
| [`05_engine_lab`](#notebook-05) | Os resultados do laboratório de engines: nove engines em dados e consultas derivados do TPC-H, em gráficos a partir da tabela Delta `bench.results` |

Todos alcançam o cluster pelo Spark Connect (`SPARK_REMOTE`, `sc://spark-connect:15002`): o notebook é um cliente fino e o trabalho roda nos executores. O `05_engine_lab` só lê uma tabela e não cria nada. Cada um dos outros remove o que cria, com duas exceções. `fd_quickstart`, `fd_timetravel` e `fd_stress` são bancos sem `LOCATION` explícito e são apagados pela última célula, e o primeiro notebook também apaga o arquivo Parquet do S3. As duas exceções são o JSON que o `04_stress_test` salva (veja [Limpeza](#stress-cleanup)) e o banco de uma execução interrompida: ele fica, com vários GB na escala `3`, até o notebook rodar de novo ou você apagá-lo. Podem ser executados de novo a qualquer momento.

Há duas formas de executá-los:

- **De forma interativa**, no JupyterLab (ou no VS Code, com o servidor como um servidor Jupyter existente): *Run > Run All Cells*.
- **Sem interface**, a partir do host, com `just test-notebooks`. Ele executa os notebooks de cima a baixo com `jupyter nbconvert --execute` dentro do container `jupyterlab` em execução e descarta as cópias executadas. Sem argumentos roda todos os notebooks de `notebooks/examples/`; os nomes escolhem alguns:

```bash
just up
just test-notebooks
just test-notebooks 01_quickstart.ipynb 03_delta_time_travel.ipynb
```

O `04_stress_test` é a exceção: sem interface ele roda só como smoke test, na escala `0.02`, no banco `fd_stress_check` e com os resultados em `/tmp`. Mude o tamanho com `STRESS_SCALE=0.1 just test-notebooks 04_stress_test.ipynb`; para uma medição de verdade, rode-o no JupyterLab.

O `05_engine_lab` não precisa de resultados para rodar sem interface: sem nenhuma rodada em `bench.results` ele termina sem erro depois de imprimir "Nothing to chart".

A receita está descrita em [Comandos](../configuration/commands.md#test-notebooks).

!!! note "Sobre as saídas abaixo"
    Os trechos vêm das execuções do próprio dono do projeto dos notebooks 01 a 03 em 2026-12-14, com o profile padrão: **um worker Spark com 2 cores**, na máquina do dono. As contagens e os resultados serão os mesmos na sua, com o mesmo profile; **os tempos dependem do host**.

## 01 Início rápido {#notebook-01}

O que ele mostra, em ordem:

1. Conecta com `SparkSession.builder.remote(...)` e executa uma consulta.
2. Cria o banco `fd_quickstart` (sem `LOCATION`) e uma tabela Delta de dez linhas, e lê o formato, o número de arquivos e a localização com `DESCRIBE DETAIL`.
3. Monta um DataFrame pandas de cerca de 70 MB e o passa a `spark.createDataFrame`: o servidor o recusa por passar do limite de 64 MiB.
4. Segue o caminho alternativo: grava o DataFrame como Parquet no S3 com o polars e a chave de workload, e deixa o Spark lê-lo de lá.
5. Lê a mesma tabela Delta com `deltalake`, polars e DuckDB, direto do S3 e sem Spark (o DuckDB por um dataset Arrow, então nenhuma extensão é baixada).
6. Apaga o banco e o arquivo Parquet.

**O que você verá**

A tabela é Delta, com dois arquivos, no warehouse do bucket `lakehouse`, e a contagem por bucket:

```text
format: delta | files: 2
location: s3a://lakehouse/warehouse/fd_quickstart.db/events
+------+---+
|bucket|  n|
+------+---+
|     0|  3|
|     1|  4|
|     2|  3|
+------+---+
```

A recusa dos 64 MiB, e as 700000 linhas que o Spark lê de volta do S3 quando os dados seguem pelo outro caminho:

```text
70 MB of text, the server's limit is 64 MiB
Rejected by the server: LOCAL_RELATION_SIZE_LIMIT_EXCEEDED
rows read by Spark from S3: 700000
```

A mesma tabela pelas outras três bibliotecas, nenhuma das quais usa o Spark:

```text
deltalake: version 0 | files 2
polars:
shape: (3, 3)
┌─────┬────────┬─────────┐
│ id  ┆ bucket ┆ label   │
│ --- ┆ ---    ┆ ---     │
│ i64 ┆ i64    ┆ str     │
╞═════╪════════╪═════════╡
│ 1   ┆ 1      ┆ event-1 │
│ 2   ┆ 2      ┆ event-2 │
│ 3   ┆ 0      ┆ event-3 │
└─────┴────────┴─────────┘
duckdb:
   bucket  n
0       0  3
1       1  4
2       2  3
```

A última célula imprime `databases left: []`. O limite está explicado nas [Limitações conhecidas](../reference/known-limitations.md#local-data).

## 02 Paralelismo {#notebook-02}

Um job do Spark é dividido em tarefas, e o cluster executa tantas ao mesmo tempo quanto tem cores. Cada tarefa aqui dorme 2 segundos e informa o nome do host do worker em que rodou, para você ver para onde vai o trabalho e quanto tempo leva.

O que ele mostra, em ordem:

1. **Aquecimento.** Sem trabalho, o cluster não tem executor (alocação dinâmica a partir de zero). Lotes de 24 tarefas fazem o Spark iniciá-los, e o laço termina quando o conjunto de workers que participaram deixa de crescer.
2. **Paralelismo padrão**: o número de cores dos executores em execução, lido da contagem de partições de um `spark.range`.
3. **Tarefas por worker**: 16 tarefas de 2 segundos rodam em `ceil(16 / cores)` ondas, então o job leva cerca de `2 * ceil(16 / cores)` segundos.
4. **O paralelismo vem das partições**: uma tarefa leva o mesmo tempo que `cores` tarefas, porque os outros cores ficam ociosos quando há uma única partição.

**O que você verá** (um worker, 2 cores)

Só o primeiro lote paga a partida do executor; 24 tarefas de 2 s em 2 cores precisam de 24 s:

```text
warm-up 1: {'spark-worker-1': 24} in 26 s
warm-up 2: {'spark-worker-1': 24} in 24 s
warm-up 3: {'spark-worker-1': 24} in 24 s
workers that took part: ['spark-worker-1']
```

O paralelismo padrão é 2, e 16 tarefas levam 16 s, como a fórmula prevê (8 ondas de 2 segundos):

```text
default parallelism (cores of the running executors): 2
workers: 1 -> cores per worker: 2
spark-worker-1: 16 tasks
took 16 s (about 16 s expected with 2 cores)
```

Uma tarefa e duas tarefas levam o mesmo tempo, porque dois cores as executam lado a lado:

```text
1 task : {'spark-worker-1': 1} in 2 s
2 tasks: {'spark-worker-1': 2} in 2 s (all at once, same wall time as one task)
```

**Com dois workers (`just up scale`, ou `just scale-on` com a stack já rodando)**

Nada muda no notebook; os números mudam. Isto é o que o código e o texto do próprio notebook levam a esperar, não uma medição:

- O aquecimento informa os dois workers, e a linha final lista `spark-worker-1` e `spark-worker-2`. Execute sem pausas longas: executores ociosos são liberados após 60 segundos, e um executor que precisa iniciar de novo soma a sua partida à próxima medição.
- O paralelismo padrão passa a 4 (dois executores de 2 cores cada), e a linha de cores por worker continua dizendo 2.
- As 16 tarefas se dividem entre os dois workers, 8 para cada, em `ceil(16 / 4)` ondas: cerca de `2 * 4 = 8` s, mais ou menos a metade do tempo com um worker. O notebook imprime essa expectativa ao lado do tempo medido.
- A última seção usa `default_parallelism` tarefas, então roda 4 tarefas no tempo de uma.

Um segundo worker precisa de cerca de 4,5 GiB a mais de memória (veja [Comandos](../configuration/commands.md#scale-on-e-scale-off)); o [plano](../roadmap/v2-plan.md) recomenda o `scale` para hosts com 24 GB ou mais. Rode `just scale-off` depois para removê-lo. O que um segundo worker, ou mais cores por worker, rende em trabalho maior está medido em [Tamanho do cluster e crescimento dos dados](cluster-size.md).

## 03 Time travel no Delta {#notebook-03}

O Delta guarda toda versão de uma tabela no seu log de transações. O notebook usa SQL pelo Spark Connect para tudo, porque a API Python `DeltaTable` do Delta precisa do Delta Connect, que esta stack não usa. Ele cria `fd_timetravel` e uma tabela `accounts`.

O que ele mostra, em ordem:

1. **Montar um histórico**: um `INSERT` (versão 1) e um `MERGE` (versão 2) que atualiza uma conta e insere outra.
2. **`DESCRIBE HISTORY`**: uma linha por versão.
3. **`VERSION AS OF`**: ler a versão 1, antes do `MERGE`, com SQL e com o leitor de DataFrame.
4. **Um erro e o `RESTORE`**: um `DELETE` esvazia a tabela (versão 3), e `RESTORE ... TO VERSION AS OF 2` a traz de volta (versão 4).
5. **`OPTIMIZE`**: cinco inserts pequenos deixam arquivos pequenos, que o `OPTIMIZE` compacta em um.
6. **`VACUUM`**: um teste a seco com a retenção padrão de 7 dias, e um pedido de 0 hora, que o Delta recusa.

**O que você verá**

O histórico da versão 0 à versão 4 depois do `RESTORE` (uma tabela pandas no notebook, reproduzida aqui como texto):

```text
 version  operation     rows_written
       0  CREATE TABLE  None
       1  WRITE         2
       2  MERGE         2
       3  DELETE        None
       4  RESTORE       None
```

A versão 1 como era antes do `MERGE`, com SQL e com o leitor de DataFrame, e a restauração:

```text
version 1 (before the MERGE):
   id  owner  balance
0   1    ana    100.0
1   2  bruno     50.0
the same with the DataFrame reader:
   id  owner  balance
0   1    ana    100.0
1   2  bruno     50.0
rows now: 0
rows after RESTORE: 3
```

O `OPTIMIZE` e a recusa do `VACUUM`; a tabela ainda pode ser lida na versão 1 depois:

```text
files before OPTIMIZE: 7, after: 1
Refused: DELTA_VACUUM_RETENTION_PERIOD_TOO_SHORT
version 1 is still readable: 2 rows
```

A última célula imprime `databases left: []`.

## 04 Teste de estresse {#notebook-04}

O `04_stress_test` leva o cluster ao máximo que a configuração padrão permite e **mede** cada passo: trabalho limitado por CPU e escalabilidade forte, dados semiestruturados (`from_json`, `get_json_object`, `VARIANT`), vazão de escrita e leitura no Delta, shuffles, AQE e spill, joins e skew, funções de janela, Python nos executores, cache, Delta sob carga, jobs concorrentes e cancelamento, custo por tarefa e novas tentativas de tarefas. Todo teste confere a própria resposta, então uma resposta errada e rápida faz o notebook falhar.

| Seção | O que carrega |
|---|---|
| 1 | Aquecimento e o formato do cluster |
| 2 | Trabalho limitado por CPU e escalabilidade forte (de 1 partição a 8 por core) |
| 3 | `from_json`, `get_json_object`, `VARIANT` |
| 4-5 | Vazão de escrita e leitura no Delta, agregações de alta cardinalidade, exato contra aproximado |
| 6-7 | Partições de shuffle e AQE, ordenação global com spill |
| 8-9 | Joins broadcast, sort-merge e shuffled hash; skew de dados e o skew join do AQE |
| 10 | Funções de janela, e a janela sem `partitionBy` |
| 11 | Python nos executores: UDF, Arrow UDF, pandas UDF, `mapInPandas`, `applyInPandas`, UDTF |
| 12 | Cache, com um limite de tempo em cada passo com cache |
| 13 | Delta: `MERGE`, `DELETE` com deletion vectors, arquivos pequenos e `OPTIMIZE`, Z-order e data skipping, time travel, escritores concorrentes |
| 14-16 | Jobs concorrentes e cancelamento, custo por tarefa, falhas e novas tentativas de tarefas |
| 17 | Resumo, salvo em JSON e comparado com execuções anteriores |

### Parâmetros e escala {#stress-parameters}

A primeira célula de código define os parâmetros. As variáveis de ambiente existem para execuções automatizadas; em um notebook você edita a célula (em uma cópia em `notebooks/`, já que `examples/` é somente leitura). Os padrões da tabela são os da execução interativa: o `just test-notebooks` define sozinho o banco e o diretório de resultados (veja acima), e a escala também, a menos que você defina `STRESS_SCALE`.

| Parâmetro | Variável de ambiente | Padrão | Significado |
|---|---|---|---|
| `SCALE` | `STRESS_SCALE` | `1` | Multiplica o tamanho dos principais conjuntos de dados: `0.1` é uma passada rápida, `1` processa 50 milhões de vendas, `3` é a execução extrema (150 milhões de vendas, vários GB no RustFS) |
| `DATABASE` | `STRESS_DATABASE` | `fd_stress` | O banco que ele cria e apaga |
| `RESULTS_DIR` | `STRESS_RESULTS_DIR` | `~/notebooks/stress-results` | Onde a seção 17 salva a execução em JSON |
| `CACHE_LIMIT_S` | `STRESS_CACHE_LIMIT_S` | `600` | Seção 12: o máximo de segundos que cada passo com cache pode levar. Um passo que passa disso é cancelado e registrado como inviável, sem tempo, e o notebook segue em frente |
| `KEEP_TABLES` | nenhuma | `False` | `True` mantém as tabelas depois da execução, para explorá-las |
| `RUN_WORKER_LOSS` | nenhuma | `False` | Seção 16b, um experimento manual que precisa de dois workers |
| `COMPARE_ENGINES` | nenhuma | `False` | `True` faz a seção 17 comparar também execuções feitas com outras versões do Spark ou do Delta; por padrão ela compara só execuções feitas com as versões da execução atual |

**Escolhendo a escala.** Comece com `0.1`: mostra quanto tempo uma passada leva na sua máquina, e o `1` faz cerca de dez vezes o trabalho. Use `1` para uma medição de verdade e `3` só quando quiser segurar o cluster por muito tempo. O tamanho das tabelas Delta cresce com a escala, então confira o espaço livre antes do `3` em dois lugares: em `DATA_DIR` (RustFS) e no diretório de dados do Docker, onde os volumes nomeados dos workers guardam shuffle, spill e cache (`spark.local.dir`).

### Custo {#stress-cost}

Ele é pesado de propósito. Uma execução na escala `1` ou acima mantém todos os cores do cluster ocupados por muito tempo e usa disco para spill, então, enquanto roda, o cluster não fica disponível para outro trabalho: outros notebooks pesados ao mesmo tempo o deixam mais lento e mudam os números. O driver do Spark Connect é compartilhado por todas as sessões, então mantenha outras pessoas fora da stack durante uma execução. O notebook traz de volta só resultados pequenos (contagens e agregados): quase nada grande passa pelo servidor Connect nem pelo container do JupyterLab (a exceção é a seção 8: até a escala `1` o broadcast join coleta `customers`, 2 milhões de linhas na escala `1`, no driver compartilhado), e o limite de 1 GiB do container do JupyterLab também cobre todos os outros kernels abertos (veja [Kernels e memória](../services/jupyterlab.md#kernels)). Execute todas as células de uma vez (*Run > Run All Cells*), porque executores ociosos são liberados após 60 segundos e uma pausa soma a partida deles ao teste seguinte.

Para acompanhar, abra a UI do master do Spark em `http://localhost:8080` (de outra máquina, por um túnel SSH), depois *Running Applications*, *FlumenData Spark Connect*, *Application Detail UI*: a aba *Stages* mostra tarefas por executor, tamanhos de shuffle, spill e skew.

Rode com um worker, depois `just scale-on` em um terminal do host e rode de novo com o mesmo `SCALE`: a seção 17 compara as execuções salvas teste a teste, uma coluna por tamanho (workers, cores e memória do executor), para execuções completas com o mesmo `SCALE`. O segundo worker custa cerca de 4,5 GiB, e o plano recomenda o `scale` para hosts com 24 GB ou mais.

### Resultados {#stress-results}

Como o notebook se comporta com três tamanhos de dados em quatro tamanhos de cluster, com as tabelas, o método e os seus limites, está na página [Tamanho do cluster e crescimento dos dados](cluster-size.md).

### Limpeza {#stress-cleanup}

A última célula apaga `fd_stress` (ou o banco que você escolheu) com todas as suas tabelas Delta, a menos que `KEEP_TABLES` seja `True`. O JSON de cada execução permanece em `RESULTS_DIR`, por padrão em `notebooks/stress-results/`, para que execuções posteriores possam ser comparadas com ele. O arquivo é reescrito depois de cada teste, então uma execução interrompida guarda o que mediu; só uma execução que chega à seção 17 é marcada como completa e comparada.

### `REORG ... APPLY (PURGE)` {#stress-reorg}

A seção 13 apaga uma loja com deletion vectors e depois roda `REORG TABLE ... APPLY (PURGE)`, que reescreve os arquivos que carregam vetores. Com a versão do Delta desta stack ele funciona e é cronometrado como qualquer outro passo. Com o Delta 4.4.1 e anteriores ele falhava num cluster com `INTERNAL_ERROR` "No active or default Spark session found", e o notebook ainda tem código para esse caso: registra o passo no resumo como um limite conhecido, sem tempo, e continua. Rode o `VACUUM` depois para apagar os arquivos antigos. As versões e a verificação estão na [emenda do ADR-003](../adr/0003-spark-delta-connect.md#emenda-2026-12-15) e na [página do Apache Spark](../services/spark.md).

## 05 Laboratório de engines {#notebook-05}

O `05_engine_lab` lê a tabela Delta `bench.results`, que o [laboratório de engines](../benchmark/methodology.md) preenche, e mostra em gráficos o que as nove engines fizeram em dados e consultas derivados do TPC-H. Ele lê a tabela pelo Spark Connect e desenha gráficos estáticos com matplotlib. Ele não inicia uma rodada: precisa de resultados do `just bench` ou da DAG `example_benchmark_trigger` (veja [Comandos](../configuration/commands.md#bench)).

| Seção | O que mostra |
|---|---|
| 0 | Como produzir resultados: os comandos `just` de uma rodada de referência |
| 1 | Quais rodadas entram nos gráficos, o ambiente de cada uma (host, versão do harness, imagem, estado do git) e as versões das engines |
| 2-3 | Tempo quente por consulta e engine, e a distância da engine mais rápida em cada consulta |
| 4 | Totais: tempo de parede e tempo de CPU, e os dois cenários lado a lado |
| 5 | Memória: o maior conjunto residente das engines dentro do runner, e o valor guardado para cada servidor |
| 6 | Frio contra quente, para cada engine |
| 7 | Execuções com falha, com timeout e inválidas, e execuções `ok` cujos limites do cenário não foram confirmados |
| 8 | O que está na tabela e não entra nos gráficos |

Por padrão ele mostra a última rodada completa de cada cenário e escala, entre as rodadas `full-sf1` e `full-sf10` que têm ao menos uma execução `ok` em um cenário confirmado. As falhas sempre aparecem, e uma execução `ok` cujo cenário não foi confirmado é listada, mas não vai para os gráficos. A regra e suas exclusões estão em [Metodologia](../benchmark/methodology.md).

### Parâmetros {#notebook-05-parameters}

A primeira célula de código define os parâmetros. Edite-a em uma cópia dentro de `notebooks/`, já que `examples/` é somente leitura.

| Parâmetro | Variável de ambiente | Padrão | Significado |
|---|---|---|---|
| `RESULTS_TABLE` | `ENGINE_LAB_TABLE` | `bench.results` | A tabela a ler |
| `ROUND_IDS` | nenhuma | `None` | Uma lista de ids de rodada (`<hora UTC>-<rodada>-<cenário>`, por exemplo `20261218T171440Z-full-sf1-4x4`) para mostrar no lugar da regra padrão, no máximo uma rodada por cenário e escala. A tabela da seção 1 lista as rodadas que existem |
| `REFERENCE_ROUNDS` | nenhuma | `("full-sf1", "full-sf10")` | Os nomes de rodada que a regra padrão considera |
| `RESULTS_CSV` | `ENGINE_LAB_CSV` | nenhum | O caminho de uma exportação CSV a analisar no lugar da tabela |

Para trabalhar a partir de um CSV, rode `just bench-export` no host. Ele grava o arquivo em `$DATA_DIR/bench/results/`; copie-o para `$DATA_DIR/notebooks/` e defina `RESULTS_CSV = "/home/jupyter/notebooks/<arquivo>.csv"` na sua cópia do notebook.

Os números são derivados do TPC-H e não são comparáveis a resultados publicados do TPC-H: o notebook repete isso na introdução, com a lista de desvios da especificação. Os mesmos dados estão no [dashboard do laboratório de engines no Superset](../services/superset.md#engine-lab).

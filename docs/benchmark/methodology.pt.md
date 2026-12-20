# Metodologia do benchmark de engines

O engine lab executa as mesmas 22 consultas analíticas em nove engines, dá a todas o mesmo orçamento de CPU e memória, lê os mesmos arquivos Parquet, confere cada resposta e guarda cada tempo numa tabela Delta que um notebook e um dashboard leem. Esta página diz o que é medido e como, quais regras tornam a comparação justa, onde ela deixa de ser justa, e como rodar uma rodada e ler os resultados. O motivo de o lab ser construído assim está registrado no [ADR-009](../adr/0009-engine-benchmark.md); para colocar outra engine nele, veja [Adicionar uma engine](add-an-engine.md).

!!! warning "Não são resultados do TPC-H"
    The FlumenData engine lab is derived from the TPC Benchmark H and as such is not comparable to published TPC Benchmark H results, as the FlumenData engine lab results do not comply with the TPC Benchmark H Specification.

    Essa é a redação exigida pela política de uso justo do TPC (a frase fica em inglês, como o TPC a publica). Ela aparece em todo lugar onde há resultados: esta página, o notebook e o dashboard. Os números nunca são chamados de "resultados do TPC-H" e nunca são comparados com os publicados.

## O que o lab mede {#what-is-measured}

Uma **rodada** é um arquivo em `bench/rounds/` que nomeia as engines, os fatores de escala, as consultas, as repetições e um limite de tempo por consulta. Para cada engine e cada escala, o runner executa cada consulta o número pedido de vezes e grava uma linha de resultado por (engine, escala, consulta, repetição).

- **Tempo.** O tempo de parede de uma consulta, da chamada até a última linha nas mãos do cliente. Levar as linhas até o cliente faz parte do tempo, como em qualquer cliente de banco de dados.
- **Tempo de CPU.** Os segundos de usuário e de sistema da árvore de processos da engine, e os segundos de CPU do container ao redor da engine inteira.
- **Memória.** Vários instrumentos que não medem a mesma coisa; [Instrumentos de memória e CPU](#instruments) os lista.
- **Correção.** Nenhum tempo vale até que sua resposta passe pela [validação](#validation).
- **Contexto.** Toda linha leva as versões da engine e das bibliotecas, as configurações efetivas, o cenário e se ele foi verificado, o host, os dados e o código que rodou ([campos do resultado](#result-fields)).

As consultas são as 22 do TPC-H com os parâmetros da sua execução de validação, como arquivos SQL em `bench/queries/sql/` (um arquivo de dialeto só onde uma engine não consegue rodar o texto comum) ou, no Polars e no pandas, como código de DataFrame. As diferenças em relação à especificação estão em [Limites da comparação](#limits). Não há funções de refresh, teste de vazão nem métrica composta.

## As engines {#engines}

| Engine | O que é | Onde roda | Como lê os dados | Tipo do dinheiro |
|---|---|---|---|---|
| `duckdb` | Engine SQL em processo | Container do runner | Sob demanda, a cada consulta | Decimal |
| `datafusion` | Engine SQL em processo | Container do runner | Sob demanda, a cada consulta | Decimal |
| `polars` | Código de DataFrame, lazy | Container do runner | Sob demanda, a cada consulta | Decimal (38,6) |
| `sail` | Servidor compatível com Spark iniciado no processo, com cliente PySpark | Container do runner | Sob demanda, a cada consulta | Decimal |
| `daft` | DataFrame e SQL | Container do runner | Lido para a memória uma vez | float64 |
| `pandas` | Código de DataFrame | Container do runner | Lido para a memória uma vez | float64 |
| `spark_local` | Spark em modo local (`local[N]`) | Container do runner | Sob demanda, a cada consulta | Decimal |
| `spark_connect` | O cluster Spark da stack, via Spark Connect | Outros containers | Sob demanda, a cada consulta | Decimal |
| `trino` | O Trino da stack | Outro container | Sob demanda, a cada consulta | Decimal |

Toda engine lê os mesmos arquivos Parquet do RustFS, `s3://bench/tpch/sf{N}/<tabela>/`: as engines do runner com a chave somente leitura limitada a `bench/tpch/`, e o Spark e o Trino, como tabelas externas, com a chave de carga de trabalho da stack. Os bytes e o caminho são os mesmos. Não há cópia Delta nem cópia local para nenhuma engine. Spark e Trino enxergam os arquivos como tabelas externas do metastore (`bench_tpch_sf{N}.<tabela>`); as outras engines leem os arquivos diretamente.

## Cenários: um orçamento para todas as engines {#scenarios}

Um **cenário** é um orçamento total de CPUs e memória, com o nome `<CPUs>x<GiB>`. Toda engine recebe exatamente esse orçamento, e as CPUs não precisam ser iguais aos GiB.

| | `4x4` | `4x8` |
|---|---|---|
| Para | Pensado para hosts de 16 GB (medido num host de 24 GiB) | Um host de cerca de 24 GB |
| Orçamento | 4 CPUs, 4 GiB | 4 CPUs, 8 GiB |
| Container do runner (engines em processo) | `bench-runner`: 4 CPUs, 4 GiB | `bench-runner-2`: 4 CPUs, 8 GiB |
| Driver do Spark (`spark-connect`) | 1 CPU, 1280 MiB | 1 CPU, 2048 MiB |
| Worker do Spark | 3 CPUs, 2816 MiB | 3 CPUs, 6144 MiB |
| Trino | 4 CPUs, 4 GiB | 4 CPUs, 8 GiB |

Os números de um cenário ficam num só lugar, `bench/scenarios/<nome>.env`. A receita que aplica o cenário e a verificação que recusa uma rodada quando a stack não corresponde a ele leem esse arquivo, então não têm como discordar; o arquivo também guarda os heaps das JVMs do driver e do executor do Spark (driver de 512 MiB e executor de 1600 MiB no `4x4`; 1536 MiB e 4608 MiB no `4x8`). A memória do driver e a do worker somam o orçamento, e um heap é o que sobra do seu container depois da memória nativa medida em rodadas de teste e de uma margem de cerca de 300 MiB. O heap do driver do `4x8` é a exceção: 2048 MiB menos o heap de 1536 MiB deixa 512 MiB, menos que a memória nativa medida do driver, de cerca de 520 MiB. Na rodada de referência o driver usou 1827 de 2048 MiB de memória anônima (89%, perto do limite) e não foi morto; se esse heap está certo é um item aberto do plano.

- **O cluster Spark inteiro está dentro do orçamento.** O driver e o worker juntos têm as CPUs e a memória do cenário, como qualquer outra engine. O master do Spark e o RustFS ficam fora: o master mantém 512 MiB e o RustFS recebe 2 GiB durante as rodadas (um RustFS menor trava as leituras). Ambos são declarados aqui. O master foi medido nas rodadas de referência (até 422 MiB); uma rodada não o registra. O RustFS não tem limite de CPU.
- **O Trino recebe o orçamento inteiro**, com o heap em 75% do container, a memória por consulta por nó em 50% desse heap e uma folga de 25% dele. Fora de uma rodada o Trino mantém seus limites normais.
- **Nenhum container de um cenário pode usar swap.** O limite de memória e o limite de memória mais swap são o mesmo número.
- **Engines com limite de memória próprio** (DuckDB, DataFusion, Sail, Spark local) recebem 75% do orçamento; o resto é o interpretador, buffers fora da contabilidade da engine e o cache de páginas que o kernel cobra do container.
- **O `4x4` é pensado para hosts de 16 GB e foi medido num host de 24 GiB.** Os limites da stack mais o runner somam mais de 16 GB, então a afirmação se apoia no uso medido. No host de 24 GiB o pico do host inteiro foi 11339 MiB de 24445 MiB durante a rodada de referência do `4x4` (pela DAG, com o Airflow no ar) e 14325 MiB durante a do `4x8` (com `just bench`, Airflow desligado). Ele não foi executado num host real de 16 GB. A combinação do plano para uma rodada em 16 GB é o core mais `sql`, com `orchestration` só no caminho da DAG, sem `bi` nem `scale` e sem sessão de notebook aberta. O `4x8` precisa de um host de cerca de 24 GB e o `just bench-scenario 4x8` recusa um host menor.

Nas rodadas de desenvolvimento do primeiro harness (não guardadas), mais CPUs não mudaram os resultados em SF1 (um cenário `8x8` anterior se comportou como o `4x4`); a memória era a restrição, por exemplo uma engine morta com 4 GiB numa consulta. Por isso o segundo cenário acrescenta memória, não CPUs. As rodadas de referência têm as mesmas 4 CPUs e 4 ou 8 GiB, uma execução cada, por caminhos diferentes (o `4x4` pela DAG com o Airflow no ar, o `4x8` com o `just bench`). Os totais quentes das engines que rodaram todas as consultas mudaram no máximo cerca de 8%, nos dois sentidos (o Spark Connect mais rápido no `4x8`, o Trino mais lento), o que uma execução por cenário não consegue distinguir de ruído ([Rodadas de referência](#reference-rounds)). O que a memória extra fez de forma mensurável: a morte do Daft no Q21 sumiu, e o worker do Spark não teve nenhum evento de `memory.max` (em vez de 190).

## Regras de justiça {#fairness}

1. **Um orçamento total por cenário, igual para toda engine.** Veja [Cenários](#scenarios).
2. **O orçamento é aplicado e depois verificado.** O `just bench-scenario <cenário>` redimensiona o cluster Spark, o Trino e o RustFS; o container do runner tem seus limites do compose. Antes de uma rodada, o runner lê o próprio cgroup, o status do Trino (processadores, heap, pool de memória) e o cluster Spark via Spark Connect (cores e memória do executor, CPUs e heap do driver e, por um job pequeno, o cgroup de cada container worker: CPUs, memória, swap). Ele **recusa** uma rodada que não corresponde, com o comando que corrige, e nada roda. Depois de cada engine servidor ele verifica de novo.
3. **As threads são definidas.** Uma cota CFS não muda o que o `os.cpu_count()` informa, então cada engine recebe a quantidade de CPUs do cenário de forma explícita, na sua própria configuração e nas variáveis de pool de threads das bibliotecas nativas.
4. **Uma engine por vez.** As engines rodam uma depois da outra, cada consulta num processo filho próprio, e o resto da stack fica ocioso durante a rodada. Um lock permite uma rodada por vez. As engines dentro do runner vão primeiro e os servidores por último, porque uma JVM guarda o heap a que cresceu.
5. **Toda resposta é validada** antes de seu tempo contar.
6. **Os mesmos dados.** Toda engine lê os mesmos arquivos; o runner recusa uma rodada cujo manifesto dos dados difere da referência commitada do gerador.
7. **Nada escondido.** Tudo o que difere entre as engines é um campo da linha de resultado: como a engine lê os dados, o tipo do dinheiro, a variante de SQL, as configurações efetivas.

## Execuções frias e quentes {#cold-warm}

Uma rodada que não é de smoke repete cada consulta pelo menos três vezes no mesmo processo filho. A repetição 1 é **fria** e as repetições 2 em diante são **quentes** (`run_kind` é `cold` ou `warm`).

- **Para as engines dentro do runner, "fria" significa processo novo.** Cada consulta roda num processo filho próprio, então a engine, seu JIT e seus caches próprios começam vazios. Não significa que o cache de arquivos do sistema operacional esteja vazio: o runner não consegue esvaziá-lo sem privilégios.
- **No WSL2 a primeira leitura nunca é realmente fria.** O host Windows faz cache do disco virtual da distro; no host de desenvolvimento uma leitura "direta" mediu cerca de 15 GB/s, muito acima do que o disco faz. Compare tempos frios entre engines no mesmo host, nunca como uma afirmação sobre um disco.
- **Para os servidores (Spark Connect e Trino), "fria" é a primeira execução da consulta numa sessão de cliente nova, num servidor que já executou SQL.** O servidor continua rodando entre as consultas, então só o processo cliente é novo. O tempo frio inclui o que uma sessão nova prepara de novo e o que a primeira execução de uma consulta prepara e as repetições reaproveitam (o código gerado e, no Spark, os metadados de tabela e as listagens de arquivos da sessão).
- **O aquecimento do servidor.** Logo antes da vez de cada engine servidor, o runner envia ao servidor um comando sem cronometragem, `SELECT count(*) FROM nation`. Ele aquece o código do próprio servidor e suas primeiras conexões com o armazenamento e o metastore e, no Spark, sobe um executor, para que a primeira consulta da rodada não pague a partida do servidor. O mesmo comando vale para os dois servidores, e seu tempo fica em `engine_run.warm_up`.
- **O que o aquecimento não remove.** Na primeira rodada depois de uma reinicialização, as primeiras consultas do Trino são cerca de 1 s mais lentas. Compare tempos frios só entre rodadas com o mesmo histórico: as duas rodadas de referência rodaram logo depois do `just bench-scenario`, que recriou o Spark Connect, o worker do Spark e o Trino, então um segundo `just bench`, ou uma rodada da DAG numa stack no ar há algum tempo, tem outro histórico. No Trino o tempo do aquecimento indica uma reinicialização: em duas rodadas `smoke-servers` seguidas no `4x4`, o `engine_run.warm_up.wall_s` foi 0,52 s logo depois de uma reinicialização e 0,06 s na rodada seguinte (cerca de 9 vezes). No Spark Connect não indica: nessas rodadas foi 2,2 s e 0,4 s (cerca de 5,5 vezes), mas numa rodada completa o Spark Connect roda em oitavo, seu executor já foi liberado (`minExecutors` 0, [ADR-003](../adr/0003-spark-delta-connect.md)) e o aquecimento sobe um, o que levou cerca de 6,8 s nas rodadas de referência. O que sobra no tempo frio do Spark Connect (cerca de 1,6 vez o quente nas rodadas de referência) é o custo de uma sessão nova e da primeira execução de cada consulta.
- **As duas ficam guardadas.** A tabela mantém as linhas frias e quentes separadas; o notebook e o dashboard as mostram lado a lado e nunca as misturam numa média.

## Validação de cada resposta {#validation}

As respostas de referência são lidas quando os testes e as rodadas executam, dos conjuntos de respostas guardados na extensão `tpch` do DuckDB (`tpch_answers()`), que a imagem do engine lab embute com um checksum do `versions.env`. Elas nunca são commitadas: os arquivos oficiais de respostas trazem a licença de usuário final do TPC, que não permite redistribuí-los. Onde não existe resposta oficial para uma escala, a linha é marcada `unvalidated` e seu tempo não é um tempo validado; o comando `agree` do harness então compara duas engines entre si.

Uma resposta passa quando tem as mesmas colunas e o mesmo número de linhas, textos e datas são iguais, e todo número está a meia unidade da última casa decimal impressa ou a um erro relativo de 1e-9, o que for maior. As linhas são comparadas na ordem do resultado, exceto que empates num `ORDER BY ... LIMIT` podem vir em qualquer ordem. O maior erro relativo é guardado com o veredito, então uma aprovação folgada fica visível. Uma resposta que falha é uma linha com `status = invalid`, nunca um tempo silencioso.

## Tipos numéricos por engine {#numeric-types}

As colunas de dinheiro dos arquivos são `Decimal(15, 2)`. As engines SQL calculam nesse tipo e dão somas exatas. O Polars calcula o dinheiro como `Decimal(38, 6)`, exato como as engines SQL. O pandas e o Daft o calculam como `float64`: o pandas não tem aritmética decimal vetorizada, e o SQL do Daft falhou em aritmética de decimais largos em quatro consultas. Os dois ficam guardados em `money_type` e aparecem ao lado de cada resultado.

O tipo muda a velocidade. Uma variante do Polars com dinheiro em `float64` foi medida em SF1 e `4x4` para ver quanto: a soma das medianas por consulta foi 2,97 s com `float64` e 3,05 s com `Decimal(38,6)`, então o Polars não ganha vantagem relevante com o tipo mais barato, e o lab usa o exato. A variante é um experimento, não faz parte de nenhuma rodada.

Mais dois fatos de engine ficam guardados. O Daft não consegue ler os arquivos Parquet do gerador com o leitor próprio (eles usam o tipo string view do Arrow), então seu adaptador lê cada arquivo com o pyarrow, converte as strings e entrega ao Daft a tabela Arrow; o tempo de leitura vai em `load_s`, fora dos tempos das consultas. O pandas faz o mesmo com a própria carga. Os dois mantêm as tabelas na memória, e por isso rodam só em SF1.

## O que uma linha de resultado guarda {#result-fields}

Uma linha de `bench.results` é uma repetição de uma consulta de uma engine numa rodada. Os números de que uma análise precisa são colunas tipadas; os fatos aninhados são texto JSON.

| Grupo | Colunas |
|---|---|
| Identidade | `round_id`, `run_id`, `round_name`, `round_started_at`, `round_complete`, `engine`, `scale`, `scenario`, `scenario_file_sha256`, `query`, `rep`, `rows` |
| Tipo de execução | `run_kind` (`cold`, `warm` ou `first_of_query`), `status` (`ok`, `invalid`, `unvalidated` ou `error`), `stage`, `error`, `validation_status`, `validation` |
| Tempo e CPU | `wall_s`, `cpu_s`, `setup_s`, `load_s`, `engine_wall_s`, `engine_cpu_s` |
| Memória | `peak_rss_mib`, `cgroup_memory_peak_mib`, `cgroup_memory_peak_scope`, `engine_cgroup_peak_start_mib`, `engine_cgroup_peak_end_mib`, `engine_cgroup_peak_rose`, `server_jvm_used_peak_mib`, `server_cgroup_peak_mib` |
| Justiça | `scenario_applied`, `cpus`, `memory_bytes`, `engine_memory_bytes`, `data_access`, `money_type`, `query_variant`, `source`, `server_persistent` |
| Procedência | `engine_versions`, `settings`, `host`, `harness_version`, `queries_sha256`, `package_sha256`, `package_matches_creation`, `data_manifest_sha256`, `data_reference_match`, `rustfs_mem_limit`, `git_commit`, `git_dirty`, `image`, `image_revision`, `round_file_sha256` |
| Bruto | `round_context`, `engine_run` |

- **`scenario_applied`** é o resultado das verificações, não uma declaração: as verificações do runner sobre o Trino e o cluster Spark antes da rodada e depois da engine, e o cgroup do próprio container para as engines em processo. Só as linhas com `true` são resultados do cenário.
- **`data_access`** é `lazy` ou `in_memory`; **`money_type`** é o tipo do dinheiro; **`query_variant`** nomeia o arquivo da variante de SQL (por exemplo `daft/q21.sql`) quando a engine rodou uma variante de dialeto. O notebook rotula as consultas de cada engine como `common SQL`; `common SQL, except daft/q15.sql, daft/q21.sql, daft/q22.sql`; `DataFrame code (bench/queries/polars_q.py)` (também para o `polars_float64`); ou `DataFrame code (bench/queries/pandas_q.py)`.
- **Procedência.** `git_commit` (o SHA completo), `git_dirty` e `image_revision` descrevem o repositório e a imagem **quando o container do runner foi criado**. No caminho do Airflow isso é o `just bench-create`, possivelmente muito antes da rodada. O código que rodou é identificado pelo `package_sha256`, e o `package_matches_creation` sinaliza a linha cujo código difere do da criação. O `data_reference_match` diz se o manifesto dos dados é igual à referência commitada. O `rustfs_mem_limit` é o limite vivo de memória do RustFS, em bytes, quando o container foi criado.
- **`host`** guarda o modelo da CPU, as CPUs lógicas, a memória, o kernel, a arquitetura e se é WSL.

### Instrumentos de memória e CPU {#instruments}

| Instrumento | O que mede | Ressalva |
|---|---|---|
| `peak_rss_mib` | A maior soma dos resident set sizes da árvore de processos do cliente, amostrada a cada 50 ms | Um pico entre duas amostras passa despercebido. No Spark Connect e no Trino é só o cliente |
| `cgroup_memory_peak_mib` | O `memory.peak` do container do runner | Acumulado desde que o container iniciou; inclui cache de páginas. A coluna de escopo diz o que ele cobriu |
| `engine_cgroup_peak_*` | O `memory.peak` antes e depois de uma engine | O cgroup não pode ser zerado por dentro, então o número é da engine só quando `engine_cgroup_peak_rose` é true |
| `server_jvm_used_peak_mib` | Heap mais non-heap da JVM do Trino, amostrados uma vez por segundo | Amostrado, então um pico curto pode passar |
| `server_cgroup_peak_mib` | A soma do `memory.peak` do cgroup dos workers do Spark | Acumulado desde que o worker iniciou, e inclui o cache de páginas, então uma barra no limite do worker significa que o cgroup estava cheio, não que o Spark precisou de tanto (na rodada de referência do `4x4` o cgroup do worker chegou ao limite de 2816 MiB com 2421 MiB de memória anônima). O driver do Spark não está em nenhuma das colunas de servidor, porque um cliente não consegue ler o cgroup dele |
| `cpu_s`, `engine_cpu_s` | Segundos de CPU da árvore de processos; segundos de CPU do container ao redor da engine | Nos servidores o `cpu_s` é o do cliente |

A memória em termos de cgroup do Spark é acumulada entre rodadas, então compare-a só depois de reiniciar o worker. Os três tipos de número (RSS do cliente, cgroup do container, servidor) são instrumentos diferentes, e o notebook e o dashboard os mostram em gráficos separados.

## Falhas são resultados {#failures}

Uma engine que fica sem memória, trava ou devolve uma resposta errada é um resultado da comparação, não um buraco nela.

- Uma consulta que excede a memória do seu container é morta pelo kernel (código de saída -9). O processo filho de uma consulta é morto, o runner grava uma linha de erro para as repetições que ele não reportou, e a rodada segue com a consulta seguinte. Os filhos das consultas também são a primeira escolha do OOM killer do kernel, então o runner sobrevive.
- Um filho de consulta que excede o `timeout_s` da rodada (todas as suas repetições juntas) é morto e registrado.
- Um processo de engine que termina de forma anormal deixa uma linha de erro para cada consulta e repetição que ele não reportou, então nenhuma linha some.
- Os códigos de saída do `just bench` e do `just bench-load` estão listados em [Comandos](../configuration/commands.md#bench).

Nas primeiras rodadas, o Daft foi morto numa consulta com o orçamento de 4 GiB em algumas rodadas e em outras não: é assim que um resultado no limite se parece, e por isso o notebook sempre mostra as falhas.

## Escalas {#scales}

- **SF1 é a escala da v2.** O `just bench-data 1` a gera (cerca de 6 milhões de linhas em `lineitem`) em aproximadamente 15 segundos num disco NVMe, com o `tpchgen-cli`, e o mesmo gerador produz arquivos idênticos byte a byte toda vez (um manifesto com o sha256 de cada arquivo é a prova).
- **SF10 existe sob demanda e não faz parte da v2.** O `just bench-data 10` leva cerca de um minuto em NVMe e cerca de 4 GB de disco no RustFS, mais o mesmo de novo no volume de staging. A rodada `full-sf10` lista sete engines (pandas e Daft ficam em SF1). Ela não foi executada na v2 e seu tempo de execução não foi medido; extrapolar a rodada SF1 dá de menos de uma hora a cerca de duas horas por cenário, e uma engine pode ficar sem memória no `4x4`, o que seria registrado como resultado.
- **Não existe SF100.**

## Rodadas de referência {#reference-rounds}

As rodadas de referência são a `full-sf1` em SF1 nos dois cenários: 9 engines, 22 consultas, 3 repetições. Elas foram executadas depois da última mudança no harness (commit `f83a5a4`), no host de desenvolvimento (WSL2, uma VM de 24 GiB), na noite de 2026-12-19 para 2026-12-20: os ids das rodadas são `20261220T004349Z-full-sf1-4x4` e `20261220T010113Z-full-sf1-4x8` (UTC), para o `ROUND_IDS` do notebook. As duas rodaram logo depois do `just bench-scenario`, que havia recriado o Spark Connect, o worker do Spark e o Trino, então as duas são a primeira rodada depois de uma reinicialização: compare os tempos frios delas só com rodadas que tenham o mesmo histórico. São um host e uma execução cada: use-as para ver a forma da comparação, não como um ranking válido em outro hardware. Tudo aqui é derivado do TPC-H e não é resultado do TPC-H.

| | `4x4` | `4x8` |
|---|---|---|
| Como foi executada | Pela DAG `example_benchmark_trigger`, com o Airflow no ar | Com `just bench`, Airflow desligado |
| Duração | 927 s | 902 s, com a carga (861,9 s só o runner) |
| Pico do host | 11339 de 24445 MiB | 14325 de 24445 MiB |
| Linhas de erro | 3: as repetições do Daft no Q21 | nenhuma |

A soma, sobre as 22 consultas, do tempo frio (repetição 1) e do tempo quente (a mediana das repetições 2 e 3) de cada engine, em segundos:

| Engine | `4x4` frio / quente | `4x8` frio / quente |
|---|---|---|
| `duckdb` | 3,0 / 1,1 | 3,0 / 1,1 |
| `daft` | 2,2 / 1,3 (21 consultas; o Q21 foi morto) | 3,2 / 2,4 |
| `polars` | 3,8 / 3,0 | 3,7 / 2,9 |
| `datafusion` | 4,8 / 4,4 | 4,5 / 4,3 |
| `sail` | 5,2 / 4,6 | 4,6 / 4,5 |
| `pandas` | 8,3 / 5,8 | 7,8 / 5,8 |
| `trino` | 29,1 / 21,6 | 30,6 / 22,6 |
| `spark_local` | 87,0 / 32,1 | 85,8 / 30,9 |
| `spark_connect` | 55,3 / 33,5 | 50,8 / 30,9 |

- **Daft no Q21 do `4x4`.** O processo filho terminou com código de saída -9, que em geral é o kernel sem memória. Com 8 GiB ele rodou as 22 consultas. Suas somas do `4x4` cobrem 21 consultas, então não são comparáveis com as outras.
- **Aquecimentos.** O comando de aquecimento sem cronometragem levou 6,771 s no Spark Connect e 0,612 s no Trino no `4x4`, e 6,863 s e 0,54 s no `4x8`. O do Spark Connect inclui subir um executor (veja [Execuções frias e quentes](#cold-warm)); o do Trino é o que indica uma reinicialização.
- **SF1 favorece as engines pequenas.** As engines em processo terminam as 22 consultas em poucos segundos; os servidores pagam planejamento, shuffles e rede ([Limites](#limits)). Não leia essas razões como razões em escala.
- **Sem SF10 na v2.** As rodadas de referência são só em SF1.

## Limites da comparação {#limits}

- **Derivado do TPC-H, não é TPC-H.** Os desvios da especificação são estes. Os dados são gerados pelo `tpchgen-cli` (uma reimplementação de código aberto do `dbgen` do TPC-H) como arquivos Parquet que toda engine lê do RustFS. As engines SQL rodam um só texto SQL comum, que difere apenas em formas portáveis (literais de data no lugar de aritmética de intervalos, `substr`, uma CTE no lugar da view do Q15 e nomes de coluna no Q13 e no Q18); o Daft roda SQL reescrito para Q15, Q21 e Q22; o pandas e o Polars rodam traduções de DataFrame escritas à mão das 22 consultas. Os parâmetros de substituição são os fixos da execução de validação (sem QGen). O pandas e o Daft calculam o dinheiro em `float64`. Não há funções de refresh, teste de vazão nem preço. Leia o aviso no início desta página.
- **Dados pequenos favorecem engines pequenas.** Em SF1 o custo fixo de um job Spark (planejamento, shuffles, início da JVM no modo local) é a maior parte do seu tempo. Não leia razões de SF1 como razões em escala.
- **pandas e Daft só em SF1.** Eles mantêm as tabelas na memória.
- **Fria significa processo novo** nas engines do runner, não cache de arquivos vazio; nos servidores significa uma sessão de cliente nova num servidor já aquecido ([Execuções frias e quentes](#cold-warm)).
- **Trino e Spark são servidores.** O orçamento deles é o do container, e a memória deles é lida com outros instrumentos do que os das engines no runner.
- **O master do Spark e o RustFS ficam fora do orçamento.** Os dois são declarados acima; toda engine lê pelo mesmo RustFS.
- **WSL2 contra bare metal.** No WSL2 o host faz cache do disco virtual e divide as CPUs com o Windows; em bare metal e num servidor o disco é o disco. As linhas guardam se o host é WSL, então rodadas de hosts diferentes não se misturam por acidente.
- **Um host, uma execução.** O lab foi desenvolvido numa máquina. Outra CPU, disco ou kernel muda os números; compare engines dentro de uma rodada, e rodadas só num mesmo host.
- **O `4x4` não foi executado num host real de 16 GB**, e o `4x8` precisa de cerca de 24 GB.
- **Não medido: o driver do Spark Connect com 1 CPU contra um sem limite.** O driver está dentro do orçamento com 1 CPU; o que um driver sem limite mudaria não foi comparado.

## Hosts: WSL2, Linux bare metal e servidor headless {#hosts}

A stack e as receitas são as mesmas em qualquer host; o que muda é quanta memória o Docker enxerga e como você lê os resultados.

### WSL2

O orçamento do `4x8` e a memória da stack pedem uma VM de cerca de 24 GB; o plano dimensiona o `4x4` (o core mais `sql`, e `orchestration` só no caminho da DAG; sem `bi`, sem `scale`) com um `.wslconfig` de cerca de 13 a 14 GB, número que não foi testado numa VM tão pequena. Defina-os em `%UserProfile%\.wslconfig` como descrito em [Preparação do host](../getting-started/host-setup.md#memory-and-profiles), rode `wsl --shutdown` e confira com `free -h` e `nproc` dentro da distro. O cache de arquivos do Windows deixa as leituras frias mais rápidas que o disco ([Execuções frias e quentes](#cold-warm)).

### Linux bare metal

O Docker enxerga a RAM e as CPUs da máquina; o `just bench-scenario 4x8` confere `MemTotal` e `nproc` e recusa um host pequeno demais (`BENCH_FORCE_SCENARIO=yes` ignora a verificação de memória se você sabe que o host aguenta). Feche outros programas pesados durante uma rodada: o lab mede um container, não a máquina, mas uma máquina ocupada acrescenta ruído.

### Servidor headless na LAN

Rode as receitas por SSH no servidor. Nada do lab é publicado na rede. Para ler os resultados, use o gateway com TLS (`just gateway-on`: o JupyterLab em `https://<PUBLIC_HOST>:8447/` e o Superset em `/superset/` na porta do gateway), ou um túnel SSH, como descrito em [Acesso remoto](../getting-started/remote-access.md); o JupyterLab e o Superset têm login próprio e também podem ser publicados em HTTP puro com o `BIND_ADDRESS` no endereço de LAN do servidor, o que não é recomendado; ou copie o CSV de `$DATA_DIR/bench/results/` no servidor. Não rode uma rodada enquanto outras pessoas usam os cores e o disco do servidor.

## Rodando uma rodada {#run-a-round}

Uma rodada precisa dos dados, da stack e de um cenário, nessa ordem. O `just bench-scenario` redimensiona serviços e o `just up` devolve todos os padrões, então aplique o cenário por último.

### Sem o Airflow {#without-airflow}

```bash
just up sql
just bench-data 1
just bench-scenario 4x4
just bench full-sf1 4x4
just bench-export
```

O `just bench <rodada> <cenário>` executa a rodada no runner do cenário e depois carrega as linhas em `bench.results`. O primeiro argumento é o arquivo `bench/rounds/<rodada>.yaml` (`full-sf1` é a comparação completa em SF1; `smoke` e `smoke-servers` são rodadas curtas para testes) e o segundo é o cenário. Ele recusa enquanto outra rodada está em execução. O `just bench-export` grava a tabela como CSV em `$DATA_DIR/bench/results/`.

### Com o Airflow {#with-airflow}

```bash
just up sql orchestration
just bench-scenario 4x4
just bench-create full-sf1 4x4
just dag-run example_benchmark_trigger
```

O `just bench-create` cria o container do runner do cenário sem iniciá-lo, porque o Airflow nunca cria containers; a DAG `example_benchmark_trigger` o inicia, espera a rodada e depois executa o loader. A DAG não tem parâmetros: a rodada e o cenário são os do container, e a DAG nunca altera um container. Os dois caminhos executam o mesmo código e dão as mesmas linhas, salvo os tempos. Veja [Airflow](../services/airflow.md) para a DAG e seus limites de segurança.

### Para onde vão os resultados {#results-go}

O runner guarda só uma chave somente leitura de `s3://bench/tpch/` e grava linhas JSON no volume `bench-results`. O loader (`just bench-load`, ou a tarefa da DAG) as mescla na tabela Delta `bench.results` via Spark Connect; carregar duas vezes não muda nada, e uma rodada interrompida é carregada com `round_complete = false` e completada pelo próximo carregamento. O `just bench-reset` apaga a tabela e o volume, e remove todo container do projeto que referencia o volume (o Airflow incluído), depois de você digitar `bench-reset` para confirmar. [Comandos](../configuration/commands.md) lista todos os argumentos.

## Lendo os resultados {#read-results}

### Notebook `05_engine_lab` {#notebook}

O `notebooks/examples/05_engine_lab.ipynb` lê o `bench.results` via Spark Connect. Por padrão ele usa a última rodada de referência completa (`full-sf1` ou `full-sf10`) de cada cenário e escala que tenha uma linha `ok` num cenário confirmado, e sempre inclui as linhas com falha, então uma engine que foi morta nunca desaparece. Uma execução `ok` cujo cenário não foi confirmado é listada, não vai para os gráficos. Rodadas com outros nomes, rodadas que não terminaram e rodadas anteriores do mesmo cenário e escala ficam fora dos gráficos e são listadas na última seção; nada é apagado. Uma célula cinza na grade de tempos quentes significa "sem tempo quente validado num cenário confirmado". Ele traça o tempo quente por consulta e engine, a razão para a engine mais rápida em cada consulta, o tempo quente total por engine, o tempo de CPU, a memória (engines no runner e servidores separados) e frio contra quente, com uma tabela depois de cada gráfico e uma tabela das execuções com falha ou inválidas. Defina `ROUND_IDS` na célula de parâmetros para ler outras rodadas; `RESULTS_TABLE` e `RESULTS_CSV` (definidos pelas variáveis de ambiente `ENGINE_LAB_TABLE` e `ENGINE_LAB_CSV`) o apontam para outra tabela ou para um CSV exportado. Sem resultados ele imprime como produzi-los. Veja [Notebooks de exemplo](../guides/example-notebooks.md).

### Dashboard "Engine lab" {#dashboard}

O `superset-init` provisiona dois datasets sobre o `bench.results` (`bench_runs` e `bench_query_engine`) e o dashboard "Engine lab" (`engine-lab`) com um filtro de Scenario, usando a mesma regra de seleção do notebook, só com o fator de escala 1. O filtro de Scenario é obrigatório e começa no primeiro cenário pelo nome. Ele é reconstruído a cada `just up bi`, então edite uma cópia se quiser guardar mudanças. Antes de qualquer rodada os gráficos dizem que a tabela não existe; assim que o loader cria a tabela eles funcionam, sem um segundo `just up bi`. Veja [Superset](../services/superset.md).

## Páginas relacionadas {#related}

- [ADR-009: benchmark de engines](../adr/0009-engine-benchmark.md): as decisões por trás destas regras.
- [Adicionar uma engine](add-an-engine.md): a interface de engine, um arquivo de rodada e os testes; também como fazer benchmark dos seus próprios dados.
- [Compatibilidade](../reference/compatibility.md): as condições de segurança do runner e as versões fixadas.
- A política de uso justo do TPC: [Fair Use of TPC Benchmarks](https://www.tpc.org/TPC_Documents_Current_Versions/pdf/Fair_Use_Quick_Reference_v1.0.0.pdf).

# Apache Spark

O Spark é o motor de processamento. Uma única imagem, `flumendata.local/spark:<SPARK_VERSION>`, construída pelo `just build` a partir de `images/spark`, roda todos os papéis abaixo. Ela inclui o Delta Lake e o conector S3A, e um Python com o qual os clientes precisam combinar (todas as versões estão na [página de compatibilidade](../reference/compatibility.md)). As decisões por trás deste desenho estão no [ADR-003](../adr/0003-spark-delta-connect.md) e no [ADR-007](../adr/0007-spark-workers.md).

## Papéis

| Serviço | Papel | Profile | Porta | Publicada em |
|---|---|---|---|---|
| `spark-master` | Master standalone e a UI web dele | core | 8080 (`SPARK_MASTER_UI_PORT`) | `LOCAL_BIND_ADDRESS` |
| `spark-worker-1` | Worker com um slot de executor | core | nenhuma | não publicada |
| `spark-worker-2` | Segundo worker | `scale` | nenhuma | não publicada |
| `spark-connect` | O servidor Spark Connect: o driver das sessões e a porta de entrada de todo cliente | core | 15002 (`SPARK_CONNECT_PORT`) | `LOCAL_BIND_ADDRESS` |
| `spark-history` | History Server | core | 18080 (`SPARK_HISTORY_PORT`) | `LOCAL_BIND_ADDRESS` |

A UI do master, o Spark Connect e o History Server não têm autenticação própria (quem alcança o Spark Connect executa código com a chave S3 de workload), então publicam só em `LOCAL_BIND_ADDRESS`, loopback por padrão. De outra máquina, use um túnel SSH ([Acesso remoto](../getting-started/remote-access.md#ssh-tunnel)) ou o gateway autenticado com TLS (profile `gateway`, `just gateway-on`: [Acesso remoto](../getting-started/remote-access.md#gateway)), que serve a UI do master em `/spark/`, o History Server em `/history/` e o Spark Connect com um token bearer. O RPC do Spark (7077), os workers (8081), o driver (7078), os block managers (7079), a UI da aplicação (4040) e o servidor REST de submissão do master (6066, desligado) nunca são publicados. A UI do master faz proxy das UIs dos workers e das aplicações, então elas não precisam de porta própria, e os botões de kill estão desativados. No modo gateway, as UIs do Spark escrevem os links sob o caminho relativo `/spark` (`spark.ui.reverseProxyUrl=/spark`, definido para o master, os workers e o Spark Connect pelo `images/spark/entrypoint.sh` só quando o arquivo do modo define `SPARK_UI_REVERSE_PROXY_URL`), porque é isso que o gateway serve. A consequência: nesse modo a UI do master acessada direto (`http://localhost:8080` ou um túnel SSH até ela) aparece sem estilos e os links dela respondem 404. Use o gateway para ela; o History Server não é afetado.

Os clientes conectam em `sc://localhost:15002` a partir do host e em `sc://spark-connect:15002` a partir de containers na rede de clientes. O [início rápido](../getting-started/quickstart.md) tem uma primeira sessão. O Spark Connect é o único papel do Spark nas duas redes: a rede de clientes, para os clientes, e a rede `cluster`, sob o alias `spark-driver`, para os executores, que alcançam o driver dele ali. Um container cliente não tem rota até o master, os workers ou o driver.

## Ordem de inicialização

O `up --wait` sobe os serviços na ordem das dependências: PostgreSQL, RustFS e seus one-shots; depois o Hive Metastore e o master; depois o worker 1; depois o Spark Connect, que espera o master, o worker 1, o metastore e o `storage-init`. O History Server espera o `storage-init`. Os healthchecks informam prontidão de verdade: o master está `ALIVE`, o worker está registrado e `ALIVE` no master, o Spark Connect responde a uma requisição gRPC que cria uma sessão e o History Server responde à sua API REST.

## Alocação dinâmica

O Spark Connect começa sem executores. A alocação dinâmica com shuffle tracking (`minExecutors=0`) os inicia sob demanda e os libera depois de 60 segundos ociosos (120 segundos quando guardam estado Delta em cache ou dados de shuffle ativos). **A primeira consulta depois de um período ocioso, portanto, espera alguns segundos até um executor subir**; isso é esperado, não é falha. Cada worker oferece exatamente um executor de `SPARK_EXECUTOR_MEMORY` e `SPARK_WORKER_CORES` cores; veja [Variáveis de ambiente](../configuration/environment.md) para a regra de dimensionamento e pares de exemplo. Com o `just scale-on` há um segundo worker, e uma consulta grande o bastante ganha um segundo executor. O que um segundo worker ou mais cores por worker rendem, medido em três tamanhos de dados, está em [Tamanho do cluster e crescimento dos dados](../guides/cluster-size.md).

## Commits do Delta no S3

Uma tabela Delta é uma pasta de arquivos Parquet mais um log, o `_delta_log`, com um arquivo numerado por mudança (um commit). Quando dois programas escrevem a mesma tabela ao mesmo tempo, os dois tentam criar o próximo número. Até o Delta 4.4, o segundo podia sobrescrever o arquivo do primeiro sem aviso, e essa mudança se perdia. Agora o armazenamento de objetos recusa o segundo, e o Delta tenta de novo com o número seguinte.

O Spark 4.3.0 roda o Delta 4.5.0, que grava os commits em `s3a://` com o `io.delta.storage.S3LogStore`, definido explicitamente em `conf/spark/spark-defaults.conf` (`spark.delta.logStore.s3a.impl`). Cada arquivo de commit é criado com um PUT condicional (`If-None-Match: *`) e o RustFS recusa o segundo escritor da mesma versão com HTTP 412. Um segundo driver Spark que escreva a mesma tabela mesmo assim, portanto, colide, é recusado e tenta de novo, em vez de perder um commit. O Spark Connect continua sendo o escritor principal das tabelas compartilhadas (a regra operacional) e a porta de entrada; nada muda na forma de se conectar. Um `UPDATE`, `DELETE` ou `MERGE` em conflito ainda pode terminar com um erro de concorrência, e deve ser executado de novo; o que foi testado, com o Trino como outro escritor, está abaixo.

### Duas regras a seguir {#two-rules}

- **O Spark Connect é o escritor principal das tabelas compartilhadas, e o Trino pode escrever numa tabela que o Spark também escreve.** Os dois fazem commit com escritas condicionais no S3: o RustFS recusa o segundo escritor de uma versão, e quem perde tenta de novo sozinho (appends) ou falha com um erro de conflito claro, que você executa de novo (`UPDATE`, `DELETE`, `MERGE`). Em testes com as duas engines ao mesmo tempo (appends com até dez escritores, `UPDATE`, `DELETE` e `MERGE` com seis, `OPTIMIZE` ao lado de quatro escritores fazendo append), nenhum commit foi perdido nem duplicado. O que esperar e fazer:
    - **Appends** das duas engines ao mesmo tempo foram todos confirmados nos testes. Os appends do Spark ficam mais lentos ao lado de escritores Trino que não param: média de cerca de 5 segundos ao lado de um e de 9 a 15 ao lado de quatro ou mais, contra 2,5 sem o Trino. Os testes usaram `INSERT ... VALUES` simples; um `INSERT` que lê a própria tabela em que escreve não foi testado e pode falhar com um erro de conflito.
    - **`UPDATE`, `DELETE` e `MERGE`** podem falhar com um erro de conflito (Spark: `DELTA_CONCURRENT_APPEND`; Trino: `Conflicting concurrent writes found`). Execute o comando de novo. Contra escritores Trino que não param, isso não basta: em um teste de 90 segundos com três escritores de cada engine nas mesmas linhas, nenhum dos 36 comandos `UPDATE` e `MERGE` do Spark teve sucesso. Pause as escritas do Trino nessa tabela enquanto o comando do Spark roda. Os conflitos são detectados por arquivo, então mudar linhas diferentes dos mesmos arquivos não ajuda. Em um job, repita somente os erros de conflito: uma nova tentativa no nível da tarefa (como o `retries` do Airflow) repete qualquer falha, e depois de um erro "Unknown outcome" a escrita já pode estar na tabela.
    - **Nunca desligue `delta.s3.transaction-log-conditional-writes.enabled`** no Trino: sem ele, uma colisão com outra engine não é detectada.
    - **Depois de um erro "Unknown outcome"**, olhe o `DESCRIBE HISTORY` antes de executar a escrita de novo (veja abaixo).
    - **O Trino se recusa a escrever em uma tabela com row tracking** (`delta.enableRowTracking`). Ele não escreve nada, e o Spark segue normalmente.

    Isto foi testado em 2026-12-15 com Spark 4.3.0, Delta 4.5.0, Trino 484 e RustFS 1.0.7, e o teste deve ser repetido quando um deles mudar. Não cobriu um segundo driver Spark ao lado do Trino, falhas de rede ou reinícios durante um commit, tabelas particionadas ou grandes, escritas concorrentes em tabelas com deletion vectors, column mapping ou change data feed, e `VACUUM`, `RESTORE`, `REORG` e `ALTER` durante as escritas. **Fora do que foi testado, mantenha um escritor por vez:** rode `VACUUM`, `RESTORE`, `REORG` e `ALTER` (mudanças de schema ou de propriedades, não o `ALTER TABLE ... EXECUTE optimize` do Trino, que foi testado) só enquanto nada mais escreve a tabela, e deixe qualquer escritor que não seja o Spark Connect ou o Trino (um segundo driver Spark, `deltalake`, polars, DuckDB, as outras engines do benchmark, qualquer engine sem escrita condicional) escrever uma tabela só quando nada mais a escreve. Em tabelas particionadas ou grandes, e em tabelas com deletion vectors, column mapping ou change data feed, deixe só um dos dois, Spark ou Trino, escrever por vez: o commit funciona do mesmo jeito, então o mesmo comportamento é esperado, mas não foi testado. Falhas de rede e reinícios durante um commit também não foram testados: é quando um erro "Unknown outcome" pode aparecer.

- **O Delta 4.5 nunca deve escrever ao lado de escritores antigos de driver único na mesma tabela**, então não aponte um checkout antigo do FlumenData para o mesmo `DATA_DIR`. Antes de um upgrade ou de um rollback entre o Delta 4.4 e o 4.5, pare todos os escritores. Os motivos, as verificações e os resultados do rollback estão na [emenda do ADR-003](../adr/0003-spark-delta-connect.md#emenda-2026-12-15).

### Verificações e modos de falha

O armazenamento precisa mesmo fazer valer a condição: o Delta confere que o cliente S3A sabe fazer a criação condicional, não que o armazenamento a faz valer, e um que ignorasse o cabeçalho perderia commits em silêncio. Só o `tests/test_01_storage.py` detecta isso, então rode-o depois de qualquer troca de armazenamento de objetos ou de `RUSTFS_IMAGE`. `just test -k conditional` roda os três testes que cobrem isso (dois contra o armazenamento de objetos, um que verifica que um commit real foi escrito pelo log store condicional).

**"Unknown outcome of conditional S3 write"** é um tipo novo de erro. Significa que o commit pode ter dado certo, porque o armazenamento não respondeu com clareza. Olhe o `DESCRIBE HISTORY` da tabela antes de executar a escrita de novo, ou você pode escrevê-la duas vezes.

O `REORG TABLE ... APPLY (PURGE)` funciona desde o Delta 4.5.0 (falhava no cluster com a 4.4.1). Ele reescreve os arquivos que carregam deletion vectors; rode `VACUUM` depois para apagar os arquivos antigos. O Delta 4.5 também mudou alguns comportamentos (veja a [emenda do ADR-003](../adr/0003-spark-delta-connect.md#emenda-2026-12-15)): constraints `CHECK` inválidas agora falham, `CREATE TABLE` sobre um caminho existente falha se a ordem das colunas for diferente, e `CREATE OR REPLACE TABLE` mantém os comentários.

## Comportamentos do Spark 4.3 que você pode notar

- As páginas do master, do worker, da aplicação e do History Server são servidas com Content-Security-Policy, e as ações na UI exigem um POST com token CSRF. As páginas respondem 200 com o cabeçalho (verificado com `curl`, não em um navegador); os botões de kill já estavam desativados.
- Os erros de uma sessão do Spark Connect trazem o SQLSTATE `08003` (eram `HY000`). Um cliente que compara o estado, e não a mensagem, precisa aceitar os dois.
- Os outros padrões que mudaram no 4.3 foram avaliados e mantidos; a lista está em `conf/spark/spark-defaults.conf`.

## Logs de eventos e o History Server

O Spark Connect grava os logs de eventos em `s3a://spark-events/`, em arquivos rotacionados de no máximo 10 MB. O S3 só publica um objeto quando o stream fecha, então o History Server só mostra a aplicação do Spark Connect depois do **primeiro roll de 10 MB** (algumas consultas pesadas), e não quando a aplicação começa; aplicações curtas ou já terminadas aparecem antes. Ele guarda no máximo 10 aplicações em memória e apaga logs de eventos com mais de 14 dias.

## Autenticação do RPC do Spark

`spark.authenticate=true` no `conf/spark/spark-defaults.conf`. O segredo compartilhado é o `SPARK_AUTH_SECRET` do `.env`, gerado pelo `just init`. O entrypoint da imagem o grava numa cópia da configuração com modo 0600 no tmpfs `/tmp` do container e remove a variável, então ele nunca está numa linha de comando nem no ambiente das JVMs dos daemons (o worker o repassa sozinho aos seus executores). O `docker inspect` ainda o mostra, e as UIs o ocultam. O History Server não faz RPC e roda sem segredo. A rotação está descrita em [Variáveis de ambiente](../configuration/environment.md).

## Armazenamento em disco

O sistema de arquivos raiz de todo container do Spark é somente leitura. Cada serviço tem o seu próprio volume nomeado em `/opt/spark/work-dir`, o único lugar em que ele escreve além do `/tmp`: logs, o diretório do worker e o `spark.local.dir` para arquivos de shuffle e spill, mais os buffers de upload do S3A, sempre em disco e nunca em tmpfs. O `/tmp` é um tmpfs de tamanho limitado, montado com `exec`, porque a JVM extrai bibliotecas nativas ali. O `java.io.tmpdir` do driver do Spark Connect fica no volume de work-dir, então os artefatos enviados são gravados em disco. Os diretórios de aplicações encerradas nos workers são limpos depois de um dia. Os volumes sobrevivem ao `just down`; o `just clean --data` os remove.

## Configurações de memória

O modo standalone não contabiliza memória off-heap, então a configuração a limita e os limites dos containers (no [plano](../roadmap/v2-plan.md)) foram dimensionados a partir de medições:

- **JVMs dos daemons** (master, workers, History Server): `-XX:+ExitOnOutOfMemoryError`, com teto para metaspace, code cache e memória direta; o master e os workers enxergam duas CPUs, para que os pools de threads não cresçam com o host.
- **Driver e executores**: a mesma flag de saída em caso de OOM e tetos para memória direta, metaspace e code cache. O heap do driver é de 1280 MB; os workers Python fazem spill acima de 256 MB. O `spark.driver.maxResultSize` é 512m: uma ação cujos resultados serializados passem disso é abortada, e todo resultado passa pelo driver compartilhado, então agregue no cluster ou grave os resultados grandes no S3.
- **`MALLOC_ARENA_MAX=2` em toda função JVM.** O glibc cria até oito arenas de malloc por core; num host com muitas CPUs, a memória nativa do Spark Connect e dos workers continuava crescendo a cada rodada de testes, mesmo com a contabilidade da própria JVM estável. Duas arenas a mantêm estável.

Quando uma JVM fica sem heap, ela sai e o Docker reinicia o container. É a falha segura e, no Spark Connect, encerra todas as sessões (veja o primeiro item das [Limitações conhecidas](../reference/known-limitations.md#local-data)).

## Cache {#caching}

**O que fazer:** use `df.cache()`. Para uma tabela muito maior que a memória, experimente `persist(StorageLevel.DISK_ONLY)`, que foi o mais rápido de ler nas execuções abaixo. Nada precisa ser configurado.

O `cache()` e os níveis `*_AND_DISK` gravam no disco local do executor o que não cabe na memória de armazenamento dele, então uma tabela em cache maior que a memória funciona, só mais devagar (o `MEMORY_ONLY` não: ele recalcula o que não cabe). Para isso valer no executor padrão de 3 GB, o `conf/spark/spark-defaults.conf` define `spark.storage.unrollMemoryThreshold` como 262144 (256 KiB; o padrão do Spark é 1 MiB). O executor lê essa configuração uma vez, quando inicia, a partir da configuração do driver do Spark Connect; por isso uma sessão não consegue mudá-la para executores que já estão rodando, e uma edição do arquivo exige `docker compose restart spark-connect`.

**O sintoma, se você a sobrescrever ou usar um checkout antigo.** Colocar uma tabela grande em cache com um nível de armazenamento serializado num executor de 4 GB ou menos faz os executores morrerem sem parar: cada um sai com código 3 mais ou menos a cada 30 segundos e o master sobe outro na hora. O job então continua sem fim ou aborta com `Task N failed 4 times ... Command exited with code 3`, conforme as tarefas que estiverem rodando a cada morte (os dois casos foram registrados: um executor de 1 GB abortou após 128 s, um de 3 GB com 120 milhões de linhas após 44,5 s, e com 150 milhões de linhas o job seguiu até um limite de tempo). O `just logs` mostra só o código de saída 3. A linha `java.lang.OutOfMemoryError: Java heap space` está no `stdout` do executor (e não no `stderr`; verificado nos logs de executores que morreram antes): na UI do master, abra o worker e depois o link `stdout` do executor. No PySpark e no Spark Connect, `StorageLevel.MEMORY_AND_DISK` (e `MEMORY_ONLY`, ...) é o nível **serializado**; `df.cache()` e `StorageLevel.MEMORY_AND_DISK_DESER` não são, e não são afetados.

**Por quê.** Um bloco serializado é gravado em pedaços de `spark.storage.unrollMemoryThreshold`. Um pedaço de 1 MiB mais o cabeçalho de 16 bytes passa de metade de uma região do G1 (regiões de 1 MiB até um heap de 2 GB, 2 MiB com 3 a 4 GB, 4 MiB a partir de 5 GB), então a JVM o trata como objeto *humongous* e lhe dá uma região inteira: com 3 GB, cada pedaço custa 2 MiB de heap enquanto o Spark conta 1 MiB. O heap enche quando o Spark acha que guarda cerca de 1,4 GiB do limite de armazenamento de 1,62 GiB, então o Spark nunca remove blocos da memória nem os grava em disco, e o executor morre. Com pedaços de 256 KiB, um pedaço nunca é humongous, seja qual for o heap.

**Por que o Spark não para sozinho.** As tarefas que já tinham terminado num executor morto são executadas de novo sem contar como falha (a saída de shuffle morreu com ele e não há serviço de shuffle externo), então uma tarefa só chega ao `spark.task.maxFailures` se estiver por acaso entre as duas em execução nas quatro mortes: sorte. O master só remove uma aplicação depois de 10 executores com falha seguidos, mas cada substituto se registra antes de o contador chegar lá e o zera. Nada padrão encerra o ciclo; a seção 12 do notebook de teste de estresse (`04_stress_test`) mantém um limite de tempo por esse motivo. Se você mudar a configuração, mantenha-a em 256 KiB ou menos, a não ser que todo executor tenha 5 GB ou mais.

**Medido** (uma execução de cada, então diferenças de alguns segundos ficam dentro do ruído de uma execução única; Spark 4.3.0, um executor de 3 GB com 2 cores, 150 milhões de linhas, a consulta do notebook; segundos a partir do Delta / enchendo o cache / a partir do cache):

| Caso | Resultado |
|---|---|
| serializado, padrão do Spark de 1 MiB | falha: 5 executores perdidos em 4 minutos, parado no limite de 240 s |
| serializado, 256 KiB (este padrão) | 46,7 / 38,2 / 37,7 |
| `cache()` (desserializado) | 49,6 / 38,4 / 34,5, 1,96 GiB gravados em disco, nenhum executor perdido |
| `DISK_ONLY` | 50,1 / 38,3 / 28,4, o menor uso de heap (pico de 1,3 GiB) |

Num executor de 1 GB (45 milhões de linhas), a configuração de 256 KiB manteve 404 MiB na memória e gravou 202 MiB em disco sem perder nenhum executor.

## Dados locais pelo Spark Connect

Uma relação local (`spark.createDataFrame(...)` a partir de pandas ou de uma lista, ou SQL com `VALUES` montado no cliente) viaja até o driver do Spark Connect e fica no heap dele. O `spark.sql.session.localRelationSizeLimit` está em 64 MiB, e um envio maior é rejeitado com `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED`. Carregue dados maiores por S3 e Parquet. Os detalhes, e o caso de linhas estreitas que ainda esgota o heap, estão em [Limitações conhecidas](../reference/known-limitations.md#local-data).

## Configuração e reinícios

O `conf/spark/` é montado somente leitura em `/opt/spark/conf`, sobre a cópia da imagem, então uma edição vale quando o serviço reinicia:

```bash
docker compose restart spark-connect
```

As configurações que dependem do papel ou do `.env` (URL do master, host e portas do driver, memória e cores do executor) estão nos comandos dos serviços em `compose/spark.yaml`, que prevalecem sobre o arquivo. Os arquivos de `conf/` precisam ser legíveis por todos (os containers rodam como uid 10002); o `just init` e o `just up` conferem. Nenhuma configuração baixa algo em tempo de execução: `spark.jars.packages` e um cliente de metastore via Maven são proibidos, e a verificação `conf` do CI garante isso.

**Reinicie o Spark Connect depois que o master reiniciar.** Um master que reinicia esquece suas aplicações, e o driver do Connect não se registra de novo por conta própria. Reiniciar o master pelo Compose reinicia o Spark Connect também; se o master reiniciou sozinho (uma falha, `docker restart`), rode `docker compose restart spark-connect`. As sessões anteriores se perdem de qualquer forma.

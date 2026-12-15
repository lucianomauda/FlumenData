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

A UI do master, o Spark Connect e o History Server não têm autenticação própria (quem alcança o Spark Connect executa código com a chave S3 de workload), então publicam só em `LOCAL_BIND_ADDRESS`, loopback por padrão. De outra máquina, use um túnel SSH ([Acesso remoto](../getting-started/remote-access.md)); o gateway autenticado chega na fase 5. O RPC do Spark (7077), os workers (8081), o driver (7078), os block managers (7079), a UI da aplicação (4040) e o servidor REST de submissão do master (6066, desligado) nunca são publicados. A UI do master faz proxy das UIs dos workers e das aplicações, então elas não precisam de porta própria, e os botões de kill estão desativados.

Os clientes conectam em `sc://localhost:15002` a partir do host e em `sc://spark-connect:15002` a partir de containers na rede de clientes. O [início rápido](../getting-started/quickstart.md) tem uma primeira sessão. O Spark Connect é o único papel do Spark nas duas redes: a rede de clientes, para os clientes, e a rede `cluster`, sob o alias `spark-driver`, para os executores, que alcançam o driver dele ali. Um container cliente não tem rota até o master, os workers ou o driver.

## Ordem de inicialização

O `up --wait` sobe os serviços na ordem das dependências: PostgreSQL, RustFS e seus one-shots; depois o Hive Metastore e o master; depois o worker 1; depois o Spark Connect, que espera o master, o worker 1, o metastore e o `storage-init`. O History Server espera o `storage-init`. Os healthchecks informam prontidão de verdade: o master está `ALIVE`, o worker está registrado e `ALIVE` no master, o Spark Connect responde a uma requisição gRPC que cria uma sessão e o History Server responde à sua API REST.

## Alocação dinâmica

O Spark Connect começa sem executores. A alocação dinâmica com shuffle tracking (`minExecutors=0`) os inicia sob demanda e os libera depois de 60 segundos ociosos (120 segundos quando guardam estado Delta em cache ou dados de shuffle ativos). **A primeira consulta depois de um período ocioso, portanto, espera alguns segundos até um executor subir**; isso é esperado, não é falha. Cada worker oferece exatamente um executor de `SPARK_EXECUTOR_MEMORY` e `SPARK_WORKER_CORES` cores; veja [Variáveis de ambiente](../configuration/environment.md) para a regra de dimensionamento e pares de exemplo. Com o `just scale-on` há um segundo worker, e uma consulta grande o bastante ganha um segundo executor.

## Commits do Delta no S3

Uma tabela Delta é uma pasta de arquivos Parquet mais um log, o `_delta_log`, com um arquivo numerado por mudança (um commit). Quando dois programas escrevem a mesma tabela ao mesmo tempo, os dois tentam criar o próximo número. Até o Delta 4.4, o segundo podia sobrescrever o arquivo do primeiro sem aviso, e essa mudança se perdia. Agora o armazenamento de objetos recusa o segundo, e o Delta tenta de novo com o número seguinte.

O Spark 4.3.0 roda o Delta 4.5.0, que grava os commits em `s3a://` com o `io.delta.storage.S3LogStore`, definido explicitamente em `conf/spark/spark-defaults.conf` (`spark.delta.logStore.s3a.impl`). Cada arquivo de commit é criado com um PUT condicional (`If-None-Match: *`) e o RustFS recusa o segundo escritor da mesma versão com HTTP 412. Um segundo driver Spark que escreva a mesma tabela mesmo assim, portanto, colide, é recusado e tenta de novo, em vez de perder um commit. O Spark Connect continua sendo o único escritor das tabelas compartilhadas (a regra operacional) e a porta de entrada; nada muda na forma de se conectar. Só appends concorrentes foram testados. Um `UPDATE`, `DELETE` ou `MERGE` em conflito ainda pode terminar com um erro de concorrência, e deve ser executado de novo.

### Duas regras a seguir

- **O Trino só escreve numa tabela compartilhada quando nada mais a escreve.** Ele também faz commit com escritas condicionais, e a documentação dele descreve esse modo como compatível com outras engines, mas uma disputa entre Spark e Trino não foi testada aqui, então a regra fica como precaução (nunca desligue `delta.s3.transaction-log-conditional-writes.enabled` no Trino). Para uma engine sem escrita condicional, é uma regra rígida.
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

## Dados locais pelo Spark Connect

Uma relação local (`spark.createDataFrame(...)` a partir de pandas ou de uma lista, ou SQL com `VALUES` montado no cliente) viaja até o driver do Spark Connect e fica no heap dele. O `spark.sql.session.localRelationSizeLimit` está em 64 MiB, e um envio maior é rejeitado com `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED`. Carregue dados maiores por S3 e Parquet. Os detalhes, e o caso de linhas estreitas que ainda esgota o heap, estão em [Limitações conhecidas](../reference/known-limitations.md#local-data).

## Configuração e reinícios

O `conf/spark/` é montado somente leitura em `/opt/spark/conf`, sobre a cópia da imagem, então uma edição vale quando o serviço reinicia:

```bash
docker compose restart spark-connect
```

As configurações que dependem do papel ou do `.env` (URL do master, host e portas do driver, memória e cores do executor) estão nos comandos dos serviços em `compose/spark.yaml`, que prevalecem sobre o arquivo. Os arquivos de `conf/` precisam ser legíveis por todos (os containers rodam como uid 10002); o `just init` e o `just up` conferem. Nenhuma configuração baixa algo em tempo de execução: `spark.jars.packages` e um cliente de metastore via Maven são proibidos, e a verificação `conf` do CI garante isso.

**Reinicie o Spark Connect depois que o master reiniciar.** Um master que reinicia esquece suas aplicações, e o driver do Connect não se registra de novo por conta própria. Reiniciar o master pelo Compose reinicia o Spark Connect também; se o master reiniciou sozinho (uma falha, `docker restart`), rode `docker compose restart spark-connect`. As sessões anteriores se perdem de qualquer forma.

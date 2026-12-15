# ADR-003: Spark, Delta Lake e Spark Connect

| | |
|---|---|
| Status | Aceito; decisão 5 substituída, decisão 2 mantida como regra operacional com outro motivo (veja a [emenda de 2026-12-15](#emenda-2026-12-15)) |
| Data | 2026-12-11 (emendado em 2026-12-15) |
| Tarefas | 1.5 (imagem), 1.6 (cluster), 1.7 (smoke tests, proteção de dados locais), 2.1 (notebooks), 2.6 (Spark 4.3.0 e Delta 4.5.0) |

!!! note "Leia a emenda primeiro"
    O texto abaixo é a decisão como foi tomada em 2026-12-11, para o Spark 4.2.1 e o Delta 4.4.1. A decisão 5 não vale mais; a decisão 2 continua como regra operacional, mas o motivo mudou. O que vale hoje está na [emenda](#emenda-2026-12-15).

## Contexto

A stack precisa oferecer um fluxo de trabalho parecido com o do Databricks: notebooks, pipelines, SQL e jobs de benchmark falando com um único cluster Spark e compartilhando tabelas Delta. Três restrições moldam o desenho:

- **Muitos clientes, um cluster.** Notebooks, jobs do Airflow e o harness de benchmark não devem trazer cada um uma distribuição Spark e uma JVM.
- **O Delta no S3 só serializa commits dentro de uma JVM de driver.** O log store S3 do Delta não tem coordenação entre processos. Dois drivers Spark que escrevem a mesma tabela ao mesmo tempo podem perder um commit. *(Vale para o Delta 4.4; o Delta 4.5 com escritas condicionais muda isso, veja a emenda.)*
- **O cluster é pequeno.** Um driver compartilhado tem heap fixo. Um cliente que carrega dados demais nele afeta todas as sessões.

## Decisão

1. **Spark com Delta Lake, clientes via Spark Connect.** Os clientes usam o pacote leve `pyspark-client` e falam com `sc://spark-connect:15002`. O cluster Spark é um master standalone com workers; o servidor Spark Connect é o driver das sessões e roda com alocação dinâmica (shuffle tracking, `minExecutors=0`), de modo que executors ociosos são liberados e a primeira consulta espera os novos.
2. **As tabelas Delta compartilhadas têm um único escritor: o servidor Spark Connect.** *(Continua como regra operacional; o motivo mudou em 2026-12-15, veja a emenda.)* Notebooks, pipelines, jobs do Airflow e a gravação de resultados do benchmark passam pelo Spark Connect. Qualquer outro escritor (um segundo driver Spark, o Trino, um engine de benchmark) só pode escrever numa tabela compartilhada quando nada mais a escreve ao mesmo tempo.
3. **O servidor recusa uploads acima de 64 MiB.** `spark.sql.session.localRelationSizeLimit` faz o servidor rejeitar uma relação local (`createDataFrame` a partir de pandas ou de uma lista, `VALUES` com dados do cliente) maior que 64 MiB com `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED`, antes de carregar qualquer coisa.
4. **Clientes Python usam SQL para o Delta.** O Delta Connect (a API Python `DeltaTable` sobre Spark Connect) não é adotado. `MERGE INTO`, `DESCRIBE HISTORY`, `RESTORE`, `OPTIMIZE`, `VACUUM` e `VERSION AS OF` são SQL. O motivo é a resolução de dependências: o `delta-spark` do PyPI exige a distribuição `pyspark` completa, que instala o mesmo pacote de import do `pyspark-client`, então os dois não podem ser travados juntos. A API `DeltaTable` está no backlog.
5. **O Spark fica um minor atrás do mais novo.** *(Substituída em 2026-12-15: a stack roda o Spark 4.3.0.)* O minor mais novo do Spark já foi lançado, mas o Delta ainda não tem versão estável para ele (só release candidate) e o conector do Unity Catalog depende dessa versão do Delta. A migração está no backlog.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Cada cliente com sua própria sessão Spark (`pyspark` clássico) | Vários drivers escrevem as mesmas tabelas, o que o log store S3 do Delta não serializa, e cada cliente precisaria de JVM e dos jars do cluster |
| Spark um minor à frente | Nenhuma versão estável do Delta o suportava em 2026-12-11 (adotado em 2026-12-15, veja a emenda) |
| Delta Connect agora | Conflito de dependências entre `delta-spark` e `pyspark-client`; o SQL cobre as operações de que a stack precisa |
| Aumentar o limite de upload ou o heap do driver | O heap é compartilhado por todas as sessões, então a proteção vale para todas. Um heap maior no driver, que permitiria um limite maior, fica no backlog até haver memória |

## Consequências

Positivas:

- Uma única JVM serializa todos os commits Delta das tabelas compartilhadas, sem perda por drivers concorrentes. (Com o Delta 4.5, quem faz isso é o armazenamento de objetos; veja a emenda.)
- Os clientes são pequenos: `pyspark-client` mais o Python do próprio cliente.
- A alocação dinâmica devolve a memória dos workers quando ninguém consulta.

Negativas:

- **O Spark Connect é um ponto único de falha.** Um erro de falta de memória no driver reinicia o container (`ExitOnOutOfMemoryError`), e todas as sessões passam a receber `SESSION_NOT_FOUND`.
- **A primeira consulta depois de um período ocioso é mais lenta**, porque os executors sobem sob demanda. O History Server só mostra a aplicação do Connect depois do primeiro roll de 10 MB do event log.
- **Dados locais são limitados.** Um upload custa cerca de oito vezes o seu tamanho em heap do driver enquanto é carregado: 96 MB funcionaram num driver recém-iniciado e derrubaram um que já tinha rodado a suíte de testes. Milhões de linhas estreitas ainda podem esgotar o heap abaixo de 64 MiB. Um cliente pode aumentar o limite na própria sessão, então a proteção evita acidentes e não é uma fronteira de segurança. Dados maiores passam por S3 e Parquet. Veja [Limitações conhecidas](../reference/known-limitations.md#local-data).
- **Reinicie o `spark-connect` depois de reiniciar o `spark-master`.** O driver do Spark Connect é uma aplicação de longa duração do master; veja a [página do serviço Spark](../services/spark.md).
- UDFs Python exigem o mesmo minor de Python no cliente e no servidor (ADR-011).
- Escritores além do Spark Connect pedem cuidado: a regra acima é uma regra operacional, não um bloqueio técnico.

## Emenda 2026-12-15 (tarefa 2.6): Spark 4.3.0, Delta 4.5.0 e commits condicionais {#emenda-2026-12-15}

### O que muda para você

- A stack roda **Spark 4.3.0 e Delta 4.5.0** (rodava 4.2.1 e 4.4.1). As versões estão no `versions.env`.
- **O Spark Connect continua sendo o único escritor das tabelas compartilhadas; essa é a regra operacional.** O que muda é a proteção quando um segundo driver Spark escreve mesmo assim: o commit dele colide, o armazenamento de objetos o recusa e o Delta tenta de novo, em vez de perder um commit. Só appends concorrentes foram testados aqui, não `UPDATE`, `MERGE` nem `OPTIMIZE` concorrentes.
- **O Trino só escreve numa tabela compartilhada quando nada mais a escreve, como antes; para qualquer engine sem escrita condicional isso é uma regra rígida.** O Trino 484 também faz commit com escritas condicionais do S3 (`delta.s3.transaction-log-conditional-writes.enabled`, verdadeiro por padrão), e a documentação dele descreve esse modo como compatível com outras engines que fazem o mesmo. Mas ninguém testou uma disputa entre Spark e Trino na mesma tabela no FlumenData, então a regra fica como precaução até esse teste existir. Nunca desligue essa propriedade do Trino: sem ela, uma colisão com outra engine não é detectada (`delta.enable-non-concurrent-writes=true` no catálogo `delta` apenas permite escritas nesse modo).
- **Nunca deixe o Delta 4.5 e um escritor Delta mais antigo, que usa o log store de driver único, escreverem a mesma tabela.** As notas de versão do Delta 4.5 proíbem rodar clientes que fazem commit com a escrita condicional ao lado de escritores antigos de driver único. Nesta stack isso significa: não rode uma segunda stack, nem uma imagem antiga do FlumenData, sobre o mesmo `DATA_DIR`. **Antes de um upgrade ou de um rollback entre o Delta 4.4 e o 4.5, pare todos os escritores** (`just down`, e qualquer outro cliente que escreva), para que um escritor 4.5 e um escritor antigo de driver único nunca escrevam a mesma tabela.
- As tabelas existentes continuam funcionando. O Delta 4.5.0 não habilita nenhuma table feature nova por padrão (verificações abaixo).
- **Mudanças de comportamento do Delta 4.5 que vale conhecer** (das [notas de versão](https://github.com/delta-io/delta/releases/tag/v4.5.0); leia-as para o texto exato): constraints `CHECK` inválidas agora falham; `CREATE TABLE` sobre um caminho existente falha se a ordem das colunas for diferente; `CREATE OR REPLACE TABLE` mantém os comentários existentes.
- **`REORG TABLE ... APPLY (PURGE)` funciona.** Falhava no cluster com a 4.4.1 e funciona desde a 4.5.0. Ele reescreve os arquivos que carregam deletion vectors; rode `VACUUM` depois para apagar os arquivos antigos.

### Por que o motivo da decisão 2 muda

O Delta 4.4 gravava os commits no S3 com o `S3SingleDriverLogStore`, que ordena commits apenas dentro de uma JVM. O Delta 4.5 pode gravar com o `io.delta.storage.S3LogStore`: cada arquivo de commit é criado com um PUT condicional (`If-None-Match: *`), e o armazenamento de objetos recusa o segundo escritor da mesma versão com HTTP 412. Isso só funciona se o armazenamento realmente fizer valer a condição. O Delta confere que o cliente S3A sabe fazer a criação condicional, não que o armazenamento a faz valer, e um que aceitasse o cabeçalho e o ignorasse perderia commits em silêncio. Só o `tests/test_01_storage.py` detecta um armazenamento que ignora a condição, então rode-o depois de qualquer troca de armazenamento de objetos ou de `RUSTFS_IMAGE`, e antes de usar outro endpoint compatível com S3.

O RustFS 1.0.7 faz valer a condição. Isso foi medido antes da mudança (400 rodadas de `PUT` simples e 60 de `CompleteMultipartUpload` com 32 escritores na mesma chave nova: exatamente um sucesso por rodada, e o objeto guardado era o do vencedor; o mesmo de novo depois de reiniciar o RustFS, com 100 rodadas de `PUT` e 20 de multipart). Dois drivers Spark separados, o servidor Connect e um `spark-submit` em modo local, anexaram 30 commits de uma linha cada, ao mesmo tempo, na mesma tabela por caminho: os 60 commits e as 60 linhas estavam lá, com as versões de 0 a 60 contíguas. O log do segundo driver mostra três commits (versões 2, 8 e 21) que o armazenamento recusou e o Delta tentou de novo, então as colisões aconteceram e foram tratadas. O teste rodou uma vez, como sessão da tarefa, e não faz parte do `just test`; os testes permanentes estão listados abaixo.

A classe é **definida explicitamente** em `conf/spark/spark-defaults.conf` (`spark.delta.logStore.s3a.impl=io.delta.storage.S3LogStore`). Deixado por conta própria, o Delta escolhe o log store pelas capacidades do cliente S3A, e quando não as detecta registra um aviso e recai no log store de driver único, que só é seguro para um driver. Com a classe explícita, um cliente que não faz a escrita condicional, ou um armazenamento que rejeita a requisição, faz o commit falhar; um armazenamento que ignora a condição só é pego pelo `tests/test_01_storage.py`.

### Por que a decisão 5 deixa de existir

O Delta 4.5.0 suporta o Spark 4.3, e o cliente dele do Unity Catalog é o 0.8.0, então o motivo para ficar um minor atrás não existe mais. As versões estão no `versions.env`; as restrições do novo par estão na [matriz de compatibilidade](../reference/compatibility.md).

### O que continua valendo

- As decisões 1, 3 e 4 não mudam.
- **A decisão 2 continua como regra operacional: o Spark Connect é o único escritor das tabelas compartilhadas.** Notebooks, pipelines, jobs do Airflow e a gravação de resultados do benchmark passam por ele. Os commits condicionais são a proteção caso um segundo driver Spark escreva mesmo assim, não uma licença para isso.
- O Spark Connect continua sendo um ponto único de falha com heap compartilhado (consequências acima).
- A regra da decisão 2 para o Trino e para qualquer engine sem escrita condicional, como descrito acima.

### Verificações por trás da mudança

- `tests/test_01_storage.py`: um `PUT` condicional e um `CompleteMultipartUpload` condicional numa chave existente recebem 412 e deixam o primeiro objeto intacto; 8 escritores disputam a mesma chave nova em 25 rodadas, com exatamente um vencedor por rodada. Roda em todo `just test`.
- `tests/test_03_delta.py`: verifica que um commit real foi escrito pelo log store condicional, e o `REORG TABLE ... APPLY (PURGE)` reescreve um arquivo que tem deletion vector.
- Tabelas criadas pela 4.2.1 e pela 4.4.1 (simples, particionada com update e delete, com deletion vectors, com 12 commits e checkpoints) foram lidas pelo Spark 4.3.0 e pelo Trino, navegadas no tempo até um commit da 4.4.1 e escritas pela 4.5.0 (insert, update, delete, `OPTIMIZE`); as duas engines continuaram lendo. As tabelas criadas pela 4.5.0 são lidas pelo Spark e pelo Trino, e um insert do Trino ficou visível para o Spark.
- Rollback: o Delta 4.4.1 leu todas as tabelas que a 4.5.0 escreveu ou criou e fez um insert em uma delas. As tabelas criadas pela 4.5.0 têm protocolo reader 1 e writer 2, ou reader 3 e writer 7 com `deletionVectors` quando os deletion vectors estão ligados. Depois de voltar para a 4.2.1 e a 4.4.1, não rode as duas versões juntas (pare todos os escritores antes, como acima).

## Implementação

- `images/spark/`: a imagem (jars do Delta, `hadoop-aws` igual ao Hadoop embutido e verificado no build, o cliente Hive, o CPython do ADR-011, usuário de runtime não-root).
- `conf/spark/spark-defaults.conf`: extensão e catálogo Delta, `spark.delta.logStore.s3a.impl`, alocação dinâmica, `spark.sql.session.localRelationSizeLimit`, limites de memória, rolagem do event log, `spark.authenticate`.
- `compose/spark.yaml`: master, workers, `spark-connect` e `spark-history`; `images/spark/entrypoint.sh` acrescenta o segredo do RPC na inicialização.
- `tests/test_01_storage.py`, `tests/test_03_delta.py`, `tests/test_90_large_data.py`: as verificações de escrita condicional, create, insert, update, time travel e `REORG` no Delta, a configuração do log store, e o teste de upload grande demais.
- As restrições de versão (Delta, Hadoop, AWS SDK, Python) estão na [matriz de compatibilidade](../reference/compatibility.md).

## Referências

- Visão geral do Spark Connect: <https://spark.apache.org/docs/latest/spark-connect-overview.html>
- Configuração de armazenamento do Delta Lake (log store S3): <https://docs.delta.io/latest/delta-storage.html>
- [Plano, seção 3 e tarefa 1.7](../roadmap/v2-plan.md)
- [Matriz de compatibilidade](../reference/compatibility.md)
- [Página do serviço: Spark](../services/spark.md)

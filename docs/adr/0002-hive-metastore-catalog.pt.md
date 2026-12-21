# ADR-002: Hive Metastore como catálogo

| | |
|---|---|
| Status | Aceito |
| Data | 2026-12-11 (a decisão sobre o transformador foi acrescentada em 2026-12-13, tarefa 1.7) |
| Tarefas | 1.4 (imagem), 1.6 (serviço), 1.7 (testes de catálogo e correção do transformador), 5.3 (prova de conceito do Unity Catalog) |

## Contexto

Spark, Trino (fase 2) e Superset (via Trino) precisam enxergar as mesmas tabelas. Isso exige um serviço de catálogo compartilhado, com protocolo estável. Dois fatos pesaram na escolha:

- O Trino open source removeu a integração com o Unity Catalog na versão 473, então um catálogo que só o Spark entende deixaria o Trino sem as tabelas Delta.
- O Hive Metastore (HMS) é o catálogo que os dois engines suportam para tabelas Delta, e não precisa de nada além do PostgreSQL, que a stack já executa.

## Decisão

1. **O Hive Metastore standalone é o catálogo das fases 1 a 4.** Ele roda como serviço próprio na rede `cluster`, guarda o schema no PostgreSQL (banco `metastore`, usuário próprio) e mantém os dados das tabelas no bucket `lakehouse` (`spark.sql.warehouse.dir`). A porta 9083 nunca é publicada.
2. **O Unity Catalog OSS é avaliado na fase 5** como prova de conceito isolada (profile `uc`), antes de poder virar o padrão.
3. **O Spark acessa o metastore por um cliente Hive 4 travado, atrás do shim 4.1.** O cliente Hive embutido do Spark (2.3.x) não lê tabelas de um metastore Hive 4: `get_table` falha com `Invalid method name: 'get_table'`, porque o servidor 4.x removeu as chamadas Thrift legadas. Por isso a imagem do Spark embute os jars do cliente Hive da imagem travada do metastore em `/opt/hive-metastore-client` e usa `spark.sql.hive.metastore.version 4.1` com `spark.sql.hive.metastore.jars path`. `jars=maven` é proibido pelas regras de reprodutibilidade e `builtin` não funciona.
4. **O catálogo REST do Iceberg da imagem oficial está desativado** e seus jars são removidos. O metastore fala apenas Thrift binário.
5. **O transformador de metadados do Hive 4 está desativado** (veja a próxima seção).

### O transformador de metadados desativado

O Hive 4 traz no metastore um transformador de metadados, o `MetastoreDefaultTransformer`. Ele reescreve as tabelas de clientes que não declaram as capacidades ACID do Hive. O Spark é um desses clientes. Com o transformador padrão, toda tabela gerenciada que o Spark cria é gravada como `EXTERNAL`, com `TRANSLATED_TO_EXTERNAL=TRUE` e `external.table.purge=TRUE`.

Isso quebra duas operações, medido em 2026-12-12:

| Operação | Efeito com o transformador padrão |
|---|---|
| `ALTER TABLE ... RENAME TO` | O metastore move o diretório e atualiza a própria localização, mas o Spark mantém o `path` antigo no serde ([SPARK-31751](https://issues.apache.org/jira/browse/SPARK-31751)). Uma tabela Parquet passa a ler vazia e uma tabela Delta falha com `DELTA_TABLE_NOT_FOUND` ou `DELTA_PATH_DOES_NOT_EXIST` |
| `TRUNCATE TABLE` | Recusado com `CANNOT_TRUNCATE_EXTERNAL_TABLE` |

A configuração `metastore.metadata.transformer.translated.to.external.follows.renames` não resolve: ela só decide se o metastore move o diretório, não o que o Spark grava em `path`.

A correção é `metastore.metadata.transformer.class` em `conf/hive/metastore-site.xml`. O handler do metastore aplica trim no nome da classe e **não cria transformador** quando o resultado é vazio. O valor é **um único espaço, de propósito**. Um `<value></value>` vazio não funciona: a chave é tratada como não definida e o metastore volta ao `MetastoreDefaultTransformer` (testado: a tabela continuou sendo traduzida; com um espaço, não). Um comentário no arquivo marca o espaço como essencial, para que ninguém o "limpe".

Com o transformador desligado, uma tabela gerenciada do Spark continua `MANAGED_TABLE`, como no Hive 2 e 3: o rename preserva os dados, o `TRUNCATE` funciona e o `DROP` de uma tabela gerenciada apaga seus dados. O metastore aceita essas tabelas porque as tabelas gerenciadas estritas e o create-as-ACID estão desligados na configuração atual.

As tabelas criadas **antes** da mudança (antes da tarefa 1.7) continuam como foram gravadas: `EXTERNAL`, traduzidas. Leitura, escrita e `DROP` (que ainda apaga os dados) funcionam como antes, o `TRUNCATE` continua recusado e o rename é recusado pelo metastore com `New location for this table ... already exists`; nada muda e os dados continuam legíveis. Para renomear ou converter uma delas, execute `CREATE TABLE ... AS SELECT` para uma tabela nova e apague a antiga. Veja [Limitações conhecidas](../reference/known-limitations.md#pre-1-7-tables).

### O que ainda não funciona: bancos com LOCATION explícito

Um banco criado com `LOCATION` explícito não ganha tabelas gerenciadas funcionais. É uma limitação do Hive 4.2, que nenhuma configuração resolve.

- Para uma tabela gerenciada de data source, o Spark grava apenas a propriedade `path` do serde, `<localização do banco>/<tabela>`, e deixa a localização da tabela para o metastore.
- O metastore calcula o caminho gerenciado a partir da localização *gerenciada* do banco e, na falta dela, usa `<warehouse>/<db>.db`. Nenhuma configuração do metastore faz as tabelas gerenciadas seguirem o `LOCATION` do banco, e o `CREATE DATABASE` do Spark não consegue definir uma localização gerenciada.
- Assim, o diretório que o metastore gerencia e o que o Spark escreve são diferentes. O `DROP TABLE` deixa os dados no lugar; o `ALTER TABLE ... RENAME` faz a tabela ler vazia; e um `DROP` seguido de `CREATE` com o mesmo nome **falha**, porque o diretório antigo `<localização do banco>/<tabela>/` ainda existe. O Delta recusa com `DELTA_CREATE_TABLE_WITH_NON_EMPTY_LOCATION` e o Parquet com `LOCATION_ALREADY_EXISTS`.

Três testes `xfail` estritos em `tests/test_04_catalog.py` fixam esse comportamento: *drop remove os dados*, *rename mantém os dados* e *recriar depois do drop*. Eles são estritos de propósito: se um metastore futuro corrigir o problema, a suíte falha e avisa que a limitação pode ser removida.

Soluções alternativas: criar os bancos **sem** `LOCATION` (usam o warehouse e tudo acima funciona), ou dar às tabelas um `LOCATION` explícito (elas são `EXTERNAL`: o `DROP` preserva os dados e o rename mantém a localização). A recuperação de um nome bloqueado é apagar `<localização do banco>/<tabela>/` com um cliente S3 usando a chave de workload; os passos exatos estão em [Limitações conhecidas](../reference/known-limitations.md#explicit-location). Os notebooks e pipelines das fases seguintes nunca criam bancos com `LOCATION` explícito.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Unity Catalog desde a fase 1 | O Trino não se integra mais a ele, então Trino e Superset perderiam as tabelas Delta. Fica como prova de conceito na fase 5 |
| Iceberg com Lakekeeper ou Polaris | Muda o formato de tabela de todo o lakehouse. Delta com HMS mantém o Trino totalmente funcional para leitura e escrita Delta |
| Cliente Hive embutido do Spark contra o servidor Hive 4 | Não funciona (`Invalid method name: 'get_table'`) |
| Manter o transformador padrão e evitar rename e truncate | Usuários esperam que rename e truncate funcionem em tabelas gerenciadas, e um rename que esvazia a tabela em silêncio é uma armadilha de visibilidade dos dados |

## Consequências

Positivas:

- Um catálogo para Spark e Trino, com protocolo padrão e backend PostgreSQL comum.
- Tabelas gerenciadas se comportam como no Hive 2 e 3: rename, truncate e drop funcionam em bancos sem `LOCATION`.
- O servlet REST do Iceberg não roda, então o metastore não expõe superfície HTTP.

Negativas:

- O shim 4.1 roda contra um servidor 4.2 e jars de cliente 4.2. Funciona (os smoke tests cobrem), mas é um valor travado que precisa acompanhar os grupos Spark e Hive, e o build da imagem do Spark o verifica.
- Bancos com `LOCATION` explícito mantêm a limitação acima. O usuário precisa conhecê-la.
- Tabelas criadas antes da tarefa 1.7 não podem ser renomeadas nem truncadas.
- Uma mudança de versão `HIVE_*` atualiza o schema do metastore de forma automática e irreversível no próximo `just up`, porque o entrypoint executa `schematool -initOrUpgradeSchema` a cada inicialização. Faça um `pg_dump` antes.
- A configuração do transformador depende de um detalhe de implementação (um único espaço). Uma mudança da chave ou do trim numa versão nova do Hive reativaria o transformador padrão sem aviso; os testes de rename, drop e truncate pegam isso.

## Implementação

- `conf/hive/metastore-site.xml`: a classe do transformador com um único espaço e as chaves que desligam o Iceberg (`metastore.catalog.servlet.port`, a factory do servlet, o otimizador do compactor e a lista de tarefas de housekeeping).
- `conf/hive/core-site.xml`: as configurações S3A.
- `images/hive/`: a imagem do metastore (usuário não-root, jars removidos, `schematool -initOrUpgradeSchema` a cada inicialização, healthcheck TCP na 9083).
- `compose/catalog.yaml`: o serviço `hive-metastore` na rede `cluster`, condicionado a `postgres-init` e `storage-init`.
- `conf/spark/spark-defaults.conf` e `images/spark/`: os jars do cliente Hive e o shim.
- `tests/test_04_catalog.py`: tabelas particionadas, ciclos de create, describe e drop, rename e truncate, e os três testes `xfail` estritos.
- `scripts/ci/check-hms-log.sh`: falha se o log do metastore tiver classe ausente depois da suíte.
- As versões, o cliente Hive 4 e as condições rígidas H1 a H7 estão na [matriz de compatibilidade](../reference/compatibility.md).

## Referências

- Referência de configuração do Hive: <https://hive.apache.org/> e a classe `MetastoreConf` da versão travada.
- Documentação do Spark sobre tabelas Hive e as versões de metastore suportadas: <https://spark.apache.org/docs/latest/sql-data-sources-hive-tables.html>
- SPARK-31751: <https://issues.apache.org/jira/browse/SPARK-31751>
- [Plano, seção 3 e tarefas 1.4, 1.6, 1.7](../roadmap/v2-plan.md)
- [Matriz de compatibilidade](../reference/compatibility.md)
- [Página do serviço: Hive Metastore](../services/hive.md)

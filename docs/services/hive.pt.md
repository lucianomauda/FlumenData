# Hive Metastore

O Hive Metastore (HMS) é o catálogo de tabelas do lakehouse: guarda os bancos, tabelas, colunas, partições e locations que o Spark SQL mostra em `SHOW DATABASES` e `SHOW TABLES`. Os dados em si ficam no RustFS. A escolha do HMS está explicada no [ADR-002](../adr/0002-hive-metastore-catalog.md); as versões estão na [página de compatibilidade](../reference/compatibility.md).

## Como ele roda

| Aspecto | Valor |
|---|---|
| Imagem | `flumendata.local/hive:<HIVE_VERSION>`, construída pelo `just build` a partir de `images/hive` (`pull_policy: never`); roda como o usuário não-root `hive` |
| Porta | 9083 (Thrift), **nunca publicada** no host |
| Rede | Só `cluster`: um container cliente não tem rota até ele, e o nome nem resolve a partir da rede de clientes |
| Banco | O banco e o role `metastore` no PostgreSQL, criados pelo `postgres-init` |
| Acesso ao storage | A chave S3 de workload (`S3_ACCESS_KEY`, `S3_SECRET_KEY`), nunca as chaves root |
| Healthcheck | Conexão TCP na 9083, que só abre depois que a etapa do schema terminou e o servidor subiu |
| Memória | Limite de 1 GiB, heap de 512 MB (`HADOOP_HEAPSIZE`) |

Só as engines de consulta falam com ele: o Spark e, com o profile `sql` ou `bi` no ar, o Trino (pelos catálogos `delta` e `hive`, veja [Trino](trino.md#catalogs)); os dois estão na rede `cluster` para isso. Para ver o que ele guarda, consulte o banco dele: `just psql -d metastore -c 'SELECT "NAME", "DB_LOCATION_URI" FROM "DBS"'`.

## Como o Spark se conecta

O cliente Hive embutido no Spark é antigo demais para este metastore (falha com `Invalid method name: 'get_table'`). Por isso a imagem do Spark leva os jars do Hive da imagem Hive travada em `/opt/hive-metastore-client` e os aciona pelo shim de cliente Hive mais novo que o Spark suporta (`SPARK_HIVE_METASTORE_SHIM` no `versions.env`). A configuração é `spark.sql.hive.metastore.jars=path`; os jars nunca são baixados em tempo de execução. O driver é o único processo do Spark que chama o metastore.

## Schema e inicialização

A cada start, o entrypoint da imagem roda `schematool -initOrUpgradeSchema` antes de subir o servidor. Num banco `metastore` vazio ele cria o schema; num schema mais antigo, faz o upgrade; na versão atual não faz nada, então reiniciar nunca recria o schema nem mexe nas suas tabelas. Mais nada cria tabelas: a criação automática do DataNucleus está desligada e a verificação de schema está ligada, então o metastore se recusa a iniciar com schema ausente ou de outra versão. É esse mesmo entrypoint que faz um dump restaurado da 1.x ser atualizado em vez de reinicializado (veja [Atualizando da 1.x](../getting-started/upgrade-from-1x.md)).

Bancos novos e tabelas gerenciadas ficam sob o warehouse, `s3a://lakehouse/warehouse` (um banco `sales` ganha `warehouse/sales.db`).

## O transformador de metadados está desligado

O Hive 4 traz um transformador de metadados que, por padrão, reescreve toda tabela gerenciada criada por um cliente sem as capacidades ACID do Hive, que é o caso do Spark, como tabela `EXTERNAL` com `external.table.purge=TRUE`. O Spark então mantém o caminho antigo depois de um `ALTER TABLE ... RENAME` e a tabela aparece vazia (ou, no Delta, dá erro), e o `TRUNCATE` é recusado. O FlumenData desliga o transformador em `conf/hive/metastore-site.xml`, de modo que uma tabela gerenciada do Spark continua gerenciada, como nas versões anteriores do Hive, e rename, drop e truncate funcionam. A justificativa e as alternativas estão no [ADR-002](../adr/0002-hive-metastore-catalog.md).

!!! warning "O valor é um único espaço, de propósito"
    `metastore.metadata.transformer.class` está definido como um caractere de espaço. O metastore o reduz à string vazia e não cria transformador. Não o "limpe" para um `<value></value>` vazio: um valor vazio cai no transformador padrão, e os problemas acima voltam.

Uma limitação continua: bancos criados com `LOCATION` explícito ainda não conseguem renomear nem descartar direito as suas tabelas gerenciadas. Ela vem da forma como o Hive 4 escolhe o diretório de uma tabela gerenciada, e tem alternativas e um procedimento de recuperação em [Limitações conhecidas](../reference/known-limitations.md#explicit-location). Tabelas criadas antes de o transformador ser desligado também se recusam a ser renomeadas ([detalhes](../reference/known-limitations.md#pre-1-7-tables)).

## Configuração e reinício

O `conf/hive/` (`metastore-site.xml`, `core-site.xml`) é montado somente leitura sobre a cópia embutida na imagem, então uma edição vale no reinício:

```bash
docker compose restart hive-metastore
```

As senhas nunca aparecem em arquivo: o XML lê `${env.NOME}` do ambiente do container, e o serviço recebe só o `METASTORE_DB_PASSWORD` e a chave S3 de workload. O entrypoint lê ainda `METASTORE_DB_HOST`, `METASTORE_DB_PORT`, `METASTORE_DB_NAME` e `METASTORE_DB_USER` (padrões `postgres`, `5432`, `metastore`, `metastore`). O `MALLOC_ARENA_MAX=2` está definido em toda função JVM: o padrão do glibc, de oito arenas de malloc por core, deixava a memória nativa dessas JVMs crescer a cada execução em hosts com muitas CPUs, e duas arenas a mantêm estável.

A imagem remove os jars do Hadoop e do Iceberg de que o metastore não precisa, e os servlets de catálogo e de propriedades do Iceberg estão desligados. O serviço roda com `cap_drop: ALL`, `no-new-privileges` e sistema de arquivos raiz somente leitura.

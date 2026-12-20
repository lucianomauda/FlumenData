# Início Rápido

Este passo a passo abre uma sessão Spark Connect na stack em execução, cria uma tabela Delta, altera-a, lê uma versão antiga dela e passa pelas interfaces do Spark. O cliente aqui é um shell Python. Se você prefere um notebook, os mesmos comandos rodam no [JupyterLab](../services/jupyterlab.md) (o primeiro [notebook de exemplo](../guides/example-notebooks.md#notebook-01) começa do mesmo jeito) ou no [VS Code](../guides/vscode.md).

Antes de começar, a stack precisa estar no ar e saudável (veja a [Instalação](installation.md)):

```bash
just health
```

## Abra uma sessão Spark Connect

O Spark Connect é a porta de entrada única do cluster: todo cliente envia as consultas para a porta 15002, e um driver compartilhado as executa. Use um dos clientes abaixo; todos chegam ao mesmo servidor.

### A partir de um container cliente

O cliente recomendado é um container descartável, construído a partir da mesma imagem travada que roda os smoke tests (`images/tests`): o Python e o `pyspark-client` dela vêm de um lockfile, coincidem com as versões do servidor e ficam fora do driver compartilhado. Ele fica na rede de clientes, como qualquer outro cliente, e o `SPARK_REMOTE` já aponta para o Spark Connect. Construa a imagem uma vez (este passo precisa de rede, e o `just test` também a constrói) e abra um shell Python em um container novo, que é removido quando você sai:

```bash
just build tests
docker compose --profile test run --rm --no-deps tests python
```

Rode exatamente como escrito: flags extras no `run` quebram as condições sob as quais os achados do scan da imagem são aceitos, e o `check-pins.sh` não as enxerga.

O shell não define uma sessão. Crie-a com o endereço que o container já tem em `SPARK_REMOTE`:

```python
import os
from pyspark.sql import SparkSession

spark = SparkSession.builder.remote(os.environ["SPARK_REMOTE"]).getOrCreate()
```

Saia do shell com `exit()`. Funciona igual no WSL2, no Linux bare-metal e por SSH em um servidor.

### A partir do container do Spark

A imagem do Spark traz o PySpark com o Python que os executors usam, então nada mais é necessário e as versões sempre coincidem:

```bash
docker compose exec spark-connect /opt/spark/bin/pyspark --remote sc://localhost:15002
```

O shell já define uma sessão Spark Connect chamada `spark`. Saia com `exit()`.

!!! warning "Este shell roda dentro da memória do driver compartilhado"
    O shell abre no container `spark-connect`, então tudo o que ele guarda conta no limite de memória do único driver que todos os clientes compartilham. Um `collect()` ou `toPandas()` grande ali pode fazer o driver ser morto, o que encerra todas as sessões. Mantenha os resultados pequenos e feche o shell antes do `just test`.

### A partir do seu computador

Um cliente em outro computador alcança o Spark Connect pelo gateway (`sc://<host>:8443/;use_ssl=true;token=<SPARK_CONNECT_GATEWAY_TOKEN>`) ou por um túnel até a porta 15002 (veja [Acesso remoto](remote-access.md#gateway)) e precisa das mesmas versões do servidor: `pyspark-client` igual a `SPARK_VERSION`, a mesma versão minor do Python que `PYTHON_VERSION` se você executar UDFs Python ([ADR-011](../adr/0011-python-313.md)) e `pandas<3`. O conjunto que o projeto testa está travado, com hashes, em `images/tests/uv.lock`; instale a partir desse lockfile ou use o container cliente acima. Não há aqui um comando de instalação sem lockfile, de propósito.

!!! note "A primeira consulta espera pelos executors"
    O Spark Connect sobe executors sob demanda (alocação dinâmica com `minExecutors=0`) e os libera depois de 60 segundos sem trabalho. Por isso, a primeira consulta depois de um período parado espera alguns segundos por um executor; as seguintes não.

## Crie uma tabela Delta

Rode estas instruções na sessão. O banco não tem `LOCATION` explícito de propósito: as tabelas dele vão para o warehouse padrão, `s3a://lakehouse/warehouse/`. Bancos com `LOCATION` explícito têm uma limitação descrita em [Limitações conhecidas](../reference/known-limitations.md#explicit-location).

```python
spark.sql("CREATE DATABASE IF NOT EXISTS demo")
spark.sql("CREATE TABLE demo.people (id INT, name STRING) USING delta")
spark.sql("INSERT INTO demo.people VALUES (1, 'Ana'), (2, 'Bruno')")
spark.sql("UPDATE demo.people SET name = 'Bruna' WHERE id = 2")
spark.sql("SELECT * FROM demo.people ORDER BY id").show()
```

Cada instrução é um commit do Delta. Veja o histórico e leia a tabela como ela estava depois do `INSERT`, antes do `UPDATE`:

```python
spark.sql("DESCRIBE HISTORY demo.people").select("version", "operation").show()
spark.sql("SELECT * FROM demo.people VERSION AS OF 1 ORDER BY id").show()
spark.sql("SHOW DATABASES").show()
```

O `SHOW DATABASES` lista `default` e `demo`. Os arquivos da tabela estão no bucket `lakehouse`, em `warehouse/demo.db/people/`; abra o console do RustFS em `http://localhost:9001` (usuário e senha no `.env`: `RUSTFS_ROOT_USER` e `RUSTFS_ROOT_PASSWORD`) para ver os arquivos Parquet e o diretório `_delta_log`.

## Veja as interfaces do Spark

- **UI do master**, `http://localhost:8080`: os workers registrados e a aplicação em execução, `FlumenData Spark Connect`. Os executors aparecem enquanto uma consulta roda e são liberados depois de um minuto ociosos.
- **History Server**, `http://localhost:18080`: aplicações encerradas e seus stages. O driver do Spark Connect nunca termina, então o log de eventos dele é publicado em arquivos rotacionados de 10 MB: a aplicação só aparece no History Server depois dos primeiros 10 MB de eventos, o que leva algumas consultas intensas, e não no começo da sessão.

Quando a stack roda em outra máquina, as duas interfaces precisam do gateway (`/spark/` e `/history/`) ou de um túnel SSH; veja [Acesso remoto](remote-access.md).

## Dados maiores

Um DataFrame montado no cliente, como `spark.createDataFrame(...)` a partir de um DataFrame pandas ou uma lista longa de `VALUES`, é enviado ao driver compartilhado do Spark Connect e mantido na memória dele. O servidor rejeita esse tipo de dado local acima de 64 MiB com `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED`. O que for maior deve estar no S3 como Parquet ou Delta: grave os arquivos no bucket `lakehouse` (o console do RustFS aceita upload) e leia-os pelo Spark, ou gere os dados no próprio cluster:

```python
spark.range(5_000_000).selectExpr("id", "id % 10 AS bucket").write.format("delta").saveAsTable("demo.numbers")
spark.sql("SELECT bucket, count(*) AS n FROM demo.numbers GROUP BY bucket ORDER BY bucket").show()
```

As [Limitações conhecidas](../reference/known-limitations.md#local-data) explicam o limite, por que ele existe e o que acontece quando um cliente o aumenta.

## Limpeza

Se você vai seguir para o [Trino](../services/trino.md) ou o [Superset](../services/superset.md), faça isto depois: os exemplos deles leem `demo.people`.

```python
spark.sql("DROP TABLE demo.numbers")
spark.sql("DROP TABLE demo.people")
spark.sql("DROP DATABASE demo")
```

## Próximos passos

- [Arquitetura](architecture.md): o que roda onde e por quê.
- [Apache Spark](../services/spark.md): portas, memória, alocação dinâmica e configuração.
- [JupyterLab](../services/jupyterlab.md) e os [notebooks de exemplo](../guides/example-notebooks.md): as mesmas tabelas em um notebook.
- [Trino](../services/trino.md): consulte as mesmas tabelas com SQL (`just up sql`).
- [Superset](../services/superset.md): gráficos e dashboards sobre o lakehouse (`just up bi`).
- [Comandos](../configuration/commands.md): todas as receitas `just`, incluindo `just test`.

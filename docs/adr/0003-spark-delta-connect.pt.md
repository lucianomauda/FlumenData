# ADR-003: Spark, Delta Lake e Spark Connect

| | |
|---|---|
| Status | Aceito |
| Data | 2026-12-11 |
| Tarefas | 1.5 (imagem), 1.6 (cluster), 1.7 (smoke tests, proteção de dados locais), 2.1 (notebooks) |

## Contexto

A stack precisa oferecer um fluxo de trabalho parecido com o do Databricks: notebooks, pipelines, SQL e jobs de benchmark falando com um único cluster Spark e compartilhando tabelas Delta. Três restrições moldam o desenho:

- **Muitos clientes, um cluster.** Notebooks, jobs do Airflow e o harness de benchmark não devem trazer cada um uma distribuição Spark e uma JVM.
- **O Delta no S3 só serializa commits dentro de uma JVM de driver.** O log store S3 do Delta não tem coordenação entre processos. Dois drivers Spark que escrevem a mesma tabela ao mesmo tempo podem perder um commit.
- **O cluster é pequeno.** Um driver compartilhado tem heap fixo. Um cliente que carrega dados demais nele afeta todas as sessões.

## Decisão

1. **Spark com Delta Lake, clientes via Spark Connect.** Os clientes usam o pacote leve `pyspark-client` e falam com `sc://spark-connect:15002`. O cluster Spark é um master standalone com workers; o servidor Spark Connect é o driver das sessões e roda com alocação dinâmica (shuffle tracking, `minExecutors=0`), de modo que executors ociosos são liberados e a primeira consulta espera os novos.
2. **As tabelas Delta compartilhadas têm um único escritor: o servidor Spark Connect.** Notebooks, pipelines, jobs do Airflow e a gravação de resultados do benchmark passam pelo Spark Connect. Qualquer outro escritor (um segundo driver Spark, o Trino, um engine de benchmark) só pode escrever numa tabela compartilhada quando nada mais a escreve ao mesmo tempo.
3. **O servidor recusa uploads acima de 64 MiB.** `spark.sql.session.localRelationSizeLimit` faz o servidor rejeitar uma relação local (`createDataFrame` a partir de pandas ou de uma lista, `VALUES` com dados do cliente) maior que 64 MiB com `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED`, antes de carregar qualquer coisa.
4. **Clientes Python usam SQL para o Delta.** O Delta Connect (a API Python `DeltaTable` sobre Spark Connect) não é adotado. `MERGE INTO`, `DESCRIBE HISTORY`, `RESTORE`, `OPTIMIZE`, `VACUUM` e `VERSION AS OF` são SQL. O motivo é a resolução de dependências: o `delta-spark` do PyPI exige a distribuição `pyspark` completa, que instala o mesmo pacote de import do `pyspark-client`, então os dois não podem ser travados juntos. A API `DeltaTable` está no backlog.
5. **O Spark fica um minor atrás do mais novo.** O minor mais novo do Spark já foi lançado, mas o Delta ainda não tem versão estável para ele (só release candidate) e o conector do Unity Catalog depende dessa versão do Delta. A migração está no backlog.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Cada cliente com sua própria sessão Spark (`pyspark` clássico) | Vários drivers escrevem as mesmas tabelas, o que o log store S3 do Delta não serializa, e cada cliente precisaria de JVM e dos jars do cluster |
| Spark um minor à frente | Nenhuma versão estável do Delta o suporta ainda |
| Delta Connect agora | Conflito de dependências entre `delta-spark` e `pyspark-client`; o SQL cobre as operações de que a stack precisa |
| Aumentar o limite de upload ou o heap do driver | O heap é compartilhado por todas as sessões, então a proteção vale para todas. Um heap maior no driver, que permitiria um limite maior, fica no backlog até haver memória |

## Consequências

Positivas:

- Uma única JVM serializa todos os commits Delta das tabelas compartilhadas, sem perda por drivers concorrentes.
- Os clientes são pequenos: `pyspark-client` mais o Python do próprio cliente.
- A alocação dinâmica devolve a memória dos workers quando ninguém consulta.

Negativas:

- **O Spark Connect é um ponto único de falha.** Um erro de falta de memória no driver reinicia o container (`ExitOnOutOfMemoryError`), e todas as sessões passam a receber `SESSION_NOT_FOUND`.
- **A primeira consulta depois de um período ocioso é mais lenta**, porque os executors sobem sob demanda. O History Server só mostra a aplicação do Connect depois do primeiro roll de 10 MB do event log.
- **Dados locais são limitados.** Um upload custa cerca de oito vezes o seu tamanho em heap do driver enquanto é carregado: 96 MB funcionaram num driver recém-iniciado e derrubaram um que já tinha rodado a suíte de testes. Milhões de linhas estreitas ainda podem esgotar o heap abaixo de 64 MiB. Um cliente pode aumentar o limite na própria sessão, então a proteção evita acidentes e não é uma fronteira de segurança. Dados maiores passam por S3 e Parquet. Veja [Limitações conhecidas](../reference/known-limitations.md#local-data).
- **Reinicie o `spark-connect` depois de reiniciar o `spark-master`.** O driver do Spark Connect é uma aplicação de longa duração do master; veja a [página do serviço Spark](../services/spark.md).
- UDFs Python exigem o mesmo minor de Python no cliente e no servidor (ADR-011).
- Escritores além do Spark Connect pedem cuidado: a regra acima é uma regra operacional, não um bloqueio técnico.

## Implementação

- `images/spark/`: a imagem (jars do Delta, `hadoop-aws` igual ao Hadoop embutido e verificado no build, o cliente Hive, o CPython do ADR-011, usuário de runtime não-root).
- `conf/spark/spark-defaults.conf`: extensão e catálogo Delta, alocação dinâmica, `spark.sql.session.localRelationSizeLimit`, limites de memória, rolagem do event log, `spark.authenticate`.
- `compose/spark.yaml`: master, workers, `spark-connect` e `spark-history`; `images/spark/entrypoint.sh` acrescenta o segredo do RPC na inicialização.
- `tests/test_03_delta.py`, `tests/test_90_large_data.py`: create, insert, update e time travel no Delta, e o teste de upload grande demais.
- As restrições de versão (Delta, Hadoop, AWS SDK, Python) estão na [matriz de compatibilidade](../reference/compatibility.md), inclusive o porquê de o minor mais novo do Spark ainda não ser usado.

## Referências

- Visão geral do Spark Connect: <https://spark.apache.org/docs/latest/spark-connect-overview.html>
- Configuração de armazenamento do Delta Lake (log store S3): <https://docs.delta.io/latest/delta-storage.html>
- [Plano, seção 3 e tarefa 1.7](../roadmap/v2-plan.md)
- [Matriz de compatibilidade](../reference/compatibility.md)
- [Página do serviço: Spark](../services/spark.md)

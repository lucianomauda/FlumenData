# Registros de Decisões de Arquitetura

Um Architecture Decision Record (ADR) é um documento curto que registra uma decisão que moldou o FlumenData 2.0: o contexto que obrigou a escolher, o que foi decidido, quais alternativas foram descartadas e quanto a decisão custa. ADRs não são guias de uso. Eles explicam *por que* o repositório é como é, para que uma mudança futura parta das razões em vez de tentar adivinhá-las.

Todo ADR segue o mesmo formato: uma tabela com o status, a data e as tarefas do plano que o implementam, seguida das seções Contexto, Decisão, Alternativas consideradas, Consequências (positivas e negativas), Implementação (onde a decisão vive no repositório) e Referências (fontes primárias).

Um ADR não é reescrito quando a stack muda. Uma nova decisão que substitui uma antiga ganha seu próprio ADR, e o antigo é marcado como substituído. Quando só algumas decisões de um ADR mudam e o resto continua valendo, como no ADR-003, o ADR mantém o texto original e ganha uma seção de emenda datada. A tabela-resumo das decisões está na seção 3 do [plano 2.0](../roadmap/v2-plan.md); os arquivos abaixo são os textos completos. Os ADRs das fases 0 e 1 são escritos na tarefa 1.9. Os demais são escritos junto com a tarefa que os implementa, exceto o ADR-004, que foi escrito na tarefa 3.3, depois da tarefa que o implementou.

## Todas as decisões

| ADR | Decisão | Status |
|---|---|---|
| [ADR-001](0001-rustfs-object-storage.md) | RustFS substitui o MinIO como armazenamento compatível com S3 | Aceito |
| [ADR-002](0002-hive-metastore-catalog.md) | O Hive Metastore é o catálogo nas fases 1 a 4; o Unity Catalog é uma prova de conceito na fase 5 | Aceito |
| [ADR-003](0003-spark-delta-connect.md) | Spark e Delta Lake com Spark Connect como porta de entrada; desde 2026-12-15 Spark 4.3.0 e Delta 4.5.0 com commits por escrita condicional | Aceito, emendado em 2026-12-15 (decisão 5 substituída; decisão 2 mantida, com outro motivo; o Trino pode escrever numa tabela que o Spark também escreve, depois de um teste de corrida) |
| [ADR-004](0004-airflow-orchestration.md) | Apache Airflow para orquestração: o LocalExecutor, o login FAB, um container com um pequeno supervisor e um único limite de memória, e um proxy de socket como único caminho até o Docker | Aceito, implementado nas tarefas 3.1 e 3.2 |
| [ADR-005](0005-compose-include-profiles.md) | Um único `compose.yaml` com `include` e profiles, `just` como linha de comando | Aceito |
| [ADR-006](0006-reproducibility.md) | Reprodutibilidade: um arquivo de versões, digests, checksums, lockfiles | Aceito |
| [ADR-007](0007-spark-workers.md) | Dois workers Spark de 4 GB, o segundo atrás do profile `scale` | Aceito |
| [ADR-008](0008-remote-access.md) | Acesso remoto: quatro variáveis de endereço e um gateway autenticado | Aceito — endereços de bind implementados na tarefa 1.1; o gateway implementado na tarefa 5.1 |
| [ADR-009](0009-engine-benchmark.md) | Benchmark de engines: consultas derivadas do TPC-H, um orçamento de CPU e memória para todas as engines, os mesmos arquivos Parquet do RustFS | Aceito, implementado nas tarefas 4.0 a 4.5 ([plano](../roadmap/v2-plan.md)) |
| [ADR-010](0010-docs-mkdocs-i18n.md) | Documentação com MkDocs Material e i18n estático | Aceito |
| [ADR-011](0011-python-313.md) | Python 3.13 em todo lugar onde o PySpark roda | Aceito |
| [ADR-012](0012-unity-catalog.md) | Prova de conceito do Unity Catalog OSS 0.8 (profile `uc`): o que funciona, o que não funciona e o go/no-go | Aceito (2026-12-20, o dono do projeto confirmou o no-go), implementado na tarefa 5.3 |

# FlumenData

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/images/flumendata-on-dark.svg">
    <img src="docs/assets/images/flumendata-on-light.svg" alt="FlumenData" width="360">
  </picture>
</p>

<p align="center"><strong>Um homelab de lakehouse no estilo Databricks: Spark, Delta Lake, catálogo Hive Metastore e armazenamento compatível com S3 sobre Docker Compose</strong></p>

<p align="center">
  <a href="https://lucianomauda.github.io/FlumenData/pt/">Documentação</a> ·
  <a href="docs/getting-started/host-setup.pt.md">Preparação do host</a> ·
  <a href="docs/getting-started/installation.pt.md">Instalação</a> ·
  <a href="./README.md">English</a>
</p>

## O que é o FlumenData?

O FlumenData roda os blocos de uma plataforma de dados gerenciada em uma máquina sob o seu controle: Spark com Delta Lake, um catálogo, armazenamento de objetos compatível com S3, notebooks, SQL, BI e orquestração e um laboratório de benchmark de engines. Tudo é travado em versão (imagens por digest, JARs por checksum, Python por lockfile) e roda sem alterações no WSL2, no Linux bare-metal e em um servidor Linux headless na sua rede local.

## Status

**O FlumenData 2.0 está em andamento** na branch `v2`. A fase 1, o núcleo reprodutível, entrega RustFS, PostgreSQL, Hive Metastore, Spark 4.3.0 com Delta Lake 4.5.0 (master, workers, Spark Connect, History Server), smoke tests e CI. A fase 2 acrescenta JupyterLab com notebooks de exemplo (também usável pelo VS Code), Spark Declarative Pipelines, Trino (`just up sql`) e Superset (`just up bi`). A fase 3 acrescenta o Airflow (`just up orchestration`) com quatro DAGs de exemplo: um job PySpark, o pipeline medallion, a manutenção do Delta e um gatilho de benchmark. A fase 4 acrescenta o laboratório de engines, que roda as mesmas 22 consultas derivadas do TPC-H em nove engines com um só orçamento de CPU e memória (`just bench`; veja a [metodologia](docs/benchmark/methodology.pt.md)), com um notebook e um dashboard do Superset para os resultados. A fase 5 acrescenta o gateway Caddy (`just gateway-on`), que serve a stack na rede local por TLS com login em toda rota ([Acesso remoto](docs/getting-started/remote-access.pt.md)); veja o [plano](docs/roadmap/v2-plan.pt.md). Vindo da 1.x? Leia [Atualizando da 1.x](docs/getting-started/upgrade-from-1x.pt.md).

## Arquitetura

Como os serviços se conectam entre si, hoje e quando a 2.0 estiver completa.

### Situação atual

```mermaid
graph TB
    GATEWAY["Gateway Caddy<br/>TLS, login · profile gateway"]

    subgraph tools["Notebooks, pipelines, BI e orquestração"]
        PIPE["Declarative Pipelines<br/>just pipeline-run"]
        JUPYTER["JupyterLab<br/>notebooks"]
        SUPERSET["Superset<br/>dashboards · profile bi"]
        AIRFLOW["Airflow<br/>jobs agendados · profile orchestration"]
        PROXY["Proxy do socket do Docker<br/>profile orchestration"]
    end

    subgraph engines["Engines"]
        subgraph spark["Spark"]
            CONNECT["Spark Connect<br/>ponto de entrada e driver"]
            MASTER["Spark master"]
            WORKERS["Spark workers<br/>1, ou 2 com o profile scale"]
            HISTORY["History Server"]
        end
        TRINO["Trino<br/>profiles sql e bi"]
        LAB["Runner do laboratório<br/>9 engines · profile bench"]
    end

    subgraph foundation["Catálogo e armazenamento"]
        HIVE["Hive Metastore<br/>catálogo"]
        RUSTFS[("RustFS · S3<br/>tabelas Delta, logs de eventos")]
        POSTGRES[("PostgreSQL<br/>metadados")]
    end

    GATEWAY --> JUPYTER
    GATEWAY --> SUPERSET
    GATEWAY --> AIRFLOW
    GATEWAY --> MASTER
    GATEWAY --> CONNECT
    GATEWAY --> TRINO
    GATEWAY --> RUSTFS
    PIPE -->|Spark Connect| CONNECT
    JUPYTER -->|Spark Connect| CONNECT
    JUPYTER -->|S3| RUSTFS
    SUPERSET -->|SQL, somente leitura| TRINO
    SUPERSET --> POSTGRES
    AIRFLOW -->|Spark Connect| CONNECT
    AIRFLOW --> POSTGRES
    AIRFLOW -->|API do Docker, 4 chamadas| PROXY
    PROXY -->|inicia, para| LAB
    LAB -->|S3, somente leitura| RUSTFS
    LAB -->|compara| CONNECT
    LAB -->|compara| TRINO
    CONNECT -->|pede executores| MASTER
    MASTER --> WORKERS
    CONNECT <-->|tarefas, resultados| WORKERS
    CONNECT -->|tabelas| HIVE
    CONNECT -->|S3| RUSTFS
    WORKERS -->|S3| RUSTFS
    HISTORY -->|S3| RUSTFS
    TRINO -->|tabelas| HIVE
    TRINO -->|S3| RUSTFS
    HIVE -->|S3| RUSTFS
    HIVE --> POSTGRES
    WORKERS ~~~ HIVE
    MASTER ~~~ HISTORY

    classDef core fill:#00D2C440,stroke:#008497,stroke-width:2px
    classDef optional fill:#0066FF33,stroke:#0066FF,stroke-width:2px
    classDef store fill:#9CA3AF66,stroke:#6B7280,stroke-width:2px
    classDef layer fill:#9CA3AF14,stroke:#9CA3AF
    classDef group fill:#00D2C414,stroke:#008497
    class JUPYTER,CONNECT,MASTER,WORKERS,HISTORY,HIVE core
    class PIPE,SUPERSET,AIRFLOW,PROXY,TRINO,LAB optional
    class POSTGRES,RUSTFS store
    class GATEWAY optional
    class tools,engines,foundation layer
    class spark group
```

Os serviços em verde-azulado são o núcleo e os cinza guardam os dados; o `just up` sempre sobe os dois grupos. Os azuis são opcionais. A seta vai do serviço que faz o pedido para o que o atende; o Spark Connect e os workers conversam nos dois sentidos. As redes, as portas e a ordem de inicialização estão na página de [Arquitetura](docs/getting-started/architecture.pt.md).

### Proposta: a 2.0 completa

```mermaid
graph TB
    USERS["Navegador na rede local"]
    GATEWAY["Gateway Caddy<br/>login, TLS, roteamento"]

    subgraph tools["Notebooks, pipelines, BI e orquestração"]
        PIPE["Declarative Pipelines"]
        JUPYTER["JupyterLab"]
        AIRFLOW["Airflow<br/>jobs agendados"]
        SUPERSET["Superset"]
    end

    subgraph engines["Engines"]
        SPARK["Spark<br/>Connect, master, workers,<br/>History Server"]
        BENCH["Laboratório de engines<br/>nove engines, um orçamento"]
        TRINO["Trino"]
    end

    subgraph foundation["Catálogo e armazenamento"]
        UNITY["Unity Catalog<br/>prova de conceito<br/>fase 5"]
        HIVE["Hive Metastore"]
        RUSTFS[("RustFS · S3")]
        POSTGRES[("PostgreSQL")]
    end

    USERS --> GATEWAY
    GATEWAY --> JUPYTER
    GATEWAY --> AIRFLOW
    GATEWAY --> SUPERSET
    PIPE --> SPARK
    JUPYTER --> SPARK
    JUPYTER --> RUSTFS
    AIRFLOW -->|Spark Connect| SPARK
    AIRFLOW -->|socket proxy| BENCH
    SUPERSET --> TRINO
    BENCH -->|compara| SPARK
    BENCH -->|compara| TRINO
    SPARK -.-> UNITY
    SPARK --> HIVE
    TRINO --> HIVE
    SPARK --> RUSTFS
    BENCH --> RUSTFS
    TRINO --> RUSTFS
    HIVE --> RUSTFS
    HIVE --> POSTGRES
    AIRFLOW --> POSTGRES
    SUPERSET --> POSTGRES

    classDef core fill:#00D2C440,stroke:#008497,stroke-width:2px
    classDef optional fill:#0066FF33,stroke:#0066FF,stroke-width:2px
    classDef store fill:#9CA3AF66,stroke:#6B7280,stroke-width:2px
    classDef planned fill:#7B2CBF40,stroke:#A467ED,stroke-width:2px,stroke-dasharray:5 3
    classDef layer fill:#9CA3AF14,stroke:#9CA3AF
    class JUPYTER,SPARK,HIVE core
    class PIPE,SUPERSET,AIRFLOW,TRINO,BENCH optional
    class POSTGRES,RUSTFS store
    class GATEWAY optional
    class UNITY planned
    class tools,engines,foundation,USERS layer
```

As cores são as do diagrama da situação atual. A caixa roxa com borda tracejada é o Unity Catalog. O gateway (`just gateway-on`) também fica na frente das UIs do Spark, do Spark Connect, do Trino e do RustFS. A prova de conceito do Unity Catalog está concluída: a recomendação é no-go como catálogo padrão, então o Hive Metastore continua sendo o catálogo e o Unity Catalog fica como um profile experimental opcional, o `uc` ([Unity Catalog](docs/services/unity-catalog.pt.md), [ADR-012](docs/adr/0012-unity-catalog.pt.md)).

## Requisitos

- Um host Linux: WSL2, Linux bare-metal ou servidor headless (Ubuntu 24.04 ou 26.04, Debian 12 ou 13).
- 16 GB de RAM para o conjunto de profiles padrão, e 30 GB de disco livre.
- Docker Engine, Compose, Buildx e `just`: o [`scripts/bootstrap-host.sh`](docs/getting-started/host-setup.pt.md) os instala nas versões travadas.

## Início rápido

```bash
git clone --branch v2 https://github.com/lucianomauda/FlumenData.git
cd FlumenData
just init   # .env com segredos aleatórios e o diretório de dados
just up     # constrói as imagens, sobe a stack e espera até ficar saudável
just test   # smoke tests contra a stack em execução
```

Depois siga o [Início Rápido](docs/getting-started/quickstart.pt.md) para criar a sua primeira tabela Delta.

## Documentação

A documentação da 2.0 está publicada em <https://lucianomauda.github.io/FlumenData/pt/>, em português e inglês. As principais páginas, que também podem ser lidas aqui no repositório:

- [Preparação do host](docs/getting-started/host-setup.pt.md)
- [Instalação](docs/getting-started/installation.pt.md)
- [Início Rápido](docs/getting-started/quickstart.pt.md)
- [Arquitetura](docs/getting-started/architecture.pt.md)
- [Acesso remoto](docs/getting-started/remote-access.pt.md)
- [JupyterLab](docs/services/jupyterlab.pt.md), [Trino](docs/services/trino.pt.md), [Superset](docs/services/superset.pt.md) e [Airflow](docs/services/airflow.pt.md)
- [Comandos](docs/configuration/commands.pt.md)
- [Metodologia do benchmark](docs/benchmark/methodology.pt.md)
- [Limitações conhecidas](docs/reference/known-limitations.pt.md)

## Licença

Este projeto é licenciado sob a Licença MIT; veja o arquivo [LICENSE](LICENSE).

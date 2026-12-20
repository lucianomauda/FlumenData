# FlumenData

<div class="fd-hero">
  <img src="../assets/images/flumendata-vertical-on-dark.svg" alt="Logo do FlumenData">
  <p>Um lakehouse no estilo Databricks para a sua própria máquina: Spark, Delta Lake, catálogo Hive Metastore e armazenamento compatível com S3, sobre Docker Compose.</p>
  <div class="fd-tags">
    <span class="fd-tag blue">Spark Connect</span>
    <span class="fd-tag mint">Delta Lake</span>
    <span class="fd-tag violet">Reprodutível</span>
  </div>
</div>

!!! info "Status: o FlumenData 2.0 está em andamento"
    As fases 1 e 2 do [plano FlumenData 2.0](roadmap/v2-plan.md) entregam um núcleo reprodutível e as ferramentas construídas sobre ele, que você já pode rodar: notebooks, pipelines, SQL e BI. A fase 3 acrescenta a orquestração com o Airflow (`just up orchestration`) e quatro DAGs de exemplo: um job PySpark, o pipeline medallion, a manutenção do Delta e um gatilho de benchmark. A fase 4 acrescenta o laboratório de engines, que roda as mesmas 22 consultas derivadas do TPC-H em nove engines com um só orçamento de CPU e memória (`just bench`; veja a [metodologia](benchmark/methodology.md)), com um notebook e um dashboard do Superset para os resultados. A fase 5 acrescenta o gateway Caddy (`just gateway-on`), que serve a stack na rede local por TLS com login em toda rota ([Acesso remoto](getting-started/remote-access.md)). Vindo da 1.x? Leia [Atualizando da 1.x](getting-started/upgrade-from-1x.md).

## O que é o FlumenData

O FlumenData é um homelab de lakehouse: os blocos de uma plataforma de dados gerenciada, rodando em uma máquina sob o seu controle. As tabelas são tabelas Delta Lake guardadas como arquivos em um armazenamento de objetos compatível com S3, um metastore mantém o catálogo e o Apache Spark executa as consultas. Tudo sobe com receitas `just` sobre um único projeto Docker Compose, e tudo é travado em versão: imagens de container por digest, JARs e binários por checksum, dependências Python por lockfile. O mesmo repositório roda sem alterações no WSL2, no Linux instalado direto no PC e em um servidor Linux headless na sua rede local.

## O que você já pode rodar

| Componente | Papel |
|---|---|
| RustFS | Armazenamento de objetos compatível com S3; guarda as tabelas, os logs de eventos e os buckets |
| PostgreSQL | Backend do Hive Metastore, do Superset e do Airflow (um banco e uma role por serviço) |
| Hive Metastore | O catálogo: bancos e tabelas, no formato `banco.tabela` |
| Spark master e worker | O cluster Spark standalone (Spark 4.3.0 com Delta Lake 4.5.0); um segundo worker fica disponível no profile `scale` |
| Spark Connect | A porta de entrada única para os clientes (`sc://localhost:15002`) e o driver por onde os clientes escrevem nas tabelas Delta compartilhadas |
| Spark History Server | Interface web das aplicações encerradas e em andamento |
| JupyterLab | Notebooks com o cliente Spark, login por senha, notebooks de exemplo e um teste de estresse; o VS Code também pode usá-lo |
| Spark Declarative Pipelines | Um exemplo medalhão (bronze, silver, gold) executado com `just pipeline-run` |
| Trino | SQL sobre as mesmas tabelas Delta, com leitura e escrita, iniciado com `just up sql` |
| Superset | Dashboards e SQL Lab sobre o Trino, somente leitura, iniciado com `just up bi` |
| Airflow | Orquestração: DAGs que rodam de forma agendada ou sob demanda e alcançam o Spark pelo Spark Connect, com login por senha, iniciado com `just up orchestration`; quatro DAGs de exemplo rodam com `just dag-run` |
| Smoke tests | Uma suíte pytest, executada com `just test`, que exercita o armazenamento, o Delta, o catálogo, o cluster, o JupyterLab, os pipelines, o Trino, o Superset e o Airflow |
| CI | Lint, build das imagens, a stack completa com seus smoke tests, verificação de paridade bilíngue da documentação e varredura das imagens |

## Como os serviços se conectam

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

Os serviços em verde-azulado são o núcleo e os cinza guardam os dados; o `just up` sempre sobe os dois grupos. Os azuis são opcionais. A seta vai do serviço que faz o pedido para o que o atende; o Spark Connect e os workers conversam nos dois sentidos. A página de [Arquitetura](getting-started/architecture.md) tem as redes, as portas e a ordem de inicialização.

## O que vem a seguir

| Fase | Acrescenta |
|---|---|
| 5 | Um gateway com autenticação para o acesso remoto (`just gateway-on`, [Acesso remoto](getting-started/remote-access.md#gateway)), e uma prova de conceito do Unity Catalog |

Com todas as fases prontas, os serviços vão se conectar assim:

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

As cores são as do diagrama da situação atual. A caixa roxa com borda tracejada é o Unity Catalog. O gateway (`just gateway-on`) também fica na frente das UIs do Spark, do Spark Connect, do Trino e do RustFS. A prova de conceito do Unity Catalog está concluída: a recomendação é no-go como catálogo padrão, então o Hive Metastore continua sendo o catálogo e o Unity Catalog fica como um profile experimental opcional, o `uc` ([Unity Catalog](services/unity-catalog.md), [ADR-012](adr/0012-unity-catalog.md)).

As tarefas, as decisões e os critérios de aceite de cada fase estão no [plano FlumenData 2.0](roadmap/v2-plan.md).

## Por onde começar

1. [Preparação do host](getting-started/host-setup.md): prepare um host WSL2, Linux bare-metal ou Linux headless com Docker, Compose e `just`.
2. [Instalação](getting-started/installation.md): clone o repositório, rode `just init` e `just up`.
3. [Início Rápido](getting-started/quickstart.md): abra uma sessão Spark Connect e crie a sua primeira tabela Delta.

Depois abra o [JupyterLab](services/jupyterlab.md) e rode os [notebooks de exemplo](guides/example-notebooks.md) (ou [use o VS Code](guides/vscode.md) como editor), consulte as tabelas com o [Trino](services/trino.md), faça gráficos no [Superset](services/superset.md) e agende jobs com o [Airflow](services/airflow.md). Leia a [Arquitetura](getting-started/architecture.md), configure o [Acesso remoto](getting-started/remote-access.md) se a stack rodar em outra máquina, e deixe as páginas de [Comandos](configuration/commands.md) e de [Limitações conhecidas](reference/known-limitations.md) à mão.

## Mapa da documentação

| Seção | O que você encontra |
|---|---|
| Começando | Preparação do host, instalação, início rápido, arquitetura, acesso remoto e a atualização da 1.x |
| Serviços | RustFS, PostgreSQL, Hive Metastore, Apache Spark, JupyterLab, Trino, Superset e Airflow: portas, credenciais, dados e ajustes |
| Configuração | Todas as variáveis do `.env` e todas as receitas `just` |
| Guias | Os notebooks de exemplo, o uso do VS Code, e como o tamanho do cluster e dos dados muda o tempo |
| Desenvolvimento | Os smoke tests e o pipeline de CI |
| Referência | A matriz de compatibilidade com todas as versões travadas, e as limitações conhecidas |
| Decisões de Arquitetura | Os ADRs que explicam por que o repositório é como é |
| Roteiro | O plano FlumenData 2.0 |

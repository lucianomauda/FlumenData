# Arquitetura

O FlumenData é um único projeto Docker Compose, o `flumendata`. O `compose.yaml` inclui os fragmentos de `compose/` (banco de dados, armazenamento, catálogo, Spark, JupyterLab, pipelines, Trino, Superset, Airflow, o servidor experimental do Unity Catalog, o laboratório de engines e smoke tests), as configurações compartilhadas ficam em `compose/_common.yaml` e os arquivos de configuração ficam em `conf/`. Esta página descreve o que roda hoje e como as partes se conectam. O plano completo, com os serviços das fases seguintes, está no [plano FlumenData 2.0](../roadmap/v2-plan.md).

## Visão geral

O primeiro diagrama é o que roda hoje; o segundo é o plano.

### Situação atual

```mermaid
graph TB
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

    GATEWAY["Gateway Caddy<br/>TLS, login · profile gateway"]

    GATEWAY -->|TLS, login| JUPYTER
    GATEWAY -->|TLS, login| SUPERSET
    GATEWAY -->|TLS, login| AIRFLOW
    GATEWAY -->|UIs, token| MASTER
    GATEWAY -->|token| CONNECT
    GATEWAY -->|login| TRINO
    GATEWAY -->|S3, console| RUSTFS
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
    class PIPE,SUPERSET,AIRFLOW,PROXY,TRINO,LAB,GATEWAY optional
    class POSTGRES,RUSTFS store
    class tools,engines,foundation layer
    class spark group
```

Os serviços em verde-azulado são o núcleo e os cinza guardam os dados; o `just up` sempre sobe os dois grupos. Os azuis são opcionais. A seta vai do serviço que faz o pedido para o que o atende; o Spark Connect e os workers conversam nos dois sentidos. Os one-shots de inicialização (`postgres-init`, `storage-init`, `superset-init`, `airflow-init`), o container de testes e o gerador de dados e o carregador do laboratório de engines (`bench-datagen`, `bench-load`) ficaram de fora; a tabela de [Componentes](#componentes) mostra todos. O runner do laboratório de engines é iniciado pelo Airflow através do proxy do socket, ou pelo `just bench`, e compara o Spark Connect, o Trino e sete engines que rodam dentro do próprio runner ([metodologia](../benchmark/methodology.md)). O diagrama em [Redes](#redes) mostra as redes e as portas principais.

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

As cores são as do diagrama da situação atual; o laboratório de engines não é mais planejado. A caixa roxa com borda tracejada é o Unity Catalog. O gateway (`just gateway-on`) também fica na frente das UIs do Spark, do Spark Connect, do Trino e do RustFS. A prova de conceito do Unity Catalog está concluída: a recomendação é no-go como catálogo padrão, então o Hive Metastore continua sendo o catálogo e o Unity Catalog fica como um profile experimental opcional, o `uc` ([Unity Catalog](../services/unity-catalog.md), [ADR-012](../adr/0012-unity-catalog.md)).

## Componentes

| Serviço | O que faz | Imagem |
|---|---|---|
| `postgres` | O armazenamento relacional; guarda o banco do Hive Metastore, com o `bi` o do Superset, com o `orchestration` o do Airflow e, para o profile experimental `uc`, o banco `unitycatalog` (criado a cada `just up`). Um banco e uma role por serviço | baixada, travada por digest |
| `postgres-init` | One-shot: cria as roles e os bancos que faltam e define as senhas das roles a partir do `.env`, a cada `just up` | a imagem do PostgreSQL |
| `rustfs` | Armazenamento de objetos compatível com S3: tabelas Delta, logs de eventos do Spark e os buckets `lakehouse`, `storage`, `spark-events` e `bench` | baixada, travada por digest |
| `storage-init` | One-shot: cria os buckets e o usuário de carga de trabalho com privilégio mínimo que todos os outros serviços usam no lugar da conta root do RustFS | a imagem do RustFS |
| `hive-metastore` | O catálogo (bancos, tabelas, locations), guardado no PostgreSQL. O Spark fala com ele pelo shim do cliente Hive travado no `versions.env` | construída localmente |
| `spark-master` | O master standalone do Spark e sua UI | construída localmente |
| `spark-worker-1` | Um worker que oferece a memória de um executor; executa os executors | construída localmente |
| `spark-worker-2` | Um segundo worker, profile `scale`; inativo por padrão | construída localmente |
| `spark-connect` | O servidor Spark Connect: a porta de entrada única dos clientes e o driver por onde os clientes escrevem nas tabelas Delta compartilhadas | construída localmente |
| `spark-history` | O History Server, lendo os logs de eventos de `s3a://spark-events/` | construída localmente |
| `jupyterlab` | JupyterLab com o cliente PySpark (sem Java, sem distribuição do Spark): os notebooks rodam nos kernels dele e falam com o Spark Connect. Login por senha, porta em `BIND_ADDRESS`; os exemplos são montados somente leitura e os seus notebooks ficam em `DATA_DIR/notebooks` | construída localmente |
| `pipeline` | One-shot, profile `pipeline`, executado só pelo `just pipeline-run` e pelo `just pipeline-dry-run`: o cliente do Spark Declarative Pipelines, que fala com o Spark Connect | construída localmente (a imagem do Spark) |
| `trino` | Profiles `sql` e `bi`: o motor SQL sobre as mesmas tabelas Delta, pelo metastore e pelo RustFS; nas duas redes, publicado em `LOCAL_BIND_ADDRESS` ([Trino](../services/trino.md)) | baixada, travada por digest |
| `superset-init`, `superset` | Profile `bi`: o one-shot que prepara o banco do Superset e provisiona a conexão, e o servidor de BI, que lê só pelos catálogos somente leitura do Trino; porta em `BIND_ADDRESS` ([Superset](../services/superset.md)) | construída localmente |
| `airflow-init`, `airflow` | Profile `orchestration`: o one-shot que migra o banco do Airflow, cria o usuário `admin` e o pool `fd_writer`, e o orquestrador, um container com o api-server, o scheduler, o processador de DAGs e o triggerer (LocalExecutor), que alcança o Spark pelo Spark Connect; porta em `BIND_ADDRESS` ([Airflow](../services/airflow.md)) | construída localmente |
| `unity-catalog` | Profile `uc`, experimental e desligado por padrão: o servidor REST do Unity Catalog OSS, com os metadados no PostgreSQL e as tabelas gerenciadas no RustFS. Só na rede `cluster`, nunca publicado, não roteado pelo gateway, sem autenticação; só o Spark o usa, e o Trino e o Superset não o leem ([Unity Catalog](../services/unity-catalog.md), [ADR-012](../adr/0012-unity-catalog.md)) | construída localmente |
| `docker-socket-proxy` | Profile `orchestration`: o único serviço que monta o socket do Docker (somente leitura); deixa o Airflow iniciar, inspecionar, parar e ler o log de dois containers, os runners de benchmark `flumendata-bench-runner-1` e `flumendata-bench-runner-2-1`, e recusa todo o resto; só na rede `internal`, sem porta publicada ([Airflow](../services/airflow.md#docker-proxy)) | baixada, travada por digest |
| `caddy` | Profile `gateway`: o gateway, a única entrada TLS vinda da LAN (`just gateway-on`). Publica cinco portas em `GATEWAY_BIND_ADDRESS`, autentica as UIs do Spark, o Trino e o Spark Connect, e faz proxy do Superset, do Airflow, do JupyterLab e do RustFS até os logins próprios deles. Configuração em `conf/caddy/`, 128 MB ([Acesso remoto](remote-access.md#gateway)) | baixada, travada por digest |
| `gateway-probe` | Profile `test`, iniciado só pelo `just test` e só quando o `caddy` está rodando (`scripts/gateway-probe.sh`): um cliente na rede `edge` que roda `tests/test_15_gateway.py` e mais nada | construída localmente (a imagem de testes) |
| `bench-datagen` | One-shot, profile `bench`, rodado só pelo `just bench-data`: gera os arquivos Parquet derivados do TPC-H, envia-os ao bucket `bench` do RustFS e os registra como tabelas externas no metastore (pelo Spark Connect). Só na rede de clientes | construída localmente (a imagem do laboratório de engines) |
| `bench-runner`, `bench-runner-2` | Profile `bench`, nunca iniciado pelo `just up`: o runner do cenário `4x4` (4 CPUs, 4 GiB) e do `4x8` (4 CPUs, 8 GiB). Ele roda uma rodada de nove engines sob um só orçamento, com uma chave S3 somente leitura e nenhum outro segredo. O `just bench-create` o cria e a DAG de benchmark o inicia; o `just bench` o roda uma vez com `docker compose run`. Ocioso, ele não existe como container em execução ([Metodologia](../benchmark/methodology.md)) | construída localmente (a imagem do laboratório de engines) |
| `bench-load` | One-shot, profile `bench`, rodado pelo `just bench`, `just bench-load` e `just bench-export`: lê o volume de resultados e faz o merge das linhas na tabela Delta `bench.results` pelo Spark Connect. A DAG de benchmark não o inicia: a última tarefa dela, `load_results`, faz o mesmo dentro do processo de tarefa do Airflow, importando `flumendata_bench.load` do mount somente leitura | construída localmente (a imagem do laboratório de engines) |
| `tests` | Os smoke tests, profile `test`, executados sob demanda só pelo `just test`, pelo seu equivalente em Compose ou pelo cliente do [início rápido](quickstart.md), exatamente como escritos | construída localmente |

O Spark Connect é por onde todos os clientes escrevem nas tabelas compartilhadas, e continua sendo o escritor principal. O Delta 4.5 grava os commits no S3 com uma criação condicional que o RustFS faz valer, então um commit que colide é recusado e repetido em vez de perdido, seja o outro escritor um segundo driver Spark ou o Trino. Uma tabela escrita pelo Spark e pelo Trino ao mesmo tempo foi testada e não perdeu nenhum commit; `UPDATE`, `DELETE` e `MERGE` podem falhar com um erro de conflito que você executa de novo ([Apache Spark](../services/spark.md#two-rules), [ADR-003](../adr/0003-spark-delta-connect.md#emenda-2026-12-15)). Qualquer escritor que não seja o Spark Connect ou o Trino, inclusive um segundo driver Spark, só escreve numa tabela compartilhada quando nada mais a escreve. O custo da porta de entrada única é que a memória dela é dividida entre todas as sessões; veja as [Limitações conhecidas](../reference/known-limitations.md#local-data). A versão travada de cada componente está na [matriz de compatibilidade](../reference/compatibility.md).

## Redes

A stack tem duas redes bridge, uma terceira enquanto o profile `orchestration` está no ar e mais duas enquanto o profile `gateway` está no ar. A divisão é uma fronteira de segmentação: um container cliente não alcança o metastore nem o RPC interno do Spark porque não tem rota até eles, e não porque uma regra de firewall o impede.

```mermaid
graph TB
    U[Cliente: shell PySpark, testes, navegador]

    subgraph both["Nas duas redes"]
        SC[spark-connect :15002]
        S3[(rustfs :9000 :9001)]
        PG[(postgres :5432)]
        TR[trino :8080 - profiles sql e bi]
    end

    subgraph cluster["rede cluster - o motor"]
        SM[spark-master]
        W1[spark-worker-1]
        W2[spark-worker-2 - profile scale]
        HS[spark-history]
        HMS[hive-metastore :9083]
        UC[unity-catalog :8080 - profile uc]
    end

    JL[jupyterlab :8888 - rede de clientes]
    SS[superset :8088 - rede de clientes, profile bi]
    AF[airflow :8085 - rede de clientes e rede internal, profile orchestration]
    PX[docker-socket-proxy - só na rede internal, profile orchestration]
    BR[bench-runner e bench-runner-2 - rede de clientes, profile bench]

    U -->|Spark Connect| SC
    U -->|API S3| S3
    U -->|navegador ou VS Code, senha| JL
    U -->|navegador, senha| SS
    U -->|navegador, senha| AF
    U -->|cliente SQL, sem senha| TR
    JL -->|Spark Connect| SC
    JL -->|API S3| S3
    AF -->|Spark Connect| SC
    AF --> PG
    AF -->|4 chamadas nos dois runners| PX
    BR -->|API S3, chave somente leitura| S3
    BR -->|Spark Connect| SC
    BR -->|SQL, sem senha| TR
    SS -->|SQL, somente leitura| TR
    SS --> PG
    TR --> HMS
    TR --> S3
    SC --> SM
    SM --> W1
    SM --> W2
    SC --> HMS
    SC -->|REST, profile uc| UC
    UC --> PG
    UC --> S3
    HMS --> PG
    HMS --> S3
    W1 --> S3
    W2 --> S3
    SC --> S3
    HS --> S3
    PGI[postgres-init] -.-> PG
    SI[storage-init] -.-> S3
```

| Rede | Nome no Compose | Quem participa | O que trafega |
|---|---|---|---|
| `default` | `flumendata_net` | `spark-connect`, `rustfs`, `postgres`, `trino`, os one-shots e todo container cliente (o `jupyterlab`, o `superset`, o `airflow`, os containers de benchmark `bench-runner`, `bench-runner-2`, `bench-load` e `bench-datagen` enquanto existem, e o `tests` e o `pipeline` quando rodam) | Spark Connect (15002), a API S3 (9000), SQL para o Trino (8080) e logins no PostgreSQL |
| `cluster` | `flumendata_cluster` | `hive-metastore`, todos os papéis do Spark, `trino`, `rustfs`, `postgres` e `unity-catalog` (profile `uc`) | Thrift do Hive Metastore (9083), a API REST do Unity Catalog (8080, profile `uc`), RPC do Spark (master 7077, workers, executors, o driver em 7078 e o block manager dele em 7079) e as UIs do Spark |
| `internal` | `flumendata_internal` | `airflow` e `docker-socket-proxy`, mais ninguém (profile `orchestration`) | As chamadas à API do Docker que a DAG de benchmark envia pelo proxy (porta 2375, não publicada) |
| `gateway` | `flumendata_gateway` | `caddy`, `superset` e `airflow`, mais ninguém (profile `gateway`, modo gateway) | O tráfego do gateway até o Superset (8088) e o Airflow (8080), sob os aliases `superset-gw` e `airflow-gw`; uma sub-rede fixa e um endereço fixo para o `caddy` |
| `edge` | `flumendata_edge` | `caddy` e o probe de testes `gateway-probe`, mais ninguém (profile `gateway`) | O lado parecido com a LAN: um cliente aqui tem rota até o gateway e até mais nada (`tests/test_15_gateway.py`) |

- O `spark-connect` é o único papel do Spark nas duas redes. Os clientes o alcançam na `default`; os executors alcançam o driver na `cluster` pelo alias `spark-driver`, ao qual as portas de RPC e de block manager do driver estão vinculadas, então essas portas não ficam acessíveis pelo lado dos clientes.
- `rustfs` e `postgres` estão nas duas redes porque os dois lados os usam (os clientes leem do S3 e fazem login no PostgreSQL; o metastore e o Spark os usam como backend).
- O `hive-metastore` está só na `cluster` e a porta 9083 nunca é publicada. A 5432 do PostgreSQL também nunca é publicada; use `just psql`.
- O `unity-catalog` (profile `uc`) fica só na `cluster`, como o `hive-metastore`, e a porta 8080 nunca é publicada. O Spark o alcança por ali; um container cliente não tem rota até ele.
- Os containers de benchmark ficam só na `default`, não publicam nada e não têm rota até o metastore nem até o RPC interno do Spark. Como todo container cliente, eles alcançam o Spark Connect e o Trino, que não têm autenticação própria, e isso é uma condição registrada ([Compatibilidade, H11](../reference/compatibility.md)).
- A `internal` é uma rede Compose com `internal: true`: não tem rota até a internet, e só o `airflow` e o `docker-socket-proxy` estão nela, então o JupyterLab, o Superset e os seus notebooks não alcançam o proxy ([Airflow](../services/airflow.md#docker-proxy)).
- O `caddy` está em `default` e `cluster` (para alcançar todos os upstreams: Spark Connect, Trino, JupyterLab e RustFS em `default`, a UI do Spark master e o History Server em `cluster`), em `gateway` e em `edge`. O Superset e o Airflow entram em `gateway` só no modo gateway, e confiam no endereço de cliente encaminhado vindo do endereço fixo do `caddy` nela e de mais nenhum lugar ([ADR-008](../adr/0008-remote-access.md)).
- Só os endpoints listados em [Acesso remoto](remote-access.md) são publicados no host.

!!! warning "A `default` e a `cluster` têm acesso de saída à internet"
    Nenhuma dessas duas redes é `internal`: o Docker não consegue publicar uma porta de um container cujas redes são todas internas, e as UIs do Spark publicam uma. Por isso todo container nelas, inclusive os executors que rodam o seu código, pode abrir conexões de saída. Nada na stack baixa algo em tempo de execução, mas a rede não impede. Fechar esse caminho exige um filtro de saída no host, que está fora dos arquivos Compose. Hoje não há filtro de saída, e nenhum está planejado.

## Ordem de inicialização

O `just up` termina com `docker compose up -d --wait`. O Compose só consegue esperar uma stack que expresse prontidão, então todo serviço de longa duração tem um healthcheck que reporta a prontidão real, e o trabalho de inicialização é feito por serviços one-shot dos quais os outros dependem com `condition: service_completed_successfully`:

1. O `postgres` fica healthy, depois o `postgres-init` executa e termina com 0.
2. O `rustfs` fica healthy, depois o `storage-init` executa e termina com 0.
3. O `hive-metastore` sobe depois dos dois one-shots. O entrypoint dele executa `schematool -initOrUpgradeSchema` a cada partida, o que cria o schema, o atualiza ou não faz nada, então um restart nunca o recria; depois passa a servir.
4. O `spark-master` fica healthy, depois o `spark-worker-1`.
5. O `spark-connect` sobe depois que o master, o worker, o metastore e o `storage-init` estão healthy ou concluídos. O `spark-history` precisa do `storage-init`.
6. Com `sql` ou `bi`, o `trino` sobe quando o metastore está healthy e o `storage-init` terminou.
7. Com `bi`, o `superset-init` roda depois do `postgres-init`, de um `postgres` healthy e de um `trino` healthy, e o `superset` sobe depois que ele sai com 0.
8. Com `orchestration`, o `airflow-init` roda depois do `postgres-init` e de um `postgres` healthy, e o `airflow` sobe depois que ele sai com 0 e depois que o `docker-socket-proxy` iniciou (ele não espera o proxy ficar healthy: só a DAG de benchmark precisa dele). O Airflow não espera o Spark Connect. O `just up` retorna quando os dois estão healthy, mas logo depois de uma partida a frio uma tarefa que roda de novo sozinha pode começar antes de o Spark Connect estar pronto.

O `--wait` retorna quando todo serviço de longa duração está healthy e todo one-shot terminou com status 0, e falha caso contrário (veja `WAIT_TIMEOUT` na [Instalação](installation.md)). Rodar `just up` de novo em uma stack em execução executa os one-shots outra vez, e eles são idempotentes. Uma sessão do Spark Connect que existe enquanto o master reinicia perde os executors: depois que o master reiniciar, por qualquer motivo, reinicie o driver também com `docker compose restart spark-connect`.

## Onde ficam os dados

| O quê | Onde | Observações |
|---|---|---|
| Dados dos objetos: tabelas, logs de eventos, todos os buckets | `DATA_DIR/rustfs` no host (bind mount) | Pertence a `HOST_UID` e `HOST_GID`; modo 700; criado pelo `just init` |
| Os seus notebooks (e o estado do próprio JupyterLab em `.jupyter-state/`) | `DATA_DIR/notebooks` no host (bind mount) | Pertence a `HOST_UID` e `HOST_GID`; modo 700; criado pelo `just init`. Os exemplos ficam no repositório (`notebooks/examples`), montados somente leitura |
| Cluster do PostgreSQL | Volume nomeado `postgres-data` (`flumendata_postgres-data`) | Pertence ao usuário PostgreSQL da imagem, por isso é um volume e não um caminho em `DATA_DIR` |
| Logs do Spark, diretórios dos workers, shuffle e spill (`spark.local.dir`), buffers de upload do S3A, staging de uploads do Spark Connect | Um volume nomeado por serviço Spark em `/opt/spark/work-dir`: `spark-master-work`, `spark-worker-1-work`, `spark-worker-2-work`, `spark-connect-work` e `spark-history-work` | Em disco, nunca em tmpfs; o diretório de staging do Spark Connect é limpo a cada partida |
| Logs de tarefa do Airflow | Volume nomeado `airflow-logs` (`flumendata_airflow-logs`) | Os arquivos mais antigos que `AIRFLOW_LOG_RETENTION_DAYS` são apagados; o histórico das execuções, os usuários e as conexões ficam no banco `airflow` do PostgreSQL. Seus arquivos de DAG ficam em `dags/` no repositório, montado somente leitura |
| Espaço temporário de cada container | Um `tmpfs` com tamanho limitado em `/tmp` | Some quando o container para |
| A autoridade certificadora e o certificado próprio do gateway | `DATA_DIR/gateway` no host (bind mount) | Criado pelo `just init`; guarda a chave raiz da CA do gateway e, no modo de certificado próprio, o `own-tls/` |
| Hive Metastore | Nada em disco | Sem estado; o schema dele fica no PostgreSQL |

O `just down` mantém tudo isso. O `just clean --data` apaga todo volume nomeado do projeto (o volume do PostgreSQL, os resultados e os dados do benchmark, os logs do Airflow e os diretórios de trabalho do Spark; o prompt os lista), o `DATA_DIR/rustfs`, o `DATA_DIR/gateway` (a CA, então os clientes precisam confiar na nova) e **os seus notebooks** em `DATA_DIR/notebooks`, depois que você digita o caminho. O PostgreSQL, os resultados do benchmark e os logs do Airflow não podem ser reconstruídos; o resto (os diretórios de trabalho do Spark, os dados preparados do benchmark e os volumes de rascunho do benchmark) pode.

## Profiles

Um `just up` simples sobe o núcleo. Os componentes opcionais são profiles do Compose, listados no `compose.yaml`:

| Profile | Significado |
|---|---|
| `scale` | `spark-worker-2`, o segundo worker (`just up scale`, ou `just scale-on` e `just scale-off` em uma stack em execução) |
| `pipeline` | O cliente de pipelines, executado pelo `just pipeline-run`. Nunca habilitado no `up`: a receita o recusa |
| `test` | O container de smoke tests. Nunca habilitado no `up`: o `just test`, seu equivalente em Compose ou o cliente do início rápido o executam sob demanda, exatamente como escritos, sem flags extras no `run` |
| `sql`, `bi` | `sql`: Trino. `bi`: Superset (`superset-init`, `superset`), e ele traz o Trino sozinho, o único serviço que lista dois profiles (`just up bi`) |
| `orchestration` | Airflow (`airflow-init`, `airflow`) e `docker-socket-proxy`: `just up orchestration` |
| `bench` | O laboratório de engines: o gerador de dados (`bench-datagen`), os dois runners (`bench-runner`, `bench-runner-2`) e o carregador (`bench-load`). Nunca habilitado no `up`: o `just bench-data`, o `just bench`, o `just bench-create` e o `just bench-load` cuidam deles, e a DAG de benchmark inicia um runner que o `just bench-create` criou |
| `gateway` | `caddy`, o gateway TLS: o `just gateway-on` o escreve no `COMPOSE_PROFILES` junto com o arquivo do modo gateway (`COMPOSE_FILE`), e o `just up` o sobe |
| `uc` | Reservado para uma fase posterior; nenhum serviço o usa ainda |

Você também pode definir `COMPOSE_PROFILES` no `.env` para subir um conjunto de profiles a cada `just up`.

## Imagens

A stack roda dois tipos de imagem, e o `compose.yaml` nunca usa uma tag flutuante:

- **Construídas localmente** pelo `docker buildx bake` através do `just build` (e pelo `just up` para as imagens da stack, e pelo `just test` para a imagem de testes): `flumendata.local/hive`, `flumendata.local/spark`, `flumendata.local/jupyter`, `flumendata.local/superset` (profile `bi`), `flumendata.local/airflow` (profile `orchestration`), `flumendata.local/bench` (profile `bench`, o laboratório de engines) e `flumendata.local/tests`. O Compose as executa com `pull_policy: never`, então nunca as procura em um registry. As imagens base são travadas por digest, todo JAR e binário tem o checksum verificado durante o build, e as dependências Python vêm de arquivos `uv.lock` com hashes.
- **Baixadas** de um registry por tag e digest, exatamente como escrito no `versions.env`: PostgreSQL, RustFS, Trino (profiles `sql` e `bi`) e o proxy do socket do Docker (profile `orchestration`).

Toda versão, digest e checksum vive apenas no `versions.env`; a [matriz de compatibilidade](../reference/compatibility.md) as lista. Veja o [ADR-005](../adr/0005-compose-include-profiles.md) para a organização do Compose e o [ADR-006](../adr/0006-reproducibility.md) para as regras de fixação.

## Configuração e memória

Os arquivos de configuração em `conf/` (`conf/hive`, `conf/spark`, `conf/postgres`, `conf/jupyter`, `conf/trino`, `conf/superset`, `conf/airflow`) são montados somente leitura nos containers, então uma edição vale quando o serviço reinicia (`docker compose restart <serviço>`), sem rebuild. Os arquivos precisam ser legíveis por todos; o `just init` e o `just up` verificam isso. As configurações que dependem do host (portas, memória, endereços de bind) vêm do `.env`; os segredos chegam a cada serviço apenas como variáveis de ambiente desse serviço.

Todo serviço tem um limite de memória, e o conjunto de profiles padrão cabe em um host de 16 GB. Os limites, o uso medido e as combinações recomendadas estão na [Preparação do host](host-setup.md#memory-and-profiles); a regra de dimensionamento dos workers do Spark está em [Variáveis de Ambiente](../configuration/environment.md) e no [ADR-007](../adr/0007-spark-workers.md).

O laboratório de engines tem o seu próprio orçamento, um total de CPUs e memória por cenário (`4x4` e `4x8`), e uma rodada é executada sob demanda, um cenário por vez. Ele é pensado para hosts de 16 GB e foi medido num host de 24 GiB: nas rodadas de referência a VM inteira usou no máximo 11339 MiB no `4x4` (pela DAG do Airflow) e 14325 MiB no `4x8` (com o `just bench`), de 24445 MiB. Ele não foi executado num host real de 16 GB, e o `4x8` exige um host de cerca de 24 GB. Os números medidos por serviço estão no [plano](../roadmap/v2-plan.md#41-servicos-profiles-e-orcamento-de-memoria) e as regras na [metodologia](../benchmark/methodology.md#scenarios).

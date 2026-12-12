# FlumenData 2.0 — Plano de modernização

> **Status:** aprovado para execução · **Branch de integração:** `v2` · **Atualizado em:** 2026-12-11
>
> Este documento é a fonte da verdade da migração 1.x → 2.0. Cada tarefa tem um agente executor, revisores e critério de aceite. A versão em inglês ([v2-plan.md](v2-plan.md)) deve ser mantida em paridade.

---

## 1. Objetivos

1. **Ambiente "Databricks-like" para homelab**, reproduzível em qualquer máquina: notebooks conectados a um cluster Spark, tabelas Delta, catálogo, pipelines declarativos, SQL e dashboards.
2. **Laboratório de comparação de engines**: executar a mesma carga (TPC-H) em Spark, Polars, pandas, DuckDB e outras engines, com recursos equivalentes e resultados registrados.
3. **Orquestração** de pipelines, manutenção e benchmarks com Apache Airflow.
4. **Rodar em três tipos de host** sem mudar código:
   - WSL2 no Windows (cenário atual, distro `flumendata`);
   - Linux instalado diretamente no PC;
   - servidor Linux headless acessado por outro computador da rede local.

## 2. Princípios inegociáveis

| # | Princípio | Como é verificado |
|---|---|---|
| P1 | **Bilíngue** — toda documentação existe em EN (`*.md`) e PT (`*.pt.md`); README e README_PT em paridade | Checagem de paridade na CI + `docs-reviewer` |
| P2 | **Versões travadas** — imagens por tag **e** digest, Python por lockfile com hashes, JARs com checksum, nenhum download em tempo de execução | `reproducibility-reviewer` + CI |
| P3 | **Fonte única de versões** — `versions.env` é o único lugar onde versões são declaradas | `reproducibility-reviewer` |
| P4 | **Host-agnóstico** — nada específico de WSL no núcleo; WSL é só um capítulo da documentação | `architecture-reviewer` |
| P5 | **Seguro por padrão na rede** — portas em `127.0.0.1` por padrão; quando expostas na LAN, toda UI exige autenticação; segredos gerados aleatoriamente | `security-reviewer` |
| P6 | **Cabe no hardware** — todo serviço tem limite de memória; o perfil padrão cabe em 16 GB | `architecture-reviewer` + QA |
| P7 | **Commits sem coautoria** — Conventional Commits, sem trailers `Co-Authored-By` ou atribuição de IA | Configurado em `.claude/settings.json` + revisão do orquestrador |

## 3. Decisões de arquitetura

| ID | Decisão | Alternativas consideradas | Motivo |
|---|---|---|---|
| ADR-001 | **RustFS 1.0.x** substitui o MinIO | SeaweedFS (fallback), Garage | MinIO Community arquivado e imagens removidas do Docker Hub (set/2026). RustFS é o mais próximo de um *drop-in*: API S3, console web, Apache-2.0, GA em 16/set/2026. Validação S3A/Delta logo na tarefa 1.2; se falhar, SeaweedFS |
| ADR-002 | **Hive Metastore 4.2.1** nas fases 1–4; **Unity Catalog OSS 0.7** como prova de conceito na fase 5 | Unity Catalog já na fase 1; Iceberg + Lakekeeper/Polaris | HMS mantém o Trino 100% funcional (leitura e escrita Delta). O Trino open source removeu a integração com UC na versão 473; o UC é avaliado isoladamente antes de virar padrão |
| ADR-003 | **Spark 4.2.1 + Delta 4.4.1**, com **Spark Connect** como porta de entrada; tabelas Delta compartilhadas são escritas por **um único driver — o servidor Spark Connect** (notebooks, pipelines, jobs do Airflow e gravação de resultados de benchmark passam por `sc://spark-connect:15002`); qualquer outro escritor — um segundo driver Spark, o Trino, uma engine de benchmark — só pode escrever uma tabela compartilhada quando nada mais a estiver escrevendo ao mesmo tempo | Spark 4.3.0 | O Delta 4.5 (que suporta Spark 4.3) ainda é RC. A migração para 4.3 fica no backlog. O log store do Delta para S3 só serializa commits dentro de uma mesma JVM de driver; drivers concorrentes escrevendo a mesma tabela podem perder dados |
| ADR-004 | **Airflow 3.4** (LocalExecutor, profile `orchestration`) | Dagster, Prefect, Kestra | Preferência do usuário, mercado e analogia com Databricks Jobs. Roda num único container (`airflow standalone`) para caber na memória; separar componentes é opção documentada. Dagster fica documentado como alternativa leve |
| ADR-005 | **Um `compose.yaml` com `include` + `profiles`**, configs estáticas, credenciais via variáveis de ambiente, jobs de inicialização *one-shot*, `just` como CLI | Manter o CLI Python + 4 arquivos de compose | O Compose v5 já resolve ordem, healthcheck e inicialização. O CLI Python e a renderização de templates deixam de ser necessários |
| ADR-006 | **Reprodutibilidade**: `versions.env` + digests + `docker buildx bake` + `ADD --checksum` + `uv.lock` + Renovate + CI | Só fixar tags | Tags podem ser republicadas ou removidas (lição do MinIO); digests e checksums não mudam |
| ADR-007 | **2 workers Spark de 4 GB**, com o **worker 2 inativo por padrão** (profile `scale`) | 2 workers sempre ativos | Mostra o paralelismo do Spark sem estourar os 16 GB atuais do WSL. Ativado com uma flag quando a memória aumentar |
| ADR-008 | **Acesso remoto**: `BIND_ADDRESS` configurável (serviços com autenticação própria e o gateway), `LOCAL_BIND_ADDRESS` (endpoints sem autenticação: UIs do Spark, Spark Connect, Trino — loopback por padrão) e `PUBLIC_HOST`; *reverse proxy* da UI do Spark; gateway Caddy opcional com autenticação (profile `gateway`) | Expor todas as portas com uma única variável | Servidor na LAN é um cenário de primeira classe; endpoints sem autenticação nunca chegam à LAN a não ser pelo gateway — um Spark Connect sem autenticação deixaria qualquer dispositivo da rede executar código com as credenciais S3 do workload |
| ADR-009 | **Benchmark**: dados TPC-H gerados com `tpchgen-cli`, harness próprio em Python, cada engine num container com o **mesmo limite de CPU e memória** | Comparar sem limites | Comparação justa e repetível; resultados gravados em tabela Delta |
| ADR-010 | **Docs**: Material for MkDocs + `mkdocs-static-i18n`, travados via `uv` | Migrar já para Zensical | O Zensical ainda não tem i18n nativo; migrar quando tiver |
| ADR-011 | **Python 3.13 em todo lugar onde o PySpark roda** (workers e servidor Connect, Jupyter, Airflow, bench, testes). A imagem do Spark usa a variante oficial sem Python mais o CPython 3.13 do python-build-standalone (com checksum) | Python 3.10 da imagem oficial do Spark | O Python 3.10 perdeu suporte em out/2026 e o Airflow 3.4 exige 3.11+. Cliente e servidor precisam da mesma versão menor do Python para UDFs. O Superset é independente (Python 3.12) porque nunca executa PySpark |

As decisões completas ficam em `docs/adr/` (EN + PT), uma por arquivo: as ADRs implementadas nas fases 0–1 são escritas na tarefa 1.9; as seguintes, junto com as tarefas que as implementam.

## 4. Arquitetura-alvo

```mermaid
graph TB
    subgraph clients["Clientes (navegador / VS Code / outro PC da rede)"]
        U[Usuário]
    end

    subgraph gateway["profile: gateway (opcional)"]
        CADDY[Caddy<br/>auth + roteamento]
    end

    subgraph core["núcleo (sempre ativo)"]
        JUP[JupyterLab<br/>pyspark-client]
        SC[Spark Connect<br/>:15002]
        SM[Spark Master]
        W1[Worker 1<br/>4 GB]
        HS[Spark History Server]
        HMS[Hive Metastore 4.2.1]
        PG[(PostgreSQL 18.7)]
        S3[(RustFS<br/>S3)]
    end

    subgraph optional["profiles opcionais"]
        W2[Worker 2 · scale]
        TR[Trino 484 · sql]
        SS[Superset 6.1 · bi]
        AF[Airflow 3.4 · orchestration]
        BR[Bench runner · bench]
        UC[Unity Catalog 0.7 · uc]
    end

    U --> CADDY
    U --> JUP
    CADDY --> JUP & SM & HS & TR & SS & AF & S3
    JUP --> SC
    AF --> SC
    AF --> BR
    SC --> SM
    SM --> W1 & W2
    SC --> HMS
    TR --> HMS
    SS --> TR
    HMS --> PG
    AF --> PG
    SS --> PG
    SC --> S3
    W1 --> S3
    W2 --> S3
    TR --> S3
    HS --> S3
    BR --> S3
```

### 4.1 Serviços, profiles e orçamento de memória

| Serviço | Profile | Limite de memória | Observação |
|---|---|---|---|
| postgres | núcleo | 512 MB | bancos separados: `metastore`, `superset`, `airflow` |
| rustfs | núcleo | 512 MB | buckets `lakehouse`, `storage`, `spark-events`, `bench` |
| storage-init | núcleo (*one-shot*) | 128 MB | cria os buckets e o usuário de workload com privilégio mínimo, e termina |
| postgres-init | núcleo (*one-shot*) | 128 MB | cria/atualiza de forma idempotente os papéis e bancos de cada serviço a cada `up`, e termina |
| hive-metastore | núcleo | 1 GB | schema via `schematool`, healthcheck TCP na 9083 |
| spark-master | núcleo | 512 MB | UI com *reverse proxy* habilitado |
| spark-worker-1 | núcleo | 4 GB + 512 MB | limite `SPARK_WORKER_MEM_LIMIT`; um executor com heap de 3 GB (`SPARK_EXECUTOR_MEMORY`, que é também o que o worker oferece) + off-heap limitado + workers Python + daemon; 2–4 cores (`SPARK_WORKER_CORES`) |
| spark-connect | núcleo | 2,5 GB | driver das sessões (heap de 1,25 GB + off-heap limitado); alocação dinâmica a partir de 0 executores libera os ociosos |
| spark-history | núcleo | 768 MB | logs de evento em `s3a://spark-events/`, com rotação a cada 10 MB e apagados após 14 dias; no máximo 10 aplicações em memória |
| jupyterlab | núcleo | 1 GB | sem Java/Spark local |
| **Subtotal núcleo** | | **≈ 11,3 GB** | cabe nos 16 GB atuais do WSL |
| spark-worker-2 | `scale` | 4 GB + 512 MB | igual ao worker 1; ativar com mais memória |
| trino | `sql` | 3 GB | |
| superset (+ init) | `bi` | 1 GB | requer `sql` |
| airflow (+ init) | `orchestration` | 1,5 GB | `airflow standalone`, LocalExecutor |
| docker-socket-proxy | `orchestration` | 64 MB | permite ao Airflow disparar os containers de benchmark com permissões mínimas |
| bench runner | `bench` | igual ao recurso do cluster comparado | executado sob demanda |
| caddy | `gateway` | 128 MB | |
| unity-catalog | `uc` | 1 GB | só na prova de conceito |

**Combinações recomendadas:**
- **16 GB (hoje):** núcleo + `orchestration`, ou núcleo + `sql`. Os limites são tetos, mas `sql,bi` juntos (≈ 15,4 GiB de limites) deixam folga pequena demais num host de 16 GB.
- **24 GB ou mais:** tudo, incluindo `bi` e `scale` (worker 2). A tarefa 1.7 mede o uso real e atualiza esta tabela.

No WSL, a memória disponível é definida em `%UserProfile%\.wslconfig` (`memory=24GB`, por exemplo). Em Linux nativo, vale a RAM da máquina.

## 5. Estrutura-alvo do repositório

```
compose.yaml                # ponto de entrada: include + profiles
compose/                    # fragmentos por domínio
  storage.yaml  catalog.yaml  spark.yaml  notebooks.yaml
  sql.yaml  bi.yaml  orchestration.yaml  bench.yaml  gateway.yaml  uc.yaml
versions.env                # ÚNICA fonte de versões, digests e checksums
.env.example                # configuração do host: caminhos, portas, BIND_ADDRESS, PUBLIC_HOST, memória
docker-bake.hcl             # build de todas as imagens
images/                     # um diretório por imagem (Dockerfile + pyproject.toml/uv.lock quando houver Python)
  spark/  hive/  jupyter/  superset/  airflow/  bench/
conf/                       # configs estáticas versionadas (spark, hive, trino, superset, caddy)
justfile                    # CLI do projeto
scripts/                    # bootstrap-host.sh, gen-secrets.sh, check-bilingual.py
tests/                      # smoke tests (pytest) executados em container
pipelines/                  # Spark Declarative Pipelines (exemplo medallion)
dags/                       # DAGs do Airflow
bench/                      # harness de benchmark, queries, adapters por engine
notebooks/examples/         # notebooks de exemplo (somente leitura no Jupyter)
docs/                       # EN + PT, incluindo docs/adr/ e docs/roadmap/
.github/workflows/          # CI e publicação da documentação
renovate.json               # atualização automatizada de versões via PR
.claude/                    # agentes e configurações do Claude Code
CLAUDE.md                   # regras do projeto para agentes
```

Será removido: `flumen`, `Makefile`, `scripts/flumendata/`, `scripts/render_config.py`, `scripts/init_dirs.py`, `templates/`, `docker-compose.tier*.yml`, `docker/`.

## 6. Fases e tarefas

**Legenda dos agentes:** PE = `platform-engineer` · SE = `spark-engineer` · AE = `analytics-engineer` · OE = `orchestration-engineer` · BE = `benchmark-engineer` · DW = `docs-writer` · VR = `version-researcher` · QA = `qa-engineer` · revisores: RR = `reproducibility-reviewer`, SR = `security-reviewer`, AR = `architecture-reviewer`, DR = `docs-reviewer`.

### Fase 0 — Fundação

| ID | Tarefa | Executor | Revisores | Critério de aceite |
|---|---|---|---|---|
| 0.1 | Governança: `CLAUDE.md`, agentes, `.claude/settings.json` sem coautoria, este plano | orquestrador | AR | Arquivos na branch `v2` ✅ |
| 0.2 | `scripts/bootstrap-host.sh`: instala Docker Engine 29.x + Compose v5 + Buildx (repositório oficial, Ubuntu/Debian) e `just`, tudo travado; verifica a impressão digital da chave apt; checa cgroup v2; doc de preparação do host (incluindo `.wslconfig`) | PE | RR, SR, AR, DR | Script idempotente; **o usuário executa com `sudo`**, a saída mostra as versões travadas de Docker/Compose e uma segunda execução não muda nada |
| 0.3 | Resolver versões: preencher `versions.env` com versão exata + digest de cada imagem, checksum de cada JAR/binário e a matriz de compatibilidade (Spark ↔ Hadoop embutido ↔ hadoop-aws ↔ AWS SDK v2 ↔ Delta ↔ UC) | VR | RR | Nenhuma tag flutuante; versão do Hadoop **lida da própria imagem do Spark**; matriz em `docs/reference/compatibility.md` + `.pt.md` |

### Fase 1 — Núcleo reprodutível

| ID | Tarefa | Executor | Revisores | Critério de aceite |
|---|---|---|---|---|
| 1.1 | Esqueleto: `compose.yaml` + `compose/*.yaml`, profiles, rede única, blocos compartilhados via `extends` de `compose/_common.yaml`, limites de memória, `BIND_ADDRESS`/`LOCAL_BIND_ADDRESS`/`PUBLIC_HOST`, healthchecks, `scripts/check-pins.sh`; `.env.example` (host) separado de `versions.env`; `justfile` (`init`, `up`, `down`, `ps`, `logs`, `health`, `clean`, `scale-on/off`); `scripts/gen-secrets.sh` | PE | AR, SR, RR | `just init` gera `.env` com segredos aleatórios; `docker compose config` válido em todos os profiles |
| 1.2 | Storage: RustFS + `storage-init` (CLI `rc` embutido no RustFS: buckets + usuário de workload com privilégio mínimo; workloads nunca recebem as credenciais root) | PE | RR, SR | Buckets e usuário de workload criados de forma idempotente; teste S3A (escrita, leitura, multipart, rename de diretório) passando a partir de um container Spark **com a chave de workload** — o go/no-go do RustFS da ADR-001 |
| 1.3 | PostgreSQL 18.7: volume em `/var/lib/postgresql`, bancos e usuários separados por serviço | PE | SR, RR | `metastore`, `superset` e `airflow` existem com credenciais próprias |
| 1.4 | Hive Metastore 4.2.1: imagem construída sobre `HIVE_RUNTIME_BASE_IMAGE` (JRE Temurin corrigido) copiando Hive/Hadoop do estágio `apache/hive` travado; JDBC e `hadoop-aws` via `ADD --checksum`; usuário não-root `hive`; remoção dos JARs do Hadoop que o metastore não usa (ex.: avro 1.9.2, netty 4.1.100); `schematool`; healthcheck TCP; porta 9083 nunca publicada | SE | RR, SR, AR | Reinício não recria schema; `SHOW DATABASES` via Spark funciona |
| 1.5 | Imagem Spark 4.2.1 (java21, variante sem Python do sistema + CPython 3.13 conforme ADR-011): JARs embutidos com checksum (Delta 4.4.1, hadoop-aws = Hadoop da imagem, AWS SDK v2, JDBC); dependências Python dos executores (pandas, pyarrow, numpy) via `uv.lock`; usuário não-root; **verificação no build** de que `hadoop-aws` = Hadoop embutido; decidir Delta Connect / `DeltaTable` em Python (página de compatibilidade, itens B.8 e C.1) | SE | RR, SR | Nenhum `spark.jars.packages` nem `metastore.jars maven`; o build falha se as versões divergirem |
| 1.6 | Serviços Compose: `hive-metastore` (depende de postgres-init + storage-init, 9083 nunca publicada) e o cluster — master, worker 1, worker 2 (`scale`), Spark Connect (15002), History Server (logs de evento com rotação, para o driver de longa duração do Connect aparecer), *reverse proxy* da UI, alocação dinâmica com *shuffle tracking*; memória de workers e driver dimensionada para que daemon + heap do executor + overhead + Python caibam no limite de cada container; configs montadas somente leitura a partir de `conf/`, para que edições valham ao reiniciar; endurecimento (`no-new-privileges`, `cap_drop: ALL`, `read_only: true` com tmpfs de tamanho limitado apenas em `/tmp`; `/opt/spark/work-dir` — para onde a imagem já aponta `SPARK_LOG_DIR`, `SPARK_WORKER_DIR` e `SPARK_PID_DIR` — é um volume nomeado por serviço, e `spark.local.dir` (shuffle, spill), `fs.s3a.buffer.dir` (buffers de upload do S3A) e o `java.io.tmpdir` do driver do Connect (staging de uploads), definidos em `conf/spark/spark-defaults.conf`, apontam para armazenamento em disco dentro dele, nunca para tmpfs; HMS e RPC do Spark na rede `cluster`, da qual participam só o HMS, os papéis do Spark e os seus backends (RustFS, PostgreSQL), sendo o Spark Connect o único papel do Spark também na rede dos clientes; `spark.authenticate` com segredo (`SPARK_AUTH_SECRET`) gerado pelo `gen-secrets.sh`, que o entrypoint da imagem Spark grava, na partida do container, numa cópia do diretório de configuração em tmpfs, nunca numa linha de comando (o History Server, que não faz RPC do Spark, não o recebe); os serviços Spark rodam com o uid de execução da imagem, nunca como root ou 185, e mantêm o `HADOOP_USER_NAME` da imagem; valem as condições obrigatórias H1–H6 dos achados do Trivy aceitos na página de compatibilidade); `just up` usa `docker compose up -d --wait` (timeout `WAIT_TIMEOUT`, padrão de 300 s); o paliativo `scripts/wait-stack.sh` foi removido | SE | AR, RR, SR | Com `scale` ativo, a UI mostra 2 workers; sessão via Connect cria tabela Delta; executores ociosos são liberados; uma consulta com shuffle pesado termina sem o container ser morto por falta de memória; **critérios de execução da tarefa 1.4**: reiniciar o HMS não recria o schema e `SHOW DATABASES` / CREATE TABLE / leitura funcionam pelo shim Hive 4.1 |
| 1.7 | Smoke tests (pytest em container `tests`): S3 RW, Delta create/insert/update/time travel, catálogo HMS, executores distribuídos entre os workers ativos; casos de catálogo pelo shim Hive 4.1 (tabelas particionadas; CREATE → DESCRIBE EXTENDED → DROP → novo CREATE, para checar o transformador de metadados (metadata transformer) do Hive 4); ao fim da execução completa, o log do HMS não tem `ClassNotFoundException` nem `NoClassDefFoundError`; dados locais grandes demais via Connect (um `createDataFrame` acima do heap do driver, hoje cerca de 100 MB, causa OOM de heap no driver compartilhado, que reinicia e encerra todas as sessões): achar uma configuração do Spark que recuse o pedido com um erro claro e testá-la, ou registrar o limite como conhecido; medir o uso real de memória e atualizar o §4.1 e a tabela de memória da preparação do host | QA | AR | `just test` verde com e sem `scale` |
| 1.8 | CI (GitHub Actions): lint (hadolint, yamllint, shellcheck, ruff), `bake` (checkout com histórico completo, já que o `just build` deriva o `SOURCE_DATE_EPOCH` do histórico do git; os IDs das imagens construídas são registrados por commit), `docker compose up --wait` do núcleo (via `just up`), smoke tests, paridade bilíngue; `bootstrap-host.sh --dry-run` + testes de funções em containers Ubuntu 24.04/26.04 e Debian 12/13; lint do `versions.env` (formato e igualdade de valores escritos duas vezes, ex.: `<NAME>_VERSION` vs a tag em `<NAME>_IMAGE`); checagem de que os valores citados em `docs/reference/compatibility*.md` batem com o `versions.env`; varredura de vulnerabilidades de toda imagem construída (Trivy ou Grype travado), com os riscos aceitos listados na página de compatibilidade; verificação da assinatura cosign das imagens travadas que publicam assinatura (no mínimo o socket proxy); `renovate.json` com grupos (ex.: Spark + Delta + hadoop-aws juntos) e managers customizados que atualizam todas as linhas com a mesma versão | QA | RR, SR | Pipeline verde na branch `v2` |
| 1.9 | Docs EN/PT da fase 1: instalação (WSL, Linux, servidor na LAN), arquitetura, variáveis, comandos, **upgrade da 1.x** (parar a 1.x antes — mesmo nome de projeto Compose e mesmas portas; dump do Postgres, sync de dados do MinIO para o RustFS); acesso remoto antes da fase 5 = túnel SSH; README e README_PT | DW | DR, AR | Paridade 100%; todos os comandos testados; com as imagens já construídas, o `just up` funciona num host sem acesso à internet (servidor na LAN); a instalação começa pela preparação do host e o "próximos passos" do script de bootstrap é atualizado |
| 1.10 | Remoção do legado (CLI Python, templates, compose por tier, Makefile) | PE | AR | Nada no repositório referencia arquivos removidos |

### Fase 2 — Experiência Databricks

| ID | Tarefa | Executor | Revisores | Critério de aceite |
|---|---|---|---|---|
| 2.1 | Imagem Jupyter enxuta (uv, JupyterLab 4, `pyspark-client` 4.2.1, polars, duckdb, pandas, deltalake, jupyterlab-git), autenticação por token/senha; notebooks: quickstart, **demonstração de paralelismo com 1 e 2 workers**, Delta time travel; Delta em Python via SQL (MERGE, DESCRIBE HISTORY, RESTORE, OPTIMIZE, VACUUM, VERSION AS OF) — o Delta Connect não foi adotado na 1.5 (backlog); antes de adicionar esta terceira imagem, o `just build` passa a derivar o `SOURCE_DATE_EPOCH` e a revisão por target do bake (`images/<t>`, `conf/<t>`, `versions.env`, `docker-bake.hcl`), para que mudar uma imagem não reconstrua as outras | AE | RR, SR, DR | Notebooks rodam do zero; sem Java na imagem |
| 2.2 | Spark Declarative Pipelines: exemplo medallion (bronze/silver/gold) em `pipelines/`, `just pipeline-run` | SE | AR | Pipeline cria as 3 camadas de forma idempotente |
| 2.3 | Trino 484 (`sql`): catálogos `delta` e `hive` com S3 nativo, segredos via `${ENV:...}`, JVM dimensionada | AE | RR, SR | Trino lê e escreve as tabelas Delta criadas pelo Spark |
| 2.4 | Superset 6.1 (`bi`): imagem com drivers travados (`trino[sqlalchemy]`, psycopg), `superset-init` *one-shot*, conexão Trino provisionada | AE | RR, SR | Login funciona; dataset de exemplo consultável |
| 2.5 | Docs EN/PT da fase 2 | DW | DR | Paridade 100% |

### Fase 3 — Orquestração (Airflow 3.4)

| ID | Tarefa | Executor | Revisores | Critério de aceite |
|---|---|---|---|---|
| 3.1 | Imagem Airflow 3.4.0 com *constraints* oficiais + `uv.lock`, providers travados, `pyspark-client`; profile `orchestration`, LocalExecutor, banco `airflow` | OE | RR, SR | UI autenticada; `airflow dags list` sem erros |
| 3.2 | DAGs de exemplo: pipeline medallion (SDP), job PySpark via Spark Connect, manutenção Delta (OPTIMIZE/VACUUM), gatilho de benchmark via DockerOperator + `docker-socket-proxy` | OE | AR, SR | As 3 primeiras DAGs executam com sucesso; a de benchmark é concluída na fase 4 |
| 3.3 | Docs EN/PT + ADR da alternativa leve (Dagster) | DW | DR | Paridade 100% |

### Fase 4 — Laboratório de engines

| ID | Tarefa | Executor | Revisores | Critério de aceite |
|---|---|---|---|---|
| 4.1 | Dados: `tpchgen-cli` travado gera Parquet SF1 e SF10 em `s3://bench/tpch/sf{N}/` e em volume local; cópia Delta via Spark | BE | RR | Geração determinística (mesmo checksum por execução) |
| 4.2 | Harness `bench/` (Python, uv): interface `Engine` e adapters **Spark cluster (Connect)**, **Spark local**, **Polars**, **pandas**, **DuckDB**, **DataFusion**, **Daft**, **Sail** (compatível com Spark Connect, roda o mesmo código PySpark), **Trino**; 22 queries TPC-H em SQL + implementações DataFrame para Polars e pandas | BE | AR, RR | Todas as engines respondem às 22 queries no SF1 com resultados validados contra a referência |
| 4.3 | Runner isolado: imagem `bench` com limites idênticos de CPU e memória (cenário "1 worker" = 4 CPU/4 GB; "2 workers" = 8 CPU/8 GB); coleta tempo, CPU e pico de memória (cgroup `memory.peak`); N repetições, execução fria/quente; registra versões e hardware; resultados → tabela Delta `bench.results` + CSV | BE | AR, RR | Rodada completa reproduzível via `just bench` e via DAG do Airflow |
| 4.4 | Análise: notebook comparativo + dashboard no Superset | AE | DR | Gráficos por query, engine e escala |
| 4.5 | Metodologia EN/PT: regras de justiça, limitações (pandas só no SF1, overhead do Spark em dados pequenos), como adicionar uma engine | DW + BE | DR, AR | Paridade 100% |

### Fase 5 — Acesso remoto, segurança e Unity Catalog

| ID | Tarefa | Executor | Revisores | Critério de aceite |
|---|---|---|---|---|
| 5.1 | Gateway Caddy (`gateway`): um ponto de entrada, roteamento por caminho ou hostname, *basic auth* nas UIs sem autenticação, TLS (exigido pela autenticação por senha do Trino), proxy gRPC (h2c) do Spark Connect com autenticação por token | PE | SR, AR | Acesso de outro computador da LAN com tudo autenticado |
| 5.2 | Revisão de segurança completa (segredos, portas, imagens, permissões, socket do Docker) | SR | — | Nenhum achado bloqueante aberto |
| 5.3 | Prova de conceito Unity Catalog 0.7 (`uc`): Spark com catálogo de 3 níveis, managed tables, impacto em Trino e Superset; ADR de go/no-go | SE | AR, RR | ADR publicado em EN/PT com recomendação |
| 5.4 | Release 2.0.0: CHANGELOG EN/PT, tag, PR `v2` → `main` | orquestrador | todos | CI verde; checklist completo |

### Backlog (após a 2.0)

- MLflow 3 (com registro de modelos no Unity Catalog, se a PoC for aprovada).
- Delta Connect (API `DeltaTable` do Python via Spark Connect): JARs de servidor na imagem do Spark mais um override de lock para o `delta-spark` (JARs candidatos listados na página de compatibilidade).
- Imagens mais enxutas: trocar o bundle completo do AWS SDK v2 pelos módulos que o S3A usa; remover JARs pesados não usados da imagem do metastore depois dos testes de catálogo da 1.7.
- Substituições opcionais, travadas por checksum, de JARs empacotados com o Spark e apontados pelo Trivy (Jackson 2.21.7, snappy-java 1.1.10.9, lz4-java 1.11.4), cada uma mantida só se os smoke tests da 1.7 passarem (veja "Achados do Trivy aceitos" na página de compatibilidade).- dbt (adapter Spark).
- Spark 4.3 quando o Delta 4.5 for GA e o conector do UC suportar.
- Migração da documentação para o Zensical quando houver i18n nativo.
- Cache local de imagens (registry *pull-through*) para não depender de registries externos.

## 7. Agentes

Os agentes ficam em `.claude/agents/` e seguem `CLAUDE.md`.

| Agente | Tipo | Responsabilidade |
|---|---|---|
| `platform-engineer` | executor | Compose, rede, volumes, profiles, `justfile`, bootstrap do host, gateway, remoção do legado |
| `spark-engineer` | executor | Imagens Spark e Hive, cluster, Spark Connect, History Server, Delta, Declarative Pipelines, PoC do Unity Catalog |
| `analytics-engineer` | executor | Jupyter, Trino, Superset, notebooks e dashboards |
| `orchestration-engineer` | executor | Airflow, DAGs, integração com Spark Connect e benchmark |
| `benchmark-engineer` | executor | Dados TPC-H, harness, adapters de engines, runner isolado, metodologia |
| `docs-writer` | executor | Documentação EN + PT, ADRs, README, changelog |
| `version-researcher` | suporte | Resolve versões exatas, digests, checksums e compatibilidade; mantém `versions.env` |
| `qa-engineer` | suporte | Smoke tests, CI, execução real do ambiente e relatório de validação |
| `reproducibility-reviewer` | revisor | Versões travadas, digests, checksums, lockfiles, ausência de downloads em runtime |
| `security-reviewer` | revisor | Segredos, exposição na LAN, autenticação, privilégios, socket do Docker |
| `architecture-reviewer` | revisor | Aderência ao plano e às ADRs, simplicidade, portabilidade entre hosts, orçamento de memória |
| `docs-reviewer` | revisor | Paridade EN/PT, precisão técnica, comandos que funcionam |

## 8. Fluxo de trabalho (Definition of Done)

1. O **orquestrador** (sessão principal do Claude Code) cria a branch da tarefa a partir de `v2` (`task/<fase>.<id>-<slug>`, ex.: `task/1.2-rustfs`).
2. O **executor** implementa e entrega um relatório: arquivos alterados, como validou, pendências.
3. O **qa-engineer** valida no ambiente real: build, `docker compose up --wait`, smoke tests.
4. Os **revisores** rodam em paralelo:
   - `reproducibility-reviewer` e `architecture-reviewer`: sempre;
   - `security-reviewer`: quando a tarefa mexe em portas, segredos, imagens ou permissões;
   - `docs-reviewer`: quando a tarefa mexe em documentação.
5. Achados **BLOCKER** voltam ao executor; só os pontos bloqueantes são revisados de novo.
6. O orquestrador faz o **commit** (Conventional Commits em inglês, **sem coautoria**), faz o merge na `v2` e marca a tarefa no checklist abaixo.
7. Uma fase só fecha com CI verde e todos os critérios de aceite atendidos.
8. **Portão entre fases:** ao fechar uma fase, o orquestrador apresenta o resumo e **espera a aprovação explícita do dono do projeto** antes de iniciar a próxima.

Agentes **nunca** fazem commit, push ou alteram versões fora do `versions.env`.

## 9. Riscos e mitigação

| Risco | Mitigação |
|---|---|
| RustFS incompatível com algum comportamento do S3A/Delta | Teste dedicado na tarefa 1.2 antes de seguir; fallback SeaweedFS (ADR-001) |
| `hadoop-aws` diferente do Hadoop embutido no Spark | Verificação automática no build da imagem (tarefa 1.5) |
| Memória insuficiente com 16 GB | Limites por serviço, profiles, worker 2 desligado por padrão |
| Imagens removidas de registries (como aconteceu com o MinIO) | Digests + backlog de cache local de imagens |
| Airflow pesado demais | `airflow standalone` em um container; Dagster documentado como alternativa |
| Benchmark enviesado | Limites idênticos de recursos, validação de resultados, metodologia publicada |
| Socket do Docker exposto ao Airflow | `docker-socket-proxy` com permissões mínimas, só no profile `orchestration` |
| Unity Catalog imaturo | PoC isolada com decisão go/no-go antes de virar padrão |

## 10. Checklist de progresso

- [x] 0.1 Governança (CLAUDE.md, agentes, settings, plano)
- [x] 0.2 Bootstrap do host
- [x] 0.3 Resolução de versões e matriz de compatibilidade
- [x] 1.1 Esqueleto Compose + justfile + segredos
- [x] 1.2 RustFS + storage-init
- [x] 1.3 PostgreSQL 18.7
- [x] 1.4 Hive Metastore 4.2.1
- [x] 1.5 Imagem Spark 4.2.1
- [x] 1.6 Cluster Spark (Connect, History, scale)
- [ ] 1.7 Smoke tests
- [ ] 1.8 CI + Renovate
- [ ] 1.9 Docs da fase 1
- [ ] 1.10 Remoção do legado
- [ ] 2.1 Jupyter enxuto + notebooks
- [ ] 2.2 Declarative Pipelines
- [ ] 2.3 Trino 484
- [ ] 2.4 Superset 6.1
- [ ] 2.5 Docs da fase 2
- [ ] 3.1 Imagem Airflow 3.4
- [ ] 3.2 DAGs de exemplo
- [ ] 3.3 Docs da fase 3
- [ ] 4.1 Dados TPC-H
- [ ] 4.2 Harness + adapters
- [ ] 4.3 Runner isolado + resultados
- [ ] 4.4 Notebook e dashboard de análise
- [ ] 4.5 Metodologia
- [ ] 5.1 Gateway Caddy
- [ ] 5.2 Revisão de segurança
- [ ] 5.3 PoC Unity Catalog
- [ ] 5.4 Release 2.0.0

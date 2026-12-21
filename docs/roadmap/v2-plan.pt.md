# FlumenData 2.0 — Plano de modernização

> **Status:** aprovado para execução · **Branch de integração:** `v2` · **Atualizado em:** 2026-12-11
>
> Este documento é a fonte da verdade da migração 1.x → 2.0. Cada tarefa tem um agente executor, revisores e critério de aceite. A versão em inglês (`v2-plan.md`) deve ser mantida em paridade.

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
| ADR-002 | **Hive Metastore 4.2.1** nas fases 1–4; **Unity Catalog OSS 0.8** como prova de conceito na fase 5 | Unity Catalog já na fase 1; Iceberg + Lakekeeper/Polaris | HMS mantém o Trino 100% funcional (leitura e escrita Delta). O Trino open source removeu a integração com UC na versão 473; o UC é avaliado isoladamente antes de virar padrão |
| ADR-003 | **Spark 4.3.0 + Delta 4.5.0** (tarefa 2.6, 2026-12-15; a primeira versão desta decisão foi Spark 4.2.1 + Delta 4.4.1), com **Spark Connect** como porta de entrada (notebooks, pipelines, jobs do Airflow e gravação de resultados de benchmark passam por `sc://spark-connect:15002`); o Delta grava os commits no S3 com `io.delta.storage.S3LogStore`, definido explicitamente: uma criação condicional que o RustFS faz valer, então um segundo driver Spark que escreva mesmo assim colide e tenta de novo em vez de perder um commit; o Spark Connect continua sendo o escritor principal das tabelas compartilhadas. O Trino 484 também faz commit com escritas condicionais e pode escrever numa tabela que o Spark também escreve: um teste de corrida em 2026-12-15 não perdeu nenhum commit (limites no ADR-003); `UPDATE`, `DELETE` e `MERGE` podem falhar com um erro de conflito (nada se perde, o comando deve ser executado de novo). Qualquer outro escritor (um segundo driver Spark, uma engine do benchmark que não seja o Trino, qualquer engine sem escrita condicional) só escreve numa tabela compartilhada quando nada mais a escreve, e `VACUUM`, `RESTORE`, `REORG` e `ALTER` só rodam enquanto nada mais escreve a tabela | Spark 4.2.1 + Delta 4.4.1 (um minor atrás, com um único driver como escritor); a escolha automática do log store | O Delta 4.5 suporta o Spark 4.3. O log store S3 dele cria cada commit com `If-None-Match: *`, e o RustFS 1.0.7 responde 412 ao segundo escritor (testado), enquanto o da 4.4 só serializava commits dentro de uma JVM de driver. Explícito, porque a escolha automática recai no log store de driver único apenas com um aviso |
| ADR-004 | **Airflow 3.4** (LocalExecutor, profile `orchestration`) | Dagster, Prefect, Kestra | Preferência do usuário, mercado e analogia com Databricks Jobs. Roda num único container, sob um só limite de memória, com os quatro processos (api-server, scheduler, dag-processor, triggerer) sob um pequeno supervisor, e não com `airflow standalone`: no Airflow 3.4 esse comando só aceita o login de desenvolvimento e continua rodando quando um dos processos morre. Separar os componentes é opção documentada. Dagster fica documentado como alternativa leve |
| ADR-005 | **Um `compose.yaml` com `include` + `profiles`**, configs estáticas, credenciais via variáveis de ambiente, jobs de inicialização *one-shot*, `just` como CLI | Manter o CLI Python + 4 arquivos de compose | O Compose v5 já resolve ordem, healthcheck e inicialização. O CLI Python e a renderização de templates deixam de ser necessários |
| ADR-006 | **Reprodutibilidade**: `versions.env` + digests + `docker buildx bake` + `ADD --checksum` + `uv.lock` + Renovate + CI | Só fixar tags | Tags podem ser republicadas ou removidas (lição do MinIO); digests e checksums não mudam |
| ADR-007 | **2 workers Spark de 4 GB**, com o **worker 2 inativo por padrão** (profile `scale`) | 2 workers sempre ativos | Mostra o paralelismo do Spark sem estourar os 16 GB atuais do WSL. Ativado com uma flag quando a memória aumentar |
| ADR-008 | **Acesso remoto**: `BIND_ADDRESS` configurável (serviços com autenticação própria), `LOCAL_BIND_ADDRESS` (endpoints sem autenticação: UIs do Spark, Spark Connect, Trino — loopback por padrão), `GATEWAY_BIND_ADDRESS` (o endereço próprio do gateway, para a LAN ver só TLS) e `PUBLIC_HOST`; *reverse proxy* da UI do Spark; gateway Caddy opcional com autenticação (profile `gateway`) | Expor todas as portas com uma única variável | Servidor na LAN é um cenário de primeira classe; endpoints sem autenticação nunca chegam à LAN a não ser pelo gateway — um Spark Connect sem autenticação deixaria qualquer dispositivo da rede executar código com as credenciais S3 do workload |
| ADR-009 | **Benchmark**: dados TPC-H gerados com `tpchgen-cli`, harness próprio em Python, um cenário é um **orçamento total de CPU e memória** (`4x4`, `4x8`) para toda engine: o runner para as engines em processo, o cluster Spark inteiro (driver e worker) e o Trino redimensionados pelo `just bench-scenario` e verificados pelo runner; os mesmos arquivos Parquet de `s3://bench/tpch/sf{N}/` (decisão D8); só SF1 na v2 | Comparar sem limites | Comparação justa e repetível; resultados gravados em tabela Delta |
| ADR-010 | **Docs**: Material for MkDocs + `mkdocs-static-i18n`, travados via `uv` | Migrar já para Zensical | O Zensical ainda não tem i18n nativo; migrar quando tiver |
| ADR-011 | **Python 3.13 em todo lugar onde o PySpark roda** (workers e servidor Connect, Jupyter, Airflow, bench, testes). A imagem do Spark usa a variante oficial sem Python mais o CPython 3.13 do python-build-standalone (com checksum) | Python 3.10 da imagem oficial do Spark | O Python 3.10 perdeu suporte em out/2026 e o Airflow 3.4 exige 3.11+. Cliente e servidor precisam da mesma versão menor do Python para UDFs. O Superset é independente (Python 3.12) porque nunca executa PySpark |

As decisões completas ficam em `docs/adr/` (EN + PT), uma por arquivo: as ADRs implementadas nas fases 0–1 são escritas na tarefa 1.9; as seguintes, junto com as tarefas que as implementam.

## 4. Arquitetura-alvo

Para a arquitetura como foi lançada, veja a página de [Arquitetura](../getting-started/architecture.md); esta seção é o plano de 2026-12-11.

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
        UC[Unity Catalog 0.8 · uc]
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

| Serviço | Profile | Limite de memória | Ocioso (MiB) | Pico em `just test` (MiB) | Observação |
|---|---|---|---|---|---|
| postgres | núcleo | 512 MB | ≈ 118 | 133 | bancos separados: `metastore`, `superset`, `airflow`, `unitycatalog` (o último fica vazio se o profile `uc` não roda) |
| rustfs | núcleo | 1 GB | ≈ 112 | 310 | buckets `lakehouse`, `storage`, `spark-events`, `bench`; limite `RUSTFS_MEM_LIMIT`, 512 MB até 2026-12-15. Com 6 cores por worker, 512 MB travaram as leituras até o kernel matar o RustFS (dois workers: `OPTIMIZE ZORDER` em 1218 s, contra 34 s com 1 GB); use 2 GB acima de 4 cores por worker. As rodadas de benchmark (tarefa 4.3) rodam com 2 GB: o `just bench-scenario` define `RUSTFS_MEM_LIMIT=2g` só para aquele comando (nunca no `.env`; o `just up` volta ao padrão), e toda rodada registra o limite em bytes que o RustFS tinha quando o contêiner do runner foi criado (o `just bench` o cria para a rodada; no caminho da DAG é o valor da chamada do `just bench-create`, não o do início da rodada). Nas rodadas de referência (SF1 completo, os nove engines, 2026-12-19) o working set amostrado teve pico de 592 MiB (4x4, pela DAG) e 184 MiB (4x8) e o `memory.peak` do kernel foi 680 e 308 MiB |
| storage-init | núcleo (*one-shot*) | 128 MB | — | — | cria os buckets e o usuário de workload com privilégio mínimo, e termina |
| postgres-init | núcleo (*one-shot*) | 128 MB | — | — | cria/atualiza de forma idempotente os papéis e bancos de cada serviço a cada `up`, e termina |
| hive-metastore | núcleo | 1 GB | ≈ 414 | 578 | schema via `schematool`, healthcheck TCP na 9083 |
| spark-master | núcleo | 512 MB | ≈ 274 | 284 | UI com *reverse proxy* habilitado; o non-heap é limitado e a JVM enxerga 2 processadores, como no History Server (`x-spark-daemon` em `compose/spark.yaml`). Mais alto em 2026-12-16: veja `spark-history e spark-master` abaixo |
| spark-worker-1 | núcleo | 4 GB + 512 MB | ≈ 316 | 3153 | limite `SPARK_WORKER_MEM_LIMIT`; um executor com heap de 3 GB (`SPARK_EXECUTOR_MEMORY`, que é também o que o worker oferece) + off-heap limitado + workers Python + daemon; 2–4 cores (`SPARK_WORKER_CORES`). O pico é de antes do teste de spill de 2026-12-15; com esse teste na suíte o container chega ao limite: até 4122 MiB de memória de processo (com o swap), e a maior parte do resto é cache de páginas (veja `spark-worker-N` abaixo) |
| spark-connect | núcleo | 2,75 GB | ≈ 611 | 2176 | driver das sessões (heap de 1,25 GB + off-heap limitado; `MALLOC_ARENA_MAX=2`, veja abaixo); alocação dinâmica a partir de 0 executores libera os ociosos |
| spark-history | núcleo | 768 MB | ≈ 601 | 642 | logs de evento em `s3a://spark-events/`, com rotação a cada 10 MB e apagados após 14 dias; no máximo 10 aplicações em memória. Com o Spark 4.3 e mais logs de evento guardados (tarefa 2.6): 673 ocioso, 681 no máximo, pico do cgroup de 686 (89% do limite), nenhum restart. Mais alto em 2026-12-16: veja `spark-history e spark-master` abaixo |
| jupyterlab | núcleo | 1 GB | ≈ 74–92 | 132 | sem Java/Spark local; só na rede dos clientes. O `memory.peak` do container (cgroup) fica em 229–272 MiB durante o `just test`. Durante o `just test-notebooks` (os quatro notebooks de exemplo, o `04_stress_test` na escala 0.02; o DataFrame pandas de 70 MB do quickstart) o `scripts/ci/measure-memory.sh` numa stack nova lê uso (sem o cache de páginas inativo) de 80 MiB ocioso e no máximo 502 MiB (49% do limite), `memory.peak` do cgroup de 905 MiB (88%: conta o cache de páginas e toda a vida do container; depois de várias execuções de notebooks seguidas chegou a 1 GiB, o limite, provavelmente cache de páginas; não medido naquela sessão), swap 0, nenhum OOM kill, nenhum restart, nenhum alerta NEAR LIMIT |
| **Subtotal núcleo** | | **≈ 12 GiB** (11 GiB sem o jupyterlab) | ≈ 2,2–2,5 GiB (sem o jupyterlab) | ≈ 7,1 GiB (soma dos máximos por serviço, 7276 MiB, com o spark-worker-1 em 3153, antes do teste de spill; sem o jupyterlab e os testes) | os limites são tetos; o uso medido cabe num host de 16 GB |
| tests (*one-shot*) | `test` | 2 GB | — | 1138 | pytest do `just test` (o `memory.peak` do kernel, 1134–1138 MiB, 55% do limite; a amostragem vê 692–1134); só na rede dos clientes; existe apenas enquanto os testes rodam |
| pipeline (*one-shot*) | `pipeline` | 512 MB | — | — | `just pipeline-run`: um cliente do Spark Connect (o Python da imagem Spark, sem JVM); não faz parte do `just test`; existe só enquanto um pipeline roda, pico ≈ 88 MiB (amostrado com `docker stats` durante o `just pipeline-run`); o trabalho em si roda no spark-connect e nos workers (medido na tarefa 2.2: spark-connect ≈ 1,0 GiB durante a primeira execução e 1,25 GiB retidos depois da segunda, worker 1 ≈ 1,7 GiB) |
| spark-worker-2 | `scale` | 4 GB + 512 MB | ≈ 323 | 2679 | igual ao worker 1; ativar com mais memória |
| trino | `sql`, `bi` | 3 GB | ≈ 1310–1992 | 2225 | heap fixo em 1536 MiB (`conf/trino/jvm.config`); em repouso 1314–1809 MiB em duas leituras de um Trino recém-iniciado (60 s depois de `just up sql`, uma consulta `tpch`); cerca de 1,8 GiB logo depois de uma suíte completa; `memory.peak` do kernel 1904 MiB (62% do limite), heap 1536 MiB; WSL2, VM de 24 GiB, 2026-12-14, tarefa 2.3. Os maiores valores são de core + `bi` (tarefa 2.4): 1941–1992 MiB em repouso, 2207 MiB durante um `just test` completo e 2225 MiB logo depois dele, `memory.peak` do kernel 2463 MiB (80% do limite) |
| superset | `bi` | 1 GB | ≈ 423–445 | 480 | gunicorn com 2 workers; o `just up bi` também sobe o Trino sozinho (o `trino` tem `profiles: [sql, bi]`), então o `bi` não precisa do `sql` na linha de comando; o `memory.peak` do kernel foi 651 MiB (64% do limite) num `just test` completo; 427 MiB logo depois do `up`; tarefa 2.4 |
| superset-init | `bi` (one-shot) | 768 MB | — | 246 | `superset db upgrade`, admin, `superset init`, a conexão e os datasets do Trino provisionados, e então termina; o valor é o pico amostrado num banco já existente (o que o `just up bi` encontra em toda subida depois da primeira). Um banco novo é coberto por outra medição, não por esta: na sessão s3 da tarefa 2.4 um banco novo terminou dentro de 768 MiB com o conjunto de pacotes anterior (antes das atualizações dos pacotes da base), e toda execução `bi` da CI começa de um banco novo, então essa entrada prova de novo que ele termina dentro do limite |
| airflow | `orchestration` | 1,5 GB | ≈ 778–826 | 953 | quatro processos em um container, LocalExecutor, no máximo duas tarefas por vez (`parallelism` 2). Depois de cada uma de três execuções completas seguidas do `just test` (3.4.1) a memória dos processos (`anon`) foi 883, 891 e 893 MiB, sem swap; o `memory.peak` do kernel foi 1239 MiB, 81% do limite, com o cache de páginas. Duas tarefas PySpark ao mesmo tempo levaram o `anon` a 1129 MiB e três a 1247 MiB, e por isso o `parallelism` é 2. O pico amostrado e os valores de tarefas em paralelo são da 3.4.0; tarefa 3.1 |
| airflow-init | `orchestration` (one-shot) | 768 MB | — | 183 | `airflow db migrate` e o usuário admin, e então termina; o valor é o `memory.peak` do kernel num banco vazio (167 MiB num banco já existente), medido com a 3.4.0 |
| docker-socket-proxy | `orchestration` | 64 MB | ≈ 3 | 7,1 | permite ao Airflow iniciar e acompanhar o container de benchmark que o Compose criou, e nada mais; amostrado com `docker stats` (2026-12-17, tarefa 3.2): 5,3 MiB durante uma rodada de benchmark, 7,1 MiB depois de duas execuções completas do `just test` |
| bench-datagen | `bench` | 1,5 GB (`BENCH_DATAGEN_MEM_LIMIT`) | — | — | one-shot (`just bench-data`): gera os arquivos TPC-H, envia e registra as tabelas; RSS de cerca de 0,73 GB no SF10 (tpchgen-cli 514 MB, o processo Python 220 MB); o `memory.peak` do cgroup é 1537 MB, o próprio limite, porque o cache de páginas conta; medido na tarefa 4.1 (SF10 em 75 s) |
| bench runner | `bench` | o orçamento TOTAL do cenário, igual para toda engine: `bench-runner` 4 CPUs / 4 GB (cenário 4x4), `bench-runner-2` 4 CPUs / 8 GB (4x8). Enquanto uma rodada roda, o `just bench-scenario` faz o cluster Spark INTEIRO caber no mesmo orçamento (números em `bench/scenarios/<cenário>.env`: driver `spark-connect` com 1 CPU e 1280 MiB (4x4, heap de 512 MiB) ou 2 GiB (4x8, heap de 1536 MiB), UM worker de 3 CPUs, 3 cores de executor e 2816 MiB (4x4, heap do executor de 1600 MiB) ou 6 GiB (4x8, heap de 4608 MiB), sem swap; um heap é o que sobra depois da memória nativa medida (driver cerca de 520 MiB, worker cerca de 900 MiB) e de uma margem de cerca de 300 MiB; o heap do driver do 4x8 é a exceção (2048 MiB menos 1536 MiB deixa 512 MiB, abaixo dos cerca de 520 MiB de memória nativa; 1827 de 2048 MiB de memória anônima na rodada de referência, sem morte); o worker do 4x4 usou 2683-2703 MiB de memória anônima de 2816 com o heap do executor em 1792 MiB (margem de só cerca de 120 MiB, 159-206 eventos de `memory.max`), então o heap baixou para 1600 MiB; nenhum cenário usa o `spark-worker-2`) e dá ao Trino o orçamento inteiro (4 CPUs, 4 ou 8 GB, heap de 75%); o runner recusa uma rodada cujos servidores não correspondem | — | rodada completa do SF1 (nove engines), WSL2 com 24 GiB, 2026-12-19, as rodadas de referência (commit `f83a5a4`); working set amostrado / `memory.peak` do kernel (com page cache) / memória anônima, em MiB: **4x4, pela DAG com o Airflow no ar**: trino 3782 / 3802 / 3749 de 4096 (92%), spark-worker-1 2571 / 2816 / 2421 de 2816 (86%; 190 eventos de `memory.max`), spark-connect 1076 / 1085 / 1059 de 1280 (83%), RustFS 592 / 680 / 184 de 2048, spark-master 422 (fora do orçamento), a VM inteira com no máximo 11339 usados de 24445; **4x8, com o `just bench` e o Airflow desligado**: trino 4519 / 4534 / 4486 de 8192 (55%), spark-worker-1 5184 / 5262 / 5125 de 6144 (83%), spark-connect 1851 / 1854 / 1827 de 2048 (89%), RustFS 184 / 308 / 172, a VM inteira com no máximo 14325 usados de 24445. Nenhum serviço reiniciou nem foi morto por falta de memória (OOM), e nenhum usou swap, nas duas rodadas. A memória das engines dentro do processo (o container do runner) está nas linhas de resultado (`peak_rss_mib`, `cgroup_memory_peak_mib`), não nestes números: o limite dele é o orçamento do cenário. O processo filho do Daft na Q21 terminou com -9 no 4x4 (um resultado registrado); no 4x8 as 22 consultas rodaram. Um driver de 1 GiB foi morto (4 vezes com heap de 768 MiB, uma vez com heap de 512 MiB, memória anônima de 991-998 MiB) antes da divisão acima | executado sob demanda (`just bench`, ou a DAG do benchmark), um cenário por vez; as rodadas de referência levaram 927 s (4x4, pela DAG) e 902 s (4x8, `just bench`, com a carga incluída). A afirmação sobre 16 GB é "pensado para hosts de 16 GB; medido num host de 24 GiB": é sobre o uso medido, não sobre os limites, e não foi provada num host de 16 GB (veja o backlog): os limites são 17,75 GiB com o `just bench` (núcleo + `sql` + o runner de 4 GB), 16,0 GiB com jupyterlab e spark-history parados, cerca de 20,1 GiB no caminho da DAG (com o Airflow e o proxy do socket); o uso medido da VM inteira foi de no máximo 11339 MiB (11,1 GiB) no 4x4 pelo caminho da DAG e 14325 MiB (14,0 GiB) no 4x8 com o `just bench`. O 4x8 exige o host de 24 GB |
| caddy | `gateway` | 128 MB | ≈ 25 | 32 | o gateway da tarefa 5.1: 25,1 MiB logo depois de subir, 27,3 MiB no pico amostrado durante um `just test` completo no modo gateway com `bi` e `orchestration` no ar (pico de 28-32 MiB nas execuções do QA, pico do cgroup de 40 MiB, cerca de 25% do limite); o limite é os 128 MB do plano; com `cpus: 1`, uma enxurrada de senhas erradas o mantém na cota e o `/healthz` responde em cerca de 1,5 s em vez de 4 ms; WSL2, 2026-12-20 |
| unity-catalog | `uc` | 1 GB | ≈ 328–360 | 369 | experimental, desligado por padrão (tarefa 5.3, [ADR-012](../adr/0012-unity-catalog.md)); heap de 512 MB e off-heap limitado (`images/unitycatalog/entrypoint.sh`). Execuções de exploração (as tabelas e consultas da tarefa, não o `just test`): 328–358 MiB ocioso, 357–408 MiB depois do uso, `memory.peak` do kernel de 500 MiB (com o cache de páginas, 49% do limite). Execução completa do QA (`just up uc sql`, `just test -m "not large"`): 360 MiB ocioso, 364 MiB depois da suíte, `memory.peak` de 387100672 bytes (369 MiB). `docker stats` e cgroup, WSL2 com 24 GiB, 2026-12-20. O profile soma 1 GiB de limite e cerca de 0,4 GiB de uso |

**Combinações recomendadas:**

- **16 GB (hoje):** núcleo + `orchestration`, núcleo + `sql`, ou núcleo + `bi` (que inclui o Trino). Os limites são tetos, mas o núcleo mais `sql` e `bi` não deixa folga para outro profile num host de 16 GB: 12288 + 3072 + 1024 MiB = 16384 MiB = 16 GiB de limites (cerca de 16,1 GiB com o `caddy`). A base é o núcleo em 12 GiB, com o JupyterLab (2.1) incluído. O `just test` soma 2 GiB do container de testes (núcleo + `sql` + testes = 17 GiB de limites), mas os limites são tetos: o QA mediu núcleo + `sql` sob o `just test` completo, mais pesado que o `just test -m "not large"`, e a VM inteira usou no máximo cerca de 9,9 GiB, então núcleo + `sql` + `just test -m "not large"` cabe num host de 16 GB (veja "Uso medido" abaixo). Rodar o módulo `large` com o `sql` parado é uma margem de segurança, não uma necessidade medida (o JupyterLab, cerca de 0,5 GiB de uso e 0,9 GiB de pico do cgroup, não estava nessa execução); a CI faz o mesmo.
- **`bi` em hosts de 16 GB:** liberado desde 2026-12-16, quando a entrada `bi` da CI (núcleo + `bi`, a cada push, o pipeline de exemplo e `-m "not large"`) passou num runner de 16 GB com os limites padrão (job "Stack + smoke tests (core + bi)", pela primeira vez na execução 49791947131; na execução 49807000970, toda verde, o runner inteiro usou no máximo 9588 de 15983 MiB (amostrado), sem swap). Os limites de núcleo + `bi` somam 16 GiB (12 + 3 + 1), 18 GiB com o container de testes; o uso medido (o item "Núcleo + `bi`" abaixo) é bem menor. Nem `orchestration` nem `scale` junto com ele, e o módulo `large` com o `bi` parado.
- **Rodada de benchmark 4x4 em 16 GB (pelo uso medido, não pelos limites):** núcleo + `sql`, sem `bi` nem `scale`; acrescente `orchestration` só para o caminho da DAG; sem sessões de notebook durante a rodada; no WSL suba a `memory` do `.wslconfig` para cerca de 13-14 GB. Os limites somam mais de 16 GiB (veja a linha `bench runner`), então isso se apoia nos picos medidos de um host de 24 GiB e não foi executado em 16 GB.
- **`uc` (experimental, tarefa 5.3):** núcleo + `uc` soma 13 GiB de limites (15 GiB com o container de testes) e cabe num host de 16 GB; núcleo + `uc` + `sql` soma 16 GiB (o QA o rodou com `just test -m "not large"` num host de 24 GiB); núcleo + `uc` + `orchestration` soma cerca de 14,6 GiB (16,6 GiB com o container de testes); núcleo + `uc` + `bi` soma 17 GiB, mais que 16 GiB.
- **24 GB ou mais:** tudo, incluindo `bi` e `scale` (worker 2). Medido com os dois workers, a máquina usou cerca de 10,5 GiB durante o `just test` (isso inclui os 1,7–1,8 GiB que a VM usa sem nenhum container).

**Uso medido (tarefa 1.7).** Método: `just down`, `just up`, 60 s de repouso (ocioso), depois `scripts/ci/measure-memory.sh run -- just test` duas vezes seguidas, amostrando o `docker stats` a cada 2 s (a coluna Pico é o maior *working set* amostrado numa execução medida) e lendo o `memory.peak` do kernel de cada container. Host: WSL2, VM de 24 GiB, 32 CPUs, 7 GiB de swap, em 2026-12-13. Os valores são MiB de *working set* (memória do cgroup sem o cache de páginas inativo), exceto o container de testes (o `memory.peak` do kernel) e os valores da máquina (`free -m`, coluna `used`, maior amostra da execução). Valores finais, medidos depois da rodada de correções da revisão com `MALLOC_ARENA_MAX=2` em todo papel JVM e com os limites finais: uma stack nova (60 s de repouso), um `just test` de aquecimento e depois a execução medida; a coluna Ocioso é a maior leitura em repouso numa stack nova e a coluna Pico o maior valor amostrado em todas as medições com stack nova (dois métodos, mesmo host).

- **Ocioso:** cerca de 2,2–2,5 GiB para o núcleo inteiro (2278 e 2585 MiB em duas medições); cerca de 2,5 GiB com `scale` (2523 MiB).
- **Sob `just test`:** cerca de 8,9 GiB usados pela máquina com um worker e cerca de 10,5 GiB com dois. Isso inclui cerca de 1,7–1,8 GiB que a VM usa sem nenhum container (1722 MiB com o núcleo, 1864 MiB com `scale`), então a stack em si (container de testes incluído) soma cerca de 7,2 e 8,7 GiB. A soma dos máximos por serviço na tabela é de cerca de 7,1 GiB sem o container de testes; os valores da máquina foram medidos antes de o master ser limitado (ele usava cerca de 420 MiB), então são um limite superior um pouco conservador, cerca de 0,1–0,15 GiB acima; todas as execuções passaram (73 passed, 1 skipped, 3 xfailed sem `scale`; 74 passed, 3 xfailed com ele), sem reinício, sem morte por falta de memória, sem swap. Com `scale` os dois workers dividem as tarefas: o worker 2 tem pico de 2011–2679 MiB amostrados (até 58% do limite), e o worker 1 fica dentro da faixa de 2453–3153 MiB nos dois profiles.
- **Núcleo + `sql` (tarefa 2.3).** O QA rodou o `just test` completo (com o módulo `large`; 11 testes do Trino, antes das correções da revisão) sob o `scripts/ci/measure-memory.sh` no núcleo + `sql`, com um worker e sem o JupyterLab: 84 passed, 1 skipped, 3 xfailed. A soma dos picos amostrados por serviço foi 9006 MiB, com o container de testes; o `used` da máquina chegou a 10143 MiB. Nenhum reinício, nenhum OOM kill. Essa execução é um limite superior para o `just test -m "not large"`, que a CI roda na entrada `sql`; desde a tarefa 2.4 essa entrada roda só no agendamento semanal e nas execuções manuais, e a entrada `bi` (que também sobe o Trino) roda a cada push e pull request; depois das correções a execução do `sql` deu 82 passed, 1 skipped, 3 xfailed. Mesmo host e método de cima (WSL2, VM de 24 GiB, 2026-12-14).
- **Núcleo + `bi` (tarefa 2.4).** O `just up bi` sobe o núcleo, o Trino e o Superset. Limites: núcleo 12 GiB (com o JupyterLab) + trino 3 GiB + superset 1 GiB = 16 GiB; 18 GiB com o container de testes (2 GiB); os 0,75 GiB do `superset-init` são de um one-shot que já terminou quando os testes rodam. Medido com o `scripts/ci/measure-memory.sh` em 2026-12-15 (WSL2, VM de 24 GiB, um worker, JupyterLab no ar): em repouso 2326 MiB só o núcleo e 4717 MiB núcleo + `bi` (superset 423, trino 1950; o working set da stack, 10 serviços). No `just test` completo (com o módulo `large`; 149 testes, 144 passed, 1 skipped, 3 xfailed, 1 failed: um teste que pedia ao Trino um caminho que não existe no Trino 484, corrigido depois) a soma dos picos amostrados foi 9594 MiB, com o container de testes (597 MiB amostrados): superset 454 MiB (o `memory.peak` do kernel 651 MiB, 64% de 1024), trino 2207 MiB (cgroup 2423 MiB, 79% de 3072), spark-worker-1 2410, spark-connect 2113. Nenhum reinício, nenhum OOM kill, swap 0, nenhum alerta do script. O `used` da máquina não foi amostrado nessa execução: some os 1,7–1,8 GiB que a VM usa sem nenhum container para comparar com um host. O `superset-init` foi medido num banco já existente (pico de 246 MiB de 768); um banco novo terminou dentro de 768 MiB numa sessão anterior da tarefa (s3, com o conjunto de pacotes anterior), e toda execução `bi` da CI começa de um banco novo, então essa execução é a evidência para um banco novo. O `just test` completo foi executado de novo depois da correção: 150 testes, 146 passed, 1 skipped, 3 xfailed, nenhum falhou; 4684 MiB em repouso e 9651 MiB na soma dos picos, a menos de 1% dos valores acima. Em 2026-12-16, com o teste de spill na suíte, três execuções completas com núcleo + `bi` deram, cada uma, 149 passed, 1 skipped, 3 xfailed: 5167–5334 MiB em repouso numa stack nova, 11949–12760 MiB na soma dos picos e no máximo 12669 MiB (12,4 GiB, amostrado) usados pela VM inteira, dos quais 6030–6496 MiB já antes de uma execução numa stack nova.
- **Núcleo + `orchestration` (tarefa 3.1).** Limites: núcleo 12 GiB (com o JupyterLab) + airflow 1,5 GiB = 13,5 GiB; 15,5 GiB com o container de testes; os 0,75 GiB do `airflow-init` são de um one-shot que já terminou. Medido em 2026-12-16 (Airflow 3.4.0, WSL2, VM de 24 GiB, um worker) durante o `just test` completo, com o módulo `large`: a VM inteira usou 4607 MiB em repouso e no máximo 10778 MiB (amostrado). Nenhum reinício, nenhum OOM kill; o swap da VM subiu de 301 para 786 MiB.
- **spark-connect** era o mais apertado nas execuções da tarefa 1.7 (em 2026-12-16 o worker e o History Server chegaram mais perto dos seus limites, veja abaixo): o driver mantém o heap e a memória nativa que tomou, cerca de 80% do limite. Depois da suíte ele tinha 2495 MiB de memória anônima mais 260 MiB em swap contra o limite anterior de 2,5 GiB (ele atingiu o limite 4821 vezes, sem morte só porque o host tem swap). Causa raiz, medida com Native Memory Tracking em três execuções seguidas de `just test` (feitas sob um limite temporário de 3,5 GiB, e por isso os 2,9 a 3,1 GiB abaixo ficam acima do limite de 2,5 GiB): o NMT ficou estável (cerca de 2,1 GiB commitados) enquanto a memória anônima do container subiu de 2,9 para 3,1 GiB e continuou subindo (threads de 621 para 663; um único processo Python de 46 MiB), então o crescimento é memória nativa de `malloc` fora da contabilidade da JVM, retida pelas arenas por thread da glibc (8 por core de CPU, no host de 32 CPUs em que foi medido). `MALLOC_ARENA_MAX=2` achata a curva. Ele vale para todo papel JVM (master, workers, Spark Connect, History Server e Hive Metastore), a partir de uma única definição compartilhada, e todos os valores atuais (a tabela e os valores pós-correção) foram medidos com ele ligado. O spark-connect fica em 2,07, 2,10 e 2,13 GiB de memória anônima depois das execuções 1 a 3, e o limite agora é de **2,75 GiB**: as execuções finais têm pico de 2129–2176 MiB amostrados (76–77%) e 2159–2283 MiB pelo `memory.peak` do kernel (77–81%), com 0 de swap. Os mesmos workers passaram de 3,1, 4,0 e 4,2 GiB de memória anônima (pico no limite de 4,5 GiB) para 1,7, 2,3 e 2,3 GiB, então o limite deles continua. A flag de diagnóstico do NMT foi removida.
- **spark-history e spark-master** com uma aplicação Connect que executou 48.000 tarefas (o log de eventos com rotação fica em torno de 10–20 MB: o History Server o compacta, então um log de 100 MB nunca se acumula) e cuja página o History Server carregou: o history tem pico de 642 MiB amostrados e 700 MiB pelo `memory.peak` do kernel, de 768 (heap limitado a 384 MiB, teto de cerca de 675 MiB). O master agora tem 263–284 MiB de *working set* (cerca de 55–57% de 512 MiB; o `memory.peak` do kernel é de no máximo 294 MiB), limitado por construção: o master e os daemons dos workers rodam com `-XX:+ExitOnOutOfMemoryError -XX:MaxMetaspaceSize=128m -XX:ReservedCodeCacheSize=48m -XX:MaxDirectMemorySize=64m -XX:ActiveProcessorCount=2` (o bloco `x-spark-daemon`), tetos de 3 a 6 vezes o que a JVM usa (metaspace de 41,5 MiB e code cache de 8 MiB, medidos com `jcmd`). Antes do limite ele ficava em 300–430 MiB e o `memory.peak` do kernel dele tocou o limite uma vez, sem morte por falta de memória. Os limites continuam. O `scripts/ci/measure-memory.sh` agora informa reinícios e mortes por falta de memória (`OOMKilled` e `oom_kill` do `memory.events`) e sinaliza qualquer *working set* a 90% do limite ou mais; as execuções finais não mostraram nenhum. Em 2026-12-16 (Spark 4.3.0, `just test` completo com núcleo + `bi`) o master marcou 404 MiB em repouso e o `memory.peak` dele chegou ao limite de 512 MiB, por causa do cache de páginas: o `anon` foi de no máximo 298 MiB, 58% do limite. O History Server marcou 680 MiB em repouso e no máximo 700 MiB, 91% do limite (com o alerta `NEAR LIMIT`), com `memory.peak` de 757 MiB; o que o ocupa não foi medido. Nenhum dos dois teve swap em uso, reinício ou OOM kill.
- **spark-worker-N** (depois da correção com `MALLOC_ARENA_MAX=2`) tem picos que variam entre execuções, de 2453–3153 MiB de *working set* e 2479–3216 MiB pelo `memory.peak` do kernel, 54–70% do limite de 4,5 GiB; sem swap, sem morte. Essas execuções são anteriores ao teste de spill (`test_serialized_cache_larger_than_memory_spills_instead_of_killing_executors`, no módulo `large` desde 2026-12-15), que põe em cache mais dados do que a memória de armazenamento do executor comporta, e o Spark grava o resto em disco. Com ele, um `just test` completo leva o container ao limite, e o `scripts/ci/measure-memory.sh` pode marcá-lo com `NEAR LIMIT`. O que ocupa o limite foi lido do `memory.stat` do cgroup a cada meio segundo, aproximadamente, em 2026-12-16 (núcleo + `bi`): a memória de processo (memória anônima, `anon`) tem pico de 3974 MiB, 86% do limite, e a maior parte do resto é cache de páginas (arquivos em cache), que o kernel pode tomar de volta quando um processo precisa do espaço. Uma segunda execução completa na mesma stack, com o swap desligado para o container, também passou: o `anon` chegou a 3882 MiB, mais 240 MiB que tinham ido para o swap na primeira execução, 4122 MiB ou 89% do limite no total. Nenhuma das duas teve OOM kill ou reinício, e o log do worker não tem nenhum executor encerrado. Somando a memória do kernel (cerca de 120 MiB), a segunda execução precisou de até cerca de 4240 MiB, o que deixa cerca de 365 MiB de folga. Por essa soma, o worker também cabe no limite num host sem swap, mas isso não foi testado: 240 MiB continuaram em swap. A memória de processo (com o swap) também estava maior no fim da segunda execução do que no da primeira, 4122 contra 3996 MiB; não foi medido se ela continua crescendo com mais execuções. A JVM do daemon do worker em si tem cerca de 290 MiB (RSS), e o executor soma cerca de 1,7 GiB enquanto os testes rodam; os cores que o worker registra continuam em `SPARK_WORKER_CORES` (o `--cores` é explícito, então `-XX:ActiveProcessorCount=2` não os altera). Antes da correção ele ficava no limite com 3,1, 4,0 e 4,2 GiB de memória anônima (o mesmo crescimento das arenas da glibc, não cache de páginas).
- **container de testes:** ele chegou primeiro a 2030 de 2048 MiB (o `toPandas()` de 256 MB e um `collect()` de 2 milhões de linhas, cujos objetos `Row` custam cerca de 1 KiB cada no cliente). O `collect()` agora tem 1 milhão de linhas, mantendo o propósito (um resultado de muitas linhas pequenas devolvido em fluxo); o `toPandas()` de 256 MB continua (ele é maior que uma mensagem gRPC de 128 MiB). A suíte inteira agora tem pico de 1134 a 1138 MiB (o `memory.peak` do kernel, 55% do limite). Os 1,5 GiB vistos para o módulo de dados grandes sozinho vêm de uma execução anterior e separada desse módulo, antes de o `collect()` cair para 1 milhão de linhas; por isso não são comparáveis com o valor da suíte inteira, e os 1134–1138 MiB são o valor atual. O limite de 2 GB continua: ele deixa cerca de 45% de folga para outros hosts. Para o CI, núcleo + `scale` (14,5 GiB de limites com os executores reduzidos) + testes soma 16,5 GiB de limites; uso medido na CI em 2026-12-16 (execução 49807000970): no máximo 9433 de 15701 MiB (amostrado) mais 553 MiB de swap no núcleo com o `just test` completo, e 9588 de 15983 MiB (amostrado) em núcleo + `bi` com `-m "not large"`; no WSL, núcleo + `scale` usou cerca de 10,5 GiB.
- Um upload pelo Connect (`createDataFrame`) custa cerca de 8 vezes o seu tamanho em heap do driver enquanto é carregado: 96 MB funcionam num driver recém-iniciado e matam um que já atendeu a suíte, então o servidor rejeita uploads acima de 64 MiB (`spark.sql.session.localRelationSizeLimit`; um cliente pode aumentar o limite na própria sessão, então ele é uma proteção contra acidentes, não uma fronteira de segurança); uma relação de milhões de linhas estreitas ainda esgota o heap abaixo desse limite. Dados maiores vão por S3/Parquet.

No WSL, a memória disponível é definida em `%UserProfile%\.wslconfig` (`memory=24GB`, por exemplo). Em Linux nativo, vale a RAM da máquina.

## 5. Estrutura-alvo do repositório

```
compose.yaml                # ponto de entrada: include + profiles
compose/                    # fragmentos por domínio
  storage.yaml  catalog.yaml  spark.yaml  notebooks.yaml  pipelines.yaml  tests.yaml
  sql.yaml  bi.yaml  orchestration.yaml  bench.yaml  gateway.yaml  uc.yaml
  gateway-mode.yaml         # NÃO é include: entra no COMPOSE_FILE pelo `just gateway-on` (ADR-005, ADR-008)
versions.env                # ÚNICA fonte de versões, digests e checksums
.env.example                # configuração do host: caminhos, portas, BIND_ADDRESS, PUBLIC_HOST, memória
docker-bake.hcl             # build de todas as imagens
images/                     # um diretório por imagem (Dockerfile + pyproject.toml/uv.lock quando houver Python)
  spark/  hive/  tests/  jupyter/  superset/  airflow/  bench/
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
| 1.2 | Storage: RustFS + `storage-init` (CLI `rc` embutido no RustFS: buckets + usuário de workload com privilégio mínimo; workloads nunca recebem as credenciais root) | PE | RR, SR | Buckets e usuário de workload criados de forma idempotente; teste S3A (escrita, leitura, multipart, rename de diretório) passando a partir de um container Spark **com a chave da carga de trabalho** — o go/no-go do RustFS da ADR-001 |
| 1.3 | PostgreSQL 18.7: volume em `/var/lib/postgresql`, bancos e usuários separados por serviço | PE | SR, RR | `metastore`, `superset` e `airflow` existem com credenciais próprias |
| 1.4 | Hive Metastore 4.2.1: imagem construída sobre `HIVE_RUNTIME_BASE_IMAGE` (JRE Temurin corrigido) copiando Hive/Hadoop do estágio `apache/hive` travado; JDBC e `hadoop-aws` via `ADD --checksum`; usuário não-root `hive`; remoção dos JARs do Hadoop que o metastore não usa (ex.: avro 1.9.2, netty 4.1.100); `schematool`; healthcheck TCP; porta 9083 nunca publicada | SE | RR, SR, AR | Reinício não recria schema; `SHOW DATABASES` via Spark funciona |
| 1.5 | Imagem Spark 4.2.1 (java21, variante sem Python do sistema + CPython 3.13 conforme ADR-011): JARs embutidos com checksum (Delta 4.4.1, hadoop-aws = Hadoop da imagem, AWS SDK v2, JDBC); dependências Python dos executores (pandas, pyarrow, numpy) via `uv.lock`; usuário não-root; **verificação no build** de que `hadoop-aws` = Hadoop embutido; decidir Delta Connect / `DeltaTable` em Python (página de compatibilidade, itens B.8 e C.1) | SE | RR, SR | Nenhum `spark.jars.packages` nem `metastore.jars maven`; o build falha se as versões divergirem |
| 1.6 | Serviços Compose: `hive-metastore` (depende de postgres-init + storage-init, 9083 nunca publicada) e o cluster — master, worker 1, worker 2 (`scale`), Spark Connect (15002), History Server (logs de evento com rotação, para o driver de longa duração do Connect aparecer), *reverse proxy* da UI, alocação dinâmica com *shuffle tracking*; memória de workers e driver dimensionada para que daemon + heap do executor + overhead + Python caibam no limite de cada container; configs montadas somente leitura a partir de `conf/`, para que edições valham ao reiniciar; endurecimento (`no-new-privileges`, `cap_drop: ALL`, `read_only: true` com tmpfs de tamanho limitado apenas em `/tmp`; `/opt/spark/work-dir` — para onde a imagem já aponta `SPARK_LOG_DIR`, `SPARK_WORKER_DIR` e `SPARK_PID_DIR` — é um volume nomeado por serviço, e `spark.local.dir` (shuffle, spill), `fs.s3a.buffer.dir` (buffers de upload do S3A) e o `java.io.tmpdir` do driver do Connect (staging de uploads), definidos em `conf/spark/spark-defaults.conf`, apontam para armazenamento em disco dentro dele, nunca para tmpfs; HMS e RPC do Spark na rede `cluster`, da qual participam só o HMS, os papéis do Spark e os seus backends (RustFS, PostgreSQL), sendo o Spark Connect o único papel do Spark também na rede dos clientes; `spark.authenticate` com segredo (`SPARK_AUTH_SECRET`) gerado pelo `gen-secrets.sh`, que o entrypoint da imagem Spark grava, na partida do container, numa cópia do diretório de configuração em tmpfs, nunca numa linha de comando (o History Server, que não faz RPC do Spark, não o recebe); os serviços Spark rodam com o uid de execução da imagem, nunca como root ou 185, e mantêm o `HADOOP_USER_NAME` da imagem; valem as condições obrigatórias H1–H6 dos achados do Trivy aceitos na página de compatibilidade); `just up` usa `docker compose up -d --wait` (timeout `WAIT_TIMEOUT`, padrão de 300 s); o paliativo `scripts/wait-stack.sh` foi removido | SE | AR, RR, SR | Com `scale` ativo, a UI mostra 2 workers; sessão via Connect cria tabela Delta; executores ociosos são liberados; uma consulta com shuffle pesado termina sem o container ser morto por falta de memória; **critérios de execução da tarefa 1.4**: reiniciar o HMS não recria o schema e `SHOW DATABASES` / CREATE TABLE / leitura funcionam pelo shim Hive 4.1 |
| 1.7 | Smoke tests (pytest em container `tests`, profile `test`, só na rede dos clientes): S3 RW, Delta create/insert/update/time travel, catálogo HMS, executores distribuídos entre os workers ativos; casos de catálogo pelo shim Hive 4.1 (tabelas particionadas; CREATE → DESCRIBE EXTENDED → DROP → novo CREATE; rename, drop e truncate de tabelas gerenciadas, que funcionam porque o transformador de metadados (metadata transformer) do Hive 4 está desligado em `conf/hive/metastore-site.xml`; um banco criado com `LOCATION` explícito mantém uma limitação do Hive 4.2.1, documentada e coberta por três xfails estritos, o terceiro sendo o novo CREATE bloqueado depois de um DROP); ao fim da execução completa, o log do HMS não tem `ClassNotFoundException` nem `NoClassDefFoundError`; dados locais grandes demais via Connect: o servidor recusa uma relação local acima de 64 MiB com um erro claro (`spark.sql.session.localRelationSizeLimit`) em vez de deixar o driver compartilhado esgotar o heap (um cliente pode aumentar o limite na própria sessão, então ele é uma proteção contra acidentes, não uma fronteira de segurança; veja o §4.1), e um teste cobre isso; `MALLOC_ARENA_MAX=2` em todo papel JVM (master, workers, Spark Connect, History Server, Hive Metastore) impede o crescimento da memória nativa entre execuções; uso real de memória medido (`scripts/ci/measure-memory.sh`) e o §4.1 e a tabela de memória da preparação do host atualizados. Entregue junto, no lado do CI: Docker e Compose travados nos runners com ferramentas estritas, uma entrada semanal `scale` na matriz do job de stack, e a aceitação do Trivy para a imagem de testes (H7 na página de compatibilidade) | QA | AR | `just test` verde com e sem `scale` |
| 1.8 | CI (GitHub Actions): lint (hadolint, yamllint, shellcheck, ruff), `bake` (checkout com histórico completo, já que o `just build` deriva o `SOURCE_DATE_EPOCH` do histórico do git; os IDs das imagens construídas são registrados por commit), `docker compose up --wait` do núcleo (via `just up`), smoke tests, paridade bilíngue; `bootstrap-host.sh --dry-run` + testes de funções em containers Ubuntu 24.04/26.04 e Debian 12/13; lint do `versions.env` (formato e igualdade de valores escritos duas vezes, ex.: `<NAME>_VERSION` vs a tag em `<NAME>_IMAGE`); checagem de que os valores citados em `docs/reference/compatibility*.md` batem com o `versions.env`; varredura de vulnerabilidades de toda imagem construída (Trivy ou Grype travado), com os riscos aceitos listados na página de compatibilidade; verificação da assinatura cosign das imagens travadas que publicam assinatura (no mínimo o socket proxy); `renovate.json` com grupos (ex.: Spark + Delta + hadoop-aws juntos) e managers customizados que atualizam todas as linhas com a mesma versão | QA | RR, SR | Pipeline verde na branch `v2` |
| 1.9 | Docs EN/PT da fase 1: instalação (WSL, Linux, servidor na LAN), arquitetura, variáveis, comandos, **upgrade da 1.x** (parar a 1.x antes — mesmo nome de projeto Compose e mesmas portas; dump do Postgres, sync de dados do MinIO para o RustFS); acesso remoto antes da fase 5 = túnel SSH; README e README_PT | DW | DR, AR | Paridade 100%; todos os comandos testados; com as imagens já construídas, o `just up` funciona num host sem acesso à internet (servidor na LAN); a instalação começa pela preparação do host e o "próximos passos" do script de bootstrap é atualizado; limites conhecidos voltados ao usuário: a regra 64 MiB / linhas estreitas / S3-Parquet para dados locais via Connect, "rode `just test` com a stack ociosa ou com `-m "not large"`", e a limitação do `LOCATION` explícito (novo CREATE bloqueado e como se recuperar), além do registro na ADR-002 do transformador de metadados desligado e dessa limitação |
| 1.10 | Remoção do legado (CLI Python, templates, compose por tier, Makefile); o `just build` deriva o `SOURCE_DATE_EPOCH` e a revisão por target do bake (`images/<t>`, `conf/<t>`, `versions.env`, `docker-bake.hcl`), para que mudar uma imagem não reconstrua as outras (movido da 2.1: a imagem de smoke tests da 1.7 já é uma terceira imagem); o epoch e a revisão por target vêm só das entradas que cada target consome, incluindo apenas as chaves do `versions.env` que ele usa, tiradas da definição do bake (args e labels de `docker buildx bake --print <target>`) e não de uma segunda lista mantida à mão, para que um comentário ou um pin sem relação não reconstrua nada; `just up` e `just test` pulam o build quando as imagens locais já trazem o label da revisão calculada e essa revisão é um commit limpo (nem `-dirty` nem `unknown`; do contrário constroem como hoje), para que a CLI funcione offline sem cache de build; fechar a lacuna de sensibilidade ao cache achada na 1.9: `ARG SOURCE_DATE_EPOCH` no estágio `hive-dist` da imagem do Hive e o `COPY --from=venv` da imagem de testes movido para baixo do seu primeiro `RUN` que depende do epoch (regra: nenhum `COPY --from` antes do primeiro `RUN` que depende do epoch de um estágio final); limpar o cache de build local e o da CI antes de registrar os digests de referência, uma vez, depois que a correção do cache entrar, e na CI trocando o prefixo da chave de cache; atualizar as opções 1 e 2 da instalação e a ADR-006 (decisão 6 e a lacuna conhecida) | PE | AR, RR | Nada no repositório referencia arquivos removidos; um teste de regressão de cache desatualizado sobre todos os targets do grupo padrão passa (um script, comparado com `--metadata-file` e `scripts/ci/record-images.sh compare`, que roda toda semana ao lado do `scripts/ci/repro-check.sh`): (1) build 1 com `--no-cache` em qualquer epoch, (2) `E2=$(( $(date +%s)+1 ))` e depois `sleep 2`, (3) build 2 com cache em `SOURCE_DATE_EPOCH=E2`, (4) build 3 com `--no-cache` em `E2` com `GIT_REVISION` constante, (5) os digests dos builds 2 e 3 são iguais; um commit que muda só um comentário do `versions.env`, ou uma chave que nenhum target usa, deixa a revisão e o digest de todos os targets inalterados, e uma mudança em `images/hive` muda só os do hive; com as imagens já construídas, `just up` e `just test` funcionam sem rede e sem cache de build (depois de `docker builder prune -af`, com a rota padrão removida como no teste offline da 1.9) |

### Fase 2 — Experiência Databricks

| ID | Tarefa | Executor | Revisores | Critério de aceite |
|---|---|---|---|---|
| 2.1 | Imagem Jupyter enxuta (uv, JupyterLab 4, `pyspark-client` 4.2.1, polars, duckdb, pandas, deltalake, jupyterlab-git); autenticação por uma senha que o usuário escolhe e pode trocar (`just jupyter-password`; o `just init` gera uma aleatória só quando nenhuma foi definida; sem token para copiar nem modo sem autenticação); o VS Code pode usar o servidor como servidor Jupyter existente (os kernels dele, com a mesma senha); notebooks: quickstart, **demonstração de paralelismo com 1 e 2 workers**, Delta time travel; Delta em Python via SQL (MERGE, DESCRIBE HISTORY, RESTORE, OPTIMIZE, VACUUM, VERSION AS OF) — o Delta Connect não foi adotado na 1.5 (backlog); a derivação do `SOURCE_DATE_EPOCH` e da revisão por target é feita na 1.10 | AE | RR, SR, DR | Notebooks rodam do zero; sem Java na imagem; o quickstart mostra `LOCAL_RELATION_SIZE_LIMIT_EXCEEDED` e o caminho por S3/Parquet; os notebooks nunca criam schemas com `LOCATION` explícito; a extensão Jupyter do VS Code conecta ao servidor com a senha e roda um notebook no kernel dele |
| 2.2 | Spark Declarative Pipelines: exemplo medallion (bronze/silver/gold) em `pipelines/`, `just pipeline-run` | SE | AR | Pipeline cria as 3 camadas de forma idempotente; os pipelines nunca criam schemas com `LOCATION` explícito |
| 2.3 | Trino 484 (`sql`): catálogos `delta` e `hive` com S3 nativo, segredos via `${ENV:...}`, JVM dimensionada | AE | RR, SR | Trino lê e escreve as tabelas Delta criadas pelo Spark |
| 2.4 | Superset 6.1 (`bi`): imagem com drivers travados (`trino[sqlalchemy]`, psycopg), `superset-init` *one-shot*, conexão Trino provisionada | AE | RR, SR | Login funciona; dataset de exemplo consultável |
| 2.5 | Docs EN/PT da fase 2, incluindo o uso do VS Code com o servidor JupyterLab e o benchmark do notebook de teste de estresse em quatro tamanhos de cluster | DW | DR | Paridade 100% |
| 2.6 | Spark 4.3.0 + Delta 4.5.0 (aprovado pelo dono em 2026-12-15): novas versões travadas e `pyspark-client` 4.3.0 nas imagens Spark, Jupyter e tests; `spark.delta.logStore.s3a.impl=io.delta.storage.S3LogStore` definido explicitamente; testes da escrita condicional contra o armazenamento de objetos, do log store e de `REORG TABLE ... APPLY (PURGE)`; ADR-003 emendado (decisão 5 substituída; decisão 2 mantida, com outro motivo), limitação conhecida SPARK-62332 | SE | RR, SR, AR, DR | O RustFS responde 412 à segunda criação condicional (também depois de um restart); dois drivers Spark que anexam à mesma tabela não perdem commit; `just test` (core, e com `sql`), `just test-notebooks` e `just pipeline-run` (duas vezes) passam; tabelas escritas pela 4.4.1 são lidas e escritas pela 4.5.0, tabelas da 4.5.0 são lidas pelo Trino e pela 4.4.1; nenhum achado HIGH/CRITICAL fora dos aceitos no scan |

### Fase 3 — Orquestração (Airflow 3.4)

| ID | Tarefa | Executor | Revisores | Critério de aceite |
|---|---|---|---|---|
| 3.1 | Imagem Airflow 3.4.1 com *constraints* oficiais + `uv.lock`, providers travados, `pyspark-client`; profile `orchestration`, LocalExecutor, banco `airflow` | OE | RR, SR | UI autenticada; `airflow dags list` sem erros |
| 3.2 | DAGs de exemplo: pipeline medallion (SDP), job PySpark via Spark Connect, manutenção Delta (OPTIMIZE/VACUUM), gatilho de benchmark pelo `docker-socket-proxy` (o Airflow inicia um container que o Compose criou; ele nunca cria um, porque um container com opções livres equivale a root no host) | OE | AR, SR | As 3 primeiras DAGs executam com sucesso; a de benchmark é concluída na fase 4; uma DAG que escreve tabelas Delta repete somente erros de conflito do Delta, um número limitado de vezes (uma nova tentativa no nível da tarefa poderia gravar um `INSERT` duas vezes); toda escrita dá a mesma tabela quando roda duas vezes, porque o Airflow executa de novo uma tarefa depois de uma parada ou queda, mesmo sem novas tentativas; a DAG de manutenção roda `VACUUM` só enquanto nada mais escreve a tabela (ADR-003); o proxy do socket fica numa rede interna própria, compartilhada só com o `airflow` |
| 3.3 | Docs EN/PT + ADR-004 (o login, o supervisor, o limite único de memória e a alternativa leve, o Dagster) | DW | DR | Paridade 100%; no README, na página inicial e na de arquitetura, o Airflow entra no diagrama da situação atual e deixa de ser roxo no da proposta |

### Fase 4 — Laboratório de engines

| ID | Tarefa | Executor | Revisores | Critério de aceite |
|---|---|---|---|---|
| 4.1 | Dados: `tpchgen-cli` travado gera Parquet SF1 e SF10 em `s3://bench/tpch/sf{N}/` e em volume local; os mesmos arquivos registrados como tabelas Parquet EXTERNAS `bench_tpch_sf{N}.<table>` no metastore pelo Spark Connect (sem cópia Delta, decisão D8); uma chave S3 somente leitura limitada a `bench/tpch/`, criada pelo storage-init | BE | RR | Geração determinística (mesmo checksum por execução); as contagens de linhas batem pelo Spark Connect e pelo Trino; a chave somente leitura é recusada em tudo fora de `bench/tpch/` |
| 4.2 | Harness `bench/` (Python, uv): interface `Engine` e adapters **Spark cluster (Connect)**, **Spark local**, **Polars**, **pandas**, **DuckDB**, **DataFusion**, **Daft**, **Sail** (compatível com Spark Connect, roda o mesmo código PySpark), **Trino**; 22 queries TPC-H em SQL + implementações DataFrame para Polars e pandas | BE | AR, RR | Todas as engines respondem às 22 queries no SF1 com resultados validados contra a referência (feito: 8 de 9 com 22/22; Trino 21/22 com a memória de query padrão do stack, Q21 passa para a 4.3) |
| 4.3 | Runner isolado: imagem `bench` com limites idênticos de CPU e memória (cenário `4x4` = 4 CPU/4 GB; cenário `4x8` = 4 CPU/8 GB, que substituiu "2 workers" = 8 CPU/8 GB por decisão do dono em 2026-12-18); coleta tempo, CPU e pico de memória (cgroup `memory.peak`); N repetições, execução fria/quente (fria é a repetição 1 de uma consulta: um processo novo para os engines do runner; para o Spark Connect e o Trino, a primeira execução numa sessão nova de cliente, num servidor que já executou SQL, porque uma instrução sem cronometragem, `SELECT count(*) FROM nation`, roda logo antes da vez de cada servidor); registra versões e hardware; resultados → tabela Delta `bench.results` + CSV; uma rodada é descrita por um arquivo do repositório e os containers dela são criados pelo Compose, porque a DAG do Airflow só pode iniciá-los, sem parâmetros | BE | AR, RR | Rodada completa reproduzível via `just bench` e via DAG do Airflow; Q21 do Trino validada no SF1 em pelo menos um cenário (no 4x4 ela passa ou fica registrada como acima do limite de memória, sob uma regra de memória fixada antes da execução) |
| 4.4 | Análise: notebook comparativo + dashboard no Superset | AE | DR | Gráficos por query, engine e escala |
| 4.5 | Metodologia EN/PT: regras de justiça, limitações (pandas só no SF1, overhead do Spark em dados pequenos), como adicionar uma engine | DW + BE | DR, AR | Paridade 100%; o laboratório de benchmark entra no diagrama da situação atual e deixa de ser roxo no da proposta, como na 3.3 |

### Fase 5 — Acesso remoto, segurança e Unity Catalog

| ID | Tarefa | Executor | Revisores | Critério de aceite |
|---|---|---|---|---|
| 5.1 | Gateway Caddy (`gateway`): um ponto de entrada, roteamento por caminho ou hostname, *basic auth* nas UIs sem autenticação, TLS (exigido pela autenticação por senha do Trino), proxy gRPC (h2c) do Spark Connect com autenticação por token; Superset atrás do gateway: o `ProxyFix` (`ENABLE_PROXY_FIX`: o endereço do cliente para o limite de tentativas de login, o esquema e o host) só é ligado quando o gateway é o único caminho até o Superset (porta 8088 não publicada), e o `Host` que o cliente envia precisa ser `PUBLIC_HOST`, `localhost` ou um endereço IP (o gateway não o reescreve; a proteção de Host do `conf/superset/superset_config.py` responde 400 a qualquer outro nome; veja o ADR-008). Airflow atrás do gateway: a mesma regra vale para o `Host` (`conf/airflow/flumendata_auth.py`), o `[api] base_url` é o endereço público, enquanto o `[core] execution_api_server_url` continua em `localhost` (é o que as tarefas usam), e o api-server só confia nos cabeçalhos de proxy quando a porta 8085 não é publicada. | PE | SR, AR | Acesso de outro computador da LAN com tudo autenticado |
| 5.2 | Revisão de segurança completa (segredos, portas, imagens, permissões, socket do Docker) | SR | — | Nenhum achado bloqueante aberto; as quatro imagens baseadas em Ubuntu (Spark e bench em jammy, Hive e Unity Catalog em noble) atualizam o `libsqlite3-0` (USN-9511-1); as imagens do Hive e do Unity Catalog têm a correção do Ubuntu para o CVE-2026-150246 (o jammy, base do Spark e do bench, não é afetado) |
| 5.3 | Prova de conceito Unity Catalog 0.8 (`uc`): Spark com catálogo de 3 níveis, managed tables, impacto em Trino e Superset; ADR de go/no-go | SE | AR, RR | ADR publicado em EN/PT com recomendação |
| 5.4 | Release 2.0.0: CHANGELOG EN/PT, tag, PR `v2` → `main` | orquestrador | todos | CI verde; checklist completo; sobra um só diagrama de arquitetura, porque a proposta passa a ser o que roda (o Unity Catalog só fica nele se o ADR da 5.3 o recomendar); antes do PR, o `stale-cache-check.sh` e o `repro-check.sh` pegam os jars do espelho do Maven como o `build-cached.sh` (os jobs semanais começam a rodar quando o workflow chega ao `main`, e o Maven Central recusa runners hospedados) |

### Backlog (após a 2.0)

- Superset: `allow_multi_catalog` da conexão provisionada do Trino (desligado hoje), para que uma só conexão mostre todos os catálogos que o usuário pode ler.
- Superset: TCP keepalive no listener do gunicorn, para que um cliente que sumiu não prenda uma vaga de conexão de um worker que não é mais reciclado (veja `images/superset/serve.sh`).
- MLflow 3 (com registro de modelos no Unity Catalog, se o Unity Catalog virar go pelo ADR-012).
- Unity Catalog para SQL e BI: dois testes curtos sobre o profile `uc`.
  - O teste 1 verifica o primeiro item de "O que mudaria a resposta" no [ADR-012](../adr/0012-unity-catalog.md#what-would-change-the-answer). O teste 2 é uma rota que o ADR não considerou.
  - Registrar os dois resultados no ADR-012. Um teste que passe é uma entrada para um novo go/no-go, não um go: os outros motivos do no-go continuam valendo.
  1. **O Trino lê o UC pelo endpoint Iceberg REST que o UC expõe.** Usar tabelas Delta que também gravam metadados Iceberg (UniForm), gerenciadas e externas, no RustFS. A prova de conceito não tentou essa rota. Segurança, porque a API do UC não tem autorização (H13):
     - todo usuário do Trino alcançaria as tabelas do UC, inclusive os usuários do Superset e o usuário do gateway;
     - então incluir o catálogo no `conf/trino/rules.json` (só leitura para `superset`), dar ao Trino a chave S3 de leitura e revisar a H13 de novo.

     Registrar quais propriedades de tabela o UniForm exigiu nas tabelas gerenciadas (as tabelas gerenciadas do UC são gerenciadas pelo catálogo, com deletion vectors, row tracking, column mapping e checkpoints v2) e se o ADR-003 precisa de uma emenda.
  2. **Um Spark Thrift Server (HiveServer2, JDBC) como segundo banco do Superset, ao lado do Trino.** Ele recebe o catálogo UC e `spark.sql.defaultCatalog=uc`. Testar o SQL Lab e um dashboard sobre uma tabela gerenciada do UC, e um join com uma tabela do Hive Metastore. Verificar:
     - a memória dele contra o orçamento de 16 GB, por ser uma segunda aplicação Spark sempre ligada ao lado do Spark Connect;
     - se a imagem do Spark tem o módulo do Thrift Server;
     - que o Superset precisa de um driver HiveServer2, de uma mudança no lock dele e de uma nova varredura, além de um novo tipo de conexão, o que reabre a H9 (só PostgreSQL e Trino);
     - a autenticação: nenhuma por padrão (dá para configurar LDAP ou uma personalizada). O servidor fica na rede interna, com as portas nunca publicadas. Ele só pode ficar atrás do gateway com o transporte HTTP;
     - uma conexão só de leitura no Superset (sem DML pelo SQL Lab), porque o Thrift Server é um segundo driver Spark e o ADR-003 mantém o Spark Connect como o gravador das tabelas compartilhadas;
     - a capacidade de executor: ele divide o executor do único worker padrão com o Spark Connect (ADR-007), então as consultas dele ficam na fila atrás das sessões de notebook.

     O Trino não consegue consultar através do Thrift Server, porque não tem conector HiveServer2.
- Delta Connect (API `DeltaTable` do Python via Spark Connect): JARs de servidor na imagem do Spark mais um override de lock para o `delta-spark` (JARs candidatos listados na página de compatibilidade).
- Imagens mais enxutas: trocar o bundle completo do AWS SDK v2 (também o de 690 MB da imagem do bench) pelos módulos que o S3A usa; remover JARs pesados não usados da imagem do metastore depois dos testes de catálogo da 1.7.
- Substituições opcionais, travadas por checksum, de JARs empacotados com o Spark e apontados pelo Trivy (Jackson 2.21.7, snappy-java 1.1.10.9, lz4-java 1.11.4), cada uma mantida só se os smoke tests da 1.7 passarem (veja "Achados do Trivy aceitos" na página de compatibilidade).
- Um heap maior para o driver do Spark Connect quando a memória permitir (isso elevaria a proteção de 64 MiB para uploads).
- dbt (adapter Spark).
- VS Code além do servidor JupyterLab (2.1): um ambiente cliente local do Spark Connect travado (o jeito de trabalhar do Databricks Connect) e um devcontainer sobre a imagem do Jupyter.
- Endurecimento do JupyterLab (revisões da 2.1): extensões do DuckDB embutidas na imagem (httpfs, delta) com checksums do `versions.env`, ou a instalação automática de extensões desligada; uma chave S3 própria dos notebooks (lê o lakehouse, escreve só no rascunho `storage/`) no lugar da chave de workload; um endereço de bind opcional para o JupyterLab, separado do `BIND_ADDRESS`.
- Memória do JupyterLab (revisões da 2.5): um limite de memória do JupyterLab configurável no `.env`, mantendo 1 GiB como padrão para que o orçamento de 16 GB se sustente, com uma nota sobre como aumentá-lo em hosts maiores; e uma decisão sobre encerrar kernels ociosos automaticamente (`cull_idle_timeout`).
- Teste de corrida entre Spark e Trino (2.5): trazer os scripts das sessões de 2026-12-15 para `tests/`, atrás de um marcador que o `just test` não executa por padrão, para que a repetição pedida pelo ADR-003 não dependa de nada fora do repositório.
- Notebook de início rápido (revisão da 2.5): a célula c09 de `notebooks/examples/01_quickstart.ipynb` ainda diz que as tabelas Delta compartilhadas são escritas somente pelo Spark Connect; reescrevê-la para a regra do ADR-003 (vale para clientes de notebook, mas não é a regra inteira).
- Migração da documentação para o Zensical quando houver i18n nativo.
- Cache local de imagens (registry *pull-through*) para não depender de registries externos.
- Benchmark (revisões da 4.3): o layout dos cenários é um arquivo por cenário (`bench/scenarios/*.env`, feito); o uid 10004 do usuário de execução como uma variável de bake compartilhada pelas imagens bench e airflow; apagar o Parquet em staging depois de um upload verificado; um aquecimento mais pesado, que rode código de varredura e agregação numa tabela média que não seja a `lineitem`; registrar o tempo de atividade de cada servidor na verificação antes da rodada; um limite de tempo no aquecimento e no retrato do Spark depois da rodada; um teste unitário de `_run_engine` com o Trino (aquecimento antes da leitura do cgroup e do amostrador); rodar uma rodada sob um limite real de 16 GB antes de a documentação afirmar 16 GB; autenticação por token no Spark Connect e autenticação no Trino em toda a stack (fase 5, G4); incluir o volume `airflow-logs` nas varreduras de segredos.
- Benchmark (segundas revisões da 4.3): ler e verificar ao vivo os limites de memória e de memória mais swap do driver do Spark e do Trino, como no RustFS; registrar o caminho de execução (`just bench` ou a DAG), os serviços que rodam ao lado da rodada e as versões do Docker Engine e do Compose; a memória do RustFS por cenário em `bench/scenarios/*.env` como fonte única; digests de `conf/trino-scenario` e `conf/spark` na proveniência; o `just up` derivar os serviços de cenário do rótulo em vez de uma lista fixa; pular no carregamento uma rodada interrompida cujas linhas já estão todas na tabela; um teste de que os digests do pacote em shell e em Python coincidem; opcionalmente uma tarefa observadora separada em vez de falhar o carregador; o carregador abrir cada diretório de rodada com `O_DIRECTORY|O_NOFOLLOW` e ler relativo a ele (`dir_fd`).
- Benchmark (revisões da 4.4 e da 4.5): o notebook avisa quando o `warm_up.status` de uma rodada exibida não é `ok`; o comentário em `bench/flumendata_bench/runner.py` (o aquecimento) diz "Delta log", mas as tabelas do benchmark são Parquet externo; medir o driver do Spark Connect com 1 CPU contra um sem limite (não foi medido, e por isso a metodologia diz isso).
- Benchmark (revisões da 4.5): refazer o cálculo do heap do driver do `4x8` (1536 MiB num container de 2048 MiB deixa menos que a memória nativa medida do driver, de cerca de 520 MiB; o driver ficou em 89% do limite na rodada de referência) ou confirmá-lo em mais rodadas, e corrigir o comentário em `bench/scenarios/4x8.env:6` ("Heaps follow the rule of 4x4.env").
- Varredura de segurança (revisão do hotfix do SQLite): restringir as linhas de SO do `.trivyignore.yaml` por pacote (`purls`, por exemplo `pkg:deb/debian/libsqlite3-0`) em vez de só por imagem e SO.
- Varredura de segurança (revisões da tarefa 5.2): cerca de 60 achados MEDIUM nas imagens baseadas em Ubuntu que o Ubuntu já corrigiu (um upgrade completo a partir do snapshot travado); uma verificação, no build, do `USER` não-root da imagem do Hive (`images/hive` não tem `verify-build.sh`); garantir que as fontes do apt venham só do snapshot (`sources.list.d` vazio, ou a origem do candidato); o `gen-trivyignore` recusar um marcador de prazo fora da célula Decision, e linhas datadas mais linhas sem data que se sobrepõem para um mesmo ID; o `check-pins` exigir `pull_policy: never` nas imagens `flumendata.local/*`; um digest mais novo da imagem do PostgreSQL (o binário `gosu` tem um achado CRITICAL de Go; o CVE-2026-6653 do libxml2 ainda não tem correção).
- Verificações (revisões da tarefa 5.4):
  - Um lint que garanta que todo script que o CI executa pelo caminho mantém o modo 100755 no índice do git. Uma edição feita no Windows por `\\wsl.localhost` derruba o bit, e o `just lint` não percebe.
  - `check-pins`: os serviços cliente (`jupyterlab`, `superset`, `airflow`) nunca entram na rede `cluster`, e os serviços do Hive e do Spark mantêm `read_only` (H1 e H3).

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
| Airflow pesado demais | todos os processos em um container, no máximo duas tarefas por vez; Dagster documentado como alternativa |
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
- [x] 1.7 Smoke tests
- [x] 1.8 CI + Renovate
- [x] 1.9 Docs da fase 1
- [x] 1.10 Remoção do legado
- [x] 2.1 Jupyter enxuto + notebooks
- [x] 2.2 Declarative Pipelines
- [x] 2.3 Trino 484
- [x] 2.4 Superset 6.1
- [x] 2.5 Docs da fase 2
- [x] 2.6 Spark 4.3.0 + Delta 4.5.0
- [x] 3.1 Imagem Airflow 3.4
- [x] 3.2 DAGs de exemplo
- [x] 3.3 Docs da fase 3
- [x] 4.1 Dados TPC-H
- [x] 4.2 Harness + adapters
- [x] 4.3 Runner isolado + resultados
- [x] 4.4 Notebook e dashboard de análise
- [x] 4.5 Metodologia
- [x] 5.1 Gateway Caddy
- [x] 5.2 Revisão de segurança
- [x] 5.3 PoC Unity Catalog
- [x] 5.4 Release 2.0.0

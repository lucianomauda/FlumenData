# Histórico de mudanças

As mudanças de cada versão do FlumenData. As decisões por trás delas estão nas [Decisões de Arquitetura](adr/index.md); as tarefas e os critérios de aceite estão no [plano FlumenData 2.0](roadmap/v2-plan.md).

## 2.0.0

O FlumenData 2.0.0 reconstrói a stack da 1.x: um núcleo reprodutível, as ferramentas de uma plataforma de dados gerenciada sobre ele, um laboratório de benchmark de engines e um gateway autenticado para a rede local. A versão recebe a tag `v2.0.0`.

### Destaques

- **Um núcleo reprodutível.** RustFS (S3), PostgreSQL, Hive Metastore e um cluster Spark 4.3.0 com Delta Lake 4.5.0 e o Spark Connect como porta de entrada. Toda imagem é travada por tag e digest, todo JAR e binário por checksum, as versões de imagens, JARs, binários e ferramentas do host são declaradas no `versions.env`, e as dependências Python são travadas com hashes ([ADR-006](adr/0006-reproducibility.md)).
- **A experiência Databricks.** JupyterLab com notebooks de exemplo (o VS Code também pode usá-lo), Spark Declarative Pipelines, Trino e Superset.
- **Orquestração.** Airflow com quatro DAGs de exemplo.
- **Um laboratório de engines.** As mesmas 22 consultas derivadas do TPC-H em nove engines, com um só orçamento de CPU e memória ([metodologia](benchmark/methodology.md)).
- **Um host ou vários.** O mesmo repositório roda no WSL2, no Linux bare-metal e em um servidor Linux headless na sua rede local; um gateway Caddy (`just gateway-on`) é o caminho recomendado de entrada pela rede local: o único com TLS e, além de um túnel SSH, o único para os endpoints sem login próprio (UIs do Spark, Spark Connect, Trino). Os serviços com login próprio também podem ser publicados na rede local com `BIND_ADDRESS` ([Acesso remoto](getting-started/remote-access.md), [um túnel SSH](getting-started/remote-access.md#ssh-tunnel), [na rede local em HTTP puro](getting-started/remote-access.md#lan)).
- **Documentação em inglês e em português**, com a mesma estrutura e o mesmo conteúdo.

### Mudanças incompatíveis com a 1.x

Não existe upgrade in-place. [Atualizando da 1.x](getting-started/upgrade-from-1x.md) mostra como instalar a 2.0 ao lado da 1.x, levar o banco do metastore e os objetos e aposentar a 1.x. O que muda:

- **A linha de comando.** A CLI `flumen`, o Makefile e os tiers 0 a 3 foram removidos. Receitas `just` e um só `compose.yaml` com profiles os substituem ([Comandos](configuration/commands.md), [ADR-005](adr/0005-compose-include-profiles.md)).
- **Armazenamento de objetos.** O RustFS substitui o MinIO ([ADR-001](adr/0001-rustfs-object-storage.md)). As portas da API e do console são as mesmas, o diretório de dados é `$DATA_DIR/rustfs` e os buckets são `lakehouse`, `storage`, `spark-events` e `bench`.
- **O PostgreSQL** não é mais publicado no host, e cada serviço tem o seu banco e a sua role.
- **Credenciais.** Não há senhas padrão: o `just init` gera segredos aleatórios no `.env`.
- **Containers e redes.** Os containers não têm nomes fixos (`<project>-<service>-1`). As redes principais são `flumendata_net` (clientes) e `flumendata_cluster` (engines).
- **Mesmo nome de projeto Compose e mesmas portas da 1.x.** Nunca rode a 1.x e a 2.0 ao mesmo tempo.

### O que a 2.0 traz

**Núcleo** (fases 0 e 1)

- Script de bootstrap do host que instala Docker Engine, Compose, Buildx e `just` em versões travadas ([Preparação do host](getting-started/host-setup.md)).
- RustFS com um one-shot que cria os buckets e um usuário de carga de trabalho com privilégio mínimo, de modo que nenhuma carga recebe as credenciais root.
- O Hive Metastore como catálogo ([ADR-002](adr/0002-hive-metastore-catalog.md)).
- Um cluster Spark standalone: master, um worker de 4 GB, um segundo worker atrás do profile `scale` ([ADR-007](adr/0007-spark-workers.md)), Spark Connect e History Server. O Python 3.13 roda em todo lugar onde o PySpark roda ([ADR-011](adr/0011-python-313.md)).
- Uma suíte de smoke tests (`just test`) e o CI: lint, build das imagens, a stack completa com seus testes, paridade bilíngue e varredura das imagens ([Testes e CI](development/testing.md)).
- As imagens são construídas por alvo com `docker buildx bake`, e uma imagem só é reconstruída quando as suas próprias entradas mudam.

**Notebooks, pipelines, SQL e BI** (fase 2)

- [JupyterLab](services/jupyterlab.md) com uma senha que você escolhe, os [notebooks de exemplo](guides/example-notebooks.md) e o [VS Code](guides/vscode.md) como editor.
- Spark Declarative Pipelines: um exemplo medalhão executado com `just pipeline-run`.
- [Trino](services/trino.md) sobre as mesmas tabelas Delta (`just up sql`) e [Superset](services/superset.md) sobre o Trino (`just up bi`).
- A passagem do Spark 4.2.1 e do Delta 4.4.1 para o Spark 4.3.0 e o Delta 4.5.0. Os commits do Delta no RustFS usam escritas condicionais, então um segundo driver Spark (ou o Trino) que escreve na mesma tabela colide em vez de perder um commit; qualquer outra engine ainda só escreve em uma tabela compartilhada quando nada mais escreve nela ([ADR-003](adr/0003-spark-delta-connect.md)).

**Orquestração** (fase 3)

- [Airflow](services/airflow.md) (`just up orchestration`): um container com um pequeno supervisor e um só limite de memória, um login e quatro DAGs de exemplo executados com `just dag-run`: um job PySpark, o pipeline medalhão, a manutenção do Delta e um gatilho de benchmark ([ADR-004](adr/0004-airflow-orchestration.md)).
- Um proxy do socket como único caminho do Airflow até o Docker: ele só consegue iniciar, parar, inspecionar e ler os logs dos dois runners de benchmark, e nada além disso.

**O laboratório de engines** (fase 4)

- Dados TPC-H gerados por um `tpchgen-cli` travado e lidos, por todas as engines, dos mesmos arquivos Parquet no RustFS.
- Um harness com nove engines (Spark, Spark local, Polars, pandas, DuckDB, DataFusion, Daft, Sail e Trino) que confere cada resposta com uma referência.
- Um runner isolado com um orçamento fixo de CPU e memória por cenário (`4x4` e `4x8`), iniciado com `just bench` ou pela DAG do Airflow; os resultados vão para a tabela Delta `bench.results`.
- Um notebook de comparação e um dashboard do Superset ([ADR-009](adr/0009-engine-benchmark.md), [metodologia](benchmark/methodology.md), [Adicionar uma engine](benchmark/add-an-engine.md)).

**O gateway, a revisão de segurança e o Unity Catalog** (fase 5)

- O gateway Caddy (profile `gateway`, `just gateway-on`): TLS, login em toda rota e autenticação por token no Spark Connect ([ADR-008](adr/0008-remote-access.md)).
- Uma revisão de segurança completa que levou a uma regra global de hardening e a verificações mais rígidas no `scripts/check-pins.sh`, e a uma atualização do `libsqlite3-0` nas quatro imagens baseadas em Ubuntu. As imagens noble (Hive, Unity Catalog) também trazem a correção do CVE-2026-150246.
- As verificações semanais de reprodutibilidade, uma reconstrução de toda imagem com `--no-cache` (job `bake`) e o teste de cache obsoleto (job `stale-cache`), pegam os JARs do mesmo espelho Maven do build a cada push, então não dependem mais de o Maven Central aceitar o runner do CI, desde que o espelho tenha os JARs; a primeira execução delas é a primeira execução agendada ou manual na `main` ([Testes e CI](development/testing.md)).
- O Unity Catalog 0.8 como **experimento**, profile `uc`. A prova de conceito terminou em no-go como catálogo padrão, então o Hive Metastore continua sendo o catálogo ([ADR-012](adr/0012-unity-catalog.md), [Unity Catalog](services/unity-catalog.md)).

### Segurança

- **Seguro por padrão na rede.** Serviços com login próprio publicam em `BIND_ADDRESS` (loopback por padrão); endpoints sem autenticação (UIs do Spark, Spark Connect, Trino) publicam só em `LOCAL_BIND_ADDRESS` e chegam à rede local apenas pelo gateway ([ADR-008](adr/0008-remote-access.md)).
- **Os segredos** são gerados pelo `just init` no `.env`, que nunca é versionado.
- **Condições rígidas H1 a H15.** Os riscos aceitos das imagens varridas só valem enquanto as condições da [página de compatibilidade](reference/compatibility.md) valem, e o `scripts/check-pins.sh` recusa uma configuração Compose resolvida que quebre as condições que ele consegue verificar (entre elas as portas e os endereços publicados da H1 e da H2, a proteção do `pipeline` e a parte de usuário não root da H3, as partes de Compose da H7, a maior parte das H11 a H14, e a H15). Os builds das imagens e o `just lint` verificam mais algumas. As demais são regras de uso listadas na página de compatibilidade, por exemplo: não clonar repositórios não confiáveis dentro do JupyterLab, e quem pode escrever em `dags/`, `pipelines/` ou `bench/` é administrador do Airflow.
- **Achados aceitos têm prazo.** Cada achado que a varredura das imagens aceita traz um prazo no `.trivyignore.yaml`, gerado a partir da [página de compatibilidade](reference/compatibility.md): 2027-02-04 para os 14 IDs da imagem do Caddy, e 2027-03-11 (90 dias a partir da revisão de 2026-12-11) para os outros 150. Depois da data, a varredura bloqueante falha até os IDs serem revisados de novo.
- Toda imagem construída e a imagem do Caddy são varridas no CI: um achado HIGH ou CRITICAL que não seja um risco aceito reprova o job, e MEDIUM e LOW não bloqueiam. As demais imagens de terceiros recebem um relatório que nunca bloqueia: semanal, em execuções manuais e sempre que o `versions.env` ou os scripts da varredura mudam.

### Limitações conhecidas

A página de [Limitações conhecidas](reference/known-limitations.md) as lista, com os contornos. As que vale conhecer antes de começar:

- Dados locais enviados pelo Spark Connect são limitados a 64 MiB ([Dados locais](reference/known-limitations.md#local-data)).
- Em um banco criado com `LOCATION` explícito, as tabelas gerenciadas mantêm os arquivos depois de um drop e são lidas vazias depois de um rename, e o nome de uma tabela removida não pode ser criado de novo sem um passo de recuperação ([LOCATION explícito](reference/known-limitations.md#explicit-location)).
- Algumas chamadas de pipeline perdem uma dependência em silêncio, SPARK-62332 ([Pipelines](reference/known-limitations.md#pipelines-dependency)).
- Limites de segurança que vale conhecer: não há limite de tentativas de login no gateway nem no JupyterLab; o Superset, o Airflow e as UIs do Spark compartilham uma só origem do navegador atrás do gateway, um risco aceito no [ADR-008](adr/0008-remote-access.md); um container na rede do Docker alcança o Spark Connect e o Trino sem token ([Atrás do gateway](reference/known-limitations.md#gateway)); e o Unity Catalog experimental não tem autorização ([Unity Catalog](reference/known-limitations.md#unity-catalog)).
- O núcleo, e o núcleo com `bi` ou `orchestration`, rodam no CI em runners de 16 GB. Uma rodada `4x4` do laboratório de engines é dimensionada para um host de 16 GB pelo uso medido, mas não foi executada em um; o `4x8` precisa de cerca de 24 GB ([metodologia](benchmark/methodology.md)).

### Depois da 2.0

O backlog está na seção 6 do [plano FlumenData 2.0](roadmap/v2-plan.md), incluindo o que sobrou da revisão de segurança (tarefa 5.2). Os itens principais: MLflow 3, Delta Connect, dbt, imagens mais enxutas, hardening do JupyterLab, multi-catálogo no Superset e a migração da documentação para o Zensical quando ele tiver i18n nativo.

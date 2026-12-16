# FlumenData

<div class="fd-hero">
  <img src="../assets/images/flumendata-logowithname.png" alt="Logo do FlumenData">
  <p>Um lakehouse no estilo Databricks para a sua própria máquina: Spark, Delta Lake, catálogo Hive Metastore e armazenamento compatível com S3, sobre Docker Compose.</p>
  <div class="fd-tags">
    <span class="fd-tag trino">Spark Connect</span>
    <span class="fd-tag jupiter">Delta Lake</span>
    <span class="fd-tag healthy">Reprodutível</span>
  </div>
</div>

!!! info "Status: o FlumenData 2.0 está em andamento"
    As fases 1 e 2 do [plano FlumenData 2.0](roadmap/v2-plan.md) entregam um núcleo reprodutível e as ferramentas construídas sobre ele, que você já pode rodar: notebooks, pipelines, SQL e BI. Orquestração, o laboratório de benchmark de engines e o gateway autenticado chegam nas próximas fases. Vindo da 1.x? Leia [Atualizando da 1.x](getting-started/upgrade-from-1x.md).

## O que é o FlumenData

O FlumenData é um homelab de lakehouse: os blocos de uma plataforma de dados gerenciada, rodando em uma máquina sob o seu controle. As tabelas são tabelas Delta Lake guardadas como arquivos em um armazenamento de objetos compatível com S3, um metastore mantém o catálogo e o Apache Spark executa as consultas. Tudo sobe com receitas `just` sobre um único projeto Docker Compose, e tudo é travado em versão: imagens de container por digest, JARs e binários por checksum, dependências Python por lockfile. O mesmo repositório roda sem alterações no WSL2, no Linux instalado direto no PC e em um servidor Linux headless na sua rede local.

## O que as fases 1 e 2 entregam

| Componente | Papel |
|---|---|
| RustFS | Armazenamento de objetos compatível com S3; guarda as tabelas, os logs de eventos e os buckets |
| PostgreSQL | Backend do Hive Metastore e do Superset (um banco e uma role por serviço) |
| Hive Metastore | O catálogo: bancos e tabelas, no formato `banco.tabela` |
| Spark master e worker | O cluster Spark standalone (Spark 4.3.0 com Delta Lake 4.5.0); um segundo worker fica disponível no profile `scale` |
| Spark Connect | A porta de entrada única para os clientes (`sc://localhost:15002`) e o driver por onde os clientes escrevem nas tabelas Delta compartilhadas |
| Spark History Server | Interface web das aplicações encerradas e em andamento |
| JupyterLab | Notebooks com o cliente Spark, login por senha, notebooks de exemplo e um teste de estresse; o VS Code também pode usá-lo |
| Spark Declarative Pipelines | Um exemplo medalhão (bronze, silver, gold) executado com `just pipeline-run` |
| Trino | SQL sobre as mesmas tabelas Delta, com leitura e escrita, iniciado com `just up sql` |
| Superset | Dashboards e SQL Lab sobre o Trino, somente leitura, iniciado com `just up bi` |
| Smoke tests | Uma suíte pytest, executada com `just test`, que exercita o armazenamento, o Delta, o catálogo, o cluster, o JupyterLab, os pipelines, o Trino e o Superset |
| CI | Lint, build das imagens, a stack completa com seus smoke tests, verificação de paridade bilíngue da documentação e varredura das imagens |

## O que vem a seguir

| Fase | Acrescenta |
|---|---|
| 3 | Apache Airflow para orquestração |
| 4 | O laboratório de benchmark de engines (a mesma carga em Spark, Polars, DuckDB e outras) |
| 5 | Um gateway com autenticação para o acesso remoto, e uma prova de conceito do Unity Catalog |

As tarefas, as decisões e os critérios de aceite de cada fase estão no [plano FlumenData 2.0](roadmap/v2-plan.md).

## Por onde começar

1. [Preparação do host](getting-started/host-setup.md): prepare um host WSL2, Linux bare-metal ou Linux headless com Docker, Compose e `just`.
2. [Instalação](getting-started/installation.md): clone o repositório, rode `just init` e `just up`.
3. [Início Rápido](getting-started/quickstart.md): abra uma sessão Spark Connect e crie a sua primeira tabela Delta.

Depois abra o [JupyterLab](services/jupyterlab.md) e rode os [notebooks de exemplo](guides/example-notebooks.md) (ou [use o VS Code](guides/vscode.md) como editor), consulte as tabelas com o [Trino](services/trino.md) e faça gráficos no [Superset](services/superset.md). Leia a [Arquitetura](getting-started/architecture.md), configure o [Acesso remoto](getting-started/remote-access.md) se a stack rodar em outra máquina, e deixe as páginas de [Comandos](configuration/commands.md) e de [Limitações conhecidas](reference/known-limitations.md) à mão.

## Mapa da documentação

| Seção | O que você encontra |
|---|---|
| Começando | Preparação do host, instalação, início rápido, arquitetura, acesso remoto e a atualização da 1.x |
| Serviços | RustFS, PostgreSQL, Hive Metastore, Apache Spark, JupyterLab, Trino e Superset: portas, credenciais, dados e ajustes |
| Configuração | Todas as variáveis do `.env` e todas as receitas `just` |
| Guias | Os notebooks de exemplo, o uso do VS Code, e como o tamanho do cluster e dos dados muda o tempo |
| Desenvolvimento | Os smoke tests e o pipeline de CI |
| Referência | A matriz de compatibilidade com todas as versões travadas, e as limitações conhecidas |
| Decisões de Arquitetura | Os ADRs que explicam por que o repositório é como é |
| Roteiro | O plano FlumenData 2.0 |

# ADR-004: Apache Airflow para orquestração

| | |
|---|---|
| Status | Aceito, implementado na tarefa 3.1 (o serviço) e na tarefa 3.2 (as DAGs de exemplo e o proxy do socket do Docker) |
| Data | 2026-12-17 (escrito na tarefa 3.3; o serviço foi integrado em 2026-12-16) |
| Tarefas | 3.1 (imagem, serviço, login), 3.2 (DAGs de exemplo), 3.3 (documentação e este ADR) |

## Contexto

O objetivo 3 do plano é orquestrar pipelines, manutenção de tabelas e benchmarks. O orquestrador precisa caber ao lado do núcleo num host de 16 GB, rodar sem mudanças no WSL2, no Linux bare-metal e num servidor headless da rede local, iniciar com `just up orchestration` e alcançar o Spark só pelo Spark Connect ([ADR-003](0003-spark-delta-connect.md)). Ele será acessível pela rede local, então precisa de um login próprio: o [ADR-008](0008-remote-access.md) só deixa um serviço publicar em `BIND_ADDRESS` quando ele tem autenticação própria.

O Airflow 3.4 é um conjunto de processos em volta de um banco de metadados. A documentação lista um scheduler, um processador de DAGs, um API server (a página web e a API), um triggerer para tarefas adiadas e o executor, que "roda dentro do processo do scheduler" ([visão geral da arquitetura](https://airflow.apache.org/docs/apache-airflow/3.4.1/core-concepts/overview.html)). Daí saem três perguntas: onde as tarefas rodam, como as pessoas entram e como os processos são iniciados e mantidos vivos.

## Decisão

1. **Apache Airflow 3.4, profile `orchestration`** (3.4.1, `AIRFLOW_VERSION` no `versions.env`), numa imagem construída a partir da imagem oficial slim fixada, com os providers PostgreSQL, FAB e standard e o cliente Spark Connect do PySpark vindos de um arquivo de lock com hashes. As razões são a preferência do dono do projeto e a analogia com o Databricks Jobs (uma DAG de tarefas, num horário, com uma página que mostra cada execução). Os metadados ficam no banco `airflow` do PostgreSQL compartilhado (um banco e um role por serviço, veja o [PostgreSQL](../services/postgres.md)).
2. **O LocalExecutor, com `parallelism` 2.** A documentação do Airflow diz que ele executa tarefas "criando processos de forma controlada no nó do scheduler", que o `parallelism` limita quantos, e que num container a memória desses subprocessos aparece como se fosse do scheduler ([LocalExecutor](https://airflow.apache.org/docs/apache-airflow/3.4.1/core-concepts/executor/local.html)). Sem Celery, sem Redis e sem Kubernetes: o CeleryExecutor precisa de um message broker como Redis ou RabbitMQ ([CeleryExecutor](https://airflow.apache.org/docs/apache-airflow-providers-celery/stable/celery_executor.html)), que é mais um serviço para um único nó. Duas de cada vez porque três tarefas PySpark simultâneas levaram o container a 1247 dos seus 1536 MiB nos testes da tarefa 3.1; as tarefas em si são leves, porque o trabalho roda no Spark.
3. **O gerenciador de autenticação FAB, não o padrão.** O padrão do Airflow 3, o `SimpleAuthManager`, é documentado como "feito para desenvolvimento e testes" e guarda as senhas geradas num arquivo ([Simple auth manager](https://airflow.apache.org/docs/apache-airflow/3.4.1/core-concepts/auth-manager/simple/index.html)). O gerenciador FAB do `apache-airflow-providers-fab` guarda as suas entidades no banco do Airflow ([FAB auth manager](https://airflow.apache.org/docs/apache-airflow-providers-fab/stable/auth-manager/index.html)), aqui como hashes scrypt com sal, sem papel anônimo e sem auto-registro. Uma pequena proteção de login na frente dele (`conf/airflow/flumendata_auth.py`) confere o cabeçalho `Host`, limita quantas verificações de senha rodam ao mesmo tempo e acrescenta dois cabeçalhos de segurança, porque os limites do próprio provider deixam lacunas que o scan e os testes da tarefa 3.1 encontraram (condição H10 da [página de compatibilidade](../reference/compatibility.md)). O serviço não inicia sem a proteção. O `just airflow-password` troca a senha do usuário `admin`.
4. **Um container com um pequeno supervisor, não o `airflow standalone`.** Um script (`images/airflow/serve.sh`) inicia o api-server, o scheduler, o processador de DAGs e o triggerer, e o container termina, e o Docker o reinicia, quando qualquer um deles sai. O script para o scheduler primeiro e com um limite, para que as tarefas em execução possam reportar antes de o servidor web sumir e para que o container termine dentro do prazo de parada do Docker. Um healthcheck lê o estado real: o servidor web responde e o banco, o scheduler, o processador de DAGs e o triggerer reportam saudável com um heartbeat mais novo que a partida do container. O `airflow standalone` não é usado porque o Airflow o documenta como "só para desenvolvimento. Não use em produção!" e ele roda sobre um banco SQLite ([Quick Start](https://airflow.apache.org/docs/apache-airflow/3.4.1/start.html)), e porque, no código-fonte da 3.4.1, ele força o `SimpleAuthManager` e o seu laço principal só termina com uma interrupção de teclado, então continua rodando quando um dos seus processos morre ([`standalone_command.py`](https://github.com/apache/airflow/blob/3.4.1/airflow-core/src/airflow/cli/commands/standalone_command.py)).
5. **Um único limite de memória para os quatro processos e as tarefas: 1,5 GiB.** Com o LocalExecutor as tarefas rodam no container do scheduler de qualquer forma, e um limite compartilhado deixa os quatro processos e as tarefas usarem o que os outros deixam livre. Quatro containers precisariam de quatro limites, cada um com a sua folga, e o orçamento de 16 GB tem espaço para um. Dividi-los é uma opção documentada, não o padrão: a mesma imagem, um comando para cada.
6. **Spark só pelo Spark Connect, e sem socket do Docker no container.** As tarefas abrem `sc://spark-connect:15002`, como os notebooks. A imagem não tem `spark-submit`, então o provider do Spark não é instalado.
7. **Ao lado disso: o Airflow só inicia containers que o Compose criou, por meio de um proxy de socket.** A DAG de benchmark precisa iniciar, acompanhar e parar os containers de runner dos dois cenários, e o Airflow não pode conseguir iniciar nenhum outro. Por isso o `docker-socket-proxy` (`wollomatic/socket-proxy`, profile `orchestration`) é o único serviço que monta o socket do Docker, numa rede `internal` que só ele e o `airflow` compartilham, sem porta publicada. A allowlist dele são quatro chamadas sobre dois nomes exatos de container, os runners dos dois cenários de benchmark: `GET` inspect e logs, `POST` start e stop do `flumendata-bench-runner-1` e do `flumendata-bench-runner-2-1`. O Airflow não cria nada: o Compose cria o runner (`just bench-create`) e a DAG o inicia. O provider e o SDK do Docker não são instalados, e a DAG chama o proxy com HTTP puro. Por que este proxy e não o da Tecnativa está na [página de compatibilidade](../reference/compatibility.md) (notas de seleção), e a condição H11 dela declara o hardening do próprio proxy (root sem capability, raiz somente leitura, um cliente, um mount), que o `scripts/check-pins.sh` impõe.
8. **As tarefas que escrevem têm `retries=0`, rodam no pool `fd_writer` de um slot e repetem só erros de conflito do Delta, no máximo três vezes.** O retry do próprio Airflow repetiria qualquer erro.
9. **O Dagster é a alternativa documentada** (veja abaixo). O plano o chama de leve; não o medimos. Nada na stack depende do Airflow além do `dags/`, do banco `airflow`, do profile `orchestration` e da DAG de benchmark, que inicia o runner do laboratório de engines (`bench-runner` e `bench-runner-2` no `compose/bench.yaml`, construídos a partir da imagem própria `flumendata.local/bench`, não da do Airflow).

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Dagster | O plano o chama de alternativa leve. O deploy de código aberto tem três serviços de longa duração (o servidor web, o daemon e um ou mais servidores de code location), e o guia de Docker roda cada um no seu próprio container, com cada execução num container próprio ([arquitetura](https://dagster.io/docs/deployment/oss/oss-deployment-architecture), [deploy com Docker](https://dagster.io/docs/deployment/oss/deployment-options/docker)). Não medimos a memória dele, então este ADR não afirma número algum; ele não foi escolhido por causa da preferência do dono pelo Airflow e do lugar do Airflow no mercado. Escolhê-lo depois significa reescrever os jobs como definições do Dagster |
| Prefect | Um servidor com SQLite por padrão e PostgreSQL como opção; rodar vários workers do servidor exige PostgreSQL e Redis ([self-hosting](https://www.prefect.io/docs/v3/how-to-guides/self-hosted/server-cli)). Não escolhido pela mesma preferência; não avaliado além disso |
| Kestra | O guia de Docker Compose roda um servidor standalone com todos os componentes numa só JVM, com PostgreSQL ([instalação](https://kestra.io/docs/installation/docker-compose)). A edição de código aberto tem autenticação básica; SSO e RBAC estão nas edições pagas ([edições](https://kestra.io/pricing)). Não escolhido pela mesma preferência; não avaliado além disso |
| `airflow standalone` | Só para desenvolvimento, força o `SimpleAuthManager` e não para quando um processo morre (decisão 4) |
| O `SimpleAuthManager` padrão | Para desenvolvimento e testes, com as senhas guardadas num arquivo (decisão 3) |
| CeleryExecutor ou KubernetesExecutor | Um broker (Redis ou RabbitMQ) ou um cluster, para um único nó que executa tarefas que passam o trabalho ao Spark |
| Quatro containers, um por processo | Quatro limites de memória em vez de um, sem ganho num único nó. Mantido como opção documentada |
| O socket do Docker montado no `airflow` | Quem pode adicionar uma DAG poderia iniciar um container privilegiado e tomar o host. Uma DAG é código que roda com os direitos do serviço (decisão 6) |
| Um proxy que libera seções inteiras da API do Docker, com o Airflow criando os containers | Uma seção como "containers" inclui criar, e um container criado pode montar qualquer caminho do host. Nomear um container e quatro chamadas não deixa nada para criar |
| Cron ou receitas `just` num laço | Sem histórico de execuções, sem retries e sem página que mostre uma falha |

## Consequências

Positivas:

- Um container do Airflow e um limite, mais o proxy de 64 MiB: o `just up orchestration` inicia um orquestrador que cabe num host de 16 GB ao lado do núcleo (limites de cerca de 13,6 GiB com o núcleo: 12 GiB + 1,5 GiB + 64 MiB; o uso medido é bem menor, veja o [orçamento de memória](../roadmap/v2-plan.md#41-servicos-profiles-e-orcamento-de-memoria)).
- Os usuários e seus hashes de senha ficam no PostgreSQL que a stack já roda, e a mesma receita manual de dump os cobre. O `just airflow-password` troca a senha, como o `just superset-password`; o valor no `.env` é só o inicial.
- Se um processo sai, o container termina e o Docker o reinicia. Se um processo trava, o container fica `unhealthy` e continua no ar até uma pessoa reiniciá-lo. O `just up`, que espera a saúde, e os smoke tests percebem os dois casos.
- As DAGs escrevem pelo mesmo servidor Spark Connect que os notebooks e os pipelines, então o Airflow não acrescenta um novo tipo de escritor à regra do [ADR-003](0003-spark-delta-connect.md) (o Spark Connect é o escritor principal, o Trino também pode escrever).

Negativas:

- **O Airflow é um serviço de bom tamanho:** limite de 1,5 GiB, de 0,8 a 0,9 GiB em uso em repouso e no máximo duas tarefas ao mesmo tempo. Pelos limites, não sobra espaço para ele ao lado do `bi` num host de 16 GB ([Preparação do host](../getting-started/host-setup.md#memory-and-profiles)).
- **Mantemos um supervisor e uma proteção de login.** Os dois dependem de como o Airflow inicia seus processos e monta a aplicação de login, então uma atualização do Airflow precisa rodar de novo os testes deles (`tests/test_11_airflow.py`, o autoteste da proteção no build). A proteção é código que o projeto original não mantém.
- **As tarefas dividem a memória do container com o scheduler.** Quando a memória acaba, o kernel mata um processo: se for uma tarefa, essa tarefa falha; se for um dos quatro, o container reinicia e toda tarefa em execução é interrompida.
- **Uma parada ou uma falha interrompe as tarefas em execução.** O scheduler as executa de novo desde o começo, como uma nova tentativa, mesmo com `retries=0`, então toda tarefa precisa ser idempotente.
- **Uma DAG é código com os direitos do serviço.** Ela herda a senha do banco e a chave Fernet, então quem pode adicionar uma DAG é administrador.
- **A imagem exige cuidado:** uma lista de pacotes Debian removidos, uma base amarrada ao seu build e 45 achados de scan aceitos sem correção ainda (veja [Limitações conhecidas](../reference/known-limitations.md#airflow-image-findings)).
- **O proxy é mais um serviço, e o único lugar que guarda o socket do Docker.** Ele roda como root sem capability, com limite de 64 MiB (3,0 MiB em repouso, 5,3 MiB durante uma rodada de benchmark e 7,1 MiB depois de duas execuções completas dos testes, medidos com `docker stats` na tarefa 3.2 em 2026-12-17). Um bug nele alcançaria o Docker do host, então a allowlist continua mínima e toda chamada nova exige uma nova decisão. Docker rootless, remapeamento de user namespace e host com SELinux em modo enforcing não são suportados.
- **O proxy limita qual container o Airflow alcança, não o que esse container pode fazer.** O runner do benchmark (fase 4) portanto não guarda nenhuma credencial que o Airflow não deva ter (só uma chave somente leitura para `s3://bench/tpch/`), não imprime segredo e nunca recebe o socket, `privileged`, root nem um mount gravável do host (H11, [ADR-009](0009-engine-benchmark.md#security)).
- **Uma pessoa cria o runner.** O `just bench-create` é necessário depois do `just up orchestration` e depois de todo `just down`; sem o container, a tarefa de benchmark é ignorada (skipped), não falha, com uma mensagem que cita a receita. Os nomes que o proxy permite são os dos dois runners, listados um a um, nunca um padrão.
- **Toda escrita de uma DAG de exemplo deve ser um overwrite ou um `MERGE`,** e o pool `fd_writer` serializa só as tarefas do Airflow que o declaram; uma DAG sem ele, um notebook, o `just pipeline-run` e o Trino não são cobertos. Depois de uma interrupção o próximo escritor cancela a sessão antiga e espera 30 segundos; um fluxo que precise de mais tempo ainda pode gravar um commit depois dele. Só a DAG medallion verifica isso (`check_gold`, chave repetida em silver ou gold), e rodar de novo repara ([Airflow](../services/airflow.md#rerun)).
- **Uma migração de metadados não pode ser desfeita**, então uma atualização começa com um dump do banco `airflow`.
- **A página web é HTTP puro na rede local** quando o `BIND_ADDRESS` a publica; o gateway com TLS (tarefa 5.1, [ADR-008](0008-remote-access.md)) ou um túnel SSH é o caminho mais seguro.

## Implementação

- `compose/orchestration.yaml`: o `airflow-init` (migração e o usuário `admin`, a cada `up`) e o `airflow`, com o hardening, os limites de memória, o healthcheck e o volume `airflow-logs`.
- `images/airflow/`: o Dockerfile, o `pyproject.toml` e o `uv.lock`, o `serve.sh` (o supervisor e a limpeza dos logs), o `healthcheck.py`, o `init.sh`, o `provision.py`, o `set-password.py`, o `purge-packages.txt` e o `verify-build.sh`.
- `conf/airflow/`: o `airflow.cfg` (LocalExecutor, `parallelism`, a duração de tokens e sessões), o `webserver_config.py` (o login por banco) e o `flumendata_auth.py` (a proteção de login).
- `just airflow-password`, `just up orchestration` e as variáveis `AIRFLOW_PORT` e `AIRFLOW_LOG_RETENTION_DAYS`.
- O `compose/orchestration.yaml` também tem o `docker-socket-proxy`, a rede `internal` (no `compose.yaml`) e os containers de runner do laboratório de engines, que ficam no `compose/bench.yaml` (profile `bench`, [ADR-009](0009-engine-benchmark.md)); o `just bench-create` e o `just dag-run`; a variável `DOCKER_SOCKET`.
- `dags/`: as quatro DAGs de exemplo e seus helpers (`dags/fd_lib/`).
- `tests/test_11_airflow.py`, `tests/test_12_dags.py` e `tests/airflow-dags/`: os smoke tests; `scripts/ci/airflow-cutoff.sh`: os cenários de interrupção, rodados à mão ([Testes e CI](../development/testing.md#airflow-cutoff)).

## Referências

- Visão geral da arquitetura do Airflow: <https://airflow.apache.org/docs/apache-airflow/3.4.1/core-concepts/overview.html>
- LocalExecutor do Airflow: <https://airflow.apache.org/docs/apache-airflow/3.4.1/core-concepts/executor/local.html>
- CeleryExecutor do Airflow: <https://airflow.apache.org/docs/apache-airflow-providers-celery/stable/celery_executor.html>
- Simple auth manager do Airflow: <https://airflow.apache.org/docs/apache-airflow/3.4.1/core-concepts/auth-manager/simple/index.html>
- FAB auth manager do Airflow: <https://airflow.apache.org/docs/apache-airflow-providers-fab/stable/auth-manager/index.html>
- Quick Start do Airflow (`airflow standalone`): <https://airflow.apache.org/docs/apache-airflow/3.4.1/start.html>
- Código-fonte do `airflow standalone` na 3.4.1: <https://github.com/apache/airflow/blob/3.4.1/airflow-core/src/airflow/cli/commands/standalone_command.py>
- Arquitetura de deploy OSS do Dagster: <https://dagster.io/docs/deployment/oss/oss-deployment-architecture>
- Deploy do Dagster com Docker: <https://dagster.io/docs/deployment/oss/deployment-options/docker>
- Servidor self-hosted do Prefect: <https://www.prefect.io/docs/v3/how-to-guides/self-hosted/server-cli>
- Instalação do Kestra com Docker Compose: <https://kestra.io/docs/installation/docker-compose>
- Edições do Kestra: <https://kestra.io/pricing>
- [Plano, linha ADR-004 e fase 3](../roadmap/v2-plan.md)

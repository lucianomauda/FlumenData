# Airflow

O Apache Airflow é o orquestrador da stack: ele executa seus jobs de forma agendada ou sob demanda, na ordem que você declarar, e mostra cada execução, seus logs e suas falhas numa página web. Um job é uma DAG, um arquivo Python que lista as tarefas e qual tarefa espera por qual. Aqui as tarefas conversam com o Spark pelo [Spark Connect](spark.md), a mesma porta de entrada que o [JupyterLab](jupyterlab.md) e os pipelines usam. Uma única imagem, `flumendata.local/airflow:<AIRFLOW_VERSION>`, construída pelo `just up orchestration` a partir de `images/airflow`, o executa: a imagem oficial slim fixada (Airflow 3.4.1, veja a [página de compatibilidade](../reference/compatibility.md)) mais os providers FAB, PostgreSQL e standard e o cliente Spark Connect do PySpark, tudo vindo de um arquivo de lock. Quatro DAGs de exemplo acompanham a stack ([Suas DAGs](#dags)). As razões desse formato estão no [ADR-004](../adr/0004-airflow-orchestration.md); a decisão de exposição está no [ADR-008](../adr/0008-remote-access.md).

## Iniciando {#starting}

```bash
just up orchestration
```

Na primeira vez, o build da imagem do Airflow acontece junto. Depois o `airflow-init`, um one-shot que roda a cada `just up orchestration` e sai quando conclui o trabalho, migra o banco do próprio Airflow (`airflow db migrate`, que também cria as tabelas do login) e cria o usuário `admin` se ele não existir. O `airflow` só inicia depois que ele terminou com sucesso. Uma migração não pode ser desfeita, e isso importa ao atualizar ([Atualizando o Airflow](#upgrade)).

| Aspecto | Valor |
|---|---|
| URL | `http://localhost:8085` na máquina que roda a stack |
| Porta | 8085 (`AIRFLOW_PORT`); o servidor web escuta na 8080 dentro do container |
| Publicado em | `BIND_ADDRESS` (`127.0.0.1` por padrão): o Airflow autentica sozinho, então segue a regra dos serviços com autenticação nativa |
| Redes | A rede de clientes, onde alcança o PostgreSQL (o próprio banco `airflow`) e o Spark Connect, e a rede `internal`, compartilhada só com o `docker-socket-proxy`. Não tem rota até o metastore nem até o RPC do Spark e nunca recebe o socket do Docker: alcança o Docker só pelo proxy ([Docker pelo proxy do socket](#docker-proxy)) |
| Memória | Limite de 1,5 GiB para o `airflow` (os quatro processos e as tarefas o dividem); 768 MiB para o one-shot `airflow-init`; 64 MiB para o `docker-socket-proxy` |
| Healthcheck | Saudável só quando o servidor web responde e o banco, o scheduler, o processador de DAGs e o triggerer reportam saudável, com um heartbeat mais novo que a partida do container |

Conte com cerca de dois minutos num host lento: o healthcheck tem um período de partida de 120 segundos, e o `just up` espera por ele. No host de desenvolvimento (tarefa 3.1), o `just up orchestration` levou cerca de um minuto com a imagem já construída.

## Login e senha {#password}

Abra `http://localhost:8085` e entre como `admin`. A primeira senha é o valor de `AIRFLOW_ADMIN_PASSWORD` no `.env`, que o `just init` gerou de forma aleatória. Para escolher a sua **antes** do primeiro `just up orchestration`, escreva-a você mesmo no `.env` (12 ou mais caracteres imprimíveis, sem espaços e sem nenhum de `$ # ' " \` nem o acento grave). Um valor mais curto faz o `airflow-init` falhar.

O `airflow-init` cria o usuário `admin` só quando ele não existe e nunca mexe na senha de um que já existe. Então o valor do `.env` é apenas a senha inicial: uma troca que você fizer depois sobrevive a todo `just up`.

Para trocar a senha depois:

```bash
just airflow-password
```

Ele pede duas vezes, com prompt oculto, a nova senha, define-a no banco do Airflow e a grava no `.env` como `AIRFLOW_ADMIN_PASSWORD`. Precisa do PostgreSQL rodando (qualquer `just up`), não do próprio Airflow, e não pede a senha antiga, então também recupera uma senha esquecida. A nova senha vale na hora, e toda sessão do navegador e todo token de API emitidos antes dela terminam em cerca de 2 segundos. A troca dentro do Airflow (o menu do usuário, "Reset my password") também funciona, mas o `.env` fica com o valor antigo, que os smoke tests usam para entrar: atualize-o à mão. As regras e a receita estão em [Comandos](../configuration/commands.md#airflow-password).

Um login, no navegador ou pela API, dura 12 horas. O auto-registro está desligado e nenhuma página é pública. Os outros usuários são gerenciados pelo gerenciador de autenticação FAB do Airflow ([a documentação dele](https://airflow.apache.org/docs/apache-airflow-providers-fab/stable/auth-manager/access-control.html) explica os papéis); o `admin` tem o papel `Admin`.

## Suas DAGs {#dags}

Os arquivos de DAG ficam na pasta `dags/` do repositório, que o container enxerga somente leitura em `/opt/airflow/dags`. O Airflow procura arquivos novos e alterados a cada 30 segundos, então um arquivo salvo aparece na lista de DAGs em até um minuto, sem reiniciar nada. Os arquivos precisam ser legíveis por outros usuários (o `just init` e o `just up` conferem isso, e o `chmod -R a+rX dags` corrige), porque o container roda como uid 50000.

Uma primeira DAG, salva como `dags/hello.py`:

```python
import pendulum
from airflow.sdk import dag, task


@dag(schedule=None, start_date=pendulum.datetime(2026, 1, 1, tz="UTC"), catchup=False)
def hello():
    @task
    def say():
        print("hello from Airflow")

    say()


hello()
```

Na UI a DAG `hello` aparece na lista de DAGs. Ligue-a, dispare-a com o botão de executar e abra a execução para ver o estado de cada tarefa e o seu log. `schedule=None` significa que ela só roda quando você a dispara; uma expressão cron como `"0 6 * * *"` a executa todo dia às 06:00 UTC (o `default_timezone` é `utc`).

A lista de DAGs também tem as DAGs com a tag `fdsmoke` (a `fdsmoke_connect` e outras), vindas de `tests/airflow-dags`. Elas são fixtures do `just test` (uma tarefa que executa uma consulta trivial no Spark Connect, sondas do proxy do Docker), não exemplos: deixe-as pausadas. Os exemplos que acompanham a stack são as quatro DAGs com a tag `example` ([abaixo](#example-dags)).

Para chegar ao Spark a partir de uma tarefa, abra uma sessão Spark Connect no endpoint que o container já tem em `SPARK_REMOTE`:

```python
import os
from pyspark.sql import SparkSession

spark = SparkSession.builder.remote(os.environ["SPARK_REMOTE"]).getOrCreate()
```

O `SPARK_REMOTE` é `sc://spark-connect:15002`. A imagem tem o cliente PySpark (a versão de `SPARK_VERSION`), sem Java e sem distribuição do Spark, então o trabalho roda no cluster. Três regras para uma tarefa:

- **Faça-a idempotente.** O Airflow executa uma tarefa de novo, desde o começo, quando uma parada ou uma falha a interrompe, mesmo com `retries=0` ([o que acontece quando o container para](#failure), e [por que toda escrita dos exemplos pode rodar de novo](#rerun)). Rodá-la duas vezes tem de dar as mesmas tabelas que rodá-la uma vez.
- **Escreva tabelas Delta compartilhadas só pelo Spark Connect**, como explica o [Apache Spark](spark.md#two-rules), e nunca crie um schema com `LOCATION` explícito. Se uma tarefa escreve com `UPDATE`, `DELETE` ou `MERGE`, repita só em erros de conflito do Delta, um número limitado de vezes: um retry no nível da tarefa repete toda falha.
- **Não conte com instalar pacotes.** A imagem não tem pip nem uv, então o `PythonVirtualenvOperator` não consegue montar o seu ambiente. O provider do Spark (um invólucro do `spark-submit`) também não está instalado, porque a stack não tem caminho de `spark-submit`: use o Spark Connect. O provider do Docker também não está instalado: o Airflow não cria containers, e a única DAG que toca o Docker passa por [um proxy restrito](#docker-proxy).

O `parallelism` é 2, então no máximo duas tarefas rodam ao mesmo tempo (`max_active_tasks_per_dag` e `max_active_runs_per_dag` também são 2). Uma terceira espera. As DAGs de exemplo do próprio Airflow estão desligadas.

### As DAGs de exemplo {#example-dags}

Quatro DAGs em `dags/` estão prontas para rodar. Cada uma é criada pausada, não tem agenda e leva a tag `example`; a documentação dela (o "Docs" da DAG na UI, o `doc_md` no arquivo) tem os detalhes. Os tempos são de uma execução no host de desenvolvimento (WSL2, tarefa 3.2), iniciada com `just dag-run`.

| DAG | O que faz | O que escreve | Tempo |
|---|---|---|---|
| `example_pyspark_job` | Gera 70.000 linhas pelo Spark Connect, escreve uma tabela Delta particionada por dia e confere a contagem de linhas | `example_pyspark.daily_events` | 33 s |
| `example_medallion_pipeline` | Executa o pipeline medallion de `pipelines/medallion`, o mesmo que o `just pipeline-run` executa, e depois confere as tabelas | Os bancos `medallion_bronze`, `medallion_silver` e `medallion_gold` | 43 s |
| `example_delta_maintenance` | `OPTIMIZE` e depois `VACUUM` com a retenção padrão de 7 dias, nas tabelas das duas DAGs acima; registra os arquivos e os bytes antes e depois | Compacta arquivos e apaga os antigos sem uso; nenhum dado muda. Uma tabela que não existe é ignorada, então rode as outras duas antes | 77 s |
| `example_benchmark_trigger` | Inicia o runner do laboratório de engines do cenário que você criou, o acompanha até o fim e depois carrega os resultados dele ([O gatilho do benchmark](#benchmark)) | A tabela Delta `bench.results`, uma linha por engine, consulta e repetição | 927 s a rodada completa do SF1 no `4x4` (a rodada de referência); uma rodada curta `smoke` leva minutos |

Para rodar uma até o fim e ver o resultado no terminal, com o `just up orchestration` no ar:

```bash
just dag-run example_pyspark_job
```

A receita tira a DAG da pausa se ela estiver pausada, dispara uma execução, espera, imprime o estado de cada tarefa e devolve a pausa. Os códigos de saída estão em [Comandos](../configuration/commands.md#dag-run). Na UI é o mesmo: ligue a DAG, aperte o botão de executar, abra a execução. Para rodar uma DAG de forma agendada, troque o `None` da linha `schedule=None` do arquivo dela, por exemplo por `"@daily"`, e ligue a DAG.

### Por que toda escrita pode rodar de novo {#rerun}

- **Toda escrita é um overwrite ou um `MERGE`.** Uma tarefa que uma parada ou uma falha interrompeu roda de novo sozinha na partida seguinte, mesmo com `retries=0` ([acima](#failure)), então rodar uma tarefa duas vezes tem de deixar as mesmas tabelas que rodá-la uma vez. Os exemplos nunca fazem append.
- **Um escritor por vez: o pool `fd_writer`.** Ele tem um slot (o `airflow-init` o define a cada `just up orchestration` e o devolve a um slot se alguém o mudou). Toda tarefa que escreve tabelas, o `VACUUM` e o gatilho do benchmark rodam nele, então o Airflow não inicia dois deles juntos. A sua própria DAG só fica protegida se a tarefa que escreve tiver `pool=POOL`. Um notebook, o `just pipeline-run` e o Trino ficam fora do pool: um notebook ou um `just pipeline-run` que escreve as mesmas tabelas ao mesmo tempo é responsabilidade sua. Depois de uma falha do Airflow o slot pode estar livre enquanto o trabalho antigo ainda roda.
- **Depois de uma tarefa de escrita que falhou ou foi interrompida, o próximo escritor espera 30 segundos.** A Variable `fd_writer_session` marca isso (não a apague à mão). O próximo escritor cancela o que a sessão antiga deixou rodando no Spark Connect, a libera e espera 30 s para que uma escrita já em andamento termine. O limite, em palavras simples: um fluxo que precisa de mais tempo que isso ainda pode gravar um commit depois que a nova execução começou. Só a DAG medallion verifica isso: o `check_gold` falha por chave repetida em silver ou gold, e rodar a DAG de novo repara as tabelas.
- **Um pipeline interrompido pode deixar uma tabela gold vazia** até a próxima execução: o Spark reconstrói uma tabela em dois commits, `TRUNCATE` e depois um append, e um leitor que olhe entre eles não vê nada.
- **O `VACUUM` deixa duas linhas no histórico de cada tabela** (`VACUUM START` e `VACUUM END`), porque a tarefa as pede: é dali que vem o número de arquivos apagados no log dela.

### A sua própria DAG a partir de um exemplo {#own-dag}

Copie `dags/example_pyspark_job.py` para um novo nome em `dags/` e mude o `dag_id`, o banco e a tabela, e as linhas. Mantenha o formato: a tarefa tem `pool=POOL` e `retries=0`, abre a sessão com `spark_session(writer=True)`, escreve por overwrite ou `MERGE` dentro de `retry_on_delta_conflict` e termina com `finish_writer(spark)`. Os helpers estão em `dags/fd_lib/` (o Airflow não lê essa pasta como DAGs). Dê ao arquivo as mesmas permissões dos outros (`chmod -R a+rX dags`). A pasta `pipelines/` é montada somente leitura no container para a DAG medallion e é tão sensível quanto `dags/` ([Notas de segurança](#security)).

## O gatilho do benchmark {#benchmark}

A `example_benchmark_trigger` roda o laboratório de engines ([metodologia](../benchmark/methodology.md)) em três tarefas, nesta ordem: a `run_benchmark` inicia o runner do cenário `4x4` (o container `flumendata-bench-runner-1`), o observa, copia o log dele para o log da tarefa e falha com o código de saída dele; a `run_benchmark_4x8` faz o mesmo com o runner do `4x8` (`flumendata-bench-runner-2-1`); e a `load_results` carrega o que os runners escreveram na tabela Delta `bench.results` pelo Spark Connect. O `just bench-create` cria o container de um só cenário, então uma execução da DAG roda exatamente esse cenário: a tarefa do outro é ignorada (skipped), não falha. O carregador roda depois dos runners seja qual for o fim deles, porque as linhas de uma rodada que terminou com uma resposta inválida também são resultados; ele é ignorado quando nenhum runner rodou, e quando um runner falhou ele carrega primeiro e depois falha, para que a execução da DAG não fique verde numa rodada que falhou.

A DAG não tem parâmetros: nada num disparo muda o que uma rodada faz. Uma rodada é um arquivo do repositório (`bench/rounds/<nome>.yaml`), o comando do container, e o cenário são os limites do próprio container. Escolher outra rodada ou outro cenário significa rodar `just bench-create` de novo, que é um comando no host e não um parâmetro da DAG. A DAG também nunca altera o cluster: o runner lê o cluster Spark e o Trino que estão no ar e recusa uma rodada cujos servidores não estão no orçamento do cenário (código de saída 2, o motivo no log da tarefa), então rode antes o `just bench-scenario`.

O Airflow não cria containers, então o Compose cria o runner e a DAG apenas o inicia. Com os dados prontos (`just bench-data`):

```bash
just up sql orchestration
just bench-scenario 4x4
just bench-create full-sf1 4x4
just dag-run example_benchmark_trigger
```

Rode `just bench-create` depois de `just up orchestration` e de novo depois de todo `just down`, que remove o container; aplique o cenário depois do `just up`, que traz todos os padrões de volta. Sem o container, as tarefas são ignoradas (skipped), não falham, com uma mensagem que cita a receita (e o `just dag-run` sai com 3). O limite de tempo de uma rodada é o argumento `timeout_seconds` do operador no arquivo da DAG (6 horas); quando ele passa, a tarefa para o runner e falha. Os códigos de saída do runner estão em [Comandos](../configuration/commands.md#bench). Para a DAG rodar toda semana, troque `None` por `"@weekly"` no `schedule=None` dela e ligue-a; o container do runner precisa existir quando ela disparar. Uma rodada semanal tem um custo: o cenário precisa ficar aplicado a semana toda, então o Spark Connect roda com 1 CPU e 1280 MiB (heap de 512 MiB) no `4x4` para todo usuário de notebook e de pipeline e o Trino fica redimensionado, e os tempos frios dessa rodada têm um histórico diferente do das rodadas de referência ([Metodologia](../benchmark/methodology.md#cold-warm)).

O runner não é filho do Airflow. Se o Airflow para ou cai durante uma rodada, o runner continua; a tarefa roda de novo sozinha e se anexa ao container em execução, em vez de iniciar uma segunda rodada. Marcar a tarefa como falha faz com que ela pare o runner; limpá-la (clear) para o runner e inicia uma nova rodada. Se o container for removido durante uma rodada (um `just down`), a tarefa falha com "the round was lost"; ela não é ignorada.

## Docker pelo proxy do socket {#docker-proxy}

O Airflow não tem socket do Docker nem provider do Docker. O único container que monta o socket do host é o `docker-socket-proxy` (`wollomatic/socket-proxy`, profile `orchestration`), que atende o `airflow` e mais ninguém, na rede `internal` que só os dois compartilham, e não publica porta. Ele permite exatamente quatro chamadas, cada uma sobre um dos dois nomes exatos de container `flumendata-bench-runner-1` (cenário `4x4`) e `flumendata-bench-runner-2-1` (cenário `4x8`), nunca um padrão:

| Permitido | Chamada |
|---|---|
| Ler | `GET /containers/<runner>/json` (inspect) e `GET .../logs` |
| Alterar | `POST .../start` e `POST .../stop` |

Todo o resto é recusado: criar, remover ou fazer exec num container, `wait`, build, imagens, volumes, redes, qualquer outro container (um id ou outro nome nunca casa) e qualquer caminho com prefixo de versão da API. Então uma DAG, mesmo uma hostil, pode iniciar e parar o runner, ler o log dele e ver o ambiente dele, e não pode iniciar um container à sua escolha. Note que quem limita as chamadas é a allowlist, não o mount somente leitura do socket.

- **`DOCKER_SOCKET`** é o caminho do socket no host (padrão `/var/run/docker.sock`, onde um Docker rootful o tem). Defina-o no `.env` quando o seu estiver em outro lugar; precisa ser um caminho absoluto terminado em `.sock`. O Docker rootless não é suportado.
- **O que isso custa.** O proxy roda como root sem nenhuma capability, porque o dono do socket consegue abri-lo sem uma e isso dispensa um group id do host, então é igual no WSL2, no bare metal e num servidor na rede local. Um bug nele alcançaria o Docker do host, e por isso ele tem a menor allowlist possível, um sistema de arquivos raiz somente leitura e um único cliente. Um remapeamento de user namespace ou um host com SELinux em modo enforcing não é suportado: o proxy não conseguiria abrir o socket e falharia fechado. As condições são a H11 da [página de compatibilidade](../reference/compatibility.md#notas-de-seguranca-e-riscos-aceitos), e a decisão está no [ADR-004](../adr/0004-airflow-orchestration.md).
- **Se o proxy não responde,** o Airflow e as outras DAGs continuam funcionando; só a DAG de benchmark falha. Na partida a tarefa falha na hora ("docker-socket-proxy did not answer"); no meio de uma rodada ela tenta por 5 minutos, depois falha e avisa que o runner ainda pode estar rodando.
- **O proxy limita qual container o Airflow alcança, não o que esse container pode fazer.** O runner do laboratório de engines, portanto, não guarda nenhuma credencial que o Airflow não deva ter (só uma chave somente leitura para `s3://bench/tpch/`), não imprime segredo (a saída dele vira log de tarefa) e nunca recebe o socket, `privileged`, root nem um mount gravável do host. Ele alcança o Spark Connect e o Trino, que não têm autenticação própria na rede Docker (H11; o gateway autentica só o que vem da LAN).

## Logs e retenção {#logs}

O log de cada tarefa fica na UI, na página da tarefa. Os arquivos estão no volume nomeado `airflow-logs`. Nada no Airflow limita o seu tamanho, então o container apaga os arquivos com mais de `AIRFLOW_LOG_RETENTION_DAYS` dias (14 por padrão; defina no `.env` e rode `just up orchestration`) uma vez na partida e depois a cada hora, e remove os diretórios vazios. Um valor não numérico faz o container sair na partida, com uma mensagem. O `just down` mantém o volume; o `just clean --data` o apaga. O histórico das execuções (estados, datas, durações) não está nesse volume: está no banco `airflow`, e a retenção não mexe nele.

O log dos próprios serviços, com a partida e a parada de cada processo, é `just logs airflow` (e `just logs airflow-init` para o one-shot). O Docker o rotaciona.

## O que roda dentro do container {#processes}

Um único container, o `airflow`, executa os quatro processos de que um Airflow de um nó precisa, iniciados por um pequeno script supervisor (`images/airflow/serve.sh`):

| Processo | O que faz |
|---|---|
| `api-server` | A página web, a API REST pública (`/api/v2`) e o endpoint que as tarefas usam para reportar o resultado |
| `scheduler` | Decide o que executar e, com o LocalExecutor, inicia cada tarefa como processo filho dele mesmo |
| `dag-processor` | Lê os arquivos de DAG |
| `triggerer` | Executa os operadores adiáveis (deferrable) |

O executor é o LocalExecutor: sem Celery, sem Redis e sem Kubernetes, então as tarefas rodam dentro deste container, sob o limite de 1,5 GiB ([o ADR-004](../adr/0004-airflow-orchestration.md) tem as razões). Dividir os quatro processos em um container cada, com a mesma imagem e os comandos `airflow api-server`, `airflow scheduler`, `airflow dag-processor` e `airflow triggerer`, é possível, mas não é o padrão: cada container precisaria do seu próprio limite de memória, e o orçamento de 16 GB tem espaço para o limite único compartilhado, não para quatro.

O `airflow standalone`, o comando que o Airflow documenta para experimentá-lo, não é usado: ele aceita só um login de desenvolvimento e continua rodando quando um dos seus processos morre.

## Quando um processo morre, e quando o container para {#failure}

- **Um processo termina.** O supervisor registra `airflow: <processo> exited`, para os outros e sai com erro, e o Docker reinicia o container. Nos testes da tarefa 3.1, matar o scheduler trouxe o container de volta em cerca de um segundo e saudável de novo após 12 segundos.
- **Um processo trava.** Ele deixa de enviar heartbeats e o container fica `unhealthy` após cerca de 70 segundos. O Docker não reinicia sozinho um container não saudável: rode `docker compose --profile orchestration restart airflow`.
- **O container para** (`just down`, `docker stop`, um novo `just up` que o recria). O Docker lhe dá 30 segundos. O scheduler é parado primeiro e tem até 18 segundos para deixar as tarefas em execução terminarem e reportarem, depois os outros param. Uma tarefa ainda rodando depois disso é morta junto com o container.
- **Uma tarefa interrompida roda de novo.** O scheduler a redefine e a executa outra vez desde o começo, como uma nova tentativa, mesmo com `retries=0`: cerca de 20 segundos depois da partida seguinte a uma parada limpa, e em cerca de um minuto quando o scheduler foi morto (um kill por falta de memória, `kill -9`). A primeira tentativa pode já ter escrito parte da saída, e por isso uma tarefa precisa ser idempotente.

## Uso pela rede local {#lan}

O Airflow publica em `BIND_ADDRESS`, que também publica o RustFS, o JupyterLab e o Superset, e o tráfego é HTTP puro: a senha, o cookie de sessão e os tokens de API trafegam em claro pela rede. De outra máquina, prefira um túnel SSH e mantenha o endereço de bind padrão:

```bash
ssh -N -L 127.0.0.1:8085:127.0.0.1:8085 user@server
```

Depois abra `http://localhost:8085` no seu próprio computador. O [Acesso remoto](../getting-started/remote-access.md#ssh-tunnel) traz o comando para vários serviços de uma vez e as notas para WSL2, Linux bare-metal e servidor headless.

Para publicar o Airflow na rede local, defina no `.env` o `BIND_ADDRESS` com o endereço do servidor e o `PUBLIC_HOST` com o nome que você vai digitar, e rode `just up orchestration`. Três comportamentos para conhecer:

- **Um nome de host desconhecido recebe `400 Bad Request`.** O próprio Airflow não confere o cabeçalho `Host`, então a proteção de login da stack (`conf/airflow/flumendata_auth.py`) aceita só `localhost`, `airflow`, um endereço IP ou o `PUBLIC_HOST`, como defesa contra DNS rebinding. Defina o `PUBLIC_HOST` no `.env` com o nome que você usa e rode `just up orchestration` (sem nenhum job rodando: o Compose recria o Airflow e, se `RUSTFS_CORS_ORIGINS` não estiver definido, também o RustFS), ou abra o Airflow pelo endereço IP, que sempre funciona.
- **O login tem limite.** O formulário de login recusa mais de cinco POSTs em 40 segundos do mesmo endereço, logins corretos inclusive, e responde `429 Too Many Requests` até o tempo passar. As rotas de token e de login pela API também permitem cinco tentativas que falham em 40 segundos, e a proteção deixa no máximo quatro verificações de senha rodarem ao mesmo tempo. Atrás do mapeamento de portas do Docker, todos os clientes da mesma máquina compartilham um endereço, então as tentativas de uma pessoa podem bloquear as outras por pouco tempo.
- **Não ligue uma configuração de cabeçalhos de proxy para "consertar" esse endereço compartilhado.** Enquanto a porta 8085 está publicada, qualquer cliente poderia forjar os cabeçalhos e contornar os limites. Só o gateway pode ser esse proxy: no modo gateway (`just gateway-on`, [Acesso remoto](../getting-started/remote-access.md#gateway)) o Airflow não publica porta nenhuma, é servido em `https://<PUBLIC_HOST>:8443/airflow/` (também em `https://localhost:8443/airflow/` no próprio host; o `[api] base_url` é sempre `https://<PUBLIC_HOST>:<GATEWAY_PORT>/airflow/`) e roda com `--proxy-headers` limitado ao endereço fixo do gateway, então a guarda de login conta o cliente real. A guarda de Host continua vendo o nome que o navegador usou, então o nome precisa ser `localhost`, um endereço IP ou o `PUBLIC_HOST`. As tarefas continuam alcançando a Execution API em `localhost`, sob o caminho `/airflow`.

## Antes de trocar os segredos do Airflow {#secrets}

O `just init` gera quatro segredos para o Airflow, além da senha do admin. O que cada um protege define quanto custa trocá-lo:

| Segredo | O que protege | O que uma troca faz |
|---|---|---|
| `AIRFLOW_FERNET_KEY` | As senhas das conexões e as variáveis guardadas no banco do Airflow, criptografadas com ela | As já guardadas ficam **ilegíveis**. Anote quais conexões têm senha e quais variáveis você usa, apague-as, troque a chave e crie tudo de novo |
| `AIRFLOW_API_SECRET_KEY` | A sessão do navegador | Toda sessão termina |
| `AIRFLOW_JWT_SECRET` | Os tokens de API (o navegador também usa um) | Todo token termina |
| `AIRFLOW_DB_PASSWORD` | O role `airflow` do PostgreSQL | O `postgres-init` define o novo valor e o Airflow é recriado com ele |

Depois de qualquer troca rode `just up orchestration`: um `just up` simples não toca o profile inativo, então o Airflow ficaria com o valor antigo. Recriar o `airflow` interrompe as tarefas em execução, que então rodam de novo ([acima](#failure)). O procedimento completo está em [Variáveis de ambiente](../configuration/environment.md#rotating-secrets). O banco do Airflow não guarda nenhuma conexão com senha até você adicionar uma, então uma instalação nova não perde nada ao trocar a chave Fernet; uma instalação em uso perde.

## Memória {#memory}

O `airflow` tem limite de 1,5 GiB. Na tarefa 3.1 (Airflow 3.4.1, WSL2, um worker) a memória de processo do container ficou em cerca de 730 a 830 MiB em repouso e em 883 a 893 MiB depois de três execuções completas seguidas do `just test`, sem swap; o pico do kernel, com o cache de páginas incluído, foi 1239 MiB. Duas tarefas PySpark ao mesmo tempo o levaram a 1129 MiB, e três a 1247 MiB com o cache de páginas espremido, e por isso o `parallelism` é 2. Com as DAGs de exemplo, medido na tarefa 3.2 com `docker stats`, o container usou 924 MiB em repouso e 949 MiB durante uma rodada de benchmark. O `docker-socket-proxy` tem limite de 64 MiB e usou 3,0 MiB em repouso, 5,3 MiB durante uma rodada e 7,1 MiB depois de duas execuções completas do `just test` (mesma medição). O one-shot `airflow-init` teve pico de 183 MiB num banco vazio, com limite próprio de 768 MiB. Os limites do núcleo com `orchestration` somam cerca de 13,6 GiB (12 GiB + 1,5 GiB + 64 MiB), então ele cabe num host de 16 GB sem `bi`, `sql` nem `scale` junto. Os limites vêm do [orçamento de memória](../roadmap/v2-plan.md#41-servicos-profiles-e-orcamento-de-memoria) e a tabela medida está em [Preparação do host](../getting-started/host-setup.md#memory-and-profiles).

Se você aumentar o `parallelism` em `conf/airflow/airflow.cfg`, aumente também o `mem_limit` do `airflow` em `compose/orchestration.yaml`: cada tarefa PySpark em execução soma cerca de 90 MiB. Quando a memória acaba, o kernel mata um processo: se for uma tarefa, ela falha; se for um dos quatro processos, o container reinicia e toda tarefa em execução é interrompida.

## Atualizando o Airflow {#upgrade}

A migração de metadados de uma nova versão do Airflow roda no próximo `just up orchestration` e não pode ser desfeita, então faça antes um dump do banco `airflow`. Em ordem:

1. Pare o Airflow, para que nada escreva enquanto o dump roda:

    ```bash
    docker compose --profile orchestration stop airflow
    ```

2. Faça o dump do banco, fora do repositório e legível só por você (o [PostgreSQL](postgres.md#backup) tem a mesma receita para os outros bancos):

    ```bash
    (umask 077; mkdir -p ~/flumendata-backup
     docker compose exec -T postgres sh -c 'exec pg_dump -U "$POSTGRES_USER" -Fc airflow' > ~/flumendata-backup/airflow.dump)
    ```

3. Passe para a nova versão (`git pull`) e inicie-a, o que constrói a nova imagem e migra:

    ```bash
    just up orchestration
    ```

Se a migração falhar, o `airflow-init` diz isso e o `airflow` não inicia. Se a mensagem disser "Can't locate revision", o banco é mais novo que a imagem: volte a usar a imagem mais nova, ou restaure o dump (o [PostgreSQL](postgres.md#backup) mostra como, com `airflow` no lugar de `superset` e antes `--profile orchestration stop airflow`). O dump guarda os hashes de senha dos usuários e as conexões que você adicionou, criptografadas com a `AIRFLOW_FERNET_KEY`, então mantenha-o tão privado quanto o `.env`.

Como uma nova versão do Airflow entra no repositório (o lock, o arquivo de constraints, os pins) é uma tarefa de quem mantém o projeto: veja o procedimento de atualização na [página de compatibilidade](../reference/compatibility.md#procedimento-de-atualizacao).

## Problemas e soluções {#problems}

| Sintoma | Causa | O que fazer |
|---|---|---|
| `400 Bad Request` da proteção de login | Você abriu o Airflow por um nome que não é o `PUBLIC_HOST` | Defina o `PUBLIC_HOST` no `.env` e rode `just up orchestration`, ou use o endereço IP |
| `429 Too Many Requests` ao entrar | Mais de cinco tentativas de login em 40 segundos deste endereço | Espere um minuto |
| A senha do `.env` não funciona | A senha do admin foi trocada no menu do Airflow, ou o `.env` foi editado depois da primeira partida; o `.env` é só o valor inicial | Rode `just airflow-password` para definir uma nova nos dois lugares |
| O `just airflow-password` diz que o PostgreSQL não está rodando | A stack está parada | `just up orchestration` |
| O `just up orchestration` falha no `airflow-init` | Um valor errado no `.env` (por exemplo `AIRFLOW_ADMIN_PASSWORD` com menos de 12 caracteres), ou um banco mais novo que a imagem | O `just logs airflow-init` mostra qual passo parou |
| O `airflow` reinicia, ou uma tarefa é "killed" | O limite de 1,5 GiB foi atingido, em geral por mais trabalho PySpark do que o limite comporta | `docker stats`; mantenha o `parallelism` em 2 ou aumente o limite ([Memória](#memory)) |
| O `airflow` fica `unhealthy` | Um processo parou de enviar heartbeats | `docker compose --profile orchestration restart airflow` e depois `just logs airflow` |
| Um arquivo de DAG não está na lista | Ele tem um erro de import, ou não é legível pelo uid 50000 | `docker compose --profile orchestration exec airflow airflow dags list-import-errors`; `chmod -R a+rX dags` |
| Uma tarefa que estava rodando começa de novo depois de um reinício | Uma parada ou uma falha a interrompeu | Esperado: faça a tarefa idempotente ([acima](#failure)) |
| Uma tarefa que escreve espera cerca de 30 segundos antes de começar | A tarefa de escrita anterior falhou ou foi interrompida, e o próximo escritor espera para que uma escrita já em andamento termine | Esperado ([por quê](#rerun)) |
| O `just dag-run example_benchmark_trigger` termina com código 3 e a tarefa é ignorada (skipped) | O container do runner não existe: o `just down` o removeu | `just bench-create` e rode de novo ([O gatilho do benchmark](#benchmark)) |
| O `just bench-create` diz que o runner está rodando | Uma rodada ainda está em andamento | Espere ela terminar, ou pare o container, e rode de novo |
| A tarefa de benchmark falha e o log dela diz que a rodada foi recusada (código de saída 2) | O cluster Spark ou o Trino que estão no ar não estão no orçamento do cenário (por exemplo depois de um `just up`, que traz todos os padrões de volta), ou os dados não são a referência | `just bench-scenario <cenário>` e rode a DAG de novo; a mensagem cita o comando |
| O log de uma tarefa em execução tem uma linha de origem extra "Could not read served logs" | O scheduler e o triggerer iniciam com `--skip-serve-logs`: a stack não roda servidor de logs, e o servidor web lê os logs do volume | Cosmético, visto nos testes da tarefa 3.1; o log em si está lá |
| A página `/auth/docs` ou `/execution/docs` responde 404 | A proteção bloqueia as páginas de documentação da API, que carregam scripts de CDNs públicas | De propósito |

## Notas de segurança {#security}

O Airflow publica em `BIND_ADDRESS` só porque tudo exige o login, exceto as rotas de login, a verificação de saúde e o número da versão. A verificação de senha é do gerenciador de autenticação FAB, com hashes scrypt com sal no banco `airflow`, sem papel anônimo e sem auto-registro. O login padrão do Airflow 3 (`SimpleAuthManager`) guarda as senhas em texto puro num arquivo e é descrito pelo próprio Airflow como feito para desenvolvimento e testes, e por isso não é usado. A proteção de login também envia `X-Frame-Options` e `X-Content-Type-Options` em toda resposta.

- **Quem pode adicionar uma DAG é administrador.** Uma DAG é código que roda com os direitos do serviço, e as suas tarefas herdam o ambiente do container: a senha do banco, a chave Fernet, a chave secreta da API e o segredo JWT. Ponha em `dags/` só código que você executaria no host.
- **Mantenha o token privado.** Um token de API é uma senha por até 12 horas. O logout da UI o encerra; a rota `/auth/logout` chamada sozinha não encerra um token que alguém copiou.
- **Depois de um vazamento suspeito, troque a senha e procure usuários que você não criou.** O token de um administrador pode criar um usuário, e esse usuário continua funcionando depois da troca de senha. Liste-os com `just psql -d airflow -c 'SELECT username, active, created_on FROM ab_user ORDER BY id'`, remova os que você não conhece no gerenciamento de usuários do Airflow e depois troque `AIRFLOW_JWT_SECRET` e `AIRFLOW_API_SECRET_KEY` ([acima](#secrets)).
- **O Docker só é alcançável pelo proxy.** O Airflow não tem socket do Docker, e o proxy o deixa iniciar, inspecionar, parar e ler o log de um container e nada além disso ([acima](#docker-proxy)). Mantenha assim: não monte o socket no `airflow`, não amplie a allowlist e não ponha outro serviço na rede `internal`.
- **A `pipelines/` é tão sensível quanto a `dags/`.** A DAG medallion executa o `pipelines/run.py` a partir de um mount somente leitura, então quem pode alterar um arquivo ali executa código com os direitos do serviço.
- **Não publique mais.** O Airflow não tem rota até o metastore nem até o RPC do Spark, e a stack mantém assim.

Os achados aceitos do scan da sua imagem, e o que eles pedem de você (acima de tudo, nenhuma mudança na proteção de login, nenhuma capability extra, nenhum socket do Docker e nenhuma entrada não confiável numa DAG), estão em [Limitações conhecidas](../reference/known-limitations.md#airflow-image-findings).

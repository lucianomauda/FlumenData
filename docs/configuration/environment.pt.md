# Variáveis de ambiente

O FlumenData lê suas configurações de dois arquivos na raiz do repositório. Eles têm donos diferentes e nunca se sobrepõem.

| Arquivo | O que contém | Quem altera | No git |
|---|---|---|---|
| `versions.env` | Só pins: tags e digests de imagens, versões e checksums de JARs e binários, versões das ferramentas do host | O agente `version-researcher` e o Renovate, com evidência | Sim |
| `.env` | Configurações do host (endereços, portas, caminhos, dimensionamento) e os segredos gerados | Você, depois que o `just init` o cria | Não (ignorado pelo git, modo 600) |
| `.env.example` | O modelo que o `just init` copia para `.env` | Quem desenvolve | Sim |

O Compose carrega os dois arquivos em cada `include` do `compose.yaml`, então as receitas do `just` e um `docker compose` direto enxergam os mesmos valores, sem a flag `--env-file`. O `scripts/check-pins.sh` falha se o `.env` ou o seu shell definir uma chave que pertence ao `versions.env`, porque um valor ali sobrescreveria um pin sem aviso. Não exporte essas chaves nem copie versões para o `.env`. As versões em si estão na [página de compatibilidade](../reference/compatibility.md).

O `.env` é só `CHAVE=VALOR`, uma por linha: sem aspas, sem espaços em volta do `=`, comentários em linhas próprias.

## Rede e exposição

| Variável | Padrão | Significado |
|---|---|---|
| `BIND_ADDRESS` | `127.0.0.1` | Endereço em que publicam os serviços com autenticação nativa: o RustFS (API e console), o JupyterLab, o Superset (profile `bi`) e o Airflow (profile `orchestration`) (uma só variável publica todos); no modo gateway o Superset e o Airflow não publicam porta. Use um endereço da LAN só em rede confiável: o tráfego é HTTP puro, então a senha root do RustFS, a senha do JupyterLab e as senhas do Superset e do Airflow (com os cookies de sessão) atravessam a LAN em claro a cada login e todos os dados S3 ficam sem criptografia. Um túnel SSH evita isso ([Acesso remoto](../getting-started/remote-access.md)) |
| `LOCAL_BIND_ADDRESS` | `127.0.0.1` | Endereço dos endpoints sem autenticação: UI do Spark master, History Server, Spark Connect e Trino. Deve continuar em loopback: o `scripts/check-pins.sh` recusa qualquer outro, porque quem alcança o Spark Connect executa código. De outra máquina, use o gateway ou um túnel SSH |
| `GATEWAY_BIND_ADDRESS` | `127.0.0.1` | Endereço em que o gateway Caddy (profile `gateway`) publica as suas cinco portas TLS, e o único serviço que deve usá-lo. Defina o endereço do servidor na LAN para servir a stack na rede por TLS, e mantenha o `BIND_ADDRESS` em loopback. O `scripts/check-pins.sh` recusa `0.0.0.0`, e recusa qualquer outro serviço neste endereço quando ele é um endereço da LAN diferente de `BIND_ADDRESS` ([Acesso remoto](../getting-started/remote-access.md#gateway)) |
| `PUBLIC_HOST` | `localhost` | Nome de host que as pessoas digitam no navegador. Compõe a origem CORS padrão do console do RustFS. Use o nome DNS ou o IP da LAN do servidor quando a stack roda em outra máquina. É também o único nome de `Host` extra que o Superset e o Airflow aceitam (além de `localhost`, do nome do próprio serviço e de endereços IP). Com o gateway, é também o nome que os clientes digitam, o nome no certificado (use aqui o IP do servidor na LAN quando não há DNS) e a URL pública do Airflow. Precisa ser um nome de host ou um endereço IP: letras, dígitos, `.`, `-` e `_`, começando e terminando com letra ou dígito, ou um endereço IPv6 entre `[colchetes]`. Espaço, porta, chaves (`{` `}`) ou `*` são recusados pelo `scripts/check-pins.sh` e pelo container do gateway na partida, porque o Caddyfile lê este valor como texto |

A justificativa e as receitas de acesso estão em [Acesso remoto](../getting-started/remote-access.md).

## Dados no host {#data-on-the-host}

| Variável | Padrão | Significado |
|---|---|---|
| `DATA_DIR` | `./data` | Onde o RustFS guarda os objetos (`$DATA_DIR/rustfs`), onde o JupyterLab guarda os seus notebooks (`$DATA_DIR/notebooks`) e onde o gateway guarda a autoridade certificadora e o seu certificado próprio (`$DATA_DIR/gateway`). Caminhos relativos partem da raiz do repositório. O `scripts/check-pins.sh` recusa `/`, um diretório de sistema em si (`/etc`, `/usr`, `/var`, `/bin`, `/sbin`, `/lib*`, `/boot`, `/dev`, `/proc`, `/sys`, `/run`, `/root`, `/opt`, `/srv`, `/tmp`, `/home`), qualquer coisa sob `/etc`, `/usr`, `/bin`, `/sbin`, `/lib*`, `/boot`, `/dev`, `/proc` ou `/sys`, o seu próprio diretório home, o repositório e qualquer diretório pai dele. Um subdiretório dedicado do seu home, de `/srv`, `/opt` ou `/var` (por exemplo `/srv/flumendata`) vale. Um subdiretório de `/tmp` é aceito, mas não para dados que você quer guardar: o `/tmp` costuma ser um tmpfs ou ser limpo na inicialização. Os bind mounts são julgados pelo caminho real, então um link simbólico dentro do repositório que sai dele é recusado, enquanto um `DATA_DIR` que é ele mesmo um link simbólico (um disco de dados) funciona. Mantenha no sistema de arquivos do Linux (ext4 ou xfs), não em `/mnt/c` no WSL2. O PostgreSQL não fica aqui: usa o volume nomeado `postgres-data`, e cada serviço do Spark tem seu próprio volume de work-dir |
| `RUSTFS_MEM_LIMIT` | `1g` | Limite de memória do container do RustFS. Aumente quando um worker passar de 4 cores: veja [Memória para o armazenamento](#storage-memory). Um cenário de benchmark o define em 2 GiB, só para aquele comando, pelo `just bench-scenario`, sem mexer no `.env` |
| `HOST_UID`, `HOST_GID` | seu `id -u` e `id -g` | Dono dos arquivos do RustFS e dos notebooks em `DATA_DIR`, e o usuário e grupo com que o container do JupyterLab roda. O `just init` preenche; o `scripts/gen-secrets.sh` se recusa a rodar como root, a menos que `FLUMEN_ALLOW_ROOT=1` esteja definido. <span id="host-uid"></span>Nem assim o root é aceito, como uid ou como gid e em qualquer grafia (`0`, `00`, `+0`, `-0`): o `scripts/check-pins.sh` recusa uma configuração em que `rustfs`, `jupyterlab` ou `caddy` rodariam como root ([H15](../reference/compatibility.md#h15)). Rode o `just init` como um usuário comum. Se ele já rodou como root (depois do `FLUMEN_ALLOW_ROOT=1`), ponha no `.env` um `HOST_UID` e um `HOST_GID` de um usuário comum, depois rode `chown -R <uid>:<gid> "$DATA_DIR"/rustfs "$DATA_DIR"/notebooks "$DATA_DIR"/gateway` e também `chown <uid>:<gid> .env` se o `just` for rodar com esse usuário: o `just init` os criou como root com modo 700 (e o `.env` com modo 600), e os serviços não conseguiriam abri-los |
| `COMPOSE_PROFILES` | vazio | Profiles, separados por vírgula, que um `just up` ou `docker compose up` simples também sobe: `scale`, `sql`, `bi`, `orchestration`, `gateway`, `uc`. Vazio significa só o core. `scale`, `sql`, `bi`, `orchestration` e `gateway` existem hoje (o `bi` traz o Trino sozinho, e o `just up` constrói a imagem do Superset quando o `bi` está ativo e a do Airflow quando o `orchestration` está), e o experimental `uc` também (o servidor do Unity Catalog, [detalhes](../services/unity-catalog.md)). O `gateway` é colocado aqui pelo `just gateway-on`, junto com o `COMPOSE_FILE`; não o acrescente à mão. Não coloque `test`, `pipeline` nem `bench` aqui: o `just test`, o `just pipeline-run` e o `just bench-create` cuidam deles |
| `COMPOSE_FILE` | não definido | Escrito pelo `just gateway-on` como `compose.yaml:compose/gateway-mode.yaml` e removido pelo `just gateway-off`. O segundo arquivo é o modo gateway: o Superset e o Airflow não publicam porta e confiam nos cabeçalhos encaminhados do gateway. O `scripts/check-pins.sh` recusa o profile `gateway` sem este arquivo e este arquivo sem o profile |
| `COMPOSE_PROJECT_NAME` | não definido | Não o defina. O nome do projeto é fixo, o `name:` do `compose.yaml` (`flumendata`): o `just clean --data` lista os volumes desse nome, e o proxy do socket do Docker libera só `flumendata-bench-runner-1` e `flumendata-bench-runner-2-1`. O `scripts/check-pins.sh` recusa qualquer outro valor, no ambiente ou no `.env` |

O `just init` cria `$DATA_DIR/rustfs`, `$DATA_DIR/notebooks` e `$DATA_DIR/gateway` (modo 700) e um arquivo marcador, `$DATA_DIR/.flumendata-data`. O `just clean --data` se recusa a apagar qualquer coisa num diretório sem esse marcador; quando roda, apaga também todo volume nomeado do Docker do projeto (não só o do PostgreSQL), os seus notebooks junto com os objetos, e também o `$DATA_DIR/gateway`: a autoridade certificadora do gateway (todo cliente terá de confiar em uma raiz nova) e o seu certificado e chave próprios (guarde uma cópia fora do `DATA_DIR`).

## Dimensionamento do Spark

Estas três configurações valem para cada worker do Spark. O desenho padrão tem dois workers, cada um num container de 4,5 GiB que roda um executor de 3 GiB. O worker 2 só roda com o profile `scale` (`just scale-on`).

| Variável | Padrão | Significado |
|---|---|---|
| `SPARK_WORKER_CORES` | `2` | Cores que cada worker oferece, e cores de cada executor. Use de 2 a 4; com mais, aumente também o `RUSTFS_MEM_LIMIT` ([Memória para o armazenamento](#storage-memory)) |
| `SPARK_EXECUTOR_MEMORY` | `3g` | Heap do único executor que cada worker roda. É também exatamente a memória que o worker oferece, então o worker sempre consegue alocar seu executor. (`SPARK_WORKER_MEMORY` não existe mais: apague de um `.env` antigo, onde agora é ignorada) |
| `SPARK_WORKER_MEM_LIMIT` | `4608m` | Limite de memória do container de um worker |

**A regra: mude as duas variáveis de memória juntas.** O limite precisa comportar o heap do executor mais cerca de 1,5 GiB para o daemon do worker (256 MiB de heap), as partes off-heap do executor com teto (memória direta, metaspace, code cache, threads), os workers Python (um por core, cada um fazendo spill acima de 256 MiB) e o `/tmp`. Portanto `SPARK_WORKER_MEM_LIMIT` fica em torno de `SPARK_EXECUTOR_MEMORY` + 1,5g.

| `SPARK_EXECUTOR_MEMORY` | `SPARK_WORKER_MEM_LIMIT` | Uso |
|---|---|---|
| `2g` | `3584m` | Hosts pequenos e CI: o `scripts/ci/size-for-ci.sh` aplica este par para que dois workers caibam num runner hospedado |
| `3g` | `4608m` | O padrão; o que o orçamento de memória e as medições descrevem |
| `6g` | `7680m` | Hosts maiores, para consultas mais pesadas |

Um limite abaixo da regra faz o kernel matar o worker (veja `restarts` e `oom` no `scripts/ci/measure-memory.sh`, em [Testes e CI](../development/testing.md)). O Spark Connect lê os mesmos dois valores como `spark.executor.memory` e `spark.executor.cores`, então os executores que ele pede sempre cabem nos workers. O `just up` aplica a mudança recriando os serviços afetados. O dimensionamento do host inteiro está no [orçamento de memória](../roadmap/v2-plan.md). O que um segundo worker ou mais cores por worker valem, medido em três tamanhos de dados, está em [Tamanho do cluster e crescimento dos dados](../guides/cluster-size.md#sizes).

### Memória para o armazenamento {#storage-memory}

O RustFS guarda em memória os buffers das leituras em andamento. O que o `RUSTFS_MEM_LIMIT` precisa comportar cresce com o número de cores do Spark que leem ao mesmo tempo (`SPARK_WORKER_CORES` × workers) e com o tamanho dos dados.

| Workers | `RUSTFS_MEM_LIMIT` |
|---|---|
| Até 4 cores cada (a faixa recomendada) | `1g`, o padrão |
| Mais de 4 cores cada, ou consultas pesadas em tabelas de vários gigabytes | `2g` (uma margem: o benchmark rodou com ela, `1g` não foi testado em tabelas desse tamanho) |

O padrão vem do notebook de estresse na escala 1, executado uma vez por linha em 2026-12-15:

| Cores do Spark no total | `RUSTFS_MEM_LIMIT` | `OPTIMIZE ZORDER` | Resultado |
|---|---|---|---|
| 2 | `512m` | 77 s | Conclui |
| 4 (2 workers) | `512m` | 54 s | Conclui |
| 6 | `512m` | 291 s | Trava, e depois o kernel mata o RustFS |
| 12 (2 workers) | `512m` | 1218 s | Trava, e depois o kernel mata o RustFS |
| 12 (2 workers) | `1g` | 34 s | Conclui; a memória do próprio RustFS chegou a cerca de 740 MiB, com o swap |
| 12 (2 workers) | `4g` | 30 s | Conclui |

A medição cobre só o Spark, com tabelas de até cerca de 1,5 GB. O Trino lê o mesmo armazenamento e não fez parte dela.

Uma execução posterior, maior, aponta para o mesmo lado. No [benchmark dos tamanhos de cluster](../guides/cluster-size.md) (escalas 1 a 3, com o RustFS em 2 GiB), a maior memória do próprio RustFS, swap incluído, foi 808 MiB, com um worker de 6 cores na maior escala; as outras execuções de 6 cores tiveram pico entre 325 e 552 MiB. Isso fica abaixo do padrão de `1g` e bem acima dos `512m` que travaram, e é por isso que a tabela acima mantém `2g` para mais de 4 cores só como margem: aquelas execuções tinham 2 GiB e não foram repetidas com 1 GiB.

Quando o limite é baixo demais, o RustFS primeiro enche a memória e o swap dele e ocupa todas as CPUs do host: a consulta para de avançar enquanto as tasks do Spark esperam, por vários minutos. As tasks que falham informam `Timeout while fetching result for range[...]` (`just logs spark-connect`), e o `docker stats` mostra o RustFS usando quase todas as CPUs (a coluna de memória dele chega ao limite também em execuções normais, por causa do page cache). Depois, o kernel pode matar o RustFS; o Docker o reinicia, as leituras em andamento falham com `Connection refused`, e o Spark refaz as tasks. Num host sem swap, espere que ele seja morto mais cedo. O `scripts/ci/measure-memory.sh` mostra o reinício na coluna `restarts` ([Testes e CI](../development/testing.md)), mas a coluna `oom` volta a 0 quando o container reinicia. O log do kernel guarda o registro: `journalctl -k | grep 'Killed process'` (com `sudo` se o seu usuário não puder lê-lo).

## Portas

| Variável | Padrão | Serviço | Publicada em |
|---|---|---|---|
| `RUSTFS_API_PORT` | `9000` | API S3 do RustFS | `BIND_ADDRESS` |
| `RUSTFS_CONSOLE_PORT` | `9001` | Console do RustFS | `BIND_ADDRESS` |
| `JUPYTER_PORT` | `8888` | JupyterLab | `BIND_ADDRESS` |
| `SUPERSET_PORT` | `8088` | Superset (profile `bi`; tem login próprio) | `BIND_ADDRESS` (nenhuma porta no modo gateway) |
| `AIRFLOW_PORT` | `8085` | Airflow (profile `orchestration`; tem login próprio) | `BIND_ADDRESS` (nenhuma porta no modo gateway) |
| `SPARK_MASTER_UI_PORT` | `8080` | UI do Spark master | `LOCAL_BIND_ADDRESS` |
| `SPARK_CONNECT_PORT` | `15002` | Spark Connect | `LOCAL_BIND_ADDRESS` |
| `SPARK_HISTORY_PORT` | `18080` | Spark History Server | `LOCAL_BIND_ADDRESS` |
| `TRINO_PORT` | `8082` | Trino (profiles `sql` e `bi`; sem autenticação) | `LOCAL_BIND_ADDRESS` |
| `GATEWAY_PORT` | `8443` | Gateway: as UIs por caminho e o Spark Connect (profile `gateway`) | `GATEWAY_BIND_ADDRESS` |
| `GATEWAY_TRINO_PORT` | `8444` | Gateway: o Trino | `GATEWAY_BIND_ADDRESS` |
| `GATEWAY_S3_PORT` | `8445` | Gateway: a API S3 do RustFS | `GATEWAY_BIND_ADDRESS` |
| `GATEWAY_CONSOLE_PORT` | `8446` | Gateway: o console do RustFS | `GATEWAY_BIND_ADDRESS` |
| `GATEWAY_JUPYTER_PORT` | `8447` | Gateway: o JupyterLab, em `/` de uma origem própria | `GATEWAY_BIND_ADDRESS` |

O PostgreSQL (5432) e o Hive Metastore (9083) nunca são publicados, nem as portas de RPC do Spark. O `scripts/check-pins.sh` confere isso na configuração resolvida a cada `just up`.

## Gateway {#gateway}

Configurações do gateway Caddy (profile `gateway`). Ligue-o com `just gateway-on`; o que ele roteia e como usá-lo está em [Acesso remoto](../getting-started/remote-access.md#gateway). As portas e o `GATEWAY_BIND_ADDRESS` estão nas duas tabelas acima.

| Variável | Padrão | Significado |
|---|---|---|
| `GATEWAY_USER` | `flumen` | O usuário do gateway: o login da UI do Spark master, do History Server e do Trino, e a identidade no Trino de toda consulta que passa pelo gateway. Não é secreto. Só letras, dígitos, `.`, `_` e `-` (`[A-Za-z0-9._-]+`) |
| `GATEWAY_CPUS` | `1` (comentada no `.env.example`) | O limite de CPU do container `caddy`. Cada senha errada enviada a uma rota com autenticação basic custa uma verificação bcrypt, então o limite impede que uma enxurrada de senhas erradas tome os núcleos do host; ela deixa lento só o gateway. O `scripts/check-pins.sh` exige um limite |
| `GATEWAY_OWN_CERT` | não definido | `1` usa o seu próprio certificado: a cadeia completa em `$DATA_DIR/gateway/own-tls/cert.pem` e a chave em `$DATA_DIR/gateway/own-tls/key.pem` (o gateway se recusa a iniciar sem eles), em vez da CA interna do Caddy. Guarde uma cópia dos dois fora do `DATA_DIR`: o `just clean --data` os apaga. O `just test` então lê a CA que o assinou em `$DATA_DIR/gateway/own-tls/ca.pem`, e o certificado também precisa nomear `gateway` e `localhost` (os nomes da sonda); este modo não foi executado de verdade com o `just test` |
| `GATEWAY_SUBNET` | `172.30.254.0/24` (comentada no `.env.example`) | A sub-rede da rede privada `gateway` que o `caddy`, o Superset e o Airflow dividem. Mude-a, junto com as duas variáveis abaixo, só quando ela colidir com uma rede sua |
| `GATEWAY_IP_RANGE` | `172.30.254.128/25` (comentada no `.env.example`) | A parte da sub-rede que o Docker distribui ao Superset e ao Airflow. Ela exclui o `GATEWAY_PROXY_IP`, então nenhum outro container pode tomá-lo. Deve estar dentro de `GATEWAY_SUBNET` |
| `GATEWAY_PROXY_IP` | `172.30.254.2` (comentada no `.env.example`) | O endereço fixo do `caddy` nessa rede. O Superset e o Airflow confiam no endereço de cliente encaminhado só deste endereço. Deve estar dentro de `GATEWAY_SUBNET` e fora de `GATEWAY_IP_RANGE`; o `scripts/check-pins.sh` recusa qualquer outra combinação |

## Airflow

| Variável | Padrão | Significado |
|---|---|---|
| `AIRFLOW_LOG_RETENTION_DAYS` | `14` (comentada no `.env.example`) | Dias de retenção dos logs de tarefa no volume `airflow-logs`: o container `airflow` apaga os arquivos mais antigos na partida e a cada hora. Deve ser um número inteiro; qualquer outra coisa faz o container sair na partida. Nada mais limita o tamanho dos logs ([Airflow](../services/airflow.md#logs)) |
| `DOCKER_SOCKET` | `/var/run/docker.sock` (comentada no `.env.example`) | Caminho do socket do Docker no host, que só o `docker-socket-proxy` monta, somente leitura, para que a DAG de benchmark possa iniciar, parar e ler o log de um container. O padrão é onde um Docker rootful o tem; defina o caminho do seu quando estiver em outro lugar. O `scripts/check-pins.sh` aceita só um caminho absoluto terminado em `.sock`. O Docker rootless não é suportado ([Airflow](../services/airflow.md#docker-proxy)) |

## Laboratório de engines {#engine-lab}

| Variável | Padrão | Significado |
|---|---|---|
| `BENCH_DATAGEN_MEM_LIMIT` | `1536m` (comentada no `.env.example`) | Limite de memória do one-shot `bench-datagen` que o `just bench-data` roda. O padrão serve para os fatores de escala 1 e 10 |
| `BENCH_DATAGEN_CPUS` | `4` (comentada no `.env.example`) | Limite de CPU do mesmo one-shot (o gerador usa até 4 threads). O Docker recusa um limite acima das CPUs do host, então reduza-o num host com menos de 4 |

Os tamanhos de um cenário não ficam no `.env`. Um cenário (`4x4` ou `4x8`) é um orçamento total de CPUs e memória que o [`just bench-scenario`](commands.md#bench) dá ao RustFS, ao cluster Spark e ao Trino por variáveis de shell daquele único comando: ele sobrescreve o `RUSTFS_MEM_LIMIT` e os tamanhos `SPARK_*` e `TRINO_*` só para aquele comando, e o `just up` traz todos os padrões de volta. Os números dele estão em `bench/scenarios/<cenário>.env`. A rodada que um container de runner executa é o `BENCH_ROUND` do `just bench-create <rodada> <cenário>`, um arquivo de `bench/rounds/`. O `scripts/check-pins.sh` recusa só as variáveis que apenas um cenário define, por exemplo `BENCH_SCENARIO`, `SPARK_CONNECT_CPUS`, `SPARK_WORKER_CPUS` e `TRINO_MEM_LIMIT`; os ajustes documentados nesta página, como `RUSTFS_MEM_LIMIT` e `SPARK_WORKER_CORES`, continuam sendo seus. Veja a [metodologia do benchmark](../benchmark/methodology.md#scenarios).

## Armazenamento de objetos

| Variável | Padrão | Significado |
|---|---|---|
| `S3_BUCKETS` | `lakehouse storage spark-events bench` | Buckets que o `storage-init` cria, separados por espaço, e os únicos que a chave de workload alcança. Mantenha `lakehouse` (o warehouse) e `spark-events` (logs de eventos): a configuração do Spark aponta para eles |
| `RUSTFS_ROOT_USER` | `flumen-admin` | Nome da conta root do RustFS: login no console e administração. Não é secreto |
| `RUSTFS_CORS_ORIGINS` | comentada | Origens permitidas pelo console e pela API do RustFS, separadas por vírgula, sem `*`. Sem ela, a origem é `http://<PUBLIC_HOST>:<RUSTFS_CONSOLE_PORT>`, e no modo gateway também `https://<PUBLIC_HOST>:<GATEWAY_CONSOLE_PORT>`. Se você a definir no modo gateway, inclua a origem `https://` do gateway, ou o login no console pela porta do gateway deixa de funcionar |

## Segredos

Deixe-os vazios no `.env.example`: o `just init` preenche cada um que estiver vazio com um valor aleatório e nunca muda um que já esteja definido. Os nomes abaixo são as chaves, não os valores.

| Variável | Usada por | Notas |
|---|---|---|
| `POSTGRES_USER` | PostgreSQL | Nome do superusuário, padrão `postgres`. Não é secreto |
| `POSTGRES_PASSWORD` | PostgreSQL, `postgres-init` | Senha do superusuário, usada pelo `just psql` |
| `METASTORE_DB_PASSWORD` | `postgres-init`, Hive Metastore | Senha do role `metastore` |
| `SUPERSET_DB_PASSWORD` | `postgres-init`, Superset | Senha do role `superset` (o banco de metadados do Superset) |
| `AIRFLOW_DB_PASSWORD` | `postgres-init`, Airflow | Senha do role `airflow` (o banco de metadados do Airflow) |
| `RUSTFS_ROOT_PASSWORD` | RustFS, `storage-init` | Senha root. Só para administração: nenhum workload a recebe |
| `S3_ACCESS_KEY`, `S3_SECRET_KEY` | Spark, Hive Metastore, testes, JupyterLab, Trino, Unity Catalog (profile `uc`, só no ambiente do hook de bootstrap) | Chave de workload com privilégio mínimo, limitada aos `S3_BUCKETS` pelo `storage-init`. A access key tem 20 caracteres |
| `BENCH_S3_ACCESS_KEY`, `BENCH_S3_SECRET_KEY` | Runner de benchmark (profile `bench`) | Chave S3 somente leitura do laboratório de engines, criada pelo `storage-init`: ela lista e lê `s3://bench/tpch/` e mais nada. O runner guarda essa chave e nenhuma outra |
| `SPARK_AUTH_SECRET` | Spark master, workers, Spark Connect | Segredo compartilhado do RPC do próprio Spark (`spark.authenticate`) |
| `JUPYTER_PASSWORD` | JupyterLab, testes | Senha de login, em texto puro no `.env` (modo 600). O `just init` gera uma aleatória só quando ela está vazia ou ausente; escolha ou troque com `just jupyter-password` (no mínimo 16 caracteres; a própria imagem recusa qualquer uma com menos de 12). O container faz o hash dela na partida |
| `TRINO_SHARED_SECRET` | Trino (profiles `sql` e `bi`) | `internal-communication.shared-secret` do Trino; exigido mesmo com um único nó |
| `SUPERSET_SECRET_KEY` | Superset (profile `bi`) | `SECRET_KEY` do Flask: assina os cookies de sessão e cifra as senhas das conexões de banco guardadas no Superset |
| `SUPERSET_ADMIN_PASSWORD` | `superset-init` do Superset, testes | Senha do usuário `admin` do Superset, em texto puro no `.env` (modo 600): usada para criá-lo na primeira vez que o `just up bi` roda, e nunca mais (um admin existente mantém a senha). Para escolher a sua, edite no `.env` antes disso, ou troque depois com `just superset-password`, que também atualiza o `.env`. No mínimo 12 caracteres imprimíveis, sem espaços, sem nenhum de `$ # ' " \` nem a crase; um valor menor faz o `superset-init` falhar. Não a esvazie |
| `AIRFLOW_ADMIN_PASSWORD` | `airflow-init` do Airflow, testes | Senha do usuário `admin` do Airflow, em texto puro no `.env` (modo 600): usada para criá-lo na primeira vez que o `just up orchestration` roda, e nunca mais (um admin existente mantém a senha). Para escolher a sua, edite no `.env` antes disso, ou troque depois com `just airflow-password`, que também atualiza o `.env`. No mínimo 12 caracteres imprimíveis, sem espaços, sem nenhum de `$ # ' " \` nem a crase; um valor menor faz o `airflow-init` falhar. Não a esvazie |
| `AIRFLOW_FERNET_KEY` | Airflow (profile `orchestration`) | Criptografa as senhas das conexões e as variáveis guardadas no banco do Airflow |
| `AIRFLOW_API_SECRET_KEY` | Airflow (profile `orchestration`) | Assina a sessão do navegador |
| `AIRFLOW_JWT_SECRET` | Airflow (profile `orchestration`) | Assina os tokens de API (o navegador também usa um) |
| `GATEWAY_PASSWORD` | Gateway (profile `gateway`) | Senha do usuário do gateway `GATEWAY_USER`, em texto puro no `.env` (modo 600). O container do gateway a transforma em hash bcrypt a cada partida e remove o valor em texto puro do seu ambiente. Ela protege as UIs do Spark e o Trino, e não tem limite de tentativas, então mantenha-a aleatória. No mínimo 24 caracteres; com o gateway ligado, o `scripts/check-pins.sh` e o container recusam uma senha menor (o valor gerado é maior) |
| `SPARK_CONNECT_GATEWAY_TOKEN` | Gateway (profile `gateway`), testes | O token bearer que os clientes do Spark Connect enviam pelo gateway: `sc://<host>:8443/;use_ssl=true;token=<este valor>`. O próprio servidor Spark nunca o verifica. No mínimo 32 letras e dígitos, nada além disso (um `*` agiria como curinga na comparação do cabeçalho no gateway); com o gateway ligado, o `scripts/check-pins.sh` e o container recusam qualquer outra coisa. Os 48 caracteres hexadecimais gerados servem |
| `UC_DB_PASSWORD` | `postgres-init`, Unity Catalog (profile `uc`, experimental) | Senha do role `unitycatalog` (o banco de metadados dele) |
| `UC_CREDENTIAL_ENCRYPTION_KEY` | Unity Catalog (profile `uc`) | 32 bytes aleatórios em base64; cifra o segredo S3 que o servidor guarda no PostgreSQL ([Unity Catalog](../services/unity-catalog.md#variables)) |

O `just init` num `.env` existente acrescenta qualquer chave de segredo que esteja faltando, sem tocar no resto. Ele não acrescenta configurações não secretas que um `.env.example` mais novo tenha introduzido: os padrões do Compose cobrem essas, e você pode copiar à mão as linhas que quiser.

## Timeouts

| Variável | Padrão | Significado |
|---|---|---|
| `WAIT_TIMEOUT` | `300` | Segundos que o `just up` e o `just scale-on` esperam até todos os serviços ficarem saudáveis e todos os one-shots terminarem com código 0 |

O `just` não lê o `.env`, então defina esta na linha de comando: `WAIT_TIMEOUT=900 just up`.

## Mudando uma configuração

Depois de editar o `.env`, rode `just up` com os profiles que você usa (por exemplo `just up bi`): o Compose recria só os serviços cuja configuração mudou. Os arquivos em `conf/` são montados somente leitura, e as edições valem quando o serviço reinicia (`docker compose restart <serviço>`). Reinicie o Spark Connect depois de reiniciar o master (veja [Apache Spark](../services/spark.md)).

## Rotacionando segredos {#rotating-secrets}

Esvazie o valor no `.env` (`KEY=`), rode `just init` e depois `just up`, a não ser que a tabela peça mais. O `just init` regenera só as chaves vazias, cada uma no seu formato (por exemplo a `S3_ACCESS_KEY` de 20 caracteres), não toca nos demais valores e mostra nomes de chaves, nunca valores. Ele gera só senhas, chaves e tokens: nomes de usuário (`RUSTFS_ROOT_USER`, `POSTGRES_USER`) não são gerados pelo `scripts/gen-secrets.sh`, então edite-os no `.env` e não os esvazie (um `RUSTFS_ROOT_USER` vazio faz o `just up` parar com um erro).

| Segredo | O que acontece | Passo extra |
|---|---|---|
| `SPARK_AUTH_SECRET` | O Compose recria o master, os workers e o Spark Connect juntos; consultas em andamento e sessões do Connect terminam. O History Server não faz RPC do Spark e continua rodando | Se o worker 2 estiver rodando, use `just up scale`: um `just up` simples não o recria, então ele ficaria com o segredo antigo e não conseguiria se registrar no master. Todos os demais precisam ter o mesmo valor, o que o `just up` garante |
| `METASTORE_DB_PASSWORD` | O `postgres-init` roda a cada `just up` e ajusta a senha do role ao valor do `.env`; o Hive Metastore é recriado com ela | Nenhum |
| `AIRFLOW_DB_PASSWORD` | O `postgres-init` ajusta a senha do role ao valor novo, mas um `airflow` em execução mantém a antiga no ambiente e as suas novas conexões ao banco falham na autenticação | Com o Airflow rodando, use `just up orchestration` (ou deixe `orchestration` no `COMPOSE_PROFILES`): um `just up` simples não toca no profile inativo, então o Airflow não seria recriado. Recriá-lo interrompe as tarefas em execução, que então rodam de novo |
| `SUPERSET_DB_PASSWORD` | O `postgres-init` ajusta a senha do role ao valor novo, mas um `superset` em execução mantém a antiga no ambiente e as suas novas conexões ao banco falham na autenticação | Com o Superset rodando, use `just up bi` (ou deixe `bi` no `COMPOSE_PROFILES`): um `just up` simples não toca no profile inativo, então o Superset não seria recriado |
| `TRINO_SHARED_SECRET` | O Trino é recriado com o valor novo | Com o Trino rodando, use `just up sql` ou `just up bi` |
| `POSTGRES_PASSWORD` | O PostgreSQL só aplica esta variável quando cria um volume de dados novo, então o servidor em execução mantém a senha antiga até você mudá-la no banco, e o `postgres-init` entra com o valor do `.env` | Nesta ordem: (1) esvazie o valor e rode `just init`; o servidor ainda tem a senha antiga, e o `just psql` não precisa de senha; (2) mostre o valor novo com `sed -n 's/^POSTGRES_PASSWORD=//p' .env`, rode `just psql`, depois `\password postgres` (use o seu `POSTGRES_USER`) e digite-o duas vezes; (3) rode `just up`. Não rode `just up` entre (1) e (2): o `postgres-init` não conseguiria entrar |
| `RUSTFS_ROOT_USER`, `RUSTFS_ROOT_PASSWORD` | O RustFS e o `storage-init` são recriados com a nova conta root | Esvazie só o `RUSTFS_ROOT_PASSWORD`; para mudar o nome de usuário, edite o `RUSTFS_ROOT_USER` à mão. Entre no console com os valores novos |
| `S3_SECRET_KEY` | O `storage-init` grava o novo segredo no usuário de workload, e todos os workloads são recriados com ele | Cite os profiles que você usa, por exemplo `just up bi` ou `just up sql scale`: um `just up` simples deixa o Trino e o worker 2 com a chave antiga. Com `uc`, rode também `just up uc`: a chave está no ambiente do hook de bootstrap do Unity Catalog, uma mudança ali muda o hash de configuração do serviço (`docker compose config --hash`), então o `up` recria o `unity-catalog` e o hook grava a chave nova no catálogo |
| `S3_ACCESS_KEY` | O `storage-init` cria um usuário novo com a policy e os workloads passam a usá-lo; o usuário antigo continua no RustFS e continua funcionando com a policy de workload | Cite os profiles que você usa, por exemplo `just up bi` ou `just up sql scale`: um `just up` simples deixa o Trino e o worker 2 com a chave antiga; com `uc`, rode `just up uc` para o hook de bootstrap gravar a chave nova (a recriação do servidor está explicada na linha do `S3_SECRET_KEY`). Apague o usuário antigo no console do RustFS. Depois de um vazamento, rotacione antes o `S3_SECRET_KEY` (o segredo antigo para de valer) ou apague o usuário antigo antes de trocar a chave |
| `JUPYTER_PASSWORD` | O `jupyterlab` é recriado; sessões e kernels abertos terminam | Use `just jupyter-password`: ele pede a nova senha num prompt oculto, grava no `.env` e recria só o `jupyterlab` |
| `SUPERSET_SECRET_KEY` | `superset-init` e `superset` são recriados com a nova chave; todas as sessões e tokens de API terminam | Com o Superset rodando, use `just up bi` (um `just up` simples não toca no profile inativo). As senhas guardadas nas conexões de banco do próprio Superset são cifradas com a chave e não podem mais ser lidas depois da troca. **Antes** de trocar a chave, anote quais conexões têm senha e apague-as; troque a chave e rode `just up bi`; depois crie as conexões de novo (a conexão Trino provisionada não tem senha, então não precisa de nada) |
| `SUPERSET_ADMIN_PASSWORD` | Esvaziá-la e rodar `just init` só gera um valor para o `.env`: um admin existente mantém a senha, porque o `superset-init` cria o usuário uma vez, e o teste de login falha até os dois voltarem a coincidir | Não a esvazie: use `just superset-password` para trocar a senha no Superset e no `.env` juntos |
| `AIRFLOW_FERNET_KEY` | O `airflow-init` e o `airflow` são recriados com a chave nova. A chave criptografa as senhas das conexões e as variáveis guardadas no banco do Airflow, e o que foi guardado com a chave antiga deixa de poder ser lido | Com o Airflow rodando, use `just up orchestration` (um `just up` simples não toca no profile inativo). **Antes** de trocar a chave, anote quais conexões têm senha e quais variáveis você usa, e apague-as; troque a chave e rode `just up orchestration`; depois crie tudo de novo. Uma instalação nova não tem nada disso, então não perde nada |
| `AIRFLOW_API_SECRET_KEY` | O `airflow-init` e o `airflow` são recriados; toda sessão do navegador termina | Com o Airflow rodando, use `just up orchestration` |
| `AIRFLOW_JWT_SECRET` | O `airflow-init` e o `airflow` são recriados; todo token de API termina, e o navegador também usa um token desse tipo | Com o Airflow rodando, use `just up orchestration`. Depois de um vazamento suspeito, procure também usuários que você não criou ([Airflow](../services/airflow.md#security)) |
| `AIRFLOW_ADMIN_PASSWORD` | Esvaziá-la e rodar `just init` só gera um valor para o `.env`: um admin existente mantém a senha, porque o `airflow-init` cria o usuário uma vez, e o teste de login falha até os dois voltarem a coincidir | Não a esvazie: use `just airflow-password` para trocar a senha no Airflow e no `.env` juntos |
| `GATEWAY_PASSWORD` | O container `caddy` é recriado e calcula o hash da nova senha na partida; os navegadores que estavam autenticados nas UIs do Spark e no Trino são questionados de novo | Nenhum: o `just up` inclui o profile `gateway` pelo `COMPOSE_PROFILES`. Avise quem usa o usuário do gateway |
| `SPARK_CONNECT_GATEWAY_TOKEN` | O container `caddy` é recriado com o novo token; o antigo para de funcionar na hora, e uma sessão do Spark Connect que veio pelo gateway falha na próxima chamada | Nenhum: `just up`. Entregue o novo valor a todo cliente que se conecta pelo gateway. Os clientes dentro da rede Docker nunca o usaram |
| `UC_DB_PASSWORD` | O `postgres-init` roda a cada `just up` (inclusive no núcleo) e ajusta a senha do role ao valor novo, mas um `unity-catalog` em execução mantém a antiga no ambiente e as suas novas conexões ao banco falham na autenticação | Com o servidor do Unity Catalog rodando, use `just up uc` (ou deixe `uc` no `COMPOSE_PROFILES`): um `just up` simples não toca no profile inativo, então o servidor não seria recriado |
| `UC_CREDENTIAL_ENCRYPTION_KEY` | O `unity-catalog` é recriado com a chave nova. A chave cifra o segredo S3 que o servidor guarda no banco dele, e o que foi guardado com a chave antiga deixa de poder ser lido. O bootstrap grava a credencial `rustfs` de novo cada vez que o `up` inicia ou recria o container, então esse início a guarda com a chave nova (a reexecução do bootstrap foi testada; uma troca de chave de ponta a ponta, não) | Com o servidor rodando, use `just up uc` (um `just up` simples não toca no profile inativo). Credenciais que você criou à mão no catálogo, por exemplo uma de STS, precisam ser criadas de novo |

!!! warning "Os segredos aparecem no `docker inspect`"
    O Compose entrega os segredos aos containers como variáveis de ambiente, então quem consegue rodar `docker` no host (membro do grupo `docker`) consegue lê-los. A imagem do Spark mantém o `SPARK_AUTH_SECRET` fora das linhas de comando e fora do ambiente das JVMs dos daemons, e a imagem do JupyterLab faz o hash do `JUPYTER_PASSWORD` na partida e o remove do ambiente do servidor, mas o `docker inspect` ainda mostra os dois. O `just config` esconde os valores; o `just config --full` os imprime.

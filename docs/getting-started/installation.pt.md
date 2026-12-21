# Instalação

Esta página leva um host preparado até uma stack FlumenData em execução: clonar o repositório, criar a configuração com `just init`, subir os serviços com `just up` e verificá-los. Tudo é feito por receitas `just` executadas na raiz do repositório. A página de [Comandos](../configuration/commands.md) documenta cada receita e a de [Variáveis de Ambiente](../configuration/environment.md) cada configuração.

Vindo de uma instalação 1.x? Pare-a primeiro e siga [Atualizando da 1.x](upgrade-from-1x.md): as duas versões usam o mesmo nome de projeto Compose e as mesmas portas.

## Antes de começar

Conclua antes a [Preparação do host](host-setup.md). Ela instala o Docker Engine, o plugin Compose, o Buildx e o `just` nas versões travadas e explica a memória que a stack precisa (16 GB de RAM para o conjunto de profiles padrão). Confirme que o seu usuário roda o Docker sem `sudo`:

```bash
docker compose version
just --version
git --version
openssl version
```

O `openssl` é usado pelo `just init` para gerar os segredos. As portas `9000`, `9001`, `8080`, `8888`, `15002` e `18080` precisam estar livres no host, e também a `8082` (Trino, profiles `sql` e `bi`), a `8088` (Superset, profile `bi`) e a `8085` (Airflow, profile `orchestration`) quando você usa esses profiles; as variáveis do `.env` permitem trocá-las (veja [Variáveis de Ambiente](../configuration/environment.md)).

## Baixe o código

```bash
git clone https://github.com/lucianomauda/FlumenData.git
cd FlumenData
```

!!! note "Fixe uma versão"
    A branch padrão, `main`, traz o FlumenData 2.0. Para fixar esta versão, clone a tag: `git clone --branch v2.0.0 https://github.com/lucianomauda/FlumenData.git`. Um checkout de tag não tem branch, então o `git pull` não se aplica a ele: para atualizar, rode `git fetch --tags` e faça o checkout da tag mais nova.

## Inicialize: `just init`

```bash
just init
```

O `just init` prepara o host para a primeira subida. Pode ser executado de novo a qualquer momento sem risco:

1. Verifica se todos os arquivos em `conf/`, `tests/`, `notebooks/`, `pipelines/` e `dags/` são legíveis por outros usuários. Os containers rodam como usuários sem privilégio e leem esses diretórios por montagens somente leitura; um checkout feito com `umask 027` ou `077` faria os serviços falharem na partida. Se a verificação falhar, a receita lista os arquivos e a correção:

    ```bash
    chmod -R a+rX conf tests notebooks pipelines dags
    ```

    O `conf/` é legível por todos por projeto, então nunca coloque uma credencial nele: os segredos ficam no `.env`.

2. Executa o `scripts/gen-secrets.sh`, que cria o `.env` a partir do `.env.example` quando o `.env` não existe e preenche cada segredo vazio com um valor aleatório (senhas do PostgreSQL e do RustFS, a chave S3 das cargas de trabalho, o segredo de RPC do Spark, o segredo compartilhado interno do Trino, a senha do JupyterLab `JUPYTER_PASSWORD` e os segredos do Superset e do Airflow, incluindo as senhas dos `admin` deles). Valores já definidos nunca são sobrescritos, então uma senha que você escolheu permanece, e o `.env` é criado com modo 600. Ele também grava `HOST_UID` e `HOST_GID`, o dono dos arquivos de objetos e de notebooks em disco e o usuário com que o JupyterLab roda. O `.env` é ignorado pelo git; nunca o versione.
3. Cria o diretório de dados: `DATA_DIR` (padrão `./data`, ajustável no `.env`) com um subdiretório `rustfs`, um subdiretório `notebooks` para os seus notebooks e um subdiretório `gateway` para a autoridade certificadora do [gateway](remote-access.md#gateway) (todos modo 700) e um arquivo marcador `.flumendata-data`, que o `just clean --data` exige antes de apagar qualquer coisa.
4. Executa o `scripts/check-pins.sh`, que recusa uma configuração que sobrescreva uma versão travada, publique fora do loopback um endpoint sem autenticação ou use uma imagem sem digest.

!!! note "Um `.env` de um build anterior da 2.0"
    Um `.env` criado por um build anterior da 2.0 pode não ter `SPARK_AUTH_SECRET` (o segredo compartilhado do RPC do próprio Spark) e, a partir da fase 2, `TRINO_SHARED_SECRET` e `JUPYTER_PASSWORD`, e a partir da fase 4 `BENCH_S3_ACCESS_KEY` e `BENCH_S3_SECRET_KEY` (a chave somente leitura do runner de benchmark); o `DATA_DIR/notebooks` também pode não existir. Rode `just init` de novo **antes** do `just up`: ele acrescenta as chaves que faltam, cria o diretório de notebooks e não altera nenhum valor existente. Configurações removidas desde então (como `SPARK_WORKER_MEMORY`, hoje substituída por `SPARK_EXECUTOR_MEMORY` e `SPARK_WORKER_MEM_LIMIT`) são ignoradas; apague-as do `.env` quando quiser.

Revise o `.env` antes da primeira subida se quiser mudar algo: a memória dos workers do Spark, as portas, o `DATA_DIR`, ou `PUBLIC_HOST` e os endereços de bind para o [Acesso remoto](remote-access.md). Mantenha o `DATA_DIR` no sistema de arquivos do Linux (ext4 ou xfs).

## Suba: `just up`

```bash
just up
```

O `just up` executa, em ordem:

1. as mesmas verificações de configuração e de permissões do `just init`;
2. `scripts/ci/build-plan.sh ensure <imagens>`, que constrói as imagens locais dos serviços que o Compose seleciona (`docker compose config --images`): `flumendata.local/hive`, `flumendata.local/spark` e `flumendata.local/jupyter` no core, `flumendata.local/superset` quando o profile `bi` está ativo, `flumendata.local/airflow` quando o `orchestration` está e `flumendata.local/unitycatalog` quando o `uc` está. Ele usa o `docker buildx bake`, mas só para as imagens cuja imagem local não está atual (para as demais ele imprime `build skipped`). Toda imagem base é travada por digest e todo JAR e binário tem o checksum verificado no build. O primeiro build baixa essas entradas e leva vários minutos; as seguintes pulam a imagem cujas entradas não mudaram e terminam em segundos;
3. `docker compose up -d --wait`, que sobe os serviços na ordem das dependências e só retorna quando todo serviço de longa duração está healthy e os serviços one-shot (`postgres-init`, `storage-init`) terminaram com status 0.

A espera é limitada a 300 segundos por padrão. Em um host lento, aumente o limite só para esse comando (ele vale para a espera, não para o build das imagens):

```bash
WAIT_TIMEOUT=600 just up
```

Os componentes opcionais são profiles: `just up scale` sobe também o segundo worker do Spark (ele precisa de cerca de 4,5 GB a mais de memória; veja o [orçamento de memória](host-setup.md#memory-and-profiles)). O `just up sql` sobe o Trino, e o `just up bi` sobe o Superset e, com ele, o Trino (também constrói a imagem do Superset; o Trino tem limite de 3 GiB e o Superset de 1 GiB, veja o [orçamento de memória](host-setup.md#memory-and-profiles)). O `just up orchestration` sobe o Airflow, que constrói a imagem dele na primeira vez e tem limite de 1,5 GiB ([Airflow](../services/airflow.md)). O profile `test` é recusado aqui: ele pertence ao `just test`.

Se o `just up` apontar um serviço não saudável, veja o estado e os logs:

```bash
just ps
just logs hive-metastore
```

## Verifique a stack

```bash
just health
just ps
```

O `just health` mostra uma linha por serviço com o estado e a saúde. Uma stack saudável tem `postgres`, `rustfs`, `hive-metastore`, `spark-master`, `spark-worker-1`, `spark-connect`, `spark-history` e `jupyterlab` em `running` e `healthy`; `postgres-init` e `storage-init` aparecem como `exited` com código 0, que é o estado final normal deles. Com `sql` ou `bi`, o `trino` também fica `running` e `healthy`; com `bi`, o `superset` também, e o `superset-init` aparece como `exited` com código 0; com `orchestration`, o `airflow` fica `running` e `healthy` (pode levar até cerca de dois minutos), o `docker-socket-proxy` também, e o `airflow-init` aparece como `exited` com código 0. O `just ps` mostra os mesmos containers com as portas. Os endpoints publicados são:

| Endpoint | URL | Credenciais |
|---|---|---|
| Console do RustFS | `http://localhost:9001` | `RUSTFS_ROOT_USER` e `RUSTFS_ROOT_PASSWORD` do `.env` |
| API S3 do RustFS | `http://localhost:9000` | a chave das cargas de trabalho, `S3_ACCESS_KEY` e `S3_SECRET_KEY` |
| JupyterLab | `http://localhost:8888` | `JUPYTER_PASSWORD` do `.env`; troque com `just jupyter-password` |
| Superset (profile `bi`) | `http://localhost:8088` | usuário `admin` e `SUPERSET_ADMIN_PASSWORD` do `.env`; troque com `just superset-password` |
| Airflow (profile `orchestration`) | `http://localhost:8085` | usuário `admin` e `AIRFLOW_ADMIN_PASSWORD` do `.env`; troque com `just airflow-password` |
| Trino (profiles `sql`, `bi`) | `http://localhost:8082` | nenhuma (somente loopback); o `just trino` abre a CLI |
| UI do Spark master | `http://localhost:8080` | nenhuma (somente loopback) |
| Spark History Server | `http://localhost:18080` | nenhuma (somente loopback) |
| Spark Connect | `sc://localhost:15002` | nenhuma (somente loopback) |

O PostgreSQL e o Hive Metastore nunca são publicados; use `just psql` para um shell no PostgreSQL. Para rodar os smoke tests contra a stack, veja [Testes e CI](../development/testing.md): `just test` em uma stack ociosa, ou `just test -m "not large"` em uma que esteja em uso.

## Pare e suba de novo

```bash
just down
```

O `just down` remove os containers e as redes e mantém todos os volumes e o diretório de dados. O `just up` traz as mesmas tabelas de volta. Para apagar os dados também, use `just clean --data`, que pede que você digite o caminho completo do `DATA_DIR`; ele apaga todo volume nomeado do projeto (PostgreSQL, resultados do benchmark, logs do Airflow, listados no prompt), os objetos do RustFS, **os seus notebooks** em `DATA_DIR/notebooks` e a autoridade certificadora do gateway em `DATA_DIR/gateway`. Um `just clean` simples pede confirmação e, como o `just down`, mantém os dados.

## Notas por tipo de host

### WSL2

- Clone o repositório dentro da distro (por exemplo `~/FlumenData`), nunca em `/mnt/c`. O `DATA_DIR` também deve ficar no sistema de arquivos do Linux.
- A memória que a stack pode usar é a da VM do WSL, definida no `.wslconfig` (veja a [Preparação do host](host-setup.md#wsl2)).
- A integração WSL do Docker Desktop deve estar desligada para esta distro, para que o Docker Engine instalado pelo `scripts/bootstrap-host.sh` seja o único.
- As portas publicadas ficam na interface de loopback da distro; o Windows as alcança como `localhost`. Se um navegador do Windows não abrir `http://localhost:9001`, veja as notas de WSL em [Acesso remoto](remote-access.md#wsl2).

### Linux bare-metal

Nada é específico deste tipo de host: abra as URLs acima em um navegador na mesma máquina.

### Servidor headless na rede local

Execute todos os comandos por SSH no servidor. A stack publica em `127.0.0.1` por padrão, então, a partir do seu computador, use um túnel SSH para chegar às interfaces e ao Spark Connect; o [Acesso remoto](remote-access.md) traz o comando pronto. Para usar as interfaces web a partir da rede local sem túnel, rode `just gateway-on`: ele coloca uma única entrada TLS na frente de todas, e o Acesso remoto explica como confiar no certificado dela. A próxima seção trata de um servidor sem acesso à internet.

## Um servidor sem acesso à internet

O servidor só precisa de rede para obter as entradas: as imagens base e os arquivos do build, e as imagens baixadas prontas (PostgreSQL e RustFS para o núcleo, Trino para `sql` e `bi`, o proxy do socket do Docker para `orchestration`, o Caddy para `gateway`). Com as imagens na máquina, a stack sobe offline: a opção 1 com o `just up` enquanto as imagens estiverem atuais, a opção 2 com o `just up` quando as imagens conferem com o checkout. Há dois caminhos até lá.

**Opção 1: preparar o servidor enquanto ele está online.** Faça a instalação como acima (`just init` e depois `just up`) uma vez, com acesso à internet, e pare a stack. Isso constrói `flumendata.local/hive`, `flumendata.local/spark` e `flumendata.local/jupyter` e baixa as imagens travadas do PostgreSQL e do RustFS. Se for usar o Trino ou o Superset, rode também `just up bi` uma vez, enquanto está online: ele baixa a imagem travada do Trino e constrói a imagem do Superset. Para o Airflow, rode também `just up orchestration` uma vez, enquanto está online: ele constrói a imagem do Airflow e baixa a imagem travada do proxy do socket. Depois disso, o `just up` (e o `just up bi`, o `just up orchestration`) é atendido pelas imagens locais e não precisa de rede.

Uma imagem está atual quando existe, o label `org.opencontainers.image.revision` dela é o último commit que mudou as entradas dessa imagem (o commit do merge quando um merge trouxe a mudança), e essa revisão é um commit limpo. O `just up` constrói apenas as imagens que não estão atuais. Com as imagens presentes, ele não precisa de rede nem do cache de build, então `docker builder prune`, `docker system prune` ou a coleta de lixo do próprio BuildKit não importam. Ele só precisa de rede de novo quando uma imagem tem de ser reconstruída: depois de um `git pull` que mudou as entradas dela, quando essas entradas têm alterações não commitadas (a revisão termina em `-dirty`), em uma cópia sem histórico git (revisão `unknown`) ou depois de a imagem ser removida; a reconstrução baixa as entradas de novo, a menos que o cache ainda as tenha. Para conferir antes de subir, compare as revisões que o checkout espera com os labels das imagens, como na verificação do servidor da opção 2 abaixo; se forem diferentes, o `just up` reconstrói e, sem rede, para. A subida só com o Compose, descrita no fim da opção 2, nunca constrói, mas também não confere as imagens com o checkout, então use-a apenas como plano B.

**Opção 2: copiar as imagens de outra máquina** que já as construiu. Ela tem três pré-requisitos; se um falhar, use a opção 1:

- **O image store containerd nas duas máquinas.** O `docker info --format '{{json .DriverStatus}}'` precisa mostrar `io.containerd.snapshotter.v1`. No store clássico `overlay2` (mantido por um engine atualizado de uma versão antiga) o ID de uma imagem não é o digest do pin dela, e as imagens baixadas não podem ser encontradas pelas referências travadas.
- **A mesma arquitetura de CPU** nas duas máquinas.
- **O mesmo commit** nas duas máquinas, sem nada modificado. Nas duas, `git rev-parse HEAD` precisa imprimir o mesmo valor e `git status --porcelain` não pode imprimir nada. A máquina de origem reconstrói logo antes do `docker save`, então as imagens correspondem ao checkout dela, e os labels de revisão impressos lá (`org.opencontainers.image.revision`) não podem terminar em `-dirty` nem ser `unknown` (a verificação está abaixo). Cada label é o último commit que mudou as entradas daquela imagem, e não o `HEAD`: em geral ele é mais antigo que o `HEAD`, e os dois labels podem ser diferentes; quando um merge trouxe a mudança, esse commit é o commit do merge. A verificação de `-dirty` é diferente do `git status --porcelain`: ela olha só `images/<imagem>`, `conf/<imagem>`, `docker-bake.hcl` e os valores do `versions.env` que a imagem usa, e também conta arquivos não rastreados e ignorados; o `git status --porcelain --ignored --untracked-files=all -- images/<imagem> conf/<imagem> docker-bake.hcl` mostra o que deixa uma imagem suja.

O servidor precisa de cinco imagens para o core: as três construídas localmente (hive, spark, jupyter) e as duas imagens de terceiros travadas, todas referenciadas no `versions.env`. Com o profile `sql` ou `bi` ele precisa também da imagem travada do Trino (`TRINO_IMAGE`, tratada como as imagens do PostgreSQL e do RustFS abaixo: `docker save` nela e, depois do `docker load`, devolva o nome com `docker tag "${ref##*@}" "${ref%@*}"`), com o `bi` da imagem construída localmente `flumendata.local/superset:<SUPERSET_VERSION>` (`just build superset`, depois salve-a e confira o label de revisão como as outras) e, com o `orchestration`, da imagem construída localmente `flumendata.local/airflow:<AIRFLOW_VERSION>`, tratada do mesmo modo (`just build airflow`), e da `DOCKER_SOCKET_PROXY_IMAGE` travada, tratada como a imagem do Trino, e, com o `uc`, da imagem construída localmente `flumendata.local/unitycatalog:<UNITYCATALOG_VERSION>`, tratada do mesmo modo (`just build unitycatalog`). Na máquina que as tem, a partir da raiz do repositório:

```bash
hive="flumendata.local/hive:$(sed -n 's/^HIVE_VERSION=//p' versions.env)"
spark="flumendata.local/spark:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
jupyter="flumendata.local/jupyter:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
rustfs="$(sed -n 's/^RUSTFS_IMAGE=//p' versions.env)"
postgres="$(sed -n 's/^POSTGRES_IMAGE=//p' versions.env)"
tests="flumendata.local/tests:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
git rev-parse HEAD
git status --porcelain
just build stack
# se você também copiar a imagem tests: just build tests
# o servidor precisa reproduzir estas revisões: os labels impressos abaixo são iguais à 2ª coluna daqui (hive, jupyter, spark, tests: o plan lista as imagens em ordem alfabética)
# sem a imagem tests, tire `tests` do comando plan e "$tests" do comando inspect
scripts/ci/build-plan.sh plan stack tests | cut -f1,3
docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$hive" "$jupyter" "$spark" "$tests"
docker save "$hive" "$spark" "$jupyter" "$rustfs" "$postgres" | ssh <usuário>@<servidor> docker load
```

Para os smoke tests e o cliente do início rápido você também precisa da imagem tests (ela existe na máquina de origem depois que o `just test` ou o `just build tests` rodou lá) e, para os procedimentos com rclone dos guias, da imagem `S3_CLI_IMAGE` (presente depois que um guia a usou). Copie-as do mesmo jeito:

```bash
tests="flumendata.local/tests:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
rclone="$(sed -n 's/^S3_CLI_IMAGE=//p' versions.env)"
docker save "$tests" "$rclone" | ssh <usuário>@<servidor> docker load
```

Para os profiles `sql` e `bi`, copie também a imagem travada do Trino e, para o `bi`, a imagem do Superset. A primeira parte roda na máquina de origem, a segunda no servidor, depois do load e do `just init` (o Compose precisa do `.env` que ele cria): o Trino chega só com um ID, então devolva o nome a ele, depois compare a revisão da imagem do Superset (nenhum dos valores pode terminar em `-dirty` nem ser `unknown`) e confira que todas as imagens do profile chegaram (o último comando imprime um erro para cada imagem que falta):

```bash
trino="$(sed -n 's/^TRINO_IMAGE=//p' versions.env)"
superset="flumendata.local/superset:$(sed -n 's/^SUPERSET_VERSION=//p' versions.env)"
# máquina de origem
just build superset
docker save "$trino" "$superset" | ssh <usuário>@<servidor> docker load
# servidor, depois do load e do `just init`
docker tag "${trino##*@}" "${trino%@*}"
scripts/ci/build-plan.sh plan superset | cut -f1,3
docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$superset"
docker compose --profile bi config --images | xargs -r -n1 docker image inspect --format '{{.Id}}'
```

Para o profile `orchestration`, faça o mesmo com a imagem travada do proxy do socket e a imagem do Airflow: nos comandos acima use `DOCKER_SOCKET_PROXY_IMAGE` onde está `TRINO_IMAGE`, `airflow` onde está `superset`, `AIRFLOW_VERSION` onde está `SUPERSET_VERSION` e `--profile orchestration` onde está `--profile bi`. Para o profile `gateway`, copie a `CADDY_IMAGE` travada do mesmo jeito que a imagem do Trino (nada é construído para ele) e use `--profile gateway` na última verificação.

Para o profile experimental `uc`, copie só a imagem do servidor do Unity Catalog, que é construída localmente: nos comandos acima use `unitycatalog` onde está `superset`, `UNITYCATALOG_VERSION` onde está `SUPERSET_VERSION` e `--profile uc` onde está `--profile bi`, e deixe de fora o que é da imagem do Trino: a linha `trino=`, a linha `docker tag "${trino##*@}" ...` e o `"$trino"` do `docker save` (o `uc` não baixa nenhuma imagem própria).

Depois, no servidor, crie a configuração. O `docker load` restaura as imagens que você construiu com os nomes delas, mas cada imagem baixada chega só com o ID, que é o digest do pin dela em `versions.env`; por isso o Compose não a encontraria e tentaria baixá-la. Devolva os nomes a elas, confira que esta máquina está no mesmo commit da origem e que toda imagem que o Compose vai usar chegou (o último comando imprime um erro para cada imagem que faltar e termina com status diferente de zero; ele prova o carregamento, não o commit):

```bash
just init
hive="flumendata.local/hive:$(sed -n 's/^HIVE_VERSION=//p' versions.env)"
spark="flumendata.local/spark:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
jupyter="flumendata.local/jupyter:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
rustfs="$(sed -n 's/^RUSTFS_IMAGE=//p' versions.env)"
postgres="$(sed -n 's/^POSTGRES_IMAGE=//p' versions.env)"
tests="flumendata.local/tests:$(sed -n 's/^SPARK_VERSION=//p' versions.env)"
for ref in "$rustfs" "$postgres"; do docker tag "${ref##*@}" "${ref%@*}"; done
# só se você também copiou a imagem do rclone:
# rclone="$(sed -n 's/^S3_CLI_IMAGE=//p' versions.env)"; docker tag "${rclone##*@}" "${rclone%@*}"
git rev-parse HEAD
git status --porcelain
# o que precisa conferir: o HEAD acima é igual ao da origem, e os labels abaixo são iguais à 2ª coluna daqui (hive, jupyter, spark, tests)
# sem a imagem tests, tire `tests` do comando plan e "$tests" do comando inspect
scripts/ci/build-plan.sh plan stack tests | cut -f1,3
docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$hive" "$jupyter" "$spark" "$tests"
docker compose config --images | xargs -r -n1 docker image inspect --format '{{.Id}}'
```

Os comandos `git` precisam imprimir o mesmo `HEAD` da origem e mais nada, e cada revisão do `plan stack tests` precisa ser igual ao label da imagem carregada (nenhum dos dois pode terminar em `-dirty` nem ser `unknown`). Quando forem, as imagens são exatamente o que este checkout constrói, e o `just up` é o jeito de subir: ele confere cada imagem com o checkout de novo a cada execução, então também pega uma imagem que sobrou de um `git pull` posterior, e não constrói nada. O `just test` funciona do mesmo modo para a imagem tests, que a mesma verificação cobre (uma imagem tests copiada, no mesmo commit, é pulada):

```bash
just up
just test -m "not large"
```

Use `-m "not large"` em uma stack em uso e tire-o em uma ociosa. O `just down` é seguro: não constrói nada.

Se uma revisão não conferir (outro commit, alterações não commitadas nas entradas de uma imagem, uma cópia sem histórico git), o `just up` reconstruiria essa imagem e precisaria de rede. O plano B é subir direto com o Compose, que nunca constrói:

```bash
scripts/check-pins.sh && docker compose up -d --wait --wait-timeout 300 --pull never
```

No mesmo plano B, os smoke tests rodam pelo serviço Compose deles. Isto espelha a receita do `just test` (o mesmo ambiente, os mesmos passos, a verificação do log do Hive Metastore no fim); use `-m "not large"` em uma stack em uso e tire-o em uma ociosa:

```bash
running="$(docker compose --profile '*' ps --status running --services)"
workers="$(printf '%s\n' "$running" | grep -E '^spark-worker-[0-9]+$' | sort | paste -sd, -)"
services="$(printf '%s\n' "$running" | sort | paste -sd, -)"
echo "Running workers: $workers"
scripts/check-pins.sh && TEST_EXPECTED_WORKERS="$workers" TEST_RUNNING_SERVICES="$services" docker compose --profile test run --rm --no-deps tests pytest -m "not large"
scripts/ci/check-hms-log.sh
```

!!! warning "A subida só com o Compose não confere as imagens com o checkout"
    Ela sobe, e a receita de testes acima roda, as imagens que estiverem na máquina com esses nomes, então, depois de um `git pull`, pode rodar imagens que não correspondem mais ao código. Use-a só quando você souber que as imagens são as certas, e rode o `scripts/check-pins.sh` depois de qualquer mudança no `.env` (o `&&` já faz isso).

!!! warning "Atualizar um servidor offline exige rede quando as imagens mudam"
    Um `git pull` seguido de `just up` reconstrói apenas as imagens cujas entradas diferem. As entradas de uma imagem são `images/<imagem>`, `conf/<imagem>` (`images/hive` e `conf/hive`, `images/spark` e `conf/spark`, `images/jupyter` e `conf/jupyter`, `images/superset` e `conf/superset`, `images/airflow` e `conf/airflow`, `images/unitycatalog` e `conf/unitycatalog`), `docker-bake.hcl` e os valores das chaves do `versions.env` que essa imagem usa; arquivos não rastreados e ignorados nesses diretórios também contam. A mudança em uma imagem, ou em uma chave que só outra imagem usa, reconstrói apenas a imagem afetada; um comentário editado no `versions.env` não reconstrói nada; qualquer mudança no `docker-bake.hcl`, até um comentário, reconstrói todas as imagens. A reconstrução baixa as entradas, então precisa de acesso à internet. Um pull que só altera documentação, testes ou outros arquivos deixa as imagens intactas. Faça a atualização em uma máquina com rede, ou copie as imagens reconstruídas como na opção 2.

## Próximos passos {#next-steps}

- [Início Rápido](quickstart.md): sua primeira sessão Spark Connect e tabela Delta.
- [Arquitetura](architecture.md): como serviços, redes e volumes se encaixam.
- [Acesso remoto](remote-access.md): como alcançar a stack a partir de outra máquina.
- [Limitações conhecidas](../reference/known-limitations.md): o que saber antes de carregar dados.
